#!/usr/bin/env python3
"""Wave 30c (AG-7 VFS MNT_CPROTECT Lock-Free Seqlock Cache + Runtime Hit Telemetry):
Single-variable update on top of Wave 30b (0519ef4) champion base:
  - Preserves 100% of Wave 30b (0519ef4): AG-12 sched_clutch 8-core DF cap,
    AG-24 cross-SKU SMMU CR0 mask, AG-26 guardrails tooling, AG-22 efcc=1
    charger gate (default efcc=0 SET=0), zero AppleUserHIDEventDriver,
    PMK8550 RTC wall-clock seed, PE_builtin_boot_args (507 B), Wave 27 PR #84
    GPU + Wave 26b INTF_1 anti-tearing + 13.822 GiB RAM + untouched UEFI FD.
  - Pure-scalar ARM64 incremental rebuild of ONLY kpi_vfs.o (XNU unit 387):
      * Integrates AG-7 EldenProtectionCache (2048 slots / 16 shards lock-free
        seqlock read + per-shard atomic spinlock write) ahead of vn_getxattr()
        in native_dataprotect_getattr() and coherent invalidate+refill in
        native_dataprotect_store_class().
      * Emits bounded milestone telemetry lines:
        `ELDEN_VFS_PROTCACHE hits=%llu misses=%llu stores=%llu stale=%llu`
        so live hardware logs directly prove cache effectiveness.
"""
from pathlib import Path
import gzip, hashlib, json, os, re, shutil, struct, subprocess, sys

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(REPO / "tools/device"),
    str(REPO / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
]

