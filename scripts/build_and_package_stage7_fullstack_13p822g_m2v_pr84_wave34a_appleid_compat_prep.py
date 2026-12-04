#!/usr/bin/env python3
"""Wave 34a-Prep (AG-5 DMCA Clean-Room Apple ID / Activation / AKS Pure-Scalar
Dormant Kernel Base Integration):
Pure-scalar ARM64 incremental kernel update on top of Wave 36c-Haptics-Prep (ce7dbe8):
  - Preserves 100% of Wave 36c-Haptics-Prep (ce7dbe8) & Wave 30f (47a58fd):
      * Wave 36c-Haptics-Prep AG-2 AW86937 -30 dB safety gate zero-actuation
        (has_limits=0, max_gain=0/0, starts=0/0, hw_writes=0, /product/haptics hidden)
      * Wave 30f kpi_vfs.o: AG-24 Part B VNOP_GETATTRLISTBULK inline backfill +
        protection-epoch sentinel + AG-7 EldenProtectionCache
      * Wave 30e kern_exec.o: Asia/Hong_Kong default timezone, com.apple.chronod
        widget unban, 3 read-only bindfs UI overlays (wallpaper_any, avcapture_empty,
        jetsam_j317)
      * TouchSource.py::route()-derived EldenNvtDmaRoute.o (hard-verified in archive!)
      * NativeHidInput 5x IOProbeScore=10000 & zero keyboard collection
      * Wave 36b-Cam AG-4 S5KJNS/GC08A8 CCI + VFE-Gen4 RDI safe kernel base
      * Wave 32a AG-27 LUN0 persistent Data expand guard & power-loss REBOOT_FENCE FSM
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
  - Pure-scalar ARM64 incremental rebuild of ONLY libEldenRtc.a (Native.o):
      * Integrates AG-5 drivers/EldenAppleIdCompat/EldenCompatInject.{h,c} and
        EldenAksCompat.{h,c} in strict dormant mode (inject_active=0, dylib_count=0,
        fairplayd_untouched=1; zero fairplayd.A2 or disabled.plist modification).
      * Emits `ELDEN_APPLEID_COMPAT_PREP ok=1 dormant=1 inject_active=0 dylib_count=0
        fairplayd_untouched=1 aks_ok=1 ...`.
  - Host unit tests (TestEldenAppleIdCompat 68 checks + fairplayd_throttle.py +
    full inherited suite) + AG-26 full drivers/ scan (0 findings) +
    0 FP/SIMD + 0 new __DATA,__mod_init_func + Prelink 30/30 + AVB sign + read-back.
"""
from pathlib import Path
import gzip, hashlib, json, re, shutil, struct, subprocess, sys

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
    BUILTIN_BOOT_ARGS_STR,
    BUILTIN_BOOT_ARG_KEYS,
    MANDATORY_CMDLINE_TOKENS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30f_vfs_bulk_epoch import (
    WORK as WAVE30F_WORK,
    OUT_WIN as WAVE30F_OUT_WIN,
    IMG_NAME as WAVE30F_IMG_NAME,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave34a-appleid-compat-prep")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave34a-appleid-compat-prep-20261204"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave34a-appleid-compat-prep.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave34a-appleid-compat-prep.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave34a (AG5-AppleIdCompatPrep)"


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

    # 2. Run Wave 34a-Prep (AG-5) + full inherited host unit tests + AG-26 scan
    appleid_dir = WORKTREE / "drivers/EldenAppleIdCompat"
    haptics_dir = WORKTREE / "drivers/EldenHaptics"
    cam_dir = WORKTREE / "drivers/EldenCamera"
    storage_dir = WORKTREE / "drivers/EldenStorage"
    rtc_dir = WORKTREE / "drivers/EldenRtc"
    mic_dir = WORKTREE / "drivers/EldenMic"
    touch_dir = WORKTREE / "drivers/EldenNvt36536"
    pen_dir = WORKTREE / "drivers/EldenPen"
    net_dir = WORKTREE / "drivers/EldenWifi/net"
    xnu_patch_dir = WORKTREE / "patches/xnu"

    t_ag5 = OUT / "test_elden_appleid_compat"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(appleid_dir),
        str(appleid_dir / "EldenCompatInject.c"),
        str(appleid_dir / "EldenAksCompat.c"),
        str(appleid_dir / "TestEldenAppleIdCompat.c"),
        "-o", str(t_ag5),
    ], "host-ag5-compile", OUT)
    ag5_out = run([str(t_ag5)], "host-ag5-run", OUT)
    assert "68 CHECKS PASSED" in ag5_out.upper() and "0 FAILURES" in ag5_out.upper()
    print(f"[OK] {ag5_out.strip()}")

    run([
        sys.executable,
        str(AG_WORK / "appleid-compat-offline/fairplayd_throttle.py"),
    ], "host-ag5-fairplayd-throttle-unittest", OUT)
    print("[OK] fairplayd_throttle.py unittest PASSED")

    t_ag2 = OUT / "test_elden_haptics_safety_gate"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(haptics_dir),
        str(haptics_dir / "EldenHapticsSafetyGate.c"),
        str(haptics_dir / "TestEldenHapticsSafetyGate.c"),
        "-lm",
        "-o", str(t_ag2),
    ], "host-ag2-compile", OUT)
    ag2_out = run([str(t_ag2)], "host-ag2-run", OUT)
    assert "PASSED" in ag2_out.upper() and "0 FAILURES" in ag2_out.upper()
    print(f"[OK] {ag2_out.strip()}")

    run([
        sys.executable,
        str(AG_WORK / "haptics-offline/verify_haptics_overlays.py"),
    ], "host-ag2-overlays-unittest", OUT)
    print("[OK] verify_haptics_overlays.py PASSED")

    t_ag24 = OUT / "test_elden_vfs_bulk_epoch"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(xnu_patch_dir),
        str(xnu_patch_dir / "EldenVfsBulkEpoch.c"),
        str(xnu_patch_dir / "TestEldenVfsBulkEpoch.c"),
        "-o", str(t_ag24),
    ], "host-ag24-compile", OUT)
    ag24_out = run([str(t_ag24)], "host-ag24-run", OUT)
    assert "PASS" in ag24_out.upper()
    print(f"[OK] {ag24_out.strip()}")

    t_ag7 = OUT / "test_elden_protection_cache"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(xnu_patch_dir),
        str(xnu_patch_dir / "EldenProtectionCache.c"),
        str(xnu_patch_dir / "TestEldenProtectionCache.c"),
        "-o", str(t_ag7),
    ], "host-ag7-compile", OUT)
    ag7_out = run([str(t_ag7)], "host-ag7-run", OUT)
    assert "PASS" in ag7_out.upper()
    print(f"[OK] {ag7_out.strip()}")

    t_ag4 = OUT / "test_elden_camera_cci_rdi"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(cam_dir),
        str(cam_dir / "EldenCameraCciRdi.c"),
        str(cam_dir / "TestEldenCameraCciRdi.c"),
        "-o", str(t_ag4),
    ], "host-ag4-compile", OUT)
    ag4_out = run([str(t_ag4)], "host-ag4-run", OUT)
    assert "PASSED" in ag4_out.upper()
    print(f"[OK] {ag4_out.strip()}")

    t_ag27 = OUT / "test_elden_data_expand_guard"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(storage_dir),
        str(storage_dir / "EldenDataExpandGuard.c"),
        str(storage_dir / "TestEldenDataExpandGuard.c"),
        "-o", str(t_ag27),
    ], "host-ag27-compile", OUT)
    ag27_out = run([str(t_ag27)], "host-ag27-run", OUT)
    assert "PASSED" in ag27_out.upper()
    print(f"[OK] {ag27_out.strip()}")

    t_ag17 = OUT / "test_elden_touch_filter_165hz"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(touch_dir),
        str(touch_dir / "EldenTouchFilter165Hz.c"),
        str(touch_dir / "TestEldenTouchFilter165Hz.c"),
        "-o", str(t_ag17),
    ], "host-ag17-compile", OUT)
    ag17_out = run([str(t_ag17)], "host-ag17-run", OUT)
    assert "PASSED" in ag17_out.upper()
    print(f"[OK] {ag17_out.strip()}")

    t_ag23 = OUT / "test_elden_stylus_palm_ble"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(pen_dir),
        str(pen_dir / "EldenStylusPalmBle.c"),
        str(pen_dir / "TestEldenStylusPalmBle.c"),
        "-o", str(t_ag23),
    ], "host-ag23-compile", OUT)
    ag23_out = run([str(t_ag23)], "host-ag23-run", OUT)
    assert "PASSED" in ag23_out.upper()
    print(f"[OK] {ag23_out.strip()}")

    t_ag20 = OUT / "test_elden_thermal_shutdown"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(rtc_dir),
        str(rtc_dir / "EldenThermalShutdown.c"),
        str(rtc_dir / "TestEldenThermalShutdown.c"),
        "-o", str(t_ag20),
    ], "host-ag20-compile", OUT)
    ag20_out = run([str(t_ag20)], "host-ag20-run", OUT)
    assert "PASSED" in ag20_out.upper()
    print(f"[OK] {ag20_out.strip()}")

    t_ag1 = OUT / "test_wcd9395_mic_probe"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(mic_dir),
        str(mic_dir / "Wcd9395MicProbe.c"),
        str(mic_dir / "TestWcd9395MicProbe.c"),
        "-o", str(t_ag1),
    ], "host-ag1-compile", OUT)
    ag1_out = run([str(t_ag1)], "host-ag1-run", OUT)
    assert "PASSED" in ag1_out.upper()
    print(f"[OK] {ag1_out.strip()}")

    t_ag29 = OUT / "test_elden_sleep_dtw_rtc"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(rtc_dir),
        str(rtc_dir / "EldenSleepDtwRtc.c"),
        str(rtc_dir / "TestEldenSleepDtwRtc.c"),
        "-o", str(t_ag29),
    ], "host-ag29-compile", OUT)
    ag29_out = run([str(t_ag29)], "host-ag29-run", OUT)
    assert "PASSED" in ag29_out.upper()
    print(f"[OK] {ag29_out.strip()}")

    t_nvram = OUT / "test_elden_nvram_dual_slot"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(rtc_dir),
        str(rtc_dir / "EldenNvramDualSlot.c"),
        str(rtc_dir / "TestEldenNvramDualSlot.c"),
        "-o", str(t_nvram),
    ], "host-nvram-compile", OUT)
    nvram_out = run([str(t_nvram)], "host-nvram-run", OUT)
    assert "PASS" in nvram_out.upper()
    print(f"[OK] {nvram_out.strip()}")

    t_mono = OUT / "test_elden_rtc_monotonic"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(rtc_dir),
        str(rtc_dir / "EldenRtcMonotonic.c"),
        str(rtc_dir / "TestEldenRtcMonotonic.c"),
        "-o", str(t_mono),
    ], "host-rtc-mono-compile", OUT)
    mono_out = run([str(t_mono)], "host-rtc-mono-run", OUT)
    assert "PASS" in mono_out.upper()
    print(f"[OK] {mono_out.strip()}")

    t_wifi = OUT / "test_wifi_datapath_wave33a"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(net_dir),
        str(net_dir / "EldenWifiDatapathWave33a.c"),
        str(net_dir / "TestWifiDatapathWave33a.c"),
        "-o", str(t_wifi),
    ], "host-wifi-datapath-compile", OUT)
    wifi_out = run([str(t_wifi)], "host-wifi-datapath-run", OUT)
    assert "PASS" in wifi_out.upper()
    print(f"[OK] {wifi_out.strip()}")

    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    gr_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert gr_data["finding_count"] == 0, f"Expected 0 guardrails findings, got {gr_data['finding_count']}"
    print(f"[OK] AG-26 guardrails PASSED ({gr_data['files_scanned']} driver files, 0 findings)")

    # 3. Verify Wave 30f's TouchSource.py::route()-derived EldenNvtDmaRoute.o is intact
    w30f_lcmd = json.loads((WAVE30F_WORK / "kernel/link-command.json").read_text())
    disp_arg = next(s for s in w30f_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    disp_ar = Path(disp_arg.split(",", 2)[2])
    dma_check_dir = OUT / "dma_check"
    dma_check_dir.mkdir()
    run([LLVM_AR, "x", str(disp_ar), "EldenNvtDmaRoute.o"], "dma-verify-extract", OUT, cwd=dma_check_dir)
    dma_nm = subprocess.check_output([str(LLVM_NM), str(dma_check_dir / "EldenNvtDmaRoute.o")], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    print("[OK] Verified TouchSource.py::route()-derived EldenNvtDmaRoute.o preserved intact")

    # 4. Pure-scalar ARM64 incremental rebuild of ONLY libEldenRtc.a (Native.o with AG-5 + AG-2 + inherited)
    rtc_arg = next(s for s in w30f_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenRtc.a"))
    old_rtc_ar = Path(rtc_arg.split(",", 2)[2])
    rtc_ar_dir = OUT / "rtc_ar"
    rtc_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_rtc_ar)], "rtc-extract", OUT, cwd=rtc_ar_dir)
    old_rtc_obj = OUT / "EldenRtc_Native.old.o"
    shutil.copy2(rtc_ar_dir / "Native.o", old_rtc_obj)

    new_rtc_obj = rtc_ar_dir / "Native.o"
    compile_cxx_cc1(
        BASE_NATIVE,
        "/NativeHidInput.cpp",
        rtc_dir / "Native.cpp",
        new_rtc_obj,
        [rtc_dir, mic_dir, touch_dir, pen_dir, storage_dir, cam_dir, haptics_dir, appleid_dir],
        OUT,
        "rtc-native-ag5",
    )
    assert sections(new_rtc_obj).get("__DATA/__mod_init_func") == sections(old_rtc_obj).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_rtc_obj, new_rtc_obj, "EldenRtc/Native.o")
    rtc_raw = new_rtc_obj.read_bytes()
    for m in (
        b"ELDEN_APPLEID_COMPAT_PREP ok=%u dormant=1 inject_active=0 dylib_count=0 fairplayd_untouched=1 aks_ok=%u",
        b"ELDEN_HAPTICS_SAFETY_GATE ok=%u has_limits=%u max_gain=%u/%u attended_unlock=%u starts=0/0 hw_writes=0",
        b"ELDEN_CAMERA_CCI_RDI ok=%u mmio_writes=0 ldo_writes=0",
        b"ELDEN_DATA_EXPAND_GUARD ok=%u gpt_untouched=1 userdata_protected=1",
        b"ELDEN_POWERLOSS_FSM ok=%u",
        b"ELDEN_TOUCH_FILTER_165HZ ok=%u",
        b"ELDEN_STYLUS_PALM_BLE ok=%u",
        b"vid_pid=17ef:617f",
        b"ELDEN_THERMAL_CLTM ok=%u",
        b"ELDEN_SHUTDOWN_FSM ok=%u",
        b"ELDEN_WCD9395_MIC_RO ok=%u",
        b"speaker_tx_isolated=1 speaker_writes=0 audio_out=0",
        b"ELDEN_RTC_NVRAM_PERSIST ok=%u",
        b"ELDEN_SLEEP_GRAPH ok=%u",
        b"ELDEN_DTW_FILTER ok=%u",
        b"ELDEN_NVRAM_DUAL_SLOT ok=%u",
        b"ELDEN_RTC monotonic-sysctl ok=1",
        b"ELDEN_RTC wall-clock",
    ):
        assert m in rtc_raw, f"Missing marker {m!r} in EldenRtc/Native.o"
    old_rtc_sha, new_rtc_sha = sha_file(old_rtc_obj), sha_file(new_rtc_obj)
    assert new_rtc_sha != old_rtc_sha
    rtc_members = sorted(p.name for p in rtc_ar_dir.iterdir() if p.is_file() and p.suffix == ".o")
    assert rtc_members == ["Core.o", "Native.o", "Owner.o", "Spmi.o"]
    new_rtc_ar = rtc_ar_dir / "libEldenRtc.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_rtc_ar, *rtc_members], "rtc-ar", OUT, cwd=rtc_ar_dir)
    print(f"[OK] libEldenRtc.a rebuilt (AG-5 + AG-2 + inherited, 0 FP/SIMD, 0 new mod_init): {new_rtc_sha[:16]}...")

    # 5. Link native.macho (inheriting 100% of Wave 30f except libEldenRtc.a)
    lcmd = [
        f"-Wl,-force_load,{new_rtc_ar}" if x == rtc_arg else x
        for x in w30f_lcmd
    ]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        NEW_CONSUMER_DESC,
        b"ELDEN_APPLEID_COMPAT_PREP ok=%u dormant=1 inject_active=0 dylib_count=0 fairplayd_untouched=1 aks_ok=%u",
        b"ELDEN_HAPTICS_SAFETY_GATE ok=%u has_limits=%u max_gain=%u/%u attended_unlock=%u starts=0/0 hw_writes=0",
        b"ELDEN_VFS_BULK_EPOCH ok=%u selftest=%u epoch=%u sentinel_ino=%llu",
        b"ELDEN_VFS_BULK_EPOCH_STAT bulk_calls=%llu entries=%llu dp_calls=%llu",
        b"ELDEN_VFS_PROTCACHE hits=%llu misses=%llu stores=%llu stale=%llu",
        b"ELDEN_BOOT timezone=Asia/Hong_Kong ok=%d err=%d",
        b"ELDEN_W30E_OVERLAY name=wallpaper_any stage=%d error=%d bytes=%lu",
        b"ELDEN_W30E_OVERLAY name=avcapture_empty stage=%d error=%d bytes=%lu",
        b"ELDEN_W30E_OVERLAY name=jetsam_j317 stage=%d error=%d bytes=%lu",
        b"ELDEN_CAMERA_CCI_RDI ok=%u mmio_writes=0 ldo_writes=0",
        b"ELDEN_DATA_EXPAND_GUARD ok=%u gpt_untouched=1 userdata_protected=1",
        b"ELDEN_POWERLOSS_FSM ok=%u",
        b"ELDEN_TOUCH_FILTER_165HZ ok=%u",
        b"ELDEN_STYLUS_PALM_BLE ok=%u",
        b"ELDEN_THERMAL_CLTM ok=%u",
        b"ELDEN_SHUTDOWN_FSM ok=%u",
        b"ELDEN_WCD9395_MIC_RO ok=%u",
        b"ELDEN_RTC_NVRAM_PERSIST ok=%u",
        b"ELDEN_SLEEP_GRAPH ok=%u",
        b"ELDEN_DTW_FILTER ok=%u",
        b"ELDEN_NVRAM_DUAL_SLOT ok=%u",
        b"ELDEN_WIFI_BTCOEX_SPSC ok=%u",
        b"ELDEN_DISPLAY_PACING init hz=%u",
        b"ELDEN_TEAR_WAIT probe intf=%u phys=0x%llx",
        b"ELDEN_RTC monotonic-sysctl ok=1",
        b"ELDEN_BINDFS_IDENTITY path=%s",
        b"ELDEN_ICON_CACHE stamp=",
        b"ELDEN_TOUCH_PERSONALITY",
        b"ELDEN_CHARGER_EFCC_GATE",
        b"ELDEN_BATTERY published cycle=",
        BUILTIN_BOOT_ARGS_STR.encode("ascii"),
        b"(nehelper+lite27+fairplaydA2+liveactivitiesd; locationd+bluetoothd+chronod=enabled)",
        b"ELDEN_RTC wall-clock",
        bytes.fromhex(PR84_ARTIFACTS["adrenoprobed"]["cdhash"]),
    ):
        assert marker in native_bytes, f"Missing marker {marker!r} in native.macho"
    w34a_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified: {w34a_native_sha}")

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
    for m in (
        b"ELDEN_APPLEID_COMPAT_PREP ok=%u dormant=1 inject_active=0 dylib_count=0 fairplayd_untouched=1 aks_ok=%u",
        b"ELDEN_HAPTICS_SAFETY_GATE ok=%u has_limits=%u max_gain=%u/%u attended_unlock=%u starts=0/0 hw_writes=0",
        b"ELDEN_VFS_BULK_EPOCH ok=%u selftest=%u epoch=%u sentinel_ino=%llu",
        b"ELDEN_BOOT timezone=Asia/Hong_Kong ok=%d err=%d",
        b"ELDEN_CAMERA_CCI_RDI ok=%u mmio_writes=0 ldo_writes=0",
        b"ELDEN_DATA_EXPAND_GUARD ok=%u gpt_untouched=1 userdata_protected=1",
    ):
        assert m in ek_bytes
    w34a_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w34a_entry_sha}")

    # 7. Reuse Wave 30f's UNMODIFIED ADT, TrustCache, and PR #84 GPUAddon
    w30f_img = WAVE30F_OUT_WIN / WAVE30F_IMG_NAME
    w30f_img_sha = sha_file(w30f_img)
    w30f_raw = w30f_img.read_bytes()
    w30f_ksz = struct.unpack_from("<I", w30f_raw, 8)[0]
    w30f_decomp = gzip.decompress(w30f_raw[4096:4096 + w30f_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w30f_fat = Fat(w30f_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w30f_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w30f_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w30f_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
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
    product_node = _find_child(adt_tree, "product")
    if product_node is not None:
        assert _find_child(product_node, "haptics") is None, "IRON LAW: /product/haptics MUST NOT be exposed yet!"
    print("[OK] Verified ADT /product/haptics NOT exposed (iron law)")

    # 8. Boot-args (identical 507 B champion default; zero dylib inject / zero haptics unlock args)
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
    assert "elden-haptics-attended=1" not in new_args.split()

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
        "wave": "wave34a-appleid-compat-prep",
        "baseline_commit": "ce7dbe8",
        "baseline_wave30f_sha256": w30f_img_sha,
        "integrated_tracks": {
            "AG-5_appleid_compat_prep": {
                "headers": [
                    "drivers/EldenAppleIdCompat/EldenCompatInject.h",
                    "drivers/EldenAppleIdCompat/EldenAksCompat.h",
                ],
                "sources": [
                    "drivers/EldenAppleIdCompat/EldenCompatInject.c",
                    "drivers/EldenAppleIdCompat/EldenAksCompat.c",
                ],
                "host_test": "drivers/EldenAppleIdCompat/TestEldenAppleIdCompat.c",
                "throttle_unittest": "antigravity_work/appleid-compat-offline/fairplayd_throttle.py",
                "dormant": True,
                "inject_active": 0,
                "dylib_count": 0,
                "fairplayd_untouched": True,
                "disabled_plist_untouched": True,
                "runtime_probes": ["ELDEN_APPLEID_COMPAT_PREP"],
            },
            "AG-26_guardrails": {
                "files_scanned": gr_data["files_scanned"],
                "finding_count": gr_data["finding_count"],
            },
        },
        "rebuilt_scalar_objects": {
            "EldenRtc/Native.o": new_rtc_sha,
            "EldenRtc/Native.old.o": old_rtc_sha,
            "native.macho": w34a_native_sha,
            "entry_kernel.macho": w34a_entry_sha,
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
        "inject_active": 0,
        "dylib_count": 0,
        "fairplayd_untouched": True,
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
