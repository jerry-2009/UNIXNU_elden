#!/usr/bin/env python3
"""Wave 28i (True Auto-Rotate + Non-Blocking Tear-Wait + BT LE HCI/SMP & KeyStore Probe)
on top of Wave 28h (731a731):
Strictly default-silent hardware baseline (audio_out=0, has_limits=0 max_gain=0/0,
/product/haptics absent, efcc=0 writes=0, charger SET=0, write_back_pmic=0,
zero GPT changes, J317/iPad8,1 ADT + /product/supports-lotx=<01 00 00 00>,
TouchSource.py::route()-derived EldenNvtDmaRoute.o preserved, UEFI FD 22f6d1dd...
untouched, 0 FP/SIMD, 0 new __DATA,__mod_init_func, Prelink 30/30):

  1. True Auto-Rotate 3-in-1 (libEldenMotion.a):
     - mot_SensorPageNativeHid.o: native IOHIDEvent accel/gyro dispatch
       (0xff00/0x03 & 0xff00/0x09) + IOHIDEventDriver::setProperties ReportInterval
       demand hook with rate-fallback clamp
     - mot_SensorPageHid.o: face-up gravity threshold raised 0.72 -> 0.85
       (|z| >= ~0.922 g so ~27 deg handheld tilt classifies as Portrait)
     - mot_SscCodec.o: retain top-4 largest sensor ranges (restoring +/-2000 dps)
  2. BT Stylus Pairing Boundary Probe (libEldenBluetooth.a + libNativeLegacyDisplay.late.a):
     - BtBridge.o (+ ABI-matched NativeHost.o for expanded PbBridgeNotes=64 &
       le_trace_logged): rate-limited LE HCI/SMP/Enc/Disc trace (cap 128)
     - EldenKeyEventsGlue.o (derived from drivers/EldenKeyStore/SourcePatch.py):
       dedicated errCalls counter (cap 64) logging any non-zero AKS return as
       ELDEN_KEY_ERR even after initial 48 boot calls
  3. Display ELDEN_TEAR_WAIT Non-Blocking Timer (libNativeLegacyDisplay.late.a):
     - NativeLegacyDisplay.late.o (+ EldenMdpLineWaiter.h): IOTimerEventSource
       tearTimer deferral + <=750 us bounded micro-spin (eliminating 4 ms
       synchronous IOWorkLoop busy-wait spikes; elden-tear-wait=2 legacy fallback)
"""
from pathlib import Path
import gzip, hashlib, importlib.util, json, os, re, shutil, struct, subprocess, sys

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
OBJCOPY = LLVM_BIN / "llvm-objcopy"
OBJDUMP = LLVM_BIN / "llvm-objdump"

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
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave15_early_wdt import (
    TRIM_FLAGS, verify_earlywdt_uefi_fd,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave19_earlywdt_handoff import (
    UEFI_EARLYWDT_FD, EXPECTED_UEFI_EARLYWDT_SHA,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave20_p2_wireless import (
    verify_dts_wireless_nodes, verify_wave19_shutdown_bindfs,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave21_p2_rotate import (
    compile_cxx_cc1,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave24c_kbd_bt import (
    NEW_CONSUMER_DESC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave25c1_motion import (
    STAGE7_8G_WORK,
    verify_scalar_no_init,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave25c4b_autorotate import (
    EXPECTED_NEW_LC_CDHASH as STRIPPED_LC_CDHASH,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave25c4i_autorotate import (
    EXPECTED_ORIG_LC_CDHASH,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave27 import (
    PR84_ARTIFACTS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BUILTIN_BOOT_ARG_KEYS,
    MANDATORY_CMDLINE_TOKENS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28g_battery_health_ui import (
    inject_product_supports_lotx_adt,
    verify_product_supports_lotx_adt,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28h_p0_ux_fixes import (
    WORK as WAVE28H_WORK,
    OUT_WIN as WAVE28H_OUT_WIN,
    IMG_NAME as WAVE28H_IMG_NAME,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28i-autorotate-tearwait-btprobe")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28i-autorotate-tearwait-btprobe-20261204"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28i-autorotate-tearwait-btprobe.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28i-autorotate-tearwait-btprobe.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28i (AutoRotate+TearWait+BtProbe)"

BT_SOURCES_MAP = {
    "BtBridge.h": WORKTREE / "profiles/current-build/sources/762c5dd0335f2c06/BtBridge.h",
    "BtBridge.c": WORKTREE / "profiles/current-build/sources/7fddbf007f66d105/BtBridge.c",
    "BtH4.h": WORKTREE / "profiles/current-build/sources/8dd4df801f1bfc98/BtH4.h",
    "BtIbs.h": WORKTREE / "profiles/current-build/sources/d5c3ed51e7619bb3/BtIbs.h",
    "BtStandIn.h": WORKTREE / "profiles/current-build/sources/85f8f9410338ea88/BtStandIn.h",
    "BtTlv.h": WORKTREE / "profiles/current-build/sources/d3db2b4c15eb84b2/BtTlv.h",
    "BtUtil.h": WORKTREE / "profiles/current-build/sources/f09b46610d210b1f/BtUtil.h",
}


def load_py_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def assert_zero_fp_simd_obj(obj: Path, label: str):
    asm = subprocess.check_output([str(OBJDUMP), "-dr", str(obj)], text=True)
    m = re.search(r"^\s*[0-9a-f]+:\s+[0-9a-f]{8}\s+.*\b[qvdshb]\d+(?:\b|\.)", asm, re.M)
    assert not m, f"FP/SIMD register found in {label}: {m.group(0)}"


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
    uefi_fd_sha = sha_file(UEFI_EARLYWDT_FD)
    assert uefi_fd_sha == EXPECTED_UEFI_EARLYWDT_SHA
    uefi_fd_verify = verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified untouched Layer 1 UEFI FD: {UEFI_EARLYWDT_FD.name} ({uefi_fd_sha[:16]}...)")

    # ------------------------------------------------------------------
    # 2. Run ALL host unit tests (including test_sensor_page_hid!)
    #    + AG-26 full drivers/ guardrails scan (0 findings)
    # ------------------------------------------------------------------
    motion_dir = WORKTREE / "drivers/EldenMotion"
    pmic_dir = WORKTREE / "drivers/EldenPmicGlink"
    appleid_dir = WORKTREE / "drivers/EldenAppleIdCompat"
    haptics_dir = WORKTREE / "drivers/EldenHaptics"
    xnu_patch_dir = WORKTREE / "patches/xnu"
    pen_dir = WORKTREE / "drivers/EldenPen"
    pcie_dir = WORKTREE / "drivers/EldenPcie"
    fb_dir = WORKTREE / "drivers/EldenFramebuffer"

    # 2a. Wave 28i test_sensor_page_hid (includes 0.85 face-up handheld tilt test)
    t_sph = OUT / "test_sensor_page_hid"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(motion_dir),
        str(motion_dir / "SensorPageHid.c"),
        str(motion_dir / "test_sensor_page_hid.c"),
        "-o", str(t_sph),
    ], "host-sensor-page-hid-compile", OUT)
    sph_out = run([str(t_sph)], "host-sensor-page-hid-run", OUT)
    assert "test_orientation_classifier" in sph_out and "[PASS]" in sph_out
    print(f"[OK] test_sensor_page_hid PASSED ({len(sph_out.strip().splitlines())} checks)")

    # 2b. Wave 31a display pacing host test
    t_pacing = OUT / "test_display_pacing_wave31a"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(fb_dir),
        str(fb_dir / "EldenDisplay165HzPacing.c"),
        str(fb_dir / "EldenPeriodEstimator.c"),
        str(fb_dir / "EldenDisplayFlipFsm.c"),
        str(fb_dir / "TestDisplayPacingWave31a.c"),
        "-o", str(t_pacing),
    ], "host-display-pacing-compile", OUT)
    pacing_out = run([str(t_pacing)], "host-display-pacing-run", OUT)
    assert "PASS" in pacing_out.upper()

    # 2c. Wave 28h EldenPen & EldenPcie host tests
    t_pen = OUT / "test_pen_hid"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-misleading-indentation",
        "-I", str(pen_dir),
        str(pen_dir / "HidReport.c"),
        str(pen_dir / "TestHid.c"),
        "-o", str(t_pen),
    ], "host-pen-hid-compile", OUT)
    pen_out = run([str(t_pen)], "host-pen-hid-run", OUT)
    assert "PASS:" in pen_out

    t_root = OUT / "test_pcie_root"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-misleading-indentation",
        "-I", str(pcie_dir),
        str(pcie_dir / "Phy.c"),
        str(pcie_dir / "TestRoot.c"),
        "-o", str(t_root),
    ], "host-pcie-root-compile", OUT)
    root_test_out = run([str(t_root)], "host-pcie-root-run", OUT)
    assert "PASS" in root_test_out.upper()

    # 2d. Inherited core host unit tests
    host_suites = [
        "test_sensor_page_hid",
        "test_display_pacing_wave31a",
        "test_pen_hid",
        "test_pcie_root",
    ]
    for name, cflags, srcs, inc_dir, needle in [
        ("charge_read", ["-Wno-misleading-indentation"], ["ChargeRead.c", "TestChargeRead.c"], pmic_dir, "PASS"),
        ("charge_poll", ["-Wno-misleading-indentation"], ["ChargeRead.c", "ChargePoll.c", "TestChargePoll.c"], pmic_dir, "PASS"),
        ("battery_snapshot", ["-Wno-misleading-indentation"], ["BatterySnapshot.c", "TestBatterySnapshot.c"], pmic_dir, "PASS"),
        ("battery_gate", ["-Wno-misleading-indentation"], ["BatterySnapshot.c", "TestBatteryGate.c"], pmic_dir, "PASS"),
        ("charger_efcc", [], ["EldenChargerEfccFsm.c", "TestChargerEfccFsm.c"], pmic_dir, "ALL WAVE 28E-1"),
        ("ag5_appleid", [], ["EldenCompatInject.c", "EldenAksCompat.c", "TestEldenAppleIdCompat.c"], appleid_dir, "68 CHECKS PASSED"),
        ("ag2_haptics", ["-lm"], ["EldenHapticsSafetyGate.c", "TestEldenHapticsSafetyGate.c"], haptics_dir, "0 FAILURES"),
        ("ag24_vfs_bulk", [], ["EldenVfsBulkEpoch.c", "TestEldenVfsBulkEpoch.c"], xnu_patch_dir, "PASS"),
    ]:
        tbin = OUT / f"test_{name}"
        extra_libs = [f for f in cflags if f.startswith("-l")]
        comp_flags = [f for f in cflags if not f.startswith("-l")]
        run([
            "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", *comp_flags,
            "-I", str(inc_dir),
            *[str(inc_dir / s) for s in srcs],
            *extra_libs,
            "-o", str(tbin),
        ], f"host-{name}-compile", OUT)
        tout = run([str(tbin)], f"host-{name}-run", OUT)
        assert needle in tout.upper(), f"Host test {name} failed: {tout}"
        host_suites.append(f"test_{name}")
    print(f"[OK] All {len(host_suites)} host unit test suites PASSED")

    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    gr_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert gr_data["finding_count"] == 0, f"Expected 0 guardrails findings, got {gr_data['finding_count']}"
    print(f"[OK] AG-26 guardrails PASSED ({gr_data['files_scanned']} driver files, 0 findings)")

    # ------------------------------------------------------------------
    # Load Wave 28h link-command.json (inheriting all Wave 28h objects!)
    # ------------------------------------------------------------------
    w28h_lcmd = json.loads((WAVE28H_WORK / "kernel/link-command.json").read_text())
    mot_arg = next(s for s in w28h_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenMotion.a"))
    bt_arg = next(s for s in w28h_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenBluetooth.a"))
    disp_arg = next(s for s in w28h_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    old_mot_ar = Path(mot_arg.split(",", 2)[2])
    old_bt_ar = Path(bt_arg.split(",", 2)[2])
    old_disp_ar = Path(disp_arg.split(",", 2)[2])

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    disp_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/units/working/EldenDisplayGlue")
    if not disp_cwd.exists():
        disp_cwd = OUT

    # ------------------------------------------------------------------
    # 3. Auto-Rotate 3-in-1: Rebuild mot_SensorPageHid.o,
    #    mot_SensorPageNativeHid.o, mot_SscCodec.o inside libEldenMotion.a
    # ------------------------------------------------------------------
    gen_dir = STAGE7_8G_WORK / "kernel/gen"
    hid_abi_dir = WORKTREE / "profiles/v91/native-build/extra/47901aa7a085"
    assert (hid_abi_dir / "OriginalHidDeviceABI.h").is_file()

    # 3a. mot_SensorPageHid.o (face-up threshold 0.85)
    old_sph_obj = OUT / "mot_SensorPageHid.old.o"
    old_sph_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_mot_ar), "mot_SensorPageHid.o"]))
    new_sph_obj = OUT / "mot_SensorPageHid.o"
    run([
        CLANG, "--target=arm64-apple-ios17.0", "-O2", "-ffreestanding", "-fno-builtin",
        "-mgeneral-regs-only", "-c",
        "-I", str(motion_dir),
        str(motion_dir / "SensorPageHid.c"), "-o", str(new_sph_obj),
    ], "mot-SensorPageHid-compile", OUT, env=env)
    verify_scalar_no_init(new_sph_obj, OUT, "mot_SensorPageHid.o")
    assert_zero_fp_simd_obj(new_sph_obj, "mot_SensorPageHid.o")
    check_zero_fp_simd_diff(old_sph_obj, new_sph_obj, "mot_SensorPageHid.o")
    new_sph_sha = sha_file(new_sph_obj)
    assert new_sph_sha != sha_file(old_sph_obj), "mot_SensorPageHid.o did not change!"

    # 3b. mot_SensorPageNativeHid.o (native IOHIDEvent dispatch + ReportInterval hook)
    old_snh_obj = OUT / "mot_SensorPageNativeHid.old.o"
    old_snh_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_mot_ar), "mot_SensorPageNativeHid.o"]))
    raw_snh_obj = OUT / "mot_SensorPageNativeHid.raw.o"
    new_snh_obj = OUT / "mot_SensorPageNativeHid.o"
    hid_inc = [hid_abi_dir, motion_dir, gen_dir, gen_dir / "motion"]
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeHidInput.cpp",
        motion_dir / "SensorPageNativeHid.cpp", raw_snh_obj,
        hid_inc, OUT, "mot-SensorPageNativeHid",
    )
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_SensorPageNativeHid.cpp",
        raw_snh_obj, new_snh_obj,
    ], "mot-SensorPageNativeHid-late", OUT)
    verify_scalar_no_init(new_snh_obj, OUT, "mot_SensorPageNativeHid.o")
    assert_zero_fp_simd_obj(new_snh_obj, "mot_SensorPageNativeHid.o")
    check_zero_fp_simd_diff(old_snh_obj, new_snh_obj, "mot_SensorPageNativeHid.o")
    new_snh_raw = new_snh_obj.read_bytes()
    for marker in (
        b"ELDEN_MOTION_HID interval-catch kind=%u(%s) hz=%u",
        b"ELDEN_MOTION_HID interval kind=%u(%s) us=%llu hz=%u->%u",
        b"accel=0xff00/0x03 gyro=0xff00/0x09 orient=0x20/0x8a",
    ):
        assert marker in new_snh_raw, f"Missing marker {marker!r} in mot_SensorPageNativeHid.o"
    new_snh_sha = sha_file(new_snh_obj)
    assert new_snh_sha != sha_file(old_snh_obj), "mot_SensorPageNativeHid.o did not change!"

    # 3c. mot_SscCodec.o (keep top-4 largest ranges -> +/-2000 dps restored)
    ssc_mod = load_py_module("elden_motion_ssc_source", motion_dir / "SscSource.py")
    ssc_files, _ = ssc_mod.derive()
    ssc_gen_dir = OUT / "ssc_gen"
    ssc_gen_dir.mkdir()
    for fname, text in ssc_files.items():
        (ssc_gen_dir / fname).write_text(text, encoding="utf-8")
    old_sc_obj = OUT / "mot_SscCodec.old.o"
    old_sc_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_mot_ar), "mot_SscCodec.o"]))
    new_sc_obj = OUT / "mot_SscCodec.o"
    run([
        CLANG, "--target=arm64-apple-ios17.0", "-O2", "-ffreestanding", "-fno-builtin",
        "-mgeneral-regs-only", "-c",
        "-I", str(motion_dir),
        "-I", str(ssc_gen_dir),
        str(motion_dir / "SscCodec.c"), "-o", str(new_sc_obj),
    ], "mot-SscCodec-compile", OUT, env=env)
    verify_scalar_no_init(new_sc_obj, OUT, "mot_SscCodec.o")
    assert_zero_fp_simd_obj(new_sc_obj, "mot_SscCodec.o")
    check_zero_fp_simd_diff(old_sc_obj, new_sc_obj, "mot_SscCodec.o")
    new_sc_sha = sha_file(new_sc_obj)
    assert new_sc_sha != sha_file(old_sc_obj), "mot_SscCodec.o did not change!"

    mot_ar_dir = OUT / "motion_ar"
    mot_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_mot_ar)], "mot-extract", OUT, cwd=mot_ar_dir)
    shutil.copy2(new_sph_obj, mot_ar_dir / "mot_SensorPageHid.o")
    shutil.copy2(new_snh_obj, mot_ar_dir / "mot_SensorPageNativeHid.o")
    shutil.copy2(new_sc_obj, mot_ar_dir / "mot_SscCodec.o")
    mot_members = sorted(p.name for p in mot_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_mot_ar = mot_ar_dir / "libEldenMotion.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_mot_ar, *mot_members], "mot-ar", OUT, cwd=mot_ar_dir)
    print(
        f"[OK] libEldenMotion.a rebuilt (0 FP/SIMD, 0 mod_init): "
        f"SensorPageHid={new_sph_sha[:12]} SensorPageNativeHid={new_snh_sha[:12]} SscCodec={new_sc_sha[:12]}"
    )

    # ------------------------------------------------------------------
    # 4. BT LE HCI/SMP Probe: Rebuild BtBridge.o AND ABI-matched NativeHost.o
    #    inside libEldenBluetooth.a (PbBridge grew +388B due to PbBridgeNotes=64
    #    and le_trace_logged; NativeHost embeds PbBridge by value!)
    # ------------------------------------------------------------------
    bt_inc_dir = OUT / "bt_inc"
    bt_inc_dir.mkdir()
    for fname, srcp in BT_SOURCES_MAP.items():
        assert srcp.is_file(), f"Missing BT source {srcp}"
        shutil.copy2(srcp, bt_inc_dir / fname)

    bt_driver_dir = WORKTREE / "drivers/EldenBluetooth"
    sys.path.insert(0, str(bt_driver_dir))
    import DiscoverySource as bt_disc_src

    # Apply NativeInitSource + DiscoverySource transforms on top of Wave 28i BtBridge.c
    btb_text = (bt_inc_dir / "BtBridge.c").read_text(encoding="utf-8")
    old_ready = "    if (!status && f[1] == PbEvtCommandComplete && opcode == PbOpErroneousData) stack_ready(b, now);"
    assert btb_text.count(old_ready) == 1, "Readiness heuristic anchor missing in BtBridge.c"
    btb_text = btb_text.replace(old_ready, "    /* Native init completion now decides ready; optional0c5b may be absent. */", 1)
    disc_inc = (bt_driver_dir / "Discovery.inc").read_text(encoding="utf-8")
    anchor_ru = "static uint32_t ring_used"
    assert btb_text.count(anchor_ru) == 1
    btb_text = btb_text.replace(anchor_ru, disc_inc + "\n" + anchor_ru, 1)
    anchor_io = "    b->io = io;"
    assert btb_text.count(anchor_io) == 1
    btb_text = btb_text.replace(anchor_io, anchor_io + "\n    discovery_init(b);", 1)
    anchor_up = "        else b->frames_up++;"
    assert btb_text.count(anchor_up) == 1
    btb_text = btb_text.replace(anchor_up, "        else {b->frames_up++;discovery_up(b,b->scratch,bytes);}", 1)
    anchor_tx = "    if (opcode == PbOpHostCompleted) return;"
    assert btb_text.count(anchor_tx) == 1
    btb_text = btb_text.replace(anchor_tx, "    discovery_tx(b,opcode);\n" + anchor_tx, 1)
    derived_btb_c = OUT / "BtBridge.derived.c"
    derived_btb_c.write_text(btb_text, encoding="utf-8")

    old_btb_obj = OUT / "BtBridge.old.o"
    old_btb_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), "BtBridge.o"]))
    new_btb_obj = OUT / "BtBridge.o"
    run([
        CLANG, "--target=arm64-apple-ios17.0", "-std=c11", "-O2",
        "-Wall", "-Wextra", "-Werror",
        "-ffreestanding", "-fno-builtin", "-fno-stack-protector", "-mgeneral-regs-only",
        "-I", str(bt_inc_dir),
        "-c", str(derived_btb_c), "-o", str(new_btb_obj),
    ], "bt-bridge-compile", OUT, env=env)
    verify_scalar_no_init(new_btb_obj, OUT, "BtBridge.o")
    assert_zero_fp_simd_obj(new_btb_obj, "BtBridge.o")
    check_zero_fp_simd_diff(old_btb_obj, new_btb_obj, "BtBridge.o")
    btb_raw = new_btb_obj.read_bytes()
    for marker in (b"[bt-le] smp_tx", b"[bt-le] smp_rx"):
        assert marker in btb_raw, f"Missing marker {marker!r} in BtBridge.o"
    btb_nm = subprocess.check_output([str(LLVM_NM), "-g", "--defined-only", str(new_btb_obj)], text=True)
    assert "_elden_bt_discovery_read" in btb_nm, "Missing _elden_bt_discovery_read in BtBridge.o"
    new_btb_sha = sha_file(new_btb_obj)
    assert new_btb_sha != sha_file(old_btb_obj), "BtBridge.o did not change!"

    derived_bth_cpp = OUT / "NativeHost.derived.cpp"
    derived_bth_cpp.write_bytes(bt_disc_src.host())
    old_bth_obj = OUT / "NativeHost.old.o"
    old_bth_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_bt_ar), "NativeHost.o"]))
    new_bth_obj = OUT / "NativeHost.o"
    bsd_after = [Path("/root/xnu-tree/bsd"), Path("/root/xnu-tree/iokit"), Path("/root/xnu-tree/libkern")]
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeUfs.cpp",
        derived_bth_cpp, new_bth_obj,
        [bt_driver_dir, bt_inc_dir], OUT, "bt-native-host",
        after_includes=bsd_after,
    )
    verify_scalar_no_init(new_bth_obj, OUT, "NativeHost.o")
    assert_zero_fp_simd_obj(new_bth_obj, "NativeHost.o")
    check_zero_fp_simd_diff(old_bth_obj, new_bth_obj, "NativeHost.o")
    bth_nm = subprocess.check_output([str(LLVM_NM), "-g", "--defined-only", str(new_bth_obj)], text=True)
    assert "_elden_bt_native_init_result" in bth_nm, "Missing _elden_bt_native_init_result in NativeHost.o"
    new_bth_sha = sha_file(new_bth_obj)

    bt_ar_dir = OUT / "bt_ar"
    bt_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_bt_ar)], "bt-extract", OUT, cwd=bt_ar_dir)
    shutil.copy2(new_btb_obj, bt_ar_dir / "BtBridge.o")
    shutil.copy2(new_bth_obj, bt_ar_dir / "NativeHost.o")
    bt_members = sorted(p.name for p in bt_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bt_ar = bt_ar_dir / "libEldenBluetooth.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_bt_ar, *bt_members], "bt-ar", OUT, cwd=bt_ar_dir)
    print(
        f"[OK] libEldenBluetooth.a rebuilt (0 FP/SIMD, 0 mod_init, PbBridge ABI synced): "
        f"BtBridge={new_btb_sha[:12]} NativeHost={new_bth_sha[:12]}"
    )

    # ------------------------------------------------------------------
    # 5. Rebuild EldenKeyEventsGlue.o + NativeLegacyDisplay.late.o inside
    #    libNativeLegacyDisplay.late.a (preserving Wave 28h NativeHidInput.late.o,
    #    EldenHidGlue.o, and TouchSource.py::route()-derived EldenNvtDmaRoute.o!)
    # ------------------------------------------------------------------
    # 5a. EldenKeyEventsGlue.o from drivers/EldenKeyStore/SourcePatch.py::glue()
    ks_mod = load_py_module("elden_keystore_patch", WORKTREE / "drivers/EldenKeyStore/SourcePatch.py")
    ks_glue_bytes = ks_mod.glue()
    assert b"ELDEN_KEY_ERR err=%u call=%u selector=%u result=%x" in ks_glue_bytes
    new_ks_src = OUT / "EldenKeyEventsGlue.cpp"
    new_ks_src.write_bytes(ks_glue_bytes)

    old_ks_obj = OUT / "EldenKeyEventsGlue.old.o"
    old_ks_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenKeyEventsGlue.o"]))
    ks_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/EldenKeyEventsGlue.cpp"))
    kscmd = list(res[str(ks_idx)]["command"])
    if "-ivfsoverlay" in kscmd:
        ksvi = kscmd.index("-ivfsoverlay") + 1
        ksov = json.loads(Path(kscmd[ksvi]).read_text())
        ksov["fallthrough"] = True
        ksov_p = OUT / "EldenKeyEventsGlue.overlay.json"
        ksov_p.write_text(json.dumps(ksov))
        kscmd[ksvi] = str(ksov_p)
    old_kssrc = next(x for x in kscmd if x.endswith("/EldenKeyEventsGlue.cpp"))
    kscmd[kscmd.index(old_kssrc)] = str(new_ks_src)
    new_ks_obj = OUT / "EldenKeyEventsGlue.o"
    kscmd[kscmd.index("-o") + 1] = str(new_ks_obj)
    ins_ks = kscmd.index("-cc1") + 1
    kscmd = kscmd[:ins_ks] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + kscmd[ins_ks:]
    run(kscmd, "keystore-glue-compile", OUT, cwd=disp_cwd, env=env)
    verify_scalar_no_init(new_ks_obj, OUT, "EldenKeyEventsGlue.o")
    assert_zero_fp_simd_obj(new_ks_obj, "EldenKeyEventsGlue.o")
    check_zero_fp_simd_diff(old_ks_obj, new_ks_obj, "EldenKeyEventsGlue.o")
    assert b"ELDEN_KEY_ERR err=%u call=%u selector=%u result=%x" in new_ks_obj.read_bytes()
    new_ks_sha = sha_file(new_ks_obj)
    assert new_ks_sha != sha_file(old_ks_obj), "EldenKeyEventsGlue.o did not change!"

    # 5b. NativeLegacyDisplay.late.o (non-blocking tearTimer + <=750 us micro-spin)
    disp_src = WORKTREE / "profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp"
    assert disp_src.is_file()
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    disp_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/NativeLegacyDisplay.cpp"))
    dcmd = list(res[str(disp_idx)]["command"])
    if "-ivfsoverlay" in dcmd:
        dvi = dcmd.index("-ivfsoverlay") + 1
        dov = json.loads(Path(dcmd[dvi]).read_text())
        dov["fallthrough"] = True
        dov_p = OUT / "NativeLegacyDisplay.overlay.json"
        dov_p.write_text(json.dumps(dov))
        dcmd[dvi] = str(dov_p)
    old_dsrc = next(x for x in dcmd if x.endswith("/NativeLegacyDisplay.cpp"))
    dcmd[dcmd.index(old_dsrc)] = str(disp_src)
    raw_disp_obj = OUT / "NativeLegacyDisplay.o"
    new_disp_obj = OUT / "NativeLegacyDisplay.late.o"
    dcmd[dcmd.index("-o") + 1] = str(raw_disp_obj)
    ins_d = dcmd.index("-cc1") + 1
    dcmd = dcmd[:ins_d] + [
        "-I", str(WORKTREE / "profiles/v104-display-cache/sources"),
        "-I", str(WORKTREE / "profiles/v95-fbwc-pairs/sources"),
        "-I", str(fb_dir),
        "-idirafter", "/root/xnu-tree/iokit",
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
    ] + dcmd[ins_d:]
    run(dcmd, "display-native-compile", OUT, cwd=disp_cwd, env=env)
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        raw_disp_obj, new_disp_obj,
    ], "display-native-late", OUT)
    verify_scalar_no_init(new_disp_obj, OUT, "NativeLegacyDisplay.late.o")
    assert_zero_fp_simd_obj(new_disp_obj, "NativeLegacyDisplay.late.o")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    new_disp_raw = new_disp_obj.read_bytes()
    for m in (
        b"ELDEN_TEAR_WAIT defer count=%llu line=%u sleep_us=%u max_us=%u timeouts=%llu",
        b"ELDEN_TEAR_WAIT deferred stall tripped line=%u ticks=%llu -> permanently bypassed",
        b"ELDEN_DISPLAY_PACING init hz=%u",
    ):
        assert m in new_disp_raw, f"Missing marker {m!r} in NativeLegacyDisplay.late.o"
    new_disp_sha = sha_file(new_disp_obj)
    assert new_disp_sha != sha_file(old_disp_obj), "NativeLegacyDisplay.late.o did not change!"

    # 5c. Repack libNativeLegacyDisplay.late.a & verify EldenNvtDmaRoute.o intact
    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_ks_obj, disp_ar_dir / "EldenKeyEventsGlue.o")
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    dma_obj_check = disp_ar_dir / "EldenNvtDmaRoute.o"
    assert dma_obj_check.is_file(), "ANTI-REGRESSION: EldenNvtDmaRoute.o missing!"
    dma_nm = subprocess.check_output([str(LLVM_NM), str(dma_obj_check)], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar", OUT, cwd=disp_ar_dir)
    print(
        f"[OK] libNativeLegacyDisplay.late.a rebuilt (0 FP/SIMD, 0 mod_init, EldenNvtDmaRoute.o intact): "
        f"EldenKeyEventsGlue={new_ks_sha[:12]} NativeLegacyDisplay={new_disp_sha[:12]}"
    )

    # ------------------------------------------------------------------
    # 6. Link native.macho, verify 0 FP/SIMD & 0 new __mod_init_func vs Wave 28h,
    #    Prelink 30/30, and entry transform
    # ------------------------------------------------------------------
    lcmd = [
        f"-Wl,-force_load,{new_mot_ar}" if s == mot_arg else
        f"-Wl,-force_load,{new_bt_ar}" if s == bt_arg else
        f"-Wl,-force_load,{new_disp_ar}" if s == disp_arg else s
        for s in w28h_lcmd
    ]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    w28h_native = WAVE28H_WORK / "kernel/native.macho"
    def mod_init_size(macho_path: Path) -> int:
        sh = subprocess.check_output([str(OBJDUMP), "--section-headers", str(macho_path)], text=True)
        m = re.search(r"__mod_init_func\s+([0-9a-fA-F]+)", sh)
        return int(m.group(1), 16) if m else 0
    w28i_mi_sz = mod_init_size(OUT / "native.macho")
    w28h_mi_sz = mod_init_size(w28h_native)
    assert w28i_mi_sz == w28h_mi_sz, f"__DATA,__mod_init_func size changed: {w28h_mi_sz} -> {w28i_mi_sz}"

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        # Wave 28i markers
        b"ELDEN_MOTION_HID interval-catch kind=%u(%s) hz=%u",
        b"ELDEN_MOTION_HID interval kind=%u(%s) us=%llu hz=%u->%u",
        b"accel=0xff00/0x03 gyro=0xff00/0x09 orient=0x20/0x8a",
        b"[bt-le] smp_tx",
        b"[bt-le] smp_rx",
        b"ELDEN_KEY_ERR err=%u call=%u selector=%u result=%x",
        b"ELDEN_TEAR_WAIT defer count=%llu line=%u sleep_us=%u max_us=%u timeouts=%llu",
        # Inherited Wave 28h / 28g / 28f / 36d-Prep markers
        NEW_CONSUMER_DESC,
        b"/usr/share/zoneinfo.default",
        b"ELDEN_BOOT timezone=Asia/Hong_Kong ok=%d err=%d zi_err=%d def_ok=%d",
        b"ELDEN_HID button-built-in=%u driver=%u",
        b"ELDEN_BUTTON_PERSONALITY",
        b"ELDEN_BATTERY_HEALTH_RO",
        b"ELDEN_HAPTICS_SAFETY_GATE ok=%u has_limits=%u max_gain=%u/%u attended_unlock=%u starts=0/0 hw_writes=0",
        b"ELDEN_VFS_BULK_EPOCH ok=%u selftest=%u epoch=%u sentinel_ino=%llu",
        b"ELDEN_W30E_OVERLAY name=wallpaper_any stage=%d error=%d bytes=%lu",
        b"<key>com.apple.liveactivitiesd</key><true/>",
        bytes.fromhex(PR84_ARTIFACTS["adrenoprobed"]["cdhash"]),
    ):
        assert marker in native_bytes, f"Missing marker {marker!r} in native.macho"
    w28i_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified (0 new mod_init): {w28i_native_sha}")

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
    w28i_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {w28i_entry_sha}")

    # ------------------------------------------------------------------
    # 7. Reuse Wave 28h ADT (/product/supports-lotx=<01 00 00 00>,
    #    /product/haptics absent), TrustCache & GPUAddon; package FAT16 + AVB
    # ------------------------------------------------------------------
    w28h_img = WAVE28H_OUT_WIN / WAVE28H_IMG_NAME
    w28h_raw = w28h_img.read_bytes()
    w28h_ksz = struct.unpack_from("<I", w28h_raw, 8)[0]
    w28h_decomp = gzip.decompress(w28h_raw[4096:4096 + w28h_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28h_fat = Fat(w28h_decomp[len(shim) + len(uefi_bytes):])
    patched_adt_bytes = w28h_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w28h_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w28h_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert bytes.fromhex(EXPECTED_ORIG_LC_CDHASH) in trust_bytes
    assert bytes.fromhex(STRIPPED_LC_CDHASH) not in trust_bytes

    adt_meta = verify_product_supports_lotx_adt(patched_adt_bytes, patched_adt_bytes, "pre-package Wave 28i ADT")
    print(f"[OK] Preserved Wave 28g/28h ADT /product/supports-lotx={adt_meta['hex_value']} (haptics_absent=True)")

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
    assert "elden-audio-attended=1" not in new_args.split()

    template = (
        base_template
        .replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)
        .replace(f'title = "{old_title}"', f'title = "{TITLE}"', 1)
    )
    identity = (
        ek_bytes + template.encode() + patched_adt_bytes
        + hashlib.sha256(trust_bytes).digest() + hashlib.sha256(gpuaddon_bytes).digest()
    )
    for p in (UEFI_EARLYWDT_FD, loader_path, data_path):
        identity += bytes.fromhex(sha_file(p))
    session = hashlib.sha256(identity).hexdigest()[:16]
    menu = template.replace("@SESSION@", session)

    fat_files = {
        "EFI/UniXNU/EldenPayloadLoader.efi": loader_path.read_bytes(),
        "EFI/UniXNU/unixnu.toml": menu.encode("utf-8"),
        "EFI/UniXNU/Payloads/kernel.macho": ek_bytes,
        "EFI/UniXNU/Payloads/data.packed": data_path.read_bytes(),
        "EFI/UniXNU/Payloads/kernel.macho.trustcache": trust_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.adt": patched_adt_bytes,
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

    # 8. Full read-back verification of final AVB-signed image
    rb_raw = out_img.read_bytes()
    rb_ksz = struct.unpack_from("<I", rb_raw, 8)[0]
    rb_decomp = gzip.decompress(rb_raw[4096:4096 + rb_ksz])
    assert rb_decomp[:len(shim)] == shim
    assert rb_decomp[len(shim):len(shim) + len(uefi_bytes)] == uefi_bytes
    rb_fat = Fat(rb_decomp[len(shim) + len(uefi_bytes):])
    assert rb_fat.read("EFI/UniXNU/Payloads/kernel.macho") == ek_bytes
    rb_adt = rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    assert rb_adt == patched_adt_bytes
    rb_adt_meta = verify_product_supports_lotx_adt(rb_adt, patched_adt_bytes, "final AVB-signed image read-back ADT")
    print("[OK] Final AVB-signed image read-back hard assertions PASSED")

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "wave": "wave28i-autorotate-tearwait-btprobe",
        "baseline_commit": "731a731",
        "wave28i_changes": {
            "autorotate_3in1": {
                "files": [
                    "drivers/EldenMotion/SensorPageNativeHid.cpp",
                    "drivers/EldenMotion/SensorPageHid.c",
                    "drivers/EldenMotion/test_sensor_page_hid.c",
                    "drivers/EldenMotion/SscCodec.c",
                ],
                "face_up_threshold": 0.85,
                "top_k_ranges_retained": 4,
                "native_iohid_event_dispatch": True,
                "report_interval_hook": True,
            },
            "bt_le_hci_smp_keystore_probe": {
                "files": [
                    "profiles/current-build/sources/762c5dd0335f2c06/BtBridge.h",
                    "profiles/current-build/sources/7fddbf007f66d105/BtBridge.c",
                    "drivers/EldenKeyStore/SourcePatch.py",
                ],
                "pb_bridge_notes": 64,
                "le_trace_cap": 128,
                "native_host_rebuilt_for_pb_bridge_abi": True,
                "aks_err_calls_cap": 64,
            },
            "display_tearwait_nonblocking_timer": {
                "files": [
                    "profiles/v104-display-cache/sources/EldenMdpLineWaiter.h",
                    "profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp",
                ],
                "short_spin_max_us": 750,
                "defer_lead_us": 350,
                "max_defer_ms": 8,
                "legacy_sync_fallback_boot_arg": "elden-tear-wait=2",
            },
        },
        "rebuilt_scalar_objects": {
            "mot_SensorPageHid.o": new_sph_sha,
            "mot_SensorPageNativeHid.o": new_snh_sha,
            "mot_SscCodec.o": new_sc_sha,
            "BtBridge.o": new_btb_sha,
            "NativeHost.o": new_bth_sha,
            "EldenKeyEventsGlue.o": new_ks_sha,
            "NativeLegacyDisplay.late.o": new_disp_sha,
            "native.macho": w28i_native_sha,
            "entry_kernel.macho": w28i_entry_sha,
            "zero_fp_simd_regression": True,
            "zero_new_mod_init_func": True,
            "derived_touch_dma_route_preserved": True,
            "original_regions_preserved": cnt,
        },
        "host_unit_tests": {
            "suites_passed": len(host_suites),
            "suites": host_suites,
        },
        "adt_supports_lotx": rb_adt_meta,
        "AG-26_guardrails": {
            "files_scanned": gr_data["files_scanned"],
            "finding_count": gr_data["finding_count"],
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
        "efcc": 0,
        "charger_set": 0,
        "writes": 0,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(
        f"[PASS] {IMG_NAME}: sha256={checked.sha256} session={session} "
        f"boot_args={boot_args_bytes}B guardrails_findings=0 host_tests={len(host_suites)}/12"
    )


if __name__ == "__main__":
    main()
