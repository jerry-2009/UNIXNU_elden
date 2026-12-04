#!/usr/bin/env python3
"""Wave 30d (Wave 30 Closure: AG-10 monotonicclock + AG-13 bindfs volume identity +
AG-8 icon_cache stamp + AG-3 UI/AMFI audit + AG-26 0-finding guardrails):
Incremental update on top of Wave 30c (214129a) champion base:
  - Preserves 100% of Wave 30c (214129a):
      * TouchSource.py::route()-derived EldenNvtDmaRoute.o (AG-24 CR0 mask +
        shared-SMMU expected_read(), fixing -16 EBUSY regression)
      * AG-7 VFS Seqlock kpi_vfs.o (ELDEN_VFS_PROTCACHE)
      * AG-12 sched_clutch 8-core DF cap
      * AG-22 efcc=0 charger gate (SET=0 / writes=0) & 5x IOProbeScore=10000
      * Untouched UEFI-mem16g-outside-earlywdt.fd (22f6d1dd...), 13.822 GiB RAM,
        Wave 27 PR #84 GPU, Wave 26b INTF_1 anti-tearing, erto=1793707239
  - Pure-scalar ARM64 incremental rebuild of ONLY:
      1) drivers/EldenRtc/Native.o inside libEldenRtc.a (AG-10 EldenRtcMonotonic
         + 4x kern.monotonicclock* sysctls including single-'c'
         kern.monotoniclock_offset_usecs, hard-locked write_back_pmic=false)
      2) XNU unit 691 bind_vfsops.o (AG-13 EldenBindfsIdentity BINDM_FORCE_ROOT
         + BINDM_INHERIT_DEVVP preserving f_fstypename=="bindfs" for AMFI &
         shutdown safety, plus AG-8 EldenIconCache GPU version-stamp sync)
  - AG-3 static NBLibrary patch dry-run & AMFI paired-audit verification
    (NBLibrary Metal dylib rebuild requires macOS Xcode host and is explicitly
    tracked as pending macOS gpuaddon refresh)
  - AG-26 full drivers/ scan asserted at 0 findings.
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
    STAGE6, STAGE6_FILES, P15R3, BASE_NATIVE,
    PRELINK_TOOL, ORIG_KC, INPUTS,
    LLVM_AR, LLVM_NM,
    EXPECTED_P15R3_BOOTSHIM_SHA,
    COMPACT_FLAGS, TARGET_GPU_HZ,
    sha_bytes, sha_file, run, check_zero_fp_simd_diff,
    build_fat16_80m,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave21_p2_rotate import (
    compile_cxx_cc1,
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30c_vfs_seqlock import (
    WORK as WAVE30C_WORK,
    OUT_WIN as WAVE30C_OUT_WIN,
    IMG_NAME as WAVE30C_IMG_NAME,
)

BASE_BIND_VFSOPS_C = Path(
    "/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records/"
    "cpu-guard-20261111/tree/.cache/xnu-work/bsd/miscfs/bindfs/bind_vfsops.c"
)
BASE_BIND_VFSOPS_O = Path(
    "/root/elden-r86-work/UniXNU_elden/lab/clean-build-20261114/isolated/unified/"
    "xnu/build/objects/691-attempt1.o"
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30d-ui-bindfs-monotonic")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave30d-ui-bindfs-monotonic-20261204"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave30d-ui-bindfs-monotonic.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave30d-ui-bindfs-monotonic.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave30d (Monotonic+BindFS+IconCache)"

GPU_ICON_CACHE_STAMP = "wave30d-pr84"

BIND_INCLUDE_ANCHOR = 'volatile int native_bindfs_boot_mount = 0;'
BIND_INCLUDE_PATCH = '''volatile int native_bindfs_boot_mount = 0;
#include <sys/sysctl.h>
#include "EldenBindfsIdentity.h"
#include "EldenIconCache.c"

extern int unlink1(vfs_context_t, vnode_t, user_addr_t, enum uio_seg, int);
extern int elden_rtc_mono_get_us(uint64_t *out_us, uint64_t *out_ticks);
extern int64_t elden_rtc_mono_get_offset_us(void);
extern void elden_rtc_mono_set_offset_us(int64_t offset_us);

SYSCTL_DECL(_kern);

struct elden_latched_monotonic {
\tuint64_t monotonic_time_usec;
\tuint64_t mach_time;
};

static int
sysctl_elden_monotonicclock SYSCTL_HANDLER_ARGS
{
\t(void)oidp; (void)arg1; (void)arg2;
\tuint64_t us = 0, ticks = 0;
\tif (elden_rtc_mono_get_us(&us, &ticks) != 0) {
\t\treturn EINVAL;
\t}
\tuint64_t sec = us / 1000000ULL;
\treturn SYSCTL_OUT(req, &sec, sizeof(sec));
}

static int
sysctl_elden_monotonicclock_usecs SYSCTL_HANDLER_ARGS
{
\t(void)oidp; (void)arg1; (void)arg2;
\tstruct elden_latched_monotonic out = {0ULL, 0ULL};
\tif (elden_rtc_mono_get_us(&out.monotonic_time_usec, &out.mach_time) != 0) {
\t\treturn EINVAL;
\t}
\treturn SYSCTL_OUT(req, &out, sizeof(out));
}

static int
sysctl_elden_monotonicclock_rate_usecs SYSCTL_HANDLER_ARGS
{
\t(void)oidp; (void)arg1; (void)arg2;
\tuint64_t rate_us = 1000000ULL;
\treturn SYSCTL_OUT(req, &rate_us, sizeof(rate_us));
}

static int
sysctl_elden_monotoniclock_offset_usecs SYSCTL_HANDLER_ARGS
{
\t(void)oidp; (void)arg1; (void)arg2;
\tint64_t val = elden_rtc_mono_get_offset_us();
\tint err = SYSCTL_OUT(req, &val, sizeof(val));
\tif (err || !req->newptr) {
\t\treturn err;
\t}
\tint64_t nval = 0;
\terr = SYSCTL_IN(req, &nval, sizeof(nval));
\tif (err) {
\t\treturn err;
\t}
\telden_rtc_mono_set_offset_us(nval);
\treturn 0;
}

static struct sysctl_oid oid_elden_monotonicclock = {
\t&sysctl__kern_children, {NULL}, OID_AUTO, CTLTYPE_QUAD | CTLFLAG_RD | CTLFLAG_LOCKED | CTLFLAG_OID2,
\tNULL, 0, "monotonicclock", sysctl_elden_monotonicclock, "Q", "Elden monotonic clock seconds", SYSCTL_OID_VERSION, 0
};
static struct sysctl_oid oid_elden_monotonicclock_usecs = {
\t&sysctl__kern_children, {NULL}, OID_AUTO, CTLTYPE_OPAQUE | CTLFLAG_RD | CTLFLAG_LOCKED | CTLFLAG_OID2,
\tNULL, 0, "monotonicclock_usecs", sysctl_elden_monotonicclock_usecs, "S", "Elden monotonic clock usecs + mach_time", SYSCTL_OID_VERSION, 0
};
static struct sysctl_oid oid_elden_monotonicclock_rate_usecs = {
\t&sysctl__kern_children, {NULL}, OID_AUTO, CTLTYPE_QUAD | CTLFLAG_RD | CTLFLAG_LOCKED | CTLFLAG_OID2,
\tNULL, 0, "monotonicclock_rate_usecs", sysctl_elden_monotonicclock_rate_usecs, "Q", "Elden monotonic clock rate usecs", SYSCTL_OID_VERSION, 0
};
static struct sysctl_oid oid_elden_monotoniclock_offset_usecs = {
\t&sysctl__kern_children, {NULL}, OID_AUTO, CTLTYPE_QUAD | CTLFLAG_RW | CTLFLAG_LOCKED | CTLFLAG_OID2,
\tNULL, 0, "monotoniclock_offset_usecs", sysctl_elden_monotoniclock_offset_usecs, "Q", "Elden monotonic clock offset usecs", SYSCTL_OID_VERSION, 0
};

void
elden_rtc_register_monotonic_sysctls(void)
{
\tsysctl_register_oid(&oid_elden_monotonicclock);
\tsysctl_register_oid(&oid_elden_monotonicclock_usecs);
\tsysctl_register_oid(&oid_elden_monotonicclock_rate_usecs);
\tsysctl_register_oid(&oid_elden_monotoniclock_offset_usecs);
}

static volatile uint32_t g_elden_icon_cache_synced = 0;

typedef struct {
\tvfs_context_t ctx;
} EldenIconCacheVfsCtx;

static int
elden_ic_read_stamp(void *vctx, char *buf, size_t cap, size_t *out_len)
{
\tEldenIconCacheVfsCtx *ic = (EldenIconCacheVfsCtx *)vctx;
\tvnode_t vp = NULLVP;
\tint err = vnode_open("/private/var/ngpu/icon-cache-gpu-stamp", FREAD, 0, 0, &vp, ic->ctx);
\tif (err != 0) {
\t\treturn err;
\t}
\tint resid = 0;
\tint rd_err = vn_rdwr(UIO_READ, vp, buf, (int)(cap > 63 ? 63 : cap), 0,
\t    UIO_SYSSPACE, IO_NODELOCKED, vfs_context_ucred(ic->ctx), &resid, vfs_context_proc(ic->ctx));
\t(void)vnode_close(vp, FREAD, ic->ctx);
\tif (rd_err != 0) {
\t\treturn rd_err;
\t}
\tsize_t got = (cap > 63 ? 63 : cap) - (size_t)resid;
\twhile (got > 0 && (buf[got - 1] == '\\n' || buf[got - 1] == '\\r')) {
\t\tgot--;
\t}
\t*out_len = got;
\treturn 0;
}

static int
elden_ic_write_stamp(void *vctx, const char *buf, size_t len)
{
\tEldenIconCacheVfsCtx *ic = (EldenIconCacheVfsCtx *)vctx;
\tvnode_t vp = NULLVP;
\tint err = vnode_open("/private/var/ngpu/icon-cache-gpu-stamp",
\t    O_CREAT | O_TRUNC | FWRITE, 0644, 0, &vp, ic->ctx);
\tif (err != 0) {
\t\treturn err;
\t}
\tint resid = 0;
\tint wr_err = vn_rdwr(UIO_WRITE, vp, (caddr_t)(uintptr_t)buf, (int)len, 0,
\t    UIO_SYSSPACE, IO_NODELOCKED, vfs_context_ucred(ic->ctx), &resid, vfs_context_proc(ic->ctx));
\t(void)vnode_close(vp, FWRITE, ic->ctx);
\treturn wr_err;
}

static int
elden_ic_unlink_cache_info(void *vctx)
{
\tEldenIconCacheVfsCtx *ic = (EldenIconCacheVfsCtx *)vctx;
\tstatic const char kCacheInfoPath[] =
\t    "/private/var/containers/Shared/SystemGroup/systemgroup.com.apple.lsd.iconscache/Library/Caches/com.apple.IconsCache/__cache_info__";
\tint err = unlink1(ic->ctx, NULLVP, CAST_USER_ADDR_T(kCacheInfoPath), UIO_SYSSPACE, 0);
\treturn (err == ENOENT) ? 0 : err;
}

static void
elden_bindfs_boot_post_hook(struct mount *mp, struct bind_mount *xmp, const char *data, vfs_context_t ctx)
{
\tif (!native_bindfs_boot_mount) {
\t\treturn;
\t}
\tstruct mount *host_mp = (mp->mnt_vnodecovered != NULLVP) ? vnode_mount(mp->mnt_vnodecovered) : NULL;
\tstruct vfsstatfs *union_sp = vfs_statfs(mp);
\tEldenVfsVolumeInfo union_vol = {
\t\t.fsid = ((uint64_t)(uint32_t)union_sp->f_fsid.val[1] << 32) | (uint32_t)union_sp->f_fsid.val[0],
\t\t.mnt_flags = (uint32_t)vfs_flags(mp),
\t\t.devvp = (uintptr_t)mp->mnt_devvp,
\t\t.stat_dev = (uint32_t)union_sp->f_fsid.val[0],
\t};
\tEldenVfsVolumeInfo host_vol = {0};
\tconst EldenVfsVolumeInfo *host_ptr = NULL;
\tif (host_mp != NULL) {
\t\tstruct vfsstatfs *host_sp = vfs_statfs(host_mp);
\t\thost_vol.fsid = ((uint64_t)(uint32_t)host_sp->f_fsid.val[1] << 32) | (uint32_t)host_sp->f_fsid.val[0];
\t\thost_vol.mnt_flags = (uint32_t)vfs_flags(host_mp);
\t\thost_vol.devvp = (uintptr_t)host_mp->mnt_devvp;
\t\thost_vol.stat_dev = (uint32_t)host_sp->f_fsid.val[0];
\t\thost_ptr = &host_vol;
\t}
\tuint32_t bind_flags = ELDEN_BINDM_FORCE_ROOT | ELDEN_BINDM_INHERIT_DEVVP;
\tEldenBindfsResolvedIdentity resolved = {0};
\telden_bindfs_resolve_identity(bind_flags, &union_vol, host_ptr, &resolved);
\txmp->bindm_flags |= ((uint64_t)bind_flags << 32);
\tprintf("ELDEN_BINDFS_IDENTITY path=%s flags=0x%x force_root=1 inherit_devvp=%u host_fsid=0x%08x:%08x\\n",
\t    data, bind_flags, (unsigned)(resolved.effective_devvp != 0U),
\t    (unsigned)(resolved.reported_statfs_fsid & 0xffffffffU),
\t    (unsigned)(resolved.reported_statfs_fsid >> 32));
\tif (strnstr(data, "/private/var/ngpu/", MAXPATHLEN) != NULL &&
\t    __atomic_exchange_n(&g_elden_icon_cache_synced, 1U, __ATOMIC_ACQ_REL) == 0U) {
\t\tEldenIconCacheVfsCtx ic_ctx = { .ctx = ctx };
\t\tEldenIconCacheIo ic_io = {
\t\t\t.ctx = &ic_ctx,
\t\t\t.read_stamp = elden_ic_read_stamp,
\t\t\t.write_stamp = elden_ic_write_stamp,
\t\t\t.unlink_cache_info = elden_ic_unlink_cache_info,
\t\t};
\t\tbool invalidated = false;
\t\tint ic_rc = elden_icon_cache_sync_gpu_version(&ic_io, "''' + GPU_ICON_CACHE_STAMP + '''", &invalidated);
\t\tprintf("ELDEN_ICON_CACHE stamp=''' + GPU_ICON_CACHE_STAMP + ''' invalidated=%u rc=%d\\n",
\t\t    (unsigned)invalidated, ic_rc);
\t}
}'''

BIND_MOUNT_ANCHOR = "\txmp->bindm_flags = BINDM_CASEINSENSITIVE; /* default to case insensitive */"
BIND_MOUNT_PATCH = (
    "\txmp->bindm_flags = BINDM_CASEINSENSITIVE; /* default to case insensitive */\n"
    "\telden_bindfs_boot_post_hook(mp, xmp, data, ctx);"
)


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

    # 2. Run AG-10, AG-8, AG-13, AG-3, AG-26 host unit tests & static guardrails
    rtc_dir = WORKTREE / "drivers/EldenRtc"
    xnu_patch_dir = WORKTREE / "patches/xnu"

    t_rtc = OUT / "test_elden_rtc_monotonic"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(rtc_dir),
        str(rtc_dir / "EldenRtcMonotonic.c"),
        str(rtc_dir / "TestEldenRtcMonotonic.c"),
        "-o", str(t_rtc),
    ], "host-rtc-mono-compile", OUT)
    assert "PASS" in run([str(t_rtc)], "host-rtc-mono-run", OUT).upper()

    t_ic = OUT / "test_elden_icon_cache"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(xnu_patch_dir),
        str(xnu_patch_dir / "EldenIconCache.c"),
        str(xnu_patch_dir / "TestEldenIconCache.c"),
        "-o", str(t_ic),
    ], "host-icon-cache-compile", OUT)
    assert "PASS" in run([str(t_ic)], "host-icon-cache-run", OUT).upper()

    run([sys.executable, str(AG_WORK / "ui-amfi-cleanup/audit_ui_amfi.py")], "host-ag3-amfi-audit", OUT)
    run([sys.executable, str(AG_WORK / "ui-amfi-cleanup/wallpaper_any_overlay.py")], "host-ag3-wallpaper", OUT)

    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    gr_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert gr_data["finding_count"] == 0, f"Expected 0 guardrails findings, got {gr_data['finding_count']}"
    print(f"[OK] Host tests & AG-26 guardrails PASSED ({gr_data['files_scanned']} driver files, 0 findings)")

    # 3. Pure-scalar ARM64 incremental rebuild of libEldenRtc.a (Native.o with AG-10 monotonicclock)
    w30c_lcmd = json.loads((WAVE30C_WORK / "kernel/link-command.json").read_text())
    rtc_force_arg = next(x for x in w30c_lcmd if x.endswith("/libEldenRtc.a"))
    old_rtc_ar = Path(rtc_force_arg.split("-Wl,-force_load,", 1)[1])
    assert old_rtc_ar.is_file()

    rtc_ar_dir = OUT / "rtc_ar"
    rtc_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_rtc_ar)], "rtc-extract", OUT, cwd=rtc_ar_dir)
    old_native_obj = OUT / "Native.old.o"
    shutil.copy2(rtc_ar_dir / "Native.o", old_native_obj)

    rtc_src = rtc_dir / "Native.cpp"
    new_native_obj = rtc_ar_dir / "Native.o"
    compile_cxx_cc1(
        BASE_NATIVE,
        "/NativeHidInput.cpp",
        rtc_src,
        new_native_obj,
        [rtc_dir],
        OUT,
        "rtc-native-monotonic",
    )
    assert sections(new_native_obj).get("__DATA/__mod_init_func") == sections(old_native_obj).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_native_obj, new_native_obj, "EldenRtc/Native.o")
    new_native_raw = new_native_obj.read_bytes()
    for m in (
        b"ELDEN_RTC monotonic-sysctl ok=1",
        b"ELDEN_RTC wall-clock",
    ):
        assert m in new_native_raw, f"Missing marker {m!r} in EldenRtc/Native.o"
    new_rtc_sha = sha_file(new_native_obj)
    old_rtc_sha = sha_file(old_native_obj)
    assert new_rtc_sha != old_rtc_sha
    rtc_members = sorted(p.name for p in rtc_ar_dir.iterdir() if p.is_file() and p.suffix == ".o")
    assert rtc_members == ["Core.o", "Native.o", "Owner.o", "Spmi.o"]
    new_rtc_ar = rtc_ar_dir / "libEldenRtc.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_rtc_ar, *rtc_members], "rtc-ar", OUT, cwd=rtc_ar_dir)
    print(f"[OK] libEldenRtc.a rebuilt (AG-10 monotonicclock, 0 FP/SIMD, 0 new mod_init): {new_rtc_sha[:16]}...")

    # 4. Pure-scalar ARM64 incremental rebuild of XNU unit 691 (bind_vfsops.o: AG-13 + AG-8)
    assert BASE_BIND_VFSOPS_C.is_file() and BASE_BIND_VFSOPS_O.is_file()
    bind_src = BASE_BIND_VFSOPS_C.read_text(encoding="utf-8")
    assert bind_src.count(BIND_INCLUDE_ANCHOR) == 1
    assert bind_src.count(BIND_MOUNT_ANCHOR) == 1
    patched_bind_c = OUT / "bind_vfsops.c"
    patched_bind_c.write_text(
        bind_src.replace(BIND_INCLUDE_ANCHOR, BIND_INCLUDE_PATCH, 1)
                .replace(BIND_MOUNT_ANCHOR, BIND_MOUNT_PATCH, 1),
        encoding="utf-8",
    )

    ov = json.loads(ORIG_BOOTARGS_OV.read_text())
    swapped = 0
    def patch_ov(nodes):
        nonlocal swapped
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "bind_vfsops.c":
                n["external-contents"] = str(patched_bind_c)
                swapped += 1
            if "contents" in n:
                patch_ov(n["contents"])
    patch_ov(ov["roots"])
    assert swapped >= 1, "Failed to swap bind_vfsops.c in source-overlay.json"
    ov["fallthrough"] = True
    ov_path = OUT / "bind_vfsops.overlay.json"
    ov_path.write_text(json.dumps(ov, indent=2) + "\n")

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    new_bind_obj = OUT / "bind_vfsops.o"
    bcmd = list(xres["691"]["command"])
    bcmd[bcmd.index("-ivfsoverlay") + 1] = str(ov_path)
    bcmd[bcmd.index("-o") + 1] = str(new_bind_obj)
    bsd_dev_dir = Path(
        "/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records/"
        "cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT"
    )
    ins = bcmd.index("-cc1") + 1
    bcmd = (
        bcmd[:ins]
        + ["-I", str(xnu_patch_dir), "-I", str(bsd_dev_dir)]
        + bcmd[ins:]
        + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    )
    run(bcmd, "bind-vfsops-compile", OUT, cwd=bsd_dev_dir if bsd_dev_dir.is_dir() else OUT, env=env)
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_bind_obj))
    check_zero_fp_simd_diff(BASE_BIND_VFSOPS_O, new_bind_obj, "bind_vfsops.o")
    new_bind_raw = new_bind_obj.read_bytes()
    assert b"ELDEN_BINDFS_IDENTITY path=%s" in new_bind_raw
    assert b"ELDEN_ICON_CACHE stamp=" in new_bind_raw
    assert b"monotonicclock_usecs" in new_bind_raw
    assert b"monotoniclock_offset_usecs" in new_bind_raw
    new_bind_sha = sha_file(new_bind_obj)
    old_bind_sha = sha_file(BASE_BIND_VFSOPS_O)
    assert new_bind_sha != old_bind_sha
    print(f"[OK] bind_vfsops.o rebuilt (AG-13 + AG-8, 0 FP/SIMD, 0 mod_init): {new_bind_sha[:16]}...")

    # 5. Preserve Wave 30c TouchSource.py::route()-derived libNativeLegacyDisplay.late.a
    #    & swap ONLY libEldenRtc.a + bind_vfsops.o (691-attempt1.o)
    disp_args = [s for s in w30c_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a")]
    assert len(disp_args) == 1
    disp_ar = Path(disp_args[0].split(",", 2)[2])
    dma_obj_check = OUT / "EldenNvtDmaRoute.verify.o"
    dma_obj_check.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(disp_ar), "EldenNvtDmaRoute.o"]))
    dma_nm = subprocess.check_output([str(LLVM_NM), str(dma_obj_check)], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    print("[OK] Verified TouchSource.py::route()-derived EldenNvtDmaRoute.o preserved intact")

    fl_idx = next(i for i, x in enumerate(w30c_lcmd) if x.endswith("link.filelist"))
    old_fl = Path(w30c_lcmd[fl_idx])
    fl_lines = old_fl.read_text(encoding="utf-8").splitlines()
    new_fl_lines = [str(new_bind_obj) if l.endswith("/691-attempt1.o") else l for l in fl_lines]
    assert str(new_bind_obj) in new_fl_lines, "Failed to replace 691-attempt1.o in link.filelist"
    new_fl = OUT / "link.filelist"
    new_fl.write_text("\n".join(new_fl_lines) + "\n", encoding="utf-8")

    lcmd = [f"-Wl,-force_load,{new_rtc_ar}" if x == rtc_force_arg else x for x in w30c_lcmd]
    lcmd[fl_idx] = str(new_fl)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        NEW_CONSUMER_DESC,
        b"ELDEN_VFS_PROTCACHE hits=%llu misses=%llu stores=%llu stale=%llu",
        b"ELDEN_RTC monotonic-sysctl ok=1",
        b"ELDEN_BINDFS_IDENTITY path=%s",
        b"ELDEN_ICON_CACHE stamp=",
        b"ELDEN_TOUCH_PERSONALITY",
        b"ELDEN_CHARGER_EFCC_GATE",
        b"ELDEN_BATTERY published cycle=",
        BUILTIN_BOOT_ARGS_STR.encode("ascii"),
        LOG_MARKER.encode("ascii"),
        b"ELDEN_RTC wall-clock",
        bytes.fromhex(PR84_ARTIFACTS["adrenoprobed"]["cdhash"]),
    ):
        assert marker in native_bytes, f"Missing marker {marker!r} in native.macho"
    w30d_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified: {w30d_native_sha}")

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
    for m in (b"ELDEN_RTC monotonic-sysctl ok=1", b"ELDEN_BINDFS_IDENTITY path=%s", b"ELDEN_ICON_CACHE stamp="):
        assert m in ek_bytes
    w30d_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w30d_entry_sha}")

    # 6. Reuse Wave 30c's UNMODIFIED ADT, TrustCache, and PR #84 GPUAddon
    w30c_img = WAVE30C_OUT_WIN / WAVE30C_IMG_NAME
    w30c_img_sha = sha_file(w30c_img)
    w30c_raw = w30c_img.read_bytes()
    w30c_ksz = struct.unpack_from("<I", w30c_raw, 8)[0]
    w30c_decomp = gzip.decompress(w30c_raw[4096:4096 + w30c_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w30c_fat = Fat(w30c_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w30c_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w30c_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w30c_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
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

    # 7. Boot-args (identical 507 B champion default)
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
        "wave": "wave30d-ui-bindfs-monotonic",
        "baseline_commit": "214129a",
        "baseline_wave30c_sha256": w30c_img_sha,
        "integrated_tracks": {
            "AG-10_monotonicclock": {
                "sysctls": [
                    "kern.monotonicclock",
                    "kern.monotonicclock_usecs",
                    "kern.monotonicclock_rate_usecs",
                    "kern.monotoniclock_offset_usecs",
                ],
                "write_back_pmic": False,
                "runtime_probe": "ELDEN_RTC monotonic-sysctl ok=1",
            },
            "AG-13_bindfs_identity": {
                "flags": ["ELDEN_BINDM_FORCE_ROOT", "ELDEN_BINDM_INHERIT_DEVVP"],
                "preserves_bindfs_fstypename_for_amfi_and_shutdown": True,
                "runtime_probe": "ELDEN_BINDFS_IDENTITY",
            },
            "AG-8_icon_cache": {
                "gpu_stamp": GPU_ICON_CACHE_STAMP,
                "runtime_probe": "ELDEN_ICON_CACHE",
            },
            "AG-3_ui_amfi": {
                "amfi_paired_audit_passed": True,
                "nblibrary_patch_dry_run_passed": True,
                "wallpaper_any_overlay_unit_test_passed": True,
                "pending_macos_dylib_rebuild_note": "libNativeAdrenoMetalPlugin.dylib rebuild with 0001-nblibrary-pipeline-library-spi.patch requires macOS Xcode toolchain and will ship in next macOS gpuaddon refresh",
            },
            "AG-26_guardrails": {
                "files_scanned": gr_data["files_scanned"],
                "finding_count": gr_data["finding_count"],
            },
        },
        "rebuilt_scalar_objects": {
            "EldenRtc/Native.o": new_rtc_sha,
            "EldenRtc/Native.old.o": old_rtc_sha,
            "bind_vfsops.o": new_bind_sha,
            "bind_vfsops.old.o": old_bind_sha,
            "native.macho": w30d_native_sha,
            "entry_kernel.macho": w30d_entry_sha,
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
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(
        f"[PASS] {IMG_NAME}: sha256={checked.sha256} session={session} "
        f"boot_args={boot_args_bytes}B guardrails_findings=0"
    )


if __name__ == "__main__":
    main()
