#!/usr/bin/env python3
"""Wave 28f (Pure Read-Only Battery Health MaximumCapacityPercent + Dual-Cell
Date/SOH GET Probe, strictly writes=0 / charger SET=0 / efcc=0):
Pure-scalar ARM64 incremental kernel update on top of Wave 34a-Prep (b813600):
  - Preserves 100% of Wave 34a-Prep (b813600):
      * Wave 34a-Prep AG-5 AppleID/AKS dormant kernel base
        (ELDEN_APPLEID_COMPAT_PREP ok=1 dormant=1 inject_active=0 dylib_count=0
         fairplayd_untouched=1)
      * Wave 36c-Haptics-Prep AG-2 AW86937 -30 dB safety gate zero-actuation
        (has_limits=0, max_gain=0/0, starts=0/0, hw_writes=0, /product/haptics hidden)
      * Wave 30f kpi_vfs.o: AG-24 Part B VNOP_GETATTRLISTBULK + AG-7 ProtectionCache
      * Wave 30e kern_exec.o: Asia/Hong_Kong, chronod=enabled, 3 UI overlays
      * TouchSource.py::route()-derived EldenNvtDmaRoute.o (hard-verified in archive!)
      * NativeHidInput 5x IOProbeScore=10000 & zero keyboard collection
      * Wave 36b-Cam AG-4, Wave 32a AG-27, Wave 29c-Prep AG-17/23, Wave 36a AG-20/1,
        Wave 35a AG-29, Wave 33a AG-18a/15/16/28, Wave 31a AG-14/18b/25B,
        Wave 30d AG-10/13/8, Wave 30b AG-12, Wave 28e-1 AG-22 efcc=0 charger gate
      * Untouched UEFI-mem16g-outside-earlywdt.fd (22f6d1dd...), 13.822 GiB RAM,
        Wave 27 PR #84 GPU, Wave 26b INTF_1 anti-tearing, 507 B boot-args + erto
  - Pure-scalar ARM64 incremental rebuild of ONLY libEldenPmicClient.a:
      1. BatteryRuntime.late.o: publishes integer-scalar MaximumCapacityPercent
         = clamp((full_mah * 100 + design_mah - 1) / design_mah, 1, 100) and
         logs cycles/design/full/max_cap_pct; strictly never publishes Serial,
         BatteryData, or AppleAuthCPRelay.
      2. ChargeRead.o: read-only GET allowlist adds {0x60, 18..25, 34..36}
         ({0x30, 5} already allowlisted); all non-GET / SET opcodes still refused.
      3. ChargePoll.o: isolated one-shot read-only EldenHealthProbe (12 fields)
         keeping the 45-field EldenChargeRawSnapshot ABI 100% untouched; per-field
         firmware errors or timeouts skip gracefully without blocking main poll.
      4. PmicClient.o: runs EldenHealthProbe once after cycle>=2 and logs
         ELDEN_BATTERY_HEALTH_RO raw values/errors (writes=0).
  - Host unit tests (TestChargeRead + TestChargePoll + TestBatterySnapshot +
    TestBatteryGate + TestChargerEfccFsm + full inherited suite) + AG-26 full
    drivers/ scan (0 findings) + 0 FP/SIMD + 0 new __DATA,__mod_init_func +
    Prelink 30/30 + AVB sign + read-back.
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
OBJCOPY = LLVM_BIN / "llvm-objcopy"

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(REPO / "tools/device"),
    str(REPO / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
    str(WORKTREE / "drivers/EldenPmicGlink"),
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
    verify_scalar_no_init,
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28e1_charger_efcc import (
    compile_pmic_unit,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave34a_appleid_compat_prep import (
    WORK as WAVE34A_WORK,
    OUT_WIN as WAVE34A_OUT_WIN,
    IMG_NAME as WAVE34A_IMG_NAME,
)

import LinkSource
import PdHighIclSource

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28f-battery-health-ro")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28f-battery-health-ro-20261204"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28f-battery-health-ro.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28f-battery-health-ro.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28f (Battery-Health-RO)"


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

    # 2. Run Wave 28f battery/health host unit tests + inherited suite + AG-26 scan
    pmic_dir = WORKTREE / "drivers/EldenPmicGlink"
    wifi_dir = WORKTREE / "drivers/EldenWifi"
    appleid_dir = WORKTREE / "drivers/EldenAppleIdCompat"
    haptics_dir = WORKTREE / "drivers/EldenHaptics"
    xnu_patch_dir = WORKTREE / "patches/xnu"

    t_cr = OUT / "test_charge_read"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-misleading-indentation",
        "-I", str(pmic_dir),
        str(pmic_dir / "ChargeRead.c"),
        str(pmic_dir / "TestChargeRead.c"),
        "-o", str(t_cr),
    ], "host-charge-read-compile", OUT)
    cr_out = run([str(t_cr)], "host-charge-read-run", OUT)
    assert "PASS" in cr_out.upper()
    print(f"[OK] {cr_out.strip()}")

    t_cp = OUT / "test_charge_poll"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-misleading-indentation",
        "-I", str(pmic_dir),
        str(pmic_dir / "ChargeRead.c"),
        str(pmic_dir / "ChargePoll.c"),
        str(pmic_dir / "TestChargePoll.c"),
        "-o", str(t_cp),
    ], "host-charge-poll-compile", OUT)
    cp_out = run([str(t_cp)], "host-charge-poll-run", OUT)
    assert "PASS" in cp_out.upper()
    print(f"[OK] {cp_out.strip()}")

    t_bs = OUT / "test_battery_snapshot"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-misleading-indentation",
        "-I", str(pmic_dir),
        str(pmic_dir / "BatterySnapshot.c"),
        str(pmic_dir / "TestBatterySnapshot.c"),
        "-o", str(t_bs),
    ], "host-battery-snapshot-compile", OUT)
    bs_out = run([str(t_bs)], "host-battery-snapshot-run", OUT)
    assert "PASS" in bs_out.upper()
    print(f"[OK] {bs_out.strip()}")

    t_bg = OUT / "test_battery_gate"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-misleading-indentation",
        "-I", str(pmic_dir),
        str(pmic_dir / "BatterySnapshot.c"),
        str(pmic_dir / "TestBatteryGate.c"),
        "-o", str(t_bg),
    ], "host-battery-gate-compile", OUT)
    bg_out = run([str(t_bg)], "host-battery-gate-run", OUT)
    assert "PASS" in bg_out.upper()
    print(f"[OK] {bg_out.strip()}")

    t_efcc = OUT / "test_charger_efcc_fsm"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(pmic_dir),
        str(pmic_dir / "EldenChargerEfccFsm.c"),
        str(pmic_dir / "TestChargerEfccFsm.c"),
        "-o", str(t_efcc),
    ], "host-efcc-compile", OUT)
    efcc_out = run([str(t_efcc)], "host-efcc-run", OUT)
    assert "ALL WAVE 28E-1 CHARGER EFCC FSM HOST UNIT TESTS PASSED" in efcc_out
    print("[OK] EldenChargerEfccFsm host unit test PASSED")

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

    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    gr_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert gr_data["finding_count"] == 0, f"Expected 0 guardrails findings, got {gr_data['finding_count']}"
    print(f"[OK] AG-26 guardrails PASSED ({gr_data['files_scanned']} driver files, 0 findings)")

    # 3. Verify Wave 34a-Prep's TouchSource.py::route()-derived EldenNvtDmaRoute.o is intact
    w34a_lcmd = json.loads((WAVE34A_WORK / "kernel/link-command.json").read_text())
    disp_arg = next(s for s in w34a_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    disp_ar = Path(disp_arg.split(",", 2)[2])
    dma_check_dir = OUT / "dma_check"
    dma_check_dir.mkdir()
    run([LLVM_AR, "x", str(disp_ar), "EldenNvtDmaRoute.o"], "dma-verify-extract", OUT, cwd=dma_check_dir)
    dma_nm = subprocess.check_output([str(LLVM_NM), str(dma_check_dir / "EldenNvtDmaRoute.o")], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    print("[OK] Verified TouchSource.py::route()-derived EldenNvtDmaRoute.o preserved intact")

    # 4. Pure-scalar ARM64 incremental rebuild of ONLY libEldenPmicClient.a:
    #    BatteryRuntime.late.o, ChargeRead.o, ChargePoll.o, PmicClient.o
    pmic_args = [s for s in w34a_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPmicClient.a")]
    assert len(pmic_args) == 1, f"Expected 1 libEldenPmicClient.a in Wave 34a link command, got {pmic_args}"
    old_pmic_ar = Path(pmic_args[0].split(",", 2)[2])
    assert old_pmic_ar.is_file(), f"Missing Wave 34a libEldenPmicClient.a: {old_pmic_ar}"

    gen_src = OUT / "pmic_src"
    gen_src.mkdir()
    for hdr in pmic_dir.glob("*.h"):
        shutil.copy2(hdr, gen_src / hdr.name)
    (gen_src / "ChargePolicy.h").write_bytes(LinkSource.header())
    bat_text = (pmic_dir / "BatteryRuntime.cpp").read_text(encoding="utf-8")
    for req_src in (
        "computeMaxCapacityPercent",
        'optional("MaximumCapacityPercent",maxCapKnown,maxCapPct);',
        "cycles=%d design=%d full=%d max_cap_pct=%d writes=0",
        "charger SET=0",
    ):
        assert req_src in bat_text, f"Missing required BatteryRuntime.cpp snippet: {req_src}"
    for forbidden in ('"AppleAuthCPRelay"', '"Serial"', '"BatteryData"'):
        assert forbidden not in bat_text, f"FORBIDDEN property in BatteryRuntime.cpp: {forbidden}"
    bat_cpp = gen_src / "BatteryRuntime.cpp"
    bat_cpp.write_text(bat_text, encoding="utf-8")
    charge_read_c = gen_src / "ChargeRead.c"
    charge_poll_c = gen_src / "ChargePoll.c"
    shutil.copy2(pmic_dir / "ChargeRead.c", charge_read_c)
    shutil.copy2(pmic_dir / "ChargePoll.c", charge_poll_c)
    client_bytes = PdHighIclSource.client()
    for needle in (
        b"ELDEN_BATTERY_HEALTH_RO",
        b"elden_health_probe_init",
        b"elden_health_probe_start",
        b"elden_health_probe_next",
        b"elden_health_probe_receive",
        b"elden_health_probe_timeout",
        b"ELDEN_CHARGER_EFCC_GATE",
    ):
        assert needle in client_bytes, f"Missing expected Wave 28f snippet in PmicClient.cpp: {needle!r}"
    pmic_client_cpp = gen_src / "PmicClient.cpp"
    pmic_client_cpp.write_bytes(client_bytes)

    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    idx_bat = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/BatteryRuntime.cpp"))
    idx_cr = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/ChargeRead.c"))
    idx_cp = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/ChargePoll.c"))
    idx_client = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/PmicClient.cpp"))

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    pmic_cwd = BASE_NATIVE / "build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT"
    if not (pmic_cwd / "meta_features.h").is_file():
        pmic_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/native-before-archive-success/build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT")
    export_hdrs = BASE_NATIVE / "build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/EXPORT_HDRS"
    extra_incs_c = [
        gen_src, wifi_dir,
        export_hdrs / "osfmk", export_hdrs / "bsd",
        export_hdrs / "libkern", export_hdrs / "iokit",
    ]
    extra_incs_cxx = [gen_src, wifi_dir]

    rebuilt_objs = {}

    # 4a. BatteryRuntime.late.o (requires llvm-objcopy __mod_init_func strip + globalize)
    raw_bat_obj = OUT / "BatteryRuntime.o"
    new_bat_obj = OUT / "BatteryRuntime.late.o"
    old_bat_obj = OUT / "BatteryRuntime.late.old.o"
    old_bat_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pmic_ar), "BatteryRuntime.late.o"]))
    compile_pmic_unit(res, idx_bat, bat_cpp, raw_bat_obj, extra_incs_cxx, OUT, "battery-runtime", pmic_cwd, env)
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_BatteryRuntime.cpp",
        raw_bat_obj, new_bat_obj,
    ], "battery-runtime-late", OUT)
    assert sections(new_bat_obj).get("__DATA/__mod_init_func") is None
    assert sections(new_bat_obj).get("__DATA/__mod_init_func") == sections(old_bat_obj).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_bat_obj, new_bat_obj, "BatteryRuntime.late.o")
    new_bat_raw = new_bat_obj.read_bytes()
    for needle in (
        b"MaximumCapacityPercent",
        b"cycles=%d design=%d full=%d max_cap_pct=%d writes=0",
        b"AppleRawExternalConnected",
        b"charger SET=0",
    ):
        assert needle in new_bat_raw, f"Missing {needle!r} in BatteryRuntime.late.o"
    for forbidden_b in (b"AppleAuthCPRelay", b"\x00BatteryData\x00", b"\x00Serial\x00"):
        assert forbidden_b not in new_bat_raw, f"FORBIDDEN {forbidden_b!r} in BatteryRuntime.late.o"
    rebuilt_objs["BatteryRuntime.late.o"] = sha_file(new_bat_obj)
    print(f"[OK] BatteryRuntime.late.o rebuilt (0 FP/SIMD, 0 mod_init): {rebuilt_objs['BatteryRuntime.late.o'][:16]}...")

    # 4b. ChargeRead.o, ChargePoll.o, PmicClient.o
    for name, jidx, spath, tag, incs in (
        ("ChargeRead.o", idx_cr, charge_read_c, "charge-read", extra_incs_c),
        ("ChargePoll.o", idx_cp, charge_poll_c, "charge-poll", extra_incs_c),
        ("PmicClient.o", idx_client, pmic_client_cpp, "pmic-client", extra_incs_cxx),
    ):
        new_obj = OUT / name
        old_obj = OUT / f"{name}.old"
        old_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pmic_ar), name]))
        compile_pmic_unit(res, jidx, spath, new_obj, incs, OUT, tag, pmic_cwd, env)
        verify_scalar_no_init(new_obj, OUT, name)
        check_zero_fp_simd_diff(old_obj, new_obj, name)
        rebuilt_objs[name] = sha_file(new_obj)
        print(f"[OK] {name} rebuilt (0 FP/SIMD, 0 mod_init): {rebuilt_objs[name][:16]}...")

    pmic_client_raw = (OUT / "PmicClient.o").read_bytes()
    assert b"ELDEN_BATTERY_HEALTH_RO" in pmic_client_raw
    assert b"ELDEN_CHARGER_EFCC_GATE" in pmic_client_raw

    pmic_ar_dir = OUT / "pmic_ar"
    pmic_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pmic_ar)], "pmic-extract", OUT, cwd=pmic_ar_dir)
    for name in rebuilt_objs:
        shutil.copy2(OUT / name, pmic_ar_dir / name)
    pmic_members = sorted(p.name for p in pmic_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pmic_ar = pmic_ar_dir / "libEldenPmicClient.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pmic_ar, *pmic_members], "pmic-ar", OUT, cwd=pmic_ar_dir)
    print(f"[OK] libEldenPmicClient.a rebuilt ({len(pmic_members)} members): {sha_file(new_pmic_ar)[:16]}...")

    # 5. Link native.macho (inheriting 100% of Wave 34a-Prep except libEldenPmicClient.a)
    lcmd = [
        f"-Wl,-force_load,{new_pmic_ar}" if x == pmic_args[0] else x
        for x in w34a_lcmd
    ]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        NEW_CONSUMER_DESC,
        b"MaximumCapacityPercent",
        b"cycles=%d design=%d full=%d max_cap_pct=%d writes=0",
        b"ELDEN_BATTERY_HEALTH_RO",
        b"ELDEN_APPLEID_COMPAT_PREP ok=%u dormant=1 inject_active=0 dylib_count=0 fairplayd_untouched=1 aks_ok=%u",
        b"ELDEN_HAPTICS_SAFETY_GATE ok=%u has_limits=%u max_gain=%u/%u attended_unlock=%u starts=0/0 hw_writes=0",
        b"ELDEN_VFS_BULK_EPOCH ok=%u selftest=%u epoch=%u sentinel_ino=%llu",
        b"ELDEN_VFS_PROTCACHE hits=%llu misses=%llu stores=%llu stale=%llu",
        b"ELDEN_BOOT timezone=Asia/Hong_Kong ok=%d err=%d",
        b"ELDEN_W30E_OVERLAY name=wallpaper_any stage=%d error=%d bytes=%lu",
        b"ELDEN_W30E_OVERLAY name=avcapture_empty stage=%d error=%d bytes=%lu",
        b"ELDEN_W30E_OVERLAY name=jetsam_j317 stage=%d error=%d bytes=%lu",
        b"ELDEN_CAMERA_CCI_RDI ok=%u mmio_writes=0 ldo_writes=0",
        b"ELDEN_DATA_EXPAND_GUARD ok=%u gpt_untouched=1 userdata_protected=1",
        b"ELDEN_TOUCH_FILTER_165HZ ok=%u",
        b"ELDEN_STYLUS_PALM_BLE ok=%u",
        b"ELDEN_THERMAL_CLTM ok=%u",
        b"ELDEN_WCD9395_MIC_RO ok=%u",
        b"ELDEN_RTC_NVRAM_PERSIST ok=%u",
        b"ELDEN_NVRAM_DUAL_SLOT ok=%u",
        b"ELDEN_WIFI_BTCOEX_SPSC ok=%u",
        b"ELDEN_DISPLAY_PACING init hz=%u",
        b"ELDEN_TEAR_WAIT probe intf=%u phys=0x%llx",
        b"ELDEN_CHARGER_EFCC_GATE",
        b"ELDEN_BATTERY published cycle=",
        BUILTIN_BOOT_ARGS_STR.encode("ascii"),
        b"(nehelper+lite27+fairplaydA2+liveactivitiesd; locationd+bluetoothd+chronod=enabled)",
        bytes.fromhex(PR84_ARTIFACTS["adrenoprobed"]["cdhash"]),
    ):
        assert marker in native_bytes, f"Missing marker {marker!r} in native.macho"
    w28f_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified: {w28f_native_sha}")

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
        b"MaximumCapacityPercent",
        b"ELDEN_BATTERY_HEALTH_RO",
        b"ELDEN_APPLEID_COMPAT_PREP ok=%u dormant=1 inject_active=0 dylib_count=0 fairplayd_untouched=1 aks_ok=%u",
        b"ELDEN_HAPTICS_SAFETY_GATE ok=%u has_limits=%u max_gain=%u/%u attended_unlock=%u starts=0/0 hw_writes=0",
        b"ELDEN_VFS_BULK_EPOCH ok=%u selftest=%u epoch=%u sentinel_ino=%llu",
        b"ELDEN_BOOT timezone=Asia/Hong_Kong ok=%d err=%d",
    ):
        assert m in ek_bytes
    w28f_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w28f_entry_sha}")

    # 7. Reuse Wave 34a-Prep's UNMODIFIED ADT (J317 identity), TrustCache, and PR #84 GPUAddon
    w34a_img = WAVE34A_OUT_WIN / WAVE34A_IMG_NAME
    w34a_img_sha = sha_file(w34a_img)
    w34a_raw = w34a_img.read_bytes()
    w34a_ksz = struct.unpack_from("<I", w34a_raw, 8)[0]
    w34a_decomp = gzip.decompress(w34a_raw[4096:4096 + w34a_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w34a_fat = Fat(w34a_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w34a_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w34a_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w34a_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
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
        assert _find_child(product_node, "haptics") is None, "IRON LAW: /product/haptics MUST NOT be exposed!"
    print("[OK] Verified J317 ADT untouched & /product/haptics NOT exposed")

    # 8. Boot-args (identical 507 B champion default; strictly efcc=0 / writes=0)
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
        "wave": "wave28f-battery-health-ro",
        "baseline_commit": "b813600",
        "baseline_wave34a_sha256": w34a_img_sha,
        "battery_health_ro": {
            "published_property": "MaximumCapacityPercent",
            "forbidden_properties_absent": ["Serial", "BatteryData", "AppleAuthCPRelay"],
            "read_only_probes": [
                "0x30:5 (BATT_SOH)",
                "0x60:18..25 (FG1/FG2 produce/activate dates, SOH, cycles)",
                "0x60:34..36 (aggregate produce/activate dates, SOH)",
            ],
            "writes": 0,
            "charger_set": 0,
            "efcc": 0,
            "adt_identity_preserved": "J317",
        },
        "AG-26_guardrails": {
            "files_scanned": gr_data["files_scanned"],
            "finding_count": gr_data["finding_count"],
        },
        "rebuilt_scalar_objects": {
            **rebuilt_objs,
            "libEldenPmicClient.a": sha_file(new_pmic_ar),
            "native.macho": w28f_native_sha,
            "entry_kernel.macho": w28f_entry_sha,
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