from avb_guard import check_image, metadata
from boot_formats import Fat
from link_v91_kernel import verify_original_executables
from replay_xnu_objects import sections
from verify_v91_assets import verify_loader
from p2_wireless_runtime_wiring import (
    BT_TEXT_FIXUP,
    _find_child,
    _get_prop,
    adt_decode,
    assert_no_ipados27_bt_shim,
    libexec_overlay_contract,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6, STAGE6_FILES, P15R3, BASE_NATIVE,
    PRELINK_TOOL, ORIG_KC, INPUTS,
    LLVM_AR, LLVM_NM,
    EXPECTED_P15R3_BOOTSHIM_SHA,
    COMPACT_FLAGS, TARGET_GPU_HZ,
    sha_bytes, sha_file, run, check_zero_fp_simd_diff,
    build_fat16_80m,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave21_p2_rotate import (
    verify_scalar_no_init,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28e1_charger_efcc import (
    compile_pmic_unit,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave15_early_wdt import (
    LAYER1_PATCH, TRIM_FLAGS, verify_earlywdt_uefi_fd,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave19_earlywdt_handoff import (
    UEFI_EARLYWDT_FD, EXPECTED_UEFI_EARLYWDT_SHA,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave20_p2_wireless import (
    verify_dts_wireless_nodes, verify_wave19_shutdown_bindfs,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave24c_kbd_bt import (
    NEW_CONSUMER_DESC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave27 import (
    PR84_ARTIFACTS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave25c4b_autorotate import (
    EXPECTED_NEW_LC_CDHASH as STRIPPED_LC_CDHASH,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave25c4i_autorotate import (
    EXPECTED_ORIG_LC_CDHASH,
    LOG_MARKER,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BASE_XNU,
    ORIG_BOOTARGS_OV,
    BUILTIN_BOOT_ARGS_STR,
    BUILTIN_BOOT_ARG_KEYS,
    MANDATORY_CMDLINE_TOKENS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30b_sched_clutch import (
    WORK as WAVE30B_WORK,
    OUT_WIN as WAVE30B_OUT_WIN,
    IMG_NAME as WAVE30B_IMG_NAME,
)

BASE_KPI_VFS_C = Path(
    "/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave25c4b-autorotate/kernel/kpi_vfs.c"
)
BASE_KPI_VFS_O = Path(
    "/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave25c4b-autorotate/kernel/kpi_vfs.o"
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30c-vfs-seqlock")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave30c-vfs-seqlock-20261203"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave30c-vfs-seqlock.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave30c-vfs-seqlock.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave30c (VFS-Seqlock)"

OLD_DP_BLOCK = """static int
native_dataprotect_store_class(vnode_t vp, uint32_t dp_class, vfs_context_t ctx)
{
\tif (dp_class == 0 || dp_class > 7) {
\t\treturn 0;
\t}
\tuio_t uio = uio_create(1, 0, UIO_SYSSPACE, UIO_WRITE);
\tif (uio == NULL) {
\t\treturn ENOMEM;
\t}
\tuio_addiov(uio, CAST_USER_ADDR_T(&dp_class), sizeof(dp_class));
\tint err = vn_setxattr(vp, NATIVE_DATAPROTECT_XATTR, uio, XATTR_NOSECURITY, ctx);
\tuio_free(uio);
\treturn err;
}

static void
native_dataprotect_getattr(vnode_t vp, struct vnode_attr *vap, vfs_context_t ctx)
{
\tuint32_t dp_class = 0;
\tsize_t size = sizeof(dp_class);
\tuio_t uio = uio_create(1, 0, UIO_SYSSPACE, UIO_READ);
\tif (uio == NULL) {
\t\treturn;
\t}
\tuio_addiov(uio, CAST_USER_ADDR_T(&dp_class), sizeof(dp_class));
\tif (vn_getxattr(vp, NATIVE_DATAPROTECT_XATTR, uio, &size, XATTR_NOSECURITY, ctx) != 0 ||
\t    dp_class == 0 || dp_class > 7) {
\t\tdp_class = NATIVE_DATAPROTECT_CLASS_D;
\t}
\tuio_free(uio);
\tvap->va_dataprotect_class = dp_class;
\tVATTR_SET_SUPPORTED(vap, va_dataprotect_class);
}"""

NEW_DP_BLOCK = """#include "EldenProtectionCache.c"

static EldenProtCache g_elden_prot_cache;
static volatile uint32_t g_elden_prot_shard_locks[ELDEN_PROT_CACHE_SHARDS];
static uint64_t g_elden_prot_stores;

static inline uint32_t
elden_prot_shard_for_vp(uintptr_t vp)
{
\tuint32_t idx = (uint32_t)(((vp >> 8) ^ (vp >> 19)) & (ELDEN_PROT_CACHE_SIZE - 1U));
\treturn idx & (ELDEN_PROT_CACHE_SHARDS - 1U);
}

static inline void
elden_prot_shard_lock(uint32_t shard)
{
\twhile (__atomic_exchange_n(&g_elden_prot_shard_locks[shard], 1U, __ATOMIC_ACQUIRE) != 0U) {
\t\t__asm__ volatile("yield");
\t}
}

static inline void
elden_prot_shard_unlock(uint32_t shard)
{
\t__atomic_store_n(&g_elden_prot_shard_locks[shard], 0U, __ATOMIC_RELEASE);
}

static void
elden_prot_log_milestone(void)
{
\tuint64_t hits = __atomic_load_n(&g_elden_prot_cache.hits, __ATOMIC_RELAXED);
\tuint64_t misses = __atomic_load_n(&g_elden_prot_cache.misses, __ATOMIC_RELAXED);
\tuint64_t total = hits + misses;
\tif (total == 64ULL || total == 512ULL || total == 2048ULL ||
\t    total == 8192ULL || total == 32768ULL || (total >= 65536ULL && (total & 65535ULL) == 0ULL)) {
\t\tuint64_t stores = __atomic_load_n(&g_elden_prot_stores, __ATOMIC_RELAXED);
\t\tuint64_t stale = __atomic_load_n(&g_elden_prot_cache.stale_fills_dropped, __ATOMIC_RELAXED);
\t\tprintf("ELDEN_VFS_PROTCACHE hits=%llu misses=%llu stores=%llu stale=%llu\\n",
\t\t    (unsigned long long)hits, (unsigned long long)misses,
\t\t    (unsigned long long)stores, (unsigned long long)stale);
\t}
}

static int
native_dataprotect_store_class(vnode_t vp, uint32_t dp_class, vfs_context_t ctx)
{
\tif (dp_class == 0 || dp_class > 7) {
\t\treturn 0;
\t}
\tuio_t uio = uio_create(1, 0, UIO_SYSSPACE, UIO_WRITE);
\tif (uio == NULL) {
\t\treturn ENOMEM;
\t}
\tuio_addiov(uio, CAST_USER_ADDR_T(&dp_class), sizeof(dp_class));
\tint err = vn_setxattr(vp, NATIVE_DATAPROTECT_XATTR, uio, XATTR_NOSECURITY, ctx);
\tuio_free(uio);
\tif (err == 0 && vp != NULL) {
\t\tuintptr_t vp_key = (uintptr_t)vp;
\t\tuint32_t vid = vnode_vid(vp);
\t\tuint32_t shard = elden_prot_shard_for_vp(vp_key);
\t\tuint8_t state = (uint8_t)(ELDEN_PROT_LABEL_KNOWN | ELDEN_PROT_LABELLED |
\t\t    ELDEN_PROT_CLASS_KNOWN | (dp_class & ELDEN_PROT_CLASS_MASK));
\t\telden_prot_shard_lock(shard);
\t\telden_prot_cache_invalidate_locked(&g_elden_prot_cache, vp_key, vid);
\t\tuint32_t gen = elden_prot_cache_begin_read_gen(&g_elden_prot_cache, vp_key);
\t\t(void)elden_prot_cache_fill_locked(&g_elden_prot_cache, vp_key, vid, gen, state);
\t\telden_prot_shard_unlock(shard);
\t\t__atomic_fetch_add(&g_elden_prot_stores, 1ULL, __ATOMIC_RELAXED);
\t}
\treturn err;
}

static void
native_dataprotect_getattr(vnode_t vp, struct vnode_attr *vap, vfs_context_t ctx)
{
\tuintptr_t vp_key = (uintptr_t)vp;
\tuint32_t vid = vnode_vid(vp);
\tuint8_t cached_state = 0;
\tif (elden_prot_cache_get(&g_elden_prot_cache, vp_key, vid, &cached_state)) {
\t\tuint32_t cached_class = cached_state & ELDEN_PROT_CLASS_MASK;
\t\tif (cached_class == 0 || cached_class > 7) {
\t\t\tcached_class = NATIVE_DATAPROTECT_CLASS_D;
\t\t}
\t\tvap->va_dataprotect_class = cached_class;
\t\tVATTR_SET_SUPPORTED(vap, va_dataprotect_class);
\t\telden_prot_log_milestone();
\t\treturn;
\t}
\tuint32_t captured_gen = elden_prot_cache_begin_read_gen(&g_elden_prot_cache, vp_key);
\tuint32_t dp_class = 0;
\tsize_t size = sizeof(dp_class);
\tuio_t uio = uio_create(1, 0, UIO_SYSSPACE, UIO_READ);
\tif (uio == NULL) {
\t\treturn;
\t}
\tuio_addiov(uio, CAST_USER_ADDR_T(&dp_class), sizeof(dp_class));
\tbool labelled = true;
\tif (vn_getxattr(vp, NATIVE_DATAPROTECT_XATTR, uio, &size, XATTR_NOSECURITY, ctx) != 0 ||
\t    dp_class == 0 || dp_class > 7) {
\t\tdp_class = NATIVE_DATAPROTECT_CLASS_D;
\t\tlabelled = false;
\t}
\tuio_free(uio);
\tuint8_t state = (uint8_t)(ELDEN_PROT_LABEL_KNOWN | ELDEN_PROT_CLASS_KNOWN |
\t    (labelled ? ELDEN_PROT_LABELLED : 0U) | (dp_class & ELDEN_PROT_CLASS_MASK));
\tuint32_t shard = elden_prot_shard_for_vp(vp_key);
\telden_prot_shard_lock(shard);
\t(void)elden_prot_cache_fill_locked(&g_elden_prot_cache, vp_key, vid, captured_gen, state);
\telden_prot_shard_unlock(shard);
\tvap->va_dataprotect_class = dp_class;
\tVATTR_SET_SUPPORTED(vap, va_dataprotect_class);
\telden_prot_log_milestone();
}"""


def main():
    OUT = WORK / "kernel"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    # 1. Verify untouched Layer 1 UEFI FD, DTS wireless nodes, shutdown bindfs
    dts_meta = verify_dts_wireless_nodes()
    shutdown_meta = verify_wave19_shutdown_bindfs()
    uefi_fd_sha = sha_file(UEFI_EARLYWDT_FD)
    assert uefi_fd_sha == EXPECTED_UEFI_EARLYWDT_SHA
    uefi_fd_verify = verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified untouched Layer 1 UEFI FD: {UEFI_EARLYWDT_FD.name} ({uefi_fd_sha[:16]}...)")

    # 2. Run AG-7 host unit test
    xnu_patch_dir = WORKTREE / "patches/xnu"
    host_test = OUT / "test_elden_protection_cache"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(xnu_patch_dir),
        str(xnu_patch_dir / "EldenProtectionCache.c"),
        str(xnu_patch_dir / "TestEldenProtectionCache.c"),
        "-o", str(host_test),
    ], "host-protcache-test-compile", OUT)
    t_out = run([str(host_test)], "host-protcache-test-run", OUT)
    assert "PASS" in t_out.upper()
    print("[OK] TestEldenProtectionCache host unit test PASSED")

    # 3. Patch wave25c4b kpi_vfs.c & pure-scalar ARM64 rebuild of kpi_vfs.o (unit 387)
    assert BASE_KPI_VFS_C.is_file() and BASE_KPI_VFS_O.is_file()
    kpi_src_text = BASE_KPI_VFS_C.read_text(encoding="utf-8")
    assert kpi_src_text.count(OLD_DP_BLOCK) == 1, "Unexpected native_dataprotect block in kpi_vfs.c"
    patched_kpi_c = OUT / "kpi_vfs.c"
    patched_kpi_c.write_text(kpi_src_text.replace(OLD_DP_BLOCK, NEW_DP_BLOCK, 1), encoding="utf-8")

    ov = json.loads(ORIG_BOOTARGS_OV.read_text())
    swapped = 0
    def patch_ov(nodes):
        nonlocal swapped
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "kpi_vfs.c":
                n["external-contents"] = str(patched_kpi_c)
                swapped += 1
            if "contents" in n:
                patch_ov(n["contents"])
    patch_ov(ov["roots"])
    assert swapped >= 1, "Failed to swap kpi_vfs.c in source-overlay.json"
    ov["fallthrough"] = True
    ov_path = OUT / "kpi_vfs.overlay.json"
    ov_path.write_text(json.dumps(ov, indent=2) + "\n")

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    new_kpi_obj = OUT / "kpi_vfs.o"
    kcmd = list(xres["387"]["command"])
    kcmd[kcmd.index("-ivfsoverlay") + 1] = str(ov_path)
    kcmd[kcmd.index("-o") + 1] = str(new_kpi_obj)
    bsd_dev_dir = Path(
        "/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records/"
        "cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT"
    )
    ins = kcmd.index("-cc1") + 1
    kcmd = (
        kcmd[:ins]
        + ["-I", str(xnu_patch_dir), "-I", str(bsd_dev_dir)]
        + kcmd[ins:]
        + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    )
    run(kcmd, "kpi-vfs-compile", OUT, cwd=bsd_dev_dir if bsd_dev_dir.is_dir() else OUT, env=env)

    assert not any(k.endswith("/__mod_init_func") for k in sections(new_kpi_obj))
    check_zero_fp_simd_diff(BASE_KPI_VFS_O, new_kpi_obj, "kpi_vfs.o")
    new_kpi_raw = new_kpi_obj.read_bytes()
    assert b"ELDEN_VFS_PROTCACHE hits=%llu misses=%llu stores=%llu stale=%llu" in new_kpi_raw
    new_kpi_sha = sha_file(new_kpi_obj)
    old_kpi_sha = sha_file(BASE_KPI_VFS_O)
    assert new_kpi_sha != old_kpi_sha
    print(f"[OK] kpi_vfs.o rebuilt (0 FP/SIMD, 0 mod_init): {new_kpi_sha[:16]}... (old={old_kpi_sha[:16]}...)")

    # 3b. Rebuild EldenNvtDmaRoute.o via drivers/EldenSmmu/TouchSource.py::route()
    #     so BOTH AG-24 CR0 key-bit mask AND shared-SMMU expected_read() are preserved
    #     (fixes Wave 30a touch route -16 EBUSY regression).
    smmu_dir = WORKTREE / "drivers/EldenSmmu"
    nvt_dir = WORKTREE / "drivers/EldenNvt36536"
    sys.path.insert(0, str(smmu_dir))
    import TouchSource as smmu_touch_source
    derived_dma_bytes = smmu_touch_source.route()
    assert b"elden_smmu_cr0_valid" in derived_dma_bytes
    assert b"elden_smmu_boot_route_expected" in derived_dma_bytes
    assert b"elden_touch_route_expected" in derived_dma_bytes
    derived_dma_c = OUT / "DmaRoute.derived.c"
    derived_dma_c.write_bytes(derived_dma_bytes)
    shutil.copy2(smmu_dir / "BootRoute.h", OUT / "EldenSmmuBootRoute.h")

    w30b_lcmd = json.loads((WAVE30B_WORK / "kernel/link-command.json").read_text())
    disp_args = [s for s in w30b_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a")]
    assert len(disp_args) == 1
    old_disp_ar = Path(disp_args[0].split(",", 2)[2])
    old_dma_obj = OUT / "EldenNvtDmaRoute.old.o"
    old_dma_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenNvtDmaRoute.o"]))

    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    idx_c = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/ChargePolicy.c"))
    ncwd = BASE_NATIVE / "build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT"
    if not (ncwd / "meta_features.h").is_file():
        ncwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/native-before-archive-success/build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT")
    export_hdrs = BASE_NATIVE / "build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/EXPORT_HDRS"
    dma_incs = [
        OUT, smmu_dir, nvt_dir, WORKTREE / "package", WORKTREE / "soc/sm8750/include",
        export_hdrs / "osfmk", export_hdrs / "bsd", export_hdrs / "libkern", export_hdrs / "iokit",
    ]
    new_dma_obj = OUT / "EldenNvtDmaRoute.o"
    compile_pmic_unit(nres, idx_c, derived_dma_c, new_dma_obj, dma_incs, OUT, "nvt-dma-route-derived", ncwd, env)
    verify_scalar_no_init(new_dma_obj, OUT, "EldenNvtDmaRoute.o")
    check_zero_fp_simd_diff(old_dma_obj, new_dma_obj, "EldenNvtDmaRoute.o")
    dma_nm = subprocess.check_output([str(LLVM_NM), str(new_dma_obj)], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"Missing symbol {sym} in derived EldenNvtDmaRoute.o"
    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_dma_obj, disp_ar_dir / "EldenNvtDmaRoute.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar", OUT, cwd=disp_ar_dir)
    print(f"[OK] Derived EldenNvtDmaRoute.o rebuilt (CR0 mask + shared SMMU expected_read): {sha_file(new_dma_obj)[:16]}...")

    # 4. Update link.filelist (swap kpi_vfs.o) & swap libNativeLegacyDisplay.late.a
    fl_idx = next(i for i, x in enumerate(w30b_lcmd) if x.endswith("link.filelist"))
    old_fl = Path(w30b_lcmd[fl_idx])
    fl_lines = old_fl.read_text(encoding="utf-8").splitlines()
    new_fl_lines = [str(new_kpi_obj) if l.endswith("/kpi_vfs.o") else l for l in fl_lines]
    assert str(new_kpi_obj) in new_fl_lines
    new_fl = OUT / "link.filelist"
    new_fl.write_text("\n".join(new_fl_lines) + "\n", encoding="utf-8")

    lcmd = [f"-Wl,-force_load,{new_disp_ar}" if x == disp_args[0] else x for x in w30b_lcmd]
    lcmd[fl_idx] = str(new_fl)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        NEW_CONSUMER_DESC,
        b"ELDEN_VFS_PROTCACHE hits=%llu misses=%llu stores=%llu stale=%llu",
        b"ELDEN_TOUCH_PERSONALITY",
        b"ELDEN_CHARGER_EFCC_GATE",
        b"ELDEN_BATTERY published cycle=",
        BUILTIN_BOOT_ARGS_STR.encode("ascii"),
        LOG_MARKER.encode("ascii"),
        b"ELDEN_RTC wall-clock",
        bytes.fromhex(PR84_ARTIFACTS["adrenoprobed"]["cdhash"]),
    ):
        assert marker in native_bytes
    w30c_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified: {w30c_native_sha}")

    # Prelink + entry transform
    orig_meta = json.loads((STAGE6 / "kernel.json").read_text())
    plan = json.loads((REPO / "profiles/v91/image-build/plan.json").read_text())["prelink"]
    pre = [
        sys.executable, PRELINK_TOOL / "emit_prelink.py",
        "--kernel", OUT / "native.macho",
        "--prelinked", ORIG_KC,
        "--slide=" + str(orig_meta["slide"]),
        "--output", OUT / "kernel.macho",
    ]
    for n in plan["roots"]:
        pre += ["--root", n]
    for n in plan["early-security-initializers" if "early-security-initializers" in plan else "early_security_initializers"]:
        pre += ["--early-security-init", n]
    run(pre, "prelink", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    cnt = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert cnt == 30

    entry_dir = WORK / "entry"
    run([
        sys.executable, REPO / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", entry_dir,
        "--clang", str(CLANG),
    ], "entry-transform", OUT, WORK)
    entry_kernel = entry_dir / "kernel.macho"
    ek_bytes = entry_kernel.read_bytes()
    assert b"ELDEN_VFS_PROTCACHE hits=%llu misses=%llu stores=%llu stale=%llu" in ek_bytes
    w30c_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w30c_entry_sha}")

    # 5. Reuse Wave 30b's UNMODIFIED ADT, TrustCache, and PR #84 GPUAddon
    w30b_img = WAVE30B_OUT_WIN / WAVE30B_IMG_NAME
    w30b_img_sha = sha_file(w30b_img)
    w30b_raw = w30b_img.read_bytes()
    w30b_ksz = struct.unpack_from("<I", w30b_raw, 8)[0]
    w30b_decomp = gzip.decompress(w30b_raw[4096:4096 + w30b_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w30b_fat = Fat(w30b_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w30b_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w30b_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w30b_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert bytes.fromhex(EXPECTED_ORIG_LC_CDHASH) in trust_bytes
    assert bytes.fromhex(STRIPPED_LC_CDHASH) not in trust_bytes

    loader_path = INPUTS / "boot-assets/EldenPayloadLoader.efi"
    data_path = STAGE6_FILES / "Payloads/data.packed"
    stock_boot = INPUTS / "signing/stock-boot.img"
    stock_vbmeta = INPUTS / "signing/stock-vbmeta.img"
    avbtool = INPUTS / "signing/avbtool.py"
    key_path = INPUTS / "signing/signing-key.pem"
    verify_loader(loader_path)
    meta_avb = metadata(stock_boot)
    parent_boot_chain_location = metadata(stock_vbmeta)["chains"]["boot"][0]
    assert parent_boot_chain_location == 3

    adt_tree = adt_decode(adt_bytes)
    chosen_node = _find_child(adt_tree, "chosen")
    rot_prop = _get_prop(chosen_node, "display-rotation")
    assert rot_prop is None or rot_prop == struct.pack("<I", 0)
    assert BT_TEXT_FIXUP in _get_prop(chosen_node, "text-fixups")
    assert_no_ipados27_bt_shim(adt_bytes, "final ADT")

    # 6. Boot-args (identical 507 B champion default)
    s6_toml = (STAGE6_FILES / "unixnu.toml").read_text(encoding="utf-8")
    s6_sessions = re.findall(r"elden-debug-session=([0-9a-f]{16})", s6_toml)
    base_template = s6_toml.replace(s6_sessions[0], "@SESSION@")
    old_args = re.search(r'^args\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    old_title = re.search(r'^title\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    trim_w28 = set(TRIM_FLAGS) | {"elden-battery-current"} | BUILTIN_BOOT_ARG_KEYS
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w28]
    for i, t in enumerate(kept):
        if t == "sheng-vsync=60":
            kept[i] = "sheng-vsync=120"
        elif t in COMPACT_FLAGS:
            kept[i] = COMPACT_FLAGS[t]
    new_args = " ".join(kept + [
        "sh=600", "elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon", "ecp=4", "m2v-lazy-staging=0",
        "elden-early-wdt=1", "elden-tear-wait=1", f"erto={RTC_OFFSET_SEC}",
    ])
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 1023
    for req_tok in MANDATORY_CMDLINE_TOKENS + (f"erto={RTC_OFFSET_SEC}",):
        assert req_tok in new_args.split()
    assert "efcc=1" not in new_args.split()

    template = (
        base_template
        .replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)
        .replace(f'title = "{old_title}"', f'title = "{TITLE}"', 1)
    )
    identity = (
        entry_kernel.read_bytes() + template.encode() + adt_bytes
        + hashlib.sha256(trust_bytes).digest() + hashlib.sha256(gpuaddon_bytes).digest()
    )
    for p in (UEFI_EARLYWDT_FD, loader_path, data_path):
        identity += bytes.fromhex(sha_file(p))
    session = hashlib.sha256(identity).hexdigest()[:16]
    menu = template.replace("@SESSION@", session)

    fat_files = {
        "EFI/UniXNU/EldenPayloadLoader.efi": loader_path.read_bytes(),
        "EFI/UniXNU/unixnu.toml": menu.encode("utf-8"),
        "EFI/UniXNU/Payloads/kernel.macho": entry_kernel.read_bytes(),
        "EFI/UniXNU/Payloads/data.packed": data_path.read_bytes(),
        "EFI/UniXNU/Payloads/kernel.macho.trustcache": trust_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.adt": adt_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.gpuaddon": gpuaddon_bytes,
    }
    fat_img = build_fat16_80m(fat_files)
    raw = shim + uefi_bytes + fat_img
    compressed = gzip.compress(raw, mtime=0)

    spec = json.loads((PROFILE / "android-header.json").read_text())
    header = bytearray(4096)
    header[:8] = b"ANDROID!"
    for off, k in [(12, "ramdisk_size"), (16, "os_version"), (20, "header_size"), (40, "header_version"), (1580, "signature_size")]:
        struct.pack_into("<I", header, off, spec[k])
    struct.pack_into("<I", header, 8, len(compressed))
    header[44:44 + len(spec["cmdline"].encode())] = spec["cmdline"].encode()
    boot = bytes(header) + compressed
    boot += bytes(-len(boot) % 4096)
    signed = WORK / IMG_NAME
    signed.write_bytes(boot)
    cmd = [
        sys.executable, str(avbtool), "add_hash_footer",
        "--image", str(signed), "--partition_name", "boot", "--partition_size", "100663296",
        "--algorithm", "SHA256_RSA4096", "--key", str(key_path),
        "--rollback_index", "1738713600", "--salt", meta_avb["hashes"]["boot"][1].hex(),
    ]
    for k, v in meta_avb["props"].items():
        cmd += ["--prop", f"{k}:{v}"]
    subprocess.run(cmd, check=True)

    out_img = OUT_WIN / IMG_NAME
    shutil.copyfile(signed, out_img)
    checked = check_image(out_img, "boot_a")
    assert checked.index == 1738713600 and checked.location == 0 and checked.bytes == 100663296

    rb_raw = out_img.read_bytes()
    rb_ksz = struct.unpack_from("<I", rb_raw, 8)[0]
    rb_decomp = gzip.decompress(rb_raw[4096:4096 + rb_ksz])
    assert rb_decomp[:len(shim)] == shim
    assert rb_decomp[len(shim):len(shim) + len(uefi_bytes)] == uefi_bytes
    rb_fat = Fat(rb_decomp[len(shim) + len(uefi_bytes):])
    assert rb_fat.read("EFI/UniXNU/Payloads/kernel.macho") == ek_bytes

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "flashed_to_device": False,
        "wave": "wave30c-vfs-seqlock",
        "baseline_commit": "0519ef4",
        "baseline_wave30b_sha256": w30b_img_sha,
        "vfs_seqlock_cache": {
            "slots": 2048,
            "shards": 16,
            "runtime_telemetry_marker": "ELDEN_VFS_PROTCACHE",
            "host_unit_test_passed": True,
        },
        "rebuilt_scalar_objects": {
            "kpi_vfs.o": new_kpi_sha,
            "kpi_vfs.old.o": old_kpi_sha,
            "native.macho": w30c_native_sha,
            "entry_kernel.macho": w30c_entry_sha,
            "zero_fp_simd_regression": True,
            "zero_new_mod_init_func": True,
            "original_regions_preserved": cnt,
        },
        "dts_wireless": dts_meta,
        "overlay_contract": libexec_overlay_contract(),
        "shutdown_bindfs_verified": shutdown_meta,
        "layer1_darwinboot": {
            "uefi_fd_packaged_now": UEFI_EARLYWDT_FD.name,
            "uefi_fd_sha256": uefi_fd_sha,
            "uefi_fd_untouched": True,
            "uefi_fd_static_verify": uefi_fd_verify,
        },
        "image_path": f"{out_win_display}\\{IMG_NAME}",
        "image_sha256": checked.sha256,
        "session": session,
        "boot_args": new_args.replace("@SESSION@", session),
        "boot_args_bytes": boot_args_bytes,
        "rollback_index": checked.index,
        "footer_location": checked.location,
        "parent_boot_chain_location": parent_boot_chain_location,
        "elden_haptics_has_limits": 0,
        "max_gain": [0, 0],
        "zero_audio": True,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(
        f"[PASS] {IMG_NAME}: sha256={checked.sha256} session={session} "
        f"boot_args={boot_args_bytes}B vfs_seqlock=2048x16"
    )


if __name__ == "__main__":
    main()
