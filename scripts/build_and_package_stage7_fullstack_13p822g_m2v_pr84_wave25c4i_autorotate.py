#!/usr/bin/env python3
"""Wave 25c-4i (Neon): Single-variable deadlock fix on top of Wave 25c-4f clean base:
  - Wave 25c-4h 14-frame deep stack symbolized 3-node deadlock cycle:
      locationd[63] t2 (ActivityKit) -> liveactivitiesd[103] t0 (CoreDuetContext) ->
      contextstored[56] t0 (CoreMotion/LocationSupport) -> locationd[63],
      with SpringBoard[27] t0 hung on ActivityKit -> liveactivitiesd.
  - Disable com.apple.liveactivitiesd via EldenWatchdogPolicy.inc disabled.plist
    (32 services = Wave 25c-4f's 31 services + com.apple.liveactivitiesd; keeping
    com.apple.locationd and com.apple.bluetoothd ENABLED), using 0x1f0 B chunked
    copyout+write at scratch+0x200, policy_bytes limit 0x1000, O_TRUNC + fstat64.
  - Preserve Wave 25c-4d clean base (NO Wave 25c-4e temporary exception.o sampler):
    Wave 27 (7d8aa3f) PR #84 3x 4K GPU + Wave 26b tear-wait (4543f6e) +
    13.822 GiB RAM + SensorPageHid + unmodified P2 launchd.cache
    (898,409 B, 563 jobs, CDHash 408e2f320f5822063dca9028a53d37e76025938a) +
    unmodified Wave 27 kernel.macho.trustcache + verified Wave 25c-4b kpi_vfs.o
    (DataProtect xattr emulation).
  - Pure-scalar ARM64 incremental rebuild of kern_exec.o ONLY (0 FP/SIMD
    regression, 0 new __DATA,__mod_init_func).
"""
from pathlib import Path
import gzip, hashlib, json, os, plistlib, re, shutil, struct, subprocess, sys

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
    STAGE6, STAGE6_FILES, P15R3,
    PRELINK_TOOL, ORIG_KC, INPUTS,
    LLVM_NM,
    EXPECTED_P15R3_BOOTSHIM_SHA,
    COMPACT_FLAGS, TARGET_GPU_HZ,
    sha_bytes, sha_file, run, check_zero_fp_simd_diff,
    build_fat16_80m,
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
    WORK as WAVE27_WORK,
    OUT_WIN as WAVE27_OUT_WIN,
    IMG_NAME as WAVE27_IMG_NAME,
    PR84_ARTIFACTS,
    OLD_ADRENOPROBED_CDHASH,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave25c3_autorotate import (
    load_module,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave25c4b_autorotate import (
    WORK as WAVE25C4B_WORK,
    EXPECTED_NEW_LC_CDHASH as STRIPPED_LC_CDHASH,
)

BASE_XNU = Path("/root/elden-r86-work/UniXNU_elden/lab/clean-build-20261114/isolated/unified/xnu")
WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave25c4i-autorotate")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave25c4i-autorotate-20261203"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave25c4i-autorotate.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave25c4i-autorotate.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave25c4i (AutoRotate-OrigCache-ChronodLiveActivitiesDisabled)"

EXPECTED_ORIG_LC_CDHASH = "408e2f320f5822063dca9028a53d37e76025938a"
EXPECTED_ORIG_LC_BYTES = 898409
EXPECTED_ORIG_LCS_BYTES = 7279
EXPECTED_ORIG_LC_JOBS = 563

LITE_DISABLED_SERVICES = [
    "com.apple.watchdogd",
    "com.apple.nehelper",
    "com.apple.fairplayd.A2",
    "com.apple.chronod",
    "com.apple.liveactivitiesd",
    "com.apple.identityservicesd",
    "com.apple.CommCenter",
    "com.apple.photoanalysisd",
    "com.apple.mediaanalysisd",
    "com.apple.mediastream.mstreamd",
    "com.apple.icloud.searchpartyd",
    "com.apple.findmy.findmybeaconingd",
    "com.apple.familycircled",
    "com.apple.financed",
    "com.apple.softwareupdateservicesd",
    "com.apple.ndoagent",
    "com.apple.biomesyncd",
    "com.apple.email.maild",
    "com.apple.amsengagementd",
    "com.apple.adid",
    "com.apple.eyereliefd",
    "com.apple.passd",
    "com.apple.mobile.obliteration",
    "com.apple.coreduetd",
    "com.apple.PerfPowerServices",
    "com.apple.PerfPowerServicesExtended",
    "com.apple.perfpowermetricd",
    "com.apple.siriinferenced",
    "com.apple.siriknowledged",
    "com.apple.siriactionsd",
    "com.apple.duetexpertd",
    "com.apple.modelcatalogd",
]

LOG_MARKER = "(nehelper+lite27+fairplaydA2+chronod+liveactivitiesd; locationd+bluetoothd=enabled)"


def build_wave25c4i_watchdog_policy(wd_text: str):
    """Build in-memory EldenWatchdogPolicy.inc with Wave 25c-4f's 31 disabled
    services plus com.apple.liveactivitiesd (32 services total), keeping
    com.apple.locationd and com.apple.bluetoothd enabled, using 0x1f0 B chunked
    copyout+write at scratch+0x200 and policy_bytes limit raised to 0x1000."""
    for forbidden in ("com.apple.locationd", "com.apple.bluetoothd"):
        assert forbidden not in LITE_DISABLED_SERVICES, f"{forbidden} must NOT be disabled!"
    assert "com.apple.fairplayd.A2" in LITE_DISABLED_SERVICES
    assert "com.apple.chronod" in LITE_DISABLED_SERVICES
    assert "com.apple.liveactivitiesd" in LITE_DISABLED_SERVICES
    assert len(LITE_DISABLED_SERVICES) == len(set(LITE_DISABLED_SERVICES)) == 32

    old_block = (
        '    static const char policy_unported[] = "<?xml version=\\"1.0\\"?><plist version=\\"1.0\\"><dict>"\n'
        '        "<key>com.apple.watchdogd</key><true/>"\n'
        '        "<key>com.apple.nehelper</key><true/>"\n'
        '        "<key>com.apple.locationd</key><true/></dict></plist>\\n";'
    )
    entry_lines = [f'        "<key>{svc}</key><true/>"' for svc in LITE_DISABLED_SERVICES]
    new_block = (
        '    static const char policy_unported[] = "<?xml version=\\"1.0\\"?><plist version=\\"1.0\\"><dict>"\n'
        + "\n".join(entry_lines)
        + '\n        "</dict></plist>\\n";'
    )
    assert old_block in wd_text, "Unexpected policy_unported block in EldenWatchdogPolicy.inc"
    out = wd_text.replace(old_block, new_block, 1)

    old_limit = "    if (policy_bytes > 0x600) return EINVAL;"
    new_limit = "    if (policy_bytes > 0x1000) return EINVAL;"
    assert old_limit in out, "Missing policy_bytes > 0x600 guard in EldenWatchdogPolicy.inc"
    out = out.replace(old_limit, new_limit, 1)

    old_write = (
        "    if ((error = copyout(policy, scratch+0x200, policy_bytes))) goto done;\n"
        "    struct write_args wr = {.fd=fd, .cbuf=scratch+0x200, .nbyte=policy_bytes};\n"
        "    user_ssize_t written = 0;\n"
        "    if ((error = write(p, &wr, &written))) goto done;\n"
        "    if (written != (user_ssize_t)(policy_bytes)) { error=EIO; goto done; }"
    )
    new_write = (
        "    for (size_t sent = 0; sent < policy_bytes;) {\n"
        "        size_t piece = (policy_bytes - sent) < 0x1f0 ? (policy_bytes - sent) : 0x1f0;\n"
        "        if ((error = copyout(policy + sent, scratch + 0x200, piece))) goto done;\n"
        "        struct write_args wr = {.fd=fd, .cbuf=scratch+0x200, .nbyte=piece};\n"
        "        user_ssize_t written = 0;\n"
        "        if ((error = write(p, &wr, &written))) goto done;\n"
        "        if (written != (user_ssize_t)(piece)) { error=EIO; goto done; }\n"
        "        sent += piece;\n"
        "    }"
    )
    assert old_write in out, "Missing single-shot copyout/write block in EldenWatchdogPolicy.inc"
    out = out.replace(old_write, new_write, 1)

    old_log = "(nehelper; locationd=disabled)"
    assert old_log in out, "Missing expected log marker in EldenWatchdogPolicy.inc"
    out = out.replace(old_log, LOG_MARKER, 1)

    assert "O_WRONLY|O_TRUNC|O_NOFOLLOW" in out, "O_TRUNC overwrite missing in EldenWatchdogPolicy.inc"
    assert "st.st_size != (off_t)(policy_bytes)" in out, "fstat64 length check missing in EldenWatchdogPolicy.inc"

    rendered_policy = (
        '<?xml version="1.0"?><plist version="1.0"><dict>'
        + "".join(f"<key>{svc}</key><true/>" for svc in LITE_DISABLED_SERVICES)
        + "</dict></plist>\n"
    )
    policy_bytes_len = len(rendered_policy.encode("ascii"))
    assert 0 < policy_bytes_len <= 0x1000, f"Unexpected policy size: {policy_bytes_len} B"
    assert "<key>com.apple.fairplayd.A2</key><true/>" in rendered_policy
    assert "<key>com.apple.chronod</key><true/>" in rendered_policy
    assert "<key>com.apple.liveactivitiesd</key><true/>" in rendered_policy
    for forbidden in (
        "<key>com.apple.locationd</key>",
        "<key>com.apple.bluetoothd</key>",
    ):
        assert forbidden not in out, f"Forbidden token {forbidden!r} found in Wave 25c-4i EldenWatchdogPolicy.inc"
    return out, rendered_policy, policy_bytes_len


def compute_cdhash_from_detached_sig(sig_bytes: bytes) -> str:
    """Extract CodeDirectory blob from SuperBlob detached signature and compute SHA-256[:20] CDHash."""
    magic, total_len, count = struct.unpack_from(">III", sig_bytes, 0)
    assert magic == 0xFADE0CC0, f"Unexpected SuperBlob magic: 0x{magic:08x}"
    for i in range(count):
        slot_type, off = struct.unpack_from(">II", sig_bytes, 12 + i * 8)
        if slot_type == 0:
            cd_magic, cd_len = struct.unpack_from(">II", sig_bytes, off)
            assert cd_magic == 0xFADE0C02, f"Unexpected CodeDirectory magic: 0x{cd_magic:08x}"
            return hashlib.sha256(sig_bytes[off:off + cd_len]).hexdigest()[:40]
    raise AssertionError("No CodeDirectory slot found in detached signature")


def main():
    OUT = WORK / "kernel"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 1. Verify untouched Layer 1 UEFI FD, DTS wireless nodes, shutdown bindfs
    # ------------------------------------------------------------------
    dts_meta = verify_dts_wireless_nodes()
    shutdown_meta = verify_wave19_shutdown_bindfs()

    assert LAYER1_PATCH.is_file(), f"Missing Layer 1 patch: {LAYER1_PATCH}"
    assert UEFI_EARLYWDT_FD.is_file(), f"Missing Layer 1 UEFI FD: {UEFI_EARLYWDT_FD}"
    uefi_fd_sha = sha_file(UEFI_EARLYWDT_FD)
    assert uefi_fd_sha == EXPECTED_UEFI_EARLYWDT_SHA, (
        f"UEFI FD SHA256 mismatch: got {uefi_fd_sha}, expected {EXPECTED_UEFI_EARLYWDT_SHA}"
    )
    uefi_fd_verify = verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified untouched Layer 1 UEFI FD: {UEFI_EARLYWDT_FD.name} ({uefi_fd_sha[:16]}...)")

    # ------------------------------------------------------------------
    # 2. Prepare Wave 25c-4i EldenWatchdogPolicy.inc (in-memory, worktree untouched)
    # ------------------------------------------------------------------
    wd_src = WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc"
    wd_wave25c4i_text, rendered_policy, policy_bytes_len = build_wave25c4i_watchdog_policy(
        wd_src.read_text(encoding="utf-8")
    )
    guard_mod = load_module("elden_data_guard", WORKTREE / "drivers/EldenDataCapacity/GuardSource.py")
    wd_bytes, wd_n = guard_mod.patch(wd_wave25c4i_text.encode("utf-8"))
    assert wd_n == 1, f"Expected 1 guard predicate in EldenWatchdogPolicy.inc, got {wd_n}"
    new_wd_file = OUT / "EldenWatchdogPolicy.inc"
    new_wd_file.write_bytes(wd_bytes)
    print(
        f"[OK] Prepared Wave 25c-4i EldenWatchdogPolicy.inc: "
        f"{len(LITE_DISABLED_SERVICES)} disabled services (+com.apple.chronod +com.apple.liveactivitiesd), "
        f"disabled.plist={policy_bytes_len} B, chunk=0x1f0 B, O_TRUNC + fstat64 preserved"
    )

    # ------------------------------------------------------------------
    # 3. Locate Wave 27's ORIGINAL unmodified EldenWifiServiceAssets.h (563 jobs)
    # ------------------------------------------------------------------
    w27_ke_ov_path = WAVE27_WORK / "kernel/kern_exec.overlay.json"
    assert w27_ke_ov_path.is_file(), f"Missing Wave 27 kern_exec.overlay.json: {w27_ke_ov_path}"
    w27_ov = json.loads(w27_ke_ov_path.read_text())
    orig_assets_paths = set()
    def find_orig_assets(nodes):
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "EldenWifiServiceAssets.h":
                orig_assets_paths.add(Path(n["external-contents"]))
            if "contents" in n:
                find_orig_assets(n["contents"])
    find_orig_assets(w27_ov["roots"])
    assert len(orig_assets_paths) == 1, f"Expected 1 original EldenWifiServiceAssets.h in Wave 27, got {orig_assets_paths}"
    orig_assets_h = next(iter(orig_assets_paths))
    assert orig_assets_h.is_file(), f"Missing original EldenWifiServiceAssets.h: {orig_assets_h}"

    orig_assets_text = orig_assets_h.read_text(encoding="utf-8")
    m_lc = re.search(r"elden_wifi_launch_cache\[\]=\{([^}]+)\}", orig_assets_text)
    m_lcs = re.search(r"elden_wifi_launch_cache_signature\[\]=\{([^}]+)\}", orig_assets_text)
    assert m_lc and m_lcs
    orig_lc_bytes = bytes(int(x) for x in m_lc.group(1).split(","))
    orig_lcs_bytes = bytes(int(x) for x in m_lcs.group(1).split(","))
    assert len(orig_lc_bytes) == EXPECTED_ORIG_LC_BYTES, f"Unexpected orig launchd.cache len: {len(orig_lc_bytes)}"
    assert len(orig_lcs_bytes) == EXPECTED_ORIG_LCS_BYTES, f"Unexpected orig launchd.cache sig len: {len(orig_lcs_bytes)}"
    orig_lc_plist = plistlib.loads(orig_lc_bytes)
    daemons_dict = orig_lc_plist.get("LaunchDaemons", orig_lc_plist)
    orig_job_count = len(daemons_dict)
    assert orig_job_count == EXPECTED_ORIG_LC_JOBS, f"Expected {EXPECTED_ORIG_LC_JOBS} jobs, got {orig_job_count}"
    assert any("com.apple.fairplayd.A2" in k for k in daemons_dict), "Original launchd.cache must retain com.apple.fairplayd.A2.plist"
    orig_lc_cdhash = compute_cdhash_from_detached_sig(orig_lcs_bytes)
    assert orig_lc_cdhash == EXPECTED_ORIG_LC_CDHASH, (
        f"Original launchd.cache CDHash mismatch: got {orig_lc_cdhash}, expected {EXPECTED_ORIG_LC_CDHASH}"
    )
    print(
        f"[OK] Verified Wave 27 original P2 launchd.cache: {len(orig_lc_bytes)} B, "
        f"{orig_job_count} jobs (fairplayd.A2 intact), sig={len(orig_lcs_bytes)} B, cdhash={orig_lc_cdhash}"
    )

    # ------------------------------------------------------------------
    # 4. Pure-scalar ARM64 rebuild of kern_exec.o ONLY on top of Wave 25c-4b
    #    (reusing Wave 25c-4b kpi_vfs.o DataProtect + restoring Wave 27
    #     original EldenWifiServiceAssets.h + applying Wave 25c-4i policy)
    # ------------------------------------------------------------------
    w25c4b_lcmd = json.loads((WAVE25C4B_WORK / "kernel/link-command.json").read_text())
    fl_idx = next(i for i, s in enumerate(w25c4b_lcmd) if s == "-filelist")
    old_filelist_path = Path(w25c4b_lcmd[fl_idx + 1])
    old_filelist_lines = old_filelist_path.read_text().splitlines()
    old_kern_exec_path = None
    kpi_vfs_path = None
    new_filelist_lines = []
    new_kern_exec_obj = OUT / "kern_exec.o"
    for line in old_filelist_lines:
        s = line.strip()
        if s.endswith("/kern_exec.o"):
            old_kern_exec_path = Path(s)
            new_filelist_lines.append(str(new_kern_exec_obj))
        else:
            if s.endswith("/kpi_vfs.o"):
                kpi_vfs_path = Path(s)
            new_filelist_lines.append(line)
    assert old_kern_exec_path is not None and old_kern_exec_path.is_file(), "kern_exec.o not found in Wave 25c-4b link.filelist"
    assert kpi_vfs_path is not None and kpi_vfs_path.is_file(), "Wave 25c-4b kpi_vfs.o not found in link.filelist"
    assert b"com.unixnu.dataprotect-class" in kpi_vfs_path.read_bytes(), "Reused kpi_vfs.o missing DataProtect patch!"

    # Start from Wave 27's kern_exec.overlay.json (already has original EldenWifiServiceAssets.h
    # and Wave 27 PR #84 adrenoprobed CDHash in EldenIconCpuCommon.inc), swap ONLY EldenWatchdogPolicy.inc
    ov = json.loads(w27_ke_ov_path.read_text())
    wd_swapped = 0
    assets_checked = 0
    def patch_ke_ov(nodes):
        nonlocal wd_swapped, assets_checked
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn == "EldenWatchdogPolicy.inc":
                    n["external-contents"] = str(new_wd_file)
                    wd_swapped += 1
                elif bn == "EldenWifiServiceAssets.h":
                    assert Path(n["external-contents"]) == orig_assets_h
                    assets_checked += 1
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ov["roots"])
    assert wd_swapped >= 1, "Failed to swap EldenWatchdogPolicy.inc in kern_exec.overlay.json"
    assert assets_checked >= 1, "Missing original EldenWifiServiceAssets.h in kern_exec.overlay.json"

    ov["fallthrough"] = True
    ke_ov = OUT / "kern_exec.overlay.json"
    ke_ov.write_text(json.dumps(ov, indent=2) + "\n")

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    kcmd = [
        x.replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden")
        for x in xres["584"]["command"]
    ]
    kcmd[kcmd.index("-ivfsoverlay") + 1] = str(ke_ov)
    kcmd[kcmd.index("-o") + 1] = str(new_kern_exec_obj)
    ins_k = kcmd.index("-cc1") + 1
    kcmd = kcmd[:ins_k] + [
        "-I", str(OUT),
        "-I", "/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source",
    ] + kcmd[ins_k:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    ke_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/units/working/kern_exec")
    if not ke_cwd.exists():
        ke_cwd = OUT
    run(kcmd, "kern-exec-compile", OUT, cwd=ke_cwd, env=env)

    assert not any(k.endswith("/__mod_init_func") for k in sections(new_kern_exec_obj))
    w27_ke_obj = WAVE27_WORK / "kernel/kern_exec.o"
    assert w27_ke_obj.is_file(), f"Missing Wave 27 kern_exec.o: {w27_ke_obj}"
    old_ke_sha = sha_file(w27_ke_obj)
    new_ke_sha = sha_file(new_kern_exec_obj)
    assert new_ke_sha != old_ke_sha, "kern_exec.o SHA256 did not change!"
    check_zero_fp_simd_diff(w27_ke_obj, new_kern_exec_obj, "kern_exec.o")

    new_daemon_cd = PR84_ARTIFACTS["adrenoprobed"]["cdhash"]
    ke_raw = new_kern_exec_obj.read_bytes()
    assert bytes.fromhex(new_daemon_cd) in ke_raw, "Wave 27 PR #84 adrenoprobed CDHash missing in kern_exec.o"
    assert bytes.fromhex(OLD_ADRENOPROBED_CDHASH) in ke_raw, "Compat adrenoprobed CDHash missing in kern_exec.o"
    assert orig_lc_bytes in ke_raw, "Wave 27 original 898,409B launchd.cache missing in kern_exec.o"
    assert orig_lcs_bytes in ke_raw, "Wave 27 original 7,279B launchd.cache sig missing in kern_exec.o"
    assert LOG_MARKER.encode("ascii") in ke_raw, "Missing Wave 25c-4i log marker in kern_exec.o"
    assert rendered_policy.encode("ascii") in ke_raw, "Exact rendered disabled.plist policy missing in kern_exec.o"
    assert b"<key>com.apple.chronod</key><true/>" in ke_raw, "Missing com.apple.chronod in kern_exec.o"
    assert b"<key>com.apple.liveactivitiesd</key><true/>" in ke_raw, "Missing com.apple.liveactivitiesd in kern_exec.o"
    for forbidden in (
        b"<key>com.apple.locationd</key><true/>",
        b"<key>com.apple.bluetoothd</key><true/>",
    ):
        assert forbidden not in ke_raw, f"Forbidden token {forbidden!r} found in kern_exec.o"
    print(f"[OK] kern_exec.o rebuilt (0 FP/SIMD, 0 mod_init): {new_ke_sha} (w27={old_ke_sha[:16]}...)")

    # ------------------------------------------------------------------
    # 5. Relink native.macho -> kernel.macho -> entry/kernel.macho
    # ------------------------------------------------------------------
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")
    lcmd = list(w25c4b_lcmd)
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    assert NEW_CONSUMER_DESC in native_bytes
    assert b"com.unixnu.dataprotect-class" in native_bytes
    assert b"ELDEN_DATAPROTECT emulated first op=%s class=%u" in native_bytes
    assert orig_lc_bytes in native_bytes
    assert orig_lcs_bytes in native_bytes
    assert LOG_MARKER.encode("ascii") in native_bytes
    assert rendered_policy.encode("ascii") in native_bytes
    assert b"<key>com.apple.fairplayd.A2</key><true/>" in native_bytes
    assert b"<key>com.apple.chronod</key><true/>" in native_bytes
    assert b"<key>com.apple.liveactivitiesd</key><true/>" in native_bytes
    assert b"<key>com.apple.locationd</key><true/>" not in native_bytes
    assert b"<key>com.apple.bluetoothd</key><true/>" not in native_bytes
    assert bytes.fromhex(new_daemon_cd) in native_bytes
    w25c4i_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & binary-verified: {w25c4i_native_sha}")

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
    assert cnt == 30, f"Expected 30 original executable regions, got {cnt}"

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
    assert b"com.unixnu.dataprotect-class" in ek_bytes
    assert b"ELDEN_DATAPROTECT emulated first op=%s class=%u" in ek_bytes
    assert orig_lc_bytes in ek_bytes
    assert orig_lcs_bytes in ek_bytes
    assert LOG_MARKER.encode("ascii") in ek_bytes
    assert rendered_policy.encode("ascii") in ek_bytes
    assert b"<key>com.apple.chronod</key><true/>" in ek_bytes
    assert b"<key>com.apple.liveactivitiesd</key><true/>" in ek_bytes
    w25c4i_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w25c4i_entry_sha}")

    # ------------------------------------------------------------------
    # 6. Reuse Wave 27's UNMODIFIED ADT, TrustCache, and PR #84 GPUAddon
    #    (no extra stripped launchd.cache CDHash in trustcache!)
    # ------------------------------------------------------------------
    w27_img = WAVE27_OUT_WIN / WAVE27_IMG_NAME
    assert w27_img.is_file(), f"Missing Wave 27 image: {w27_img}"
    w27_img_sha = sha_file(w27_img)
    w27_raw = w27_img.read_bytes()
    w27_ksz = struct.unpack_from("<I", w27_raw, 8)[0]
    w27_decomp = gzip.decompress(w27_raw[4096:4096 + w27_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w27_fat = Fat(w27_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w27_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w27_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w27_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert bytes.fromhex(EXPECTED_ORIG_LC_CDHASH) in trust_bytes, "Missing original launchd.cache CDHash in Wave 27 trustcache"
    assert bytes.fromhex(STRIPPED_LC_CDHASH) not in trust_bytes, "Stripped launchd.cache CDHash must NOT be in Wave 25c-4i trustcache"
    for label, spec in PR84_ARTIFACTS.items():
        assert bytes.fromhex(spec["cdhash"]) in trust_bytes, f"Missing PR #84 {label} CDHash in trustcache"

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

    # ------------------------------------------------------------------
    # 7. Boot-args: exact Wave 27 / 25c-4d (1011 B <= 1023 B)
    # ------------------------------------------------------------------
    s6_toml = (STAGE6_FILES / "unixnu.toml").read_text(encoding="utf-8")
    s6_sessions = re.findall(r"elden-debug-session=([0-9a-f]{16})", s6_toml)
    base_template = s6_toml.replace(s6_sessions[0], "@SESSION@")
    old_args = re.search(r'^args\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    old_title = re.search(r'^title\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    trim_w25c4i = set(TRIM_FLAGS) | {"elden-battery-current"}
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w25c4i]
    for i, t in enumerate(kept):
        if t == "sheng-vsync=60":
            kept[i] = "sheng-vsync=120"
        elif t in COMPACT_FLAGS:
            kept[i] = COMPACT_FLAGS[t]
    new_args = " ".join(kept + [
        "sh=600",
        "elden-gpu",
        f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon",
        "ecp=4",
        "m2v-lazy-staging=0",
        "elden-early-wdt=1",
        "elden-tear-wait=1",
    ])
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 1023, f"boot-args too long: {boot_args_bytes} B"
    for req_tok in ("elden-gop-console", "elden-early-wdt=1", "sh=600", "ebl=6", "m2v-lazy-staging=0", "elden-tear-wait=1"):
        assert req_tok in new_args.split(), f"Required boot-arg missing: {req_tok}"

    template = (
        base_template
        .replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)
        .replace(f'title = "{old_title}"', f'title = "{TITLE}"', 1)
    )
    identity = (
        entry_kernel.read_bytes()
        + template.encode()
        + adt_bytes
        + hashlib.sha256(trust_bytes).digest()
        + hashlib.sha256(gpuaddon_bytes).digest()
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

    # End-to-end readback check
    rb_raw = out_img.read_bytes()
    rb_ksz = struct.unpack_from("<I", rb_raw, 8)[0]
    rb_decomp = gzip.decompress(rb_raw[4096:4096 + rb_ksz])
    assert rb_decomp[:len(shim)] == shim
    assert rb_decomp[len(shim):len(shim) + len(uefi_bytes)] == uefi_bytes
    rb_fat = Fat(rb_decomp[len(shim) + len(uefi_bytes):])
    rb_kernel = rb_fat.read("EFI/UniXNU/Payloads/kernel.macho")
    assert rb_kernel == ek_bytes
    assert b"com.unixnu.dataprotect-class" in rb_kernel
    assert b"ELDEN_DATAPROTECT emulated first op=%s class=%u" in rb_kernel
    assert orig_lc_bytes in rb_kernel
    assert orig_lcs_bytes in rb_kernel
    assert LOG_MARKER.encode("ascii") in rb_kernel
    assert rendered_policy.encode("ascii") in rb_kernel
    assert b"<key>com.apple.chronod</key><true/>" in rb_kernel
    assert b"<key>com.apple.liveactivitiesd</key><true/>" in rb_kernel
    rb_trust = rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    assert bytes.fromhex(EXPECTED_ORIG_LC_CDHASH) in rb_trust
    assert bytes.fromhex(STRIPPED_LC_CDHASH) not in rb_trust

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "flashed_to_device": False,
        "wave": "wave25c4i-autorotate",
        "baseline_commit": "7d8aa3f",
        "baseline_wave27_sha256": w27_img_sha,
        "watchdog_policy": {
            "worktree_source_untouched": True,
            "locationd_enabled": True,
            "bluetoothd_enabled": True,
            "fairplayd_a2_disabled_in_plist": True,
            "chronod_disabled_in_plist": True,
            "liveactivitiesd_disabled_in_plist": True,
            "chunked_copyout_write_bytes": 0x1F0,
            "policy_bytes_limit": 0x1000,
            "disabled_plist_bytes": policy_bytes_len,
            "disabled_service_count": len(LITE_DISABLED_SERVICES),
            "disabled_services": LITE_DISABLED_SERVICES,
            "o_trunc_overwrite_verified": True,
            "fstat64_length_check_verified": True,
            "log_marker": LOG_MARKER,
        },
        "rebuilt_scalar_objects": {
            "kern_exec.o": new_ke_sha,
            "kern_exec.w27.o": old_ke_sha,
            "reused_kpi_vfs.o": sha_file(kpi_vfs_path),
            "native.macho": w25c4i_native_sha,
            "entry_kernel.macho": w25c4i_entry_sha,
            "zero_fp_simd_regression": True,
            "zero_new_mod_init_func": True,
            "original_regions_preserved": cnt,
        },
        "launchd_cache": {
            "restored_original_wave27": True,
            "bytes": len(orig_lc_bytes),
            "sig_bytes": len(orig_lcs_bytes),
            "daemon_count": orig_job_count,
            "cdhash": orig_lc_cdhash,
            "extra_trustcache_cdhash_added": False,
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
        f"boot_args={boot_args_bytes}B disabled_plist={policy_bytes_len}B ({len(LITE_DISABLED_SERVICES)} services) "
        f"launchd_cache_cdhash={orig_lc_cdhash}"
    )


if __name__ == "__main__":
    main()
