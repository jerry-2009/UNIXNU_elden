#!/usr/bin/env python3
"""Wave 36b-Cam (AG-4 Front/Rear Camera S5KJNS / GC08A8 CCI + VFE-Gen4 RDI
Pure-Scalar Safe Kernel Base):
Pure-scalar ARM64 incremental kernel update on top of Wave 32a (e5fcb67) champion:
  - Preserves 100% of Wave 32a (e5fcb67):
      * TouchSource.py::route()-derived EldenNvtDmaRoute.o (hard-verified in archive!)
      * NativeHidInput 5x IOProbeScore=10000 & zero keyboard collection (0x05,0x01,0x09,0x06)
      * Wave 32a AG-27 LUN0 persistent Data expand guard & power-loss REBOOT_FENCE FSM
      * Wave 29c-Prep AG-17 165Hz Touch Filter + AG-23 AP501U Palm Rejection & BLE 17EF:617F
      * Wave 36a AG-20 TP0Z=51.82C CLTM & 6-stage ordered shutdown FSM + AG-1 WCD9395 mic RO
      * Wave 35a AG-29 RTC NVRAM persist (write_back_pmic=0) + setPowerState DAG + NT36536 DTW
      * Wave 33a AG-18a Dual-Slot Adler-32 NVRAM + AG-15/16/28 Wi-Fi SPSC & BTCOEX WBM=0
      * Wave 31a AG-14/18b/25B Display 165Hz pacing + PeriodEstimator + FlipFSM
      * Wave 30d AG-10 monotonicclock + AG-13 bindfs identity + AG-8 icon_cache
      * Wave 30c AG-7 VFS Seqlock kpi_vfs.o (ELDEN_VFS_PROTCACHE)
      * Wave 30b AG-12 sched_clutch 8-core DF cap
      * Wave 28e-1 AG-22 efcc=0 charger gate (SET=0 / writes=0)
      * Untouched UEFI-mem16g-outside-earlywdt.fd (22f6d1dd...), 13.822 GiB RAM,
        Wave 27 PR #84 GPU, Wave 26b INTF_1 anti-tearing (ELDEN_TEAR_WAIT mode=1),
        507 B boot-args including erto=1793707239
  - Pure-scalar ARM64 incremental rebuild of ONLY:
      1. Native.o inside libEldenRtc.a:
         - AG-4: Standalone drivers/EldenCamera/EldenCameraCciRdi.{h,c} (does NOT touch
           SharedBusSource.py) — S5KJNS/GC08A8 CCI protocol + Samsung 0x6F12 no_auto_inc
           + reverse-order power rollback + VFE-Gen4 RDI WM planner + SMMU sid=0x1c00
           zero-fault capture ring self-test (ELDEN_CAMERA_CCI_RDI ok=1 mmio_writes=0 ldo_writes=0).
         - Preserves AG-27, AG-17, AG-23, AG-20, AG-1, AG-29, AG-18a, AG-10, and wall-clock intact.
  - Host unit tests + AG-26 full drivers/ scan (0 findings) + 0 FP/SIMD + 0 new
    __DATA,__mod_init_func + Prelink 30/30 + AVB sign + read-back verification.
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
    LOG_MARKER,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BUILTIN_BOOT_ARGS_STR,
    BUILTIN_BOOT_ARG_KEYS,
    MANDATORY_CMDLINE_TOKENS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave32a_data_expand_guard import (
    WORK as WAVE32A_WORK,
    OUT_WIN as WAVE32A_OUT_WIN,
    IMG_NAME as WAVE32A_IMG_NAME,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave36b-camera-cci-rdi")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave36b-camera-cci-rdi-20261204"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave36b-camera-cci-rdi.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave36b-camera-cci-rdi.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave36b-Cam (AG4-CameraCciRdi)"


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

    # 2. Run Wave 36b-Cam (AG-4) & inherited host unit tests + AG-26 full drivers/ scan
    cam_dir = WORKTREE / "drivers/EldenCamera"
    storage_dir = WORKTREE / "drivers/EldenStorage"
    rtc_dir = WORKTREE / "drivers/EldenRtc"
    mic_dir = WORKTREE / "drivers/EldenMic"
    touch_dir = WORKTREE / "drivers/EldenNvt36536"
    pen_dir = WORKTREE / "drivers/EldenPen"
    net_dir = WORKTREE / "drivers/EldenWifi/net"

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

    # 3. Verify Wave 32a's TouchSource.py::route()-derived EldenNvtDmaRoute.o is intact
    w32a_lcmd = json.loads((WAVE32A_WORK / "kernel/link-command.json").read_text())
    disp_arg = next(s for s in w32a_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    disp_ar = Path(disp_arg.split(",", 2)[2])
    dma_check_dir = OUT / "dma_check"
    dma_check_dir.mkdir()
    run([LLVM_AR, "x", str(disp_ar), "EldenNvtDmaRoute.o"], "dma-verify-extract", OUT, cwd=dma_check_dir)
    dma_nm = subprocess.check_output([str(LLVM_NM), str(dma_check_dir / "EldenNvtDmaRoute.o")], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    print("[OK] Verified TouchSource.py::route()-derived EldenNvtDmaRoute.o preserved intact")

    # 4. Pure-scalar ARM64 incremental rebuild of ONLY libEldenRtc.a (Native.o with AG-4 + AG-27 + inherited)
    rtc_arg = next(s for s in w32a_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenRtc.a"))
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
        [rtc_dir, mic_dir, touch_dir, pen_dir, storage_dir, cam_dir],
        OUT,
        "rtc-native-ag4",
    )
    assert sections(new_rtc_obj).get("__DATA/__mod_init_func") == sections(old_rtc_obj).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_rtc_obj, new_rtc_obj, "EldenRtc/Native.o")
    rtc_raw = new_rtc_obj.read_bytes()
    for m in (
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
    print(f"[OK] libEldenRtc.a rebuilt (AG-4 + AG-27 + inherited, 0 FP/SIMD, 0 new mod_init): {new_rtc_sha[:16]}...")

    # 5. Link native.macho (inheriting 100% of Wave 32a except libEldenRtc.a)
    lcmd = [
        f"-Wl,-force_load,{new_rtc_ar}" if x == rtc_arg else x
        for x in w32a_lcmd
    ]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        NEW_CONSUMER_DESC,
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
        b"ELDEN_WIFI_BTCOEX_SPSC stop purged=%u",
        b"ELDEN_DISPLAY_PACING init hz=%u",
        b"ELDEN_TEAR_WAIT probe intf=%u phys=0x%llx",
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
    w36b_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified: {w36b_native_sha}")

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
    ):
        assert m in ek_bytes
    w36b_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w36b_entry_sha}")

    # 7. Reuse Wave 32a's UNMODIFIED ADT, TrustCache, and PR #84 GPUAddon
    w32a_img = WAVE32A_OUT_WIN / WAVE32A_IMG_NAME
    w32a_img_sha = sha_file(w32a_img)
    w32a_raw = w32a_img.read_bytes()
    w32a_ksz = struct.unpack_from("<I", w32a_raw, 8)[0]
    w32a_decomp = gzip.decompress(w32a_raw[4096:4096 + w32a_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w32a_fat = Fat(w32a_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w32a_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w32a_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w32a_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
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
        "wave": "wave36b-camera-cci-rdi",
        "baseline_commit": "e5fcb67",
        "baseline_wave32a_sha256": w32a_img_sha,
        "integrated_tracks": {
            "AG-4_camera_cci_rdi": {
                "rear_sensor": "S5KJNS (cci0@0x56, CSIPHY3, 4080x3072 RAW10, chip_id=0x38ee)",
                "front_sensor": "GC08A8 (cci1@0x31, CSIPHY4, 3264x2448 RAW10, chip_id=0x08a8)",
                "smmu_sid": "0x1c00",
                "samsung_6f12_no_auto_inc": True,
                "reverse_order_power_rollback": True,
                "active_dma_drain_guard": True,
                "zero_mmio_ldo_writes": True,
                "shared_bus_source_untouched": True,
                "runtime_probes": ["ELDEN_CAMERA_CCI_RDI"],
            },
            "AG-26_guardrails": {
                "files_scanned": gr_data["files_scanned"],
                "finding_count": gr_data["finding_count"],
            },
        },
        "rebuilt_scalar_objects": {
            "EldenRtc/Native.o": new_rtc_sha,
            "EldenRtc/Native.old.o": old_rtc_sha,
            "native.macho": w36b_native_sha,
            "entry_kernel.macho": w36b_entry_sha,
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
