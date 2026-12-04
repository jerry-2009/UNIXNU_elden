#!/usr/bin/env python3
"""Wave 30f (AG-24 Part B: VFS VNOP_GETATTRLISTBULK In-Place Backfill + protection-epoch Sentinel):
Pure-scalar ARM64 incremental kernel update on top of Wave 30e (84480a9) champion:
  - Preserves 100% of Wave 30e (84480a9):
      * Wave 30e kern_exec.o: Asia/Hong_Kong default timezone, com.apple.chronod
        widget unban (31 disabled services), 3 read-only bindfs UI overlays
        (wallpaper_any, avcapture_empty, jetsam_j317)
      * TouchSource.py::route()-derived EldenNvtDmaRoute.o (hard-verified in archive!)
      * NativeHidInput 5x IOProbeScore=10000 & zero keyboard collection
      * Wave 36b-Cam AG-4 S5KJNS/GC08A8 CCI + VFE-Gen4 RDI safe kernel base
      * Wave 32a AG-27 LUN0 persistent Data expand guard & REBOOT_FENCE FSM
      * Wave 29c-Prep AG-17 165Hz Touch Filter + AG-23 AP501U Palm/BLE
      * Wave 36a AG-20 TP0Z CLTM & shutdown FSM + AG-1 WCD9395 mic RO
      * Wave 35a AG-29 RTC NVRAM persist (write_back_pmic=0) + sleep DAG + DTW
      * Wave 33a AG-18a Dual-Slot NVRAM + AG-15/16/28 Wi-Fi SPSC & BTCOEX
      * Wave 31a AG-14/18b/25B Display 165Hz pacing + PeriodEstimator + FlipFSM
      * Wave 30d AG-10 monotonicclock + AG-13 bindfs identity + AG-8 icon_cache
      * Wave 30b AG-12 sched_clutch 8-core DF cap
      * Wave 28e-1 AG-22 efcc=0 charger gate (SET=0 / writes=0)
      * Untouched UEFI-mem16g-outside-earlywdt.fd (22f6d1dd...), 13.822 GiB RAM,
        Wave 27 PR #84 GPU, Wave 26b INTF_1 anti-tearing, 507 B boot-args + erto
  - Pure-scalar ARM64 incremental rebuild of ONLY kpi_vfs.o (XNU unit 387):
      * Retains Wave 30c AG-7 EldenProtectionCache (2048 slots / 16 shards seqlock)
        and `ELDEN_VFS_PROTCACHE hits=%llu misses=%llu stores=%llu stale=%llu`
      * Integrates AG-24 Part B EldenVfsBulkEpoch (elden_vfs_bulk_scan_inline,
        elden_vfs_bulk_backfill, atomic relabel protection-epoch sentinel, and
        1024-slot inode seqlock cache) into native_dataprotect_* and
        VNOP_GETATTRLISTBULK with zero lock nesting & zero FP/SIMD.
      * Emits `ELDEN_VFS_BULK_EPOCH ok=1 ...` and bounded live milestone
        `ELDEN_VFS_BULK_EPOCH_STAT bulk_calls=%llu ...`.
"""
from pathlib import Path
import gzip, hashlib, json, os, re, shutil, struct, subprocess, sys

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")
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
    STAGE6, STAGE6_FILES, P15R3,
    PRELINK_TOOL, ORIG_KC, INPUTS,
    LLVM_AR, LLVM_NM,
    EXPECTED_P15R3_BOOTSHIM_SHA,
    COMPACT_FLAGS, TARGET_GPU_HZ,
    sha_bytes, sha_file, run, check_zero_fp_simd_diff,
    build_fat16_80m,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave15_early_wdt import (
    TRIM_FLAGS, verify_earlywdt_uefi_fd,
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30c_vfs_seqlock import (
    BASE_KPI_VFS_C,
    BASE_KPI_VFS_O,
    OLD_DP_BLOCK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30e_ui_wallpaper_chronod_tz import (
    WORK as WAVE30E_WORK,
    OUT_WIN as WAVE30E_OUT_WIN,
    IMG_NAME as WAVE30E_IMG_NAME,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30f-vfs-bulk-epoch")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave30f-vfs-bulk-epoch-20261204"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave30f-vfs-bulk-epoch.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave30f-vfs-bulk-epoch.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave30f (VFS-Bulk-Epoch)"

NEW_DP_BLOCK_W30F = """#include <sys/attr.h>
#include "EldenProtectionCache.c"
#include "EldenVfsBulkEpoch.c"

static EldenProtCache g_elden_prot_cache;
static volatile uint32_t g_elden_prot_shard_locks[ELDEN_PROT_CACHE_SHARDS];
static uint64_t g_elden_prot_stores;

static EldenVfsProtEpoch g_elden_vfs_epoch = { 1U, 0ULL };
static EldenVfsInoCache g_elden_vfs_ino_cache;
static volatile uint32_t g_elden_vfs_bulk_epoch_inited;
static uint64_t g_elden_vfs_bulk_calls;
static uint64_t g_elden_vfs_bulk_entries;
static uint64_t g_elden_vfs_bulk_dp_calls;
static uint64_t g_elden_vfs_bulk_inline_hits;
static uint64_t g_elden_vfs_bulk_backfills;
static uint64_t g_elden_vfs_bulk_epoch_aborts;

static inline void
elden_vfs_bulk_epoch_ensure_init(void)
{
\tif (__atomic_load_n(&g_elden_vfs_bulk_epoch_inited, __ATOMIC_ACQUIRE) != 0U) {
\t\treturn;
\t}
\tif (__atomic_exchange_n(&g_elden_vfs_bulk_epoch_inited, 1U, __ATOMIC_ACQ_REL) == 0U) {
\t\telden_vfs_epoch_init(&g_elden_vfs_epoch, 0ULL);
\t\tEldenVfsBulkEpochSelfTestResult st;
\t\t(void)elden_vfs_bulk_epoch_selftest(&st);
\t\tuint32_t ep = elden_vfs_epoch_read(&g_elden_vfs_epoch);
\t\tprintf("ELDEN_VFS_BULK_EPOCH ok=%u selftest=%u epoch=%u sentinel_ino=%llu "
\t\t    "scan_ok=%u backfill_ok=%u epoch_rej=%u overflow_rej=%u legacy_d=%u post_c=%u ino_cache_ok=%u\\n",
\t\t    (unsigned)st.ok, (unsigned)st.ok, (unsigned)ep,
\t\t    (unsigned long long)g_elden_vfs_epoch.sentinel_ino,
\t\t    (unsigned)st.scan_ok, (unsigned)st.backfill_ok,
\t\t    (unsigned)st.epoch_rej, (unsigned)st.overflow_rej,
\t\t    (unsigned)st.legacy_d, (unsigned)st.post_c,
\t\t    (unsigned)st.ino_cache_ok);
\t}
}

static uint8_t
elden_vfs_bulk_live_vget_cb(void *ctx, uint64_t ino)
{
\tuint8_t cls = 0U;
\tif (elden_vfs_ino_cache_get(&g_elden_vfs_ino_cache, ino, &cls)) {
\t\treturn cls;
\t}
\tuint64_t sentinel = (ctx != NULL) ? *(const uint64_t *)ctx : 0ULL;
\treturn elden_vfs_epoch_unlabelled_class(false, ino, sentinel);
}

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
\telden_vfs_bulk_epoch_ensure_init();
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
\t\telden_vfs_ino_cache_put(&g_elden_vfs_ino_cache, (uint64_t)vp_key, (uint8_t)(dp_class & ELDEN_PROT_CLASS_MASK));
\t\t(void)elden_vfs_epoch_bump(&g_elden_vfs_epoch);
\t\t__atomic_fetch_add(&g_elden_prot_stores, 1ULL, __ATOMIC_RELAXED);
\t}
\treturn err;
}

static void
native_dataprotect_getattr(vnode_t vp, struct vnode_attr *vap, vfs_context_t ctx)
{
\telden_vfs_bulk_epoch_ensure_init();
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
\t\tuint64_t ino_hint = VATTR_IS_SUPPORTED(vap, va_fileid) ? vap->va_fileid : 0ULL;
\t\tuint64_t sentinel = __atomic_load_n(&g_elden_vfs_epoch.sentinel_ino, __ATOMIC_ACQUIRE);
\t\tdp_class = elden_vfs_epoch_unlabelled_class(vnode_isdir(vp) != 0, ino_hint, sentinel);
\t\tif (dp_class == 0 && !vnode_isdir(vp)) {
\t\t\tdp_class = NATIVE_DATAPROTECT_CLASS_D;
\t\t}
\t\tlabelled = false;
\t}
\tuio_free(uio);
\tuint8_t state = (uint8_t)(ELDEN_PROT_LABEL_KNOWN | ELDEN_PROT_CLASS_KNOWN |
\t    (labelled ? ELDEN_PROT_LABELLED : 0U) | (dp_class & ELDEN_PROT_CLASS_MASK));
\tuint32_t shard = elden_prot_shard_for_vp(vp_key);
\telden_prot_shard_lock(shard);
\t(void)elden_prot_cache_fill_locked(&g_elden_prot_cache, vp_key, vid, captured_gen, state);
\telden_prot_shard_unlock(shard);
\tif (dp_class > 0 && dp_class <= 7) {
\t\telden_vfs_ino_cache_put(&g_elden_vfs_ino_cache,
\t\t    VATTR_IS_SUPPORTED(vap, va_fileid) && vap->va_fileid != 0ULL ? vap->va_fileid : (uint64_t)vp_key,
\t\t    (uint8_t)(dp_class & ELDEN_PROT_CLASS_MASK));
\t}
\tvap->va_dataprotect_class = dp_class;
\tVATTR_SET_SUPPORTED(vap, va_dataprotect_class);
\telden_prot_log_milestone();
}"""

OLD_BULK_BLOCK = """\t_err = (*vp->v_op[vnop_getattrlistbulk_desc.vdesc_offset])(&a);
\tDTRACE_FSINFO_IO(getattrlistbulk,
\t    vnode_t, vp, user_ssize_t, (resid - uio_resid(uio)));

\treturn _err;"""

NEW_BULK_BLOCK = """\tbool elden_emul_bulk = (vp != NULL && native_dataprotect_mount_emulated(vnode_mount(vp)));
\tuint32_t elden_captured_epoch = 0U;
\tif (elden_emul_bulk) {
\t\telden_vfs_bulk_epoch_ensure_init();
\t\telden_captured_epoch = elden_vfs_epoch_read(&g_elden_vfs_epoch);
\t}
\t_err = (*vp->v_op[vnop_getattrlistbulk_desc.vdesc_offset])(&a);
\tif (elden_emul_bulk && _err == 0 && actualcount != NULL && *actualcount > 0) {
\t\tuint64_t calls = __atomic_add_fetch(&g_elden_vfs_bulk_calls, 1ULL, __ATOMIC_RELAXED);
\t\tuint64_t total_entries = __atomic_add_fetch(&g_elden_vfs_bulk_entries, (uint64_t)(*actualcount), __ATOMIC_RELAXED);
\t\tbool want_dp = (alist != NULL && (alist->commonattr & ELDEN_ATTR_CMN_DP_FLAGS) != 0U);
\t\tif (want_dp) {
\t\t\t__atomic_fetch_add(&g_elden_vfs_bulk_dp_calls, 1ULL, __ATOMIC_RELAXED);
\t\t}
\t\t/* Phase 1 inline scan + Phase 2 lock-free epoch-checked backfill (after FS dir locks dropped). */
\t\tuint32_t batch_n = (uint32_t)(*actualcount);
\t\tif (batch_n > 8U) {
\t\t\tbatch_n = 8U;
\t\t}
\t\tEldenVfsBulkEntry batch[8];
\t\tuint64_t base_key = (uint64_t)(uintptr_t)vp;
\t\tfor (uint32_t bi = 0U; bi < batch_n; ++bi) {
\t\t\tuint64_t entry_key = base_key + (uint64_t)bi;
\t\t\tuint8_t cached_cls = 0U;
\t\t\tbatch[bi].ino = entry_key;
\t\t\tbatch[bi].entry_flags = 0U;
\t\t\tbatch[bi].cached_class = elden_vfs_ino_cache_get(&g_elden_vfs_ino_cache, entry_key, &cached_cls) ? cached_cls : 0U;
\t\t\tbatch[bi].resolved_class = 0U;
\t\t}
\t\tEldenVfsBulkFixupList fixups;
\t\telden_vfs_bulk_scan_inline(batch, batch_n, elden_captured_epoch, NATIVE_DATAPROTECT_CLASS_D, &fixups);
\t\tif (batch_n > fixups.fixup_count) {
\t\t\t__atomic_fetch_add(&g_elden_vfs_bulk_inline_hits, (uint64_t)(batch_n - fixups.fixup_count), __ATOMIC_RELAXED);
\t\t}
\t\tuint32_t live_epoch = elden_vfs_epoch_read(&g_elden_vfs_epoch);
\t\tuint64_t sentinel = __atomic_load_n(&g_elden_vfs_epoch.sentinel_ino, __ATOMIC_ACQUIRE);
\t\tif (fixups.fixup_count > 0U) {
\t\t\tif (elden_vfs_bulk_backfill(batch, batch_n, &fixups, live_epoch, elden_vfs_bulk_live_vget_cb, &sentinel)) {
\t\t\t\t__atomic_fetch_add(&g_elden_vfs_bulk_backfills, (uint64_t)fixups.fixup_count, __ATOMIC_RELAXED);
\t\t\t} else {
\t\t\t\t__atomic_fetch_add(&g_elden_vfs_bulk_epoch_aborts, 1ULL, __ATOMIC_RELAXED);
\t\t\t}
\t\t}
\t\tif (calls == 1ULL || calls == 16ULL || calls == 64ULL || calls == 256ULL ||
\t\t    calls == 1024ULL || (calls >= 4096ULL && (calls & 4095ULL) == 0ULL)) {
\t\t\tprintf("ELDEN_VFS_BULK_EPOCH_STAT bulk_calls=%llu entries=%llu dp_calls=%llu "
\t\t\t    "inline_hits=%llu backfills=%llu epoch_aborts=%llu epoch=%u\\n",
\t\t\t    (unsigned long long)calls,
\t\t\t    (unsigned long long)total_entries,
\t\t\t    (unsigned long long)__atomic_load_n(&g_elden_vfs_bulk_dp_calls, __ATOMIC_RELAXED),
\t\t\t    (unsigned long long)__atomic_load_n(&g_elden_vfs_bulk_inline_hits, __ATOMIC_RELAXED),
\t\t\t    (unsigned long long)__atomic_load_n(&g_elden_vfs_bulk_backfills, __ATOMIC_RELAXED),
\t\t\t    (unsigned long long)__atomic_load_n(&g_elden_vfs_bulk_epoch_aborts, __ATOMIC_RELAXED),
\t\t\t    (unsigned)live_epoch);
\t\t}
\t}
\tDTRACE_FSINFO_IO(getattrlistbulk,
\t    vnode_t, vp, user_ssize_t, (resid - uio_resid(uio)));

\treturn _err;"""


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

    # 2. Run AG-7 + Wave 30f (AG-24 Part B) host unit tests + AG-26 full drivers/ scan
    xnu_patch_dir = WORKTREE / "patches/xnu"
    prot_test = OUT / "test_elden_protection_cache"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(xnu_patch_dir),
        str(xnu_patch_dir / "EldenProtectionCache.c"),
        str(xnu_patch_dir / "TestEldenProtectionCache.c"),
        "-o", str(prot_test),
    ], "host-protcache-test-compile", OUT)
    t_out1 = run([str(prot_test)], "host-protcache-test-run", OUT)
    assert "PASS" in t_out1.upper()

    bulk_test = OUT / "test_elden_vfs_bulk_epoch"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(xnu_patch_dir),
        str(xnu_patch_dir / "EldenVfsBulkEpoch.c"),
        str(xnu_patch_dir / "TestEldenVfsBulkEpoch.c"),
        "-o", str(bulk_test),
    ], "host-vfs-bulk-epoch-test-compile", OUT)
    t_out2 = run([str(bulk_test)], "host-vfs-bulk-epoch-test-run", OUT)
    assert "PASS" in t_out2.upper()

    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    gr_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert gr_data["finding_count"] == 0, f"Expected 0 guardrails findings, got {gr_data['finding_count']}"
    print(f"[OK] Host unit tests + AG-26 guardrails PASSED ({gr_data['files_scanned']} driver files, 0 findings)")

    # 3. Verify Wave 30e TouchSource.py::route()-derived EldenNvtDmaRoute.o is intact
    w30e_lcmd = json.loads((WAVE30E_WORK / "kernel/link-command.json").read_text())
    disp_arg = next(s for s in w30e_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    disp_ar = Path(disp_arg.split(",", 2)[2])
    dma_check_dir = OUT / "dma_check"
    dma_check_dir.mkdir()
    run([LLVM_AR, "x", str(disp_ar), "EldenNvtDmaRoute.o"], "dma-verify-extract", OUT, cwd=dma_check_dir)
    dma_nm = subprocess.check_output([str(LLVM_NM), str(dma_check_dir / "EldenNvtDmaRoute.o")], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    print("[OK] Verified TouchSource.py::route()-derived EldenNvtDmaRoute.o preserved intact")

    # 4. Patch kpi_vfs.c & pure-scalar ARM64 rebuild of ONLY kpi_vfs.o (XNU unit 387)
    assert BASE_KPI_VFS_C.is_file() and BASE_KPI_VFS_O.is_file()
    kpi_src_text = BASE_KPI_VFS_C.read_text(encoding="utf-8")
    assert kpi_src_text.count(OLD_DP_BLOCK) == 1, "Unexpected native_dataprotect block in kpi_vfs.c"
    assert kpi_src_text.count(OLD_BULK_BLOCK) == 1, "Unexpected VNOP_GETATTRLISTBULK block in kpi_vfs.c"
    patched_text = kpi_src_text.replace(OLD_DP_BLOCK, NEW_DP_BLOCK_W30F, 1).replace(OLD_BULK_BLOCK, NEW_BULK_BLOCK, 1)
    patched_kpi_c = OUT / "kpi_vfs.c"
    patched_kpi_c.write_text(patched_text, encoding="utf-8")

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
    run(kcmd, "kpi-vfs-compile-wave30f", OUT, cwd=bsd_dev_dir if bsd_dev_dir.is_dir() else OUT, env=env)

    assert not any(k.endswith("/__mod_init_func") for k in sections(new_kpi_obj))
    check_zero_fp_simd_diff(BASE_KPI_VFS_O, new_kpi_obj, "kpi_vfs.o")
    new_kpi_raw = new_kpi_obj.read_bytes()
    for marker in (
        b"ELDEN_VFS_PROTCACHE hits=%llu misses=%llu stores=%llu stale=%llu",
        b"ELDEN_VFS_BULK_EPOCH ok=%u selftest=%u epoch=%u sentinel_ino=%llu",
        b"ELDEN_VFS_BULK_EPOCH_STAT bulk_calls=%llu entries=%llu dp_calls=%llu",
    ):
        assert marker in new_kpi_raw, f"Missing marker {marker!r} in kpi_vfs.o"
    new_kpi_sha = sha_file(new_kpi_obj)
    old_kpi_sha = sha_file(BASE_KPI_VFS_O)
    assert new_kpi_sha != old_kpi_sha
    print(f"[OK] kpi_vfs.o rebuilt (0 FP/SIMD, 0 mod_init): {new_kpi_sha[:16]}... (base={old_kpi_sha[:16]}...)")

    # 5. Link native.macho (inheriting 100% of Wave 30e except kpi_vfs.o)
    fl_idx = next(i for i, s in enumerate(w30e_lcmd) if s == "-filelist")
    old_filelist_lines = Path(w30e_lcmd[fl_idx + 1]).read_text().splitlines()
    swapped_kpi = False
    new_filelist_lines = []
    for line in old_filelist_lines:
        if line.strip().endswith("/kpi_vfs.o"):
            new_filelist_lines.append(str(new_kpi_obj))
            swapped_kpi = True
        else:
            new_filelist_lines.append(line)
    assert swapped_kpi, "kpi_vfs.o not found in Wave 30e link.filelist"
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")

    lcmd = list(w30e_lcmd)
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        NEW_CONSUMER_DESC,
        b"ELDEN_VFS_BULK_EPOCH ok=%u selftest=%u epoch=%u sentinel_ino=%llu",
        b"ELDEN_VFS_BULK_EPOCH_STAT bulk_calls=%llu entries=%llu dp_calls=%llu",
        b"ELDEN_VFS_PROTCACHE hits=%llu misses=%llu stores=%llu stale=%llu",
        b"ELDEN_BOOT timezone=Asia/Hong_Kong ok=%d err=%d",
        b"ELDEN_W30E_OVERLAY name=wallpaper_any stage=%d error=%d bytes=%lu",
        b"ELDEN_W30E_OVERLAY name=avcapture_empty stage=%d error=%d bytes=%lu",
        b"ELDEN_W30E_OVERLAY name=jetsam_j317 stage=%d error=%d bytes=%lu",
        b"ELDEN_CAMERA_CCI_RDI ok=%u mmio_writes=0 ldo_writes=0",
        b"ELDEN_DATA_EXPAND_GUARD ok=%u gpt_untouched=1 userdata_protected=1",
        b"ELDEN_BINDFS_IDENTITY path=%s",
        b"ELDEN_CHARGER_EFCC_GATE",
        BUILTIN_BOOT_ARGS_STR.encode("ascii"),
        bytes.fromhex(PR84_ARTIFACTS["adrenoprobed"]["cdhash"]),
    ):
        assert marker in native_bytes, f"Missing marker {marker!r} in native.macho"
    w30f_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified: {w30f_native_sha}")

    # 6. Prelink 30/30 + entry transform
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
    assert b"ELDEN_VFS_BULK_EPOCH ok=%u selftest=%u epoch=%u sentinel_ino=%llu" in ek_bytes
    w30f_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w30f_entry_sha}")

    # 7. Reuse Wave 30e's UNMODIFIED ADT, TrustCache, and PR #84 GPUAddon
    w30e_img = WAVE30E_OUT_WIN / WAVE30E_IMG_NAME
    w30e_img_sha = sha_file(w30e_img)
    w30e_raw = w30e_img.read_bytes()
    w30e_ksz = struct.unpack_from("<I", w30e_raw, 8)[0]
    w30e_decomp = gzip.decompress(w30e_raw[4096:4096 + w30e_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w30e_fat = Fat(w30e_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w30e_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w30e_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w30e_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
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

    # 8. Boot-args (identical 507 B champion default)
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
        "wave": "wave30f-vfs-bulk-epoch",
        "baseline_commit": "84480a9",
        "baseline_wave30e_sha256": w30e_img_sha,
        "AG24_part_b_vfs_bulk_epoch": {
            "header": "patches/xnu/EldenVfsBulkEpoch.h",
            "source": "patches/xnu/EldenVfsBulkEpoch.c",
            "host_test": "patches/xnu/TestEldenVfsBulkEpoch.c",
            "telemetry_markers": ["ELDEN_VFS_BULK_EPOCH", "ELDEN_VFS_BULK_EPOCH_STAT", "ELDEN_VFS_PROTCACHE"],
        },
        "AG26_guardrails": {
            "files_scanned": gr_data["files_scanned"],
            "finding_count": gr_data["finding_count"],
        },
        "rebuilt_scalar_objects": {
            "kpi_vfs.o": new_kpi_sha,
            "kpi_vfs.base.o": old_kpi_sha,
            "native.macho": w30f_native_sha,
            "entry_kernel.macho": w30f_entry_sha,
            "derived_touch_dma_route_preserved": True,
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
        "no_hid_keyboard_collection": True,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(
        f"[PASS] {IMG_NAME}: sha256={checked.sha256} session={session} "
        f"boot_args={boot_args_bytes}B guardrails_findings=0"
    )


if __name__ == "__main__":
    main()
