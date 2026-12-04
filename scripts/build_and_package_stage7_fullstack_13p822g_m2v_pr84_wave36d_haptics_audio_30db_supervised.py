#!/usr/bin/env python3
"""Wave 36d-Prep (Dual -30 dB Hard-Limited Haptics + Speaker Audio Supervised
Offline Packaging — STRICTLY ZERO HARDWARE / NEVER FLASHED UNATTENDED):
Built on top of Wave 28g (15a9d02) champion baseline (preserving /product/supports-lotx,
TouchSource.py::route()-derived EldenNvtDmaRoute.o, efcc=0 / writes=0, PR #84 GPU,
untouched UEFI-mem16g-outside-earlywdt.fd 22f6d1dd..., 13.822 GiB RAM):
  - Pure-scalar ARM64 incremental rebuild of ONLY libEldenRtc.a (Native.o):
      * Integrates drivers/EldenAudio/EldenAudioSafetyGate.{h,c} (PCM >> 5 = -30.11 dB
        |out| <= 1023, PA gain <= -3000 mB / >= 60 half-dB, DC guard, single-frame
        kill-switch, hw_pa_ready=0, hw_writes=0)
      * Extends AG-2 drivers/EldenHaptics/EldenHapticsSafetyGate.{h,c} with Q15 <= 1035
        (-30.01 dB), <= 100 ms (4800-frame) single-pulse ceiling, and DC zeroing
      * Default silent baseline remains 100% locked (audio_out=0, has_limits=0,
        max_gain=0/0); ONLY explicit opt-in boot-args (`elden-haptics-attended=1`
        `elden-audio-attended=1`) arm the -30 dB gates in this isolated supervised image
  - ADT (ONLY in this isolated supervised image; default Wave 28g remains untouched):
      * Preserves Wave 28g IODeviceTree:/product/supports-lotx = <01 00 00 00>
      * Injects minimal IODeviceTree:/product/haptics node:
        supports-3rd-party-haptics = <01 00 00 00>
        supports-closed-loop-haptics = <00 00 00 00> (held 0 until 48 kHz RTP HW qual)
  - Hard static gates:
      * Full host unit tests (EldenAudioSafetyGate, Wave36dDualSafetyGate,
        EldenHapticsSafetyGate, verify_haptics_overlays.py, verify_austrip_bypass.py,
        and full Wave 28g inherited suite)
      * AG-26 full drivers/ guardrails scan = 0 findings
      * 0 FP/SIMD diff & 0 new __DATA,__mod_init_func on rebuilt ARM64 .o
      * Prelink 30/30, boot_args <= 1023 B, UEFI FD 22f6d1dd... untouched, AVB sign
        + full read-back verification (flashed_to_device=False).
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
    adt_encode,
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28f_battery_health_ro import (
    WORK as WAVE28F_WORK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28g_battery_health_ui import (
    OUT_WIN as WAVE28G_OUT_WIN,
    IMG_NAME as WAVE28G_IMG_NAME,
    SUPPORTS_LOTX_PROP,
    SUPPORTS_LOTX_VALUE,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave36d-haptics-audio-30db-supervised")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave36d-haptics-audio-30db-supervised-20261204"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave36d-haptics-audio-30db-supervised.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave36d-haptics-audio-30db-supervised.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave36d (Haptics-Audio-30dB-Supervised)"


def inject_supervised_product_haptics_adt(base_adt_bytes: bytes) -> bytes:
    """Inject minimal /product/haptics node ONLY for this isolated supervised image.

    Preserves Wave 28g /product/supports-lotx = <01 00 00 00> and J317 / iPad8,1 identity.
    Keeps supports-closed-loop-haptics = 0 until 48 kHz RTP hardware qualification passes.
    """
    tree = adt_decode(base_adt_bytes)
    product = _find_child(tree, "product")
    if product is None:
        raise ValueError("ADT missing /product node")
    if _get_prop(product, SUPPORTS_LOTX_PROP) != SUPPORTS_LOTX_VALUE:
        raise ValueError("Wave 28g baseline /product/supports-lotx missing or mutated!")
    if _find_child(product, "haptics") is not None:
        raise ValueError("Unexpected pre-existing /product/haptics in Wave 28g baseline ADT")

    haptics_node = {
        "props": [
            ("name", len(b"haptics\x00"), b"haptics\x00"),
            ("supports-3rd-party-haptics", 4, struct.pack("<I", 1)),
            ("supports-closed-loop-haptics", 4, struct.pack("<I", 0)),
        ],
        "children": [],
    }
    product["children"].append(haptics_node)
    return adt_encode(tree)


def verify_supervised_adt(
    patched_adt_bytes: bytes,
    baseline_adt_bytes: bytes,
    context: str = "supervised ADT",
) -> dict:
    """Hard static assertions on supervised ADT (including final AVB read-back)."""
    assert_no_ipados27_bt_shim(patched_adt_bytes, context)
    base_tree = adt_decode(baseline_adt_bytes)
    tree = adt_decode(patched_adt_bytes)

    assert _get_prop(tree, "compatible") == _get_prop(base_tree, "compatible")
    assert _get_prop(tree, "model") == b"iPad8,1\x00"

    chosen = _find_child(tree, "chosen")
    assert chosen is not None
    rot_prop = _get_prop(chosen, "display-rotation")
    assert rot_prop is None or rot_prop == struct.pack("<I", 0)
    assert BT_TEXT_FIXUP in _get_prop(chosen, "text-fixups")

    product = _find_child(tree, "product")
    assert product is not None
    assert _get_prop(product, SUPPORTS_LOTX_PROP) == SUPPORTS_LOTX_VALUE

    haptics = _find_child(product, "haptics")
    assert haptics is not None, f"Missing /product/haptics in {context}"
    s3p = _get_prop(haptics, "supports-3rd-party-haptics")
    scl = _get_prop(haptics, "supports-closed-loop-haptics")
    assert s3p == struct.pack("<I", 1), f"Bad supports-3rd-party-haptics: {s3p!r}"
    assert scl == struct.pack("<I", 0), f"Bad supports-closed-loop-haptics: {scl!r}"

    return {
        "supports_lotx_preserved": True,
        "product_haptics_injected": True,
        "supports_3rd_party_haptics": 1,
        "supports_closed_loop_haptics": 0,
        "root_model": "iPad8,1",
        "baseline_adt_bytes": len(baseline_adt_bytes),
        "patched_adt_bytes": len(patched_adt_bytes),
        "patched_adt_sha256": sha_bytes(patched_adt_bytes),
    }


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

    # 2. Run Wave 36d-Prep + AG-2 + AG-9 + full Wave 28g inherited host unit tests
    audio_dir = WORKTREE / "drivers/EldenAudio"
    haptics_dir = WORKTREE / "drivers/EldenHaptics"
    pmic_dir = WORKTREE / "drivers/EldenPmicGlink"
    appleid_dir = WORKTREE / "drivers/EldenAppleIdCompat"
    cam_dir = WORKTREE / "drivers/EldenCamera"
    storage_dir = WORKTREE / "drivers/EldenStorage"
    rtc_dir = WORKTREE / "drivers/EldenRtc"
    mic_dir = WORKTREE / "drivers/EldenMic"
    touch_dir = WORKTREE / "drivers/EldenNvt36536"
    pen_dir = WORKTREE / "drivers/EldenPen"
    xnu_patch_dir = WORKTREE / "patches/xnu"

    t_aud = OUT / "test_elden_audio_safety_gate"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(audio_dir),
        str(audio_dir / "EldenAudioSafetyGate.c"),
        str(audio_dir / "TestEldenAudioSafetyGate.c"),
        "-o", str(t_aud),
    ], "host-audio-gate-compile", OUT)
    aud_out = run([str(t_aud)], "host-audio-gate-run", OUT)
    assert "PASSED" in aud_out.upper() and "0 FAILURES" in aud_out.upper()
    print(f"[OK] {aud_out.strip()}")

    t_dual = OUT / "test_wave36d_dual_safety_gate"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(haptics_dir), "-I", str(audio_dir),
        str(haptics_dir / "EldenHapticsSafetyGate.c"),
        str(audio_dir / "EldenAudioSafetyGate.c"),
        str(audio_dir / "TestWave36dDualSafetyGate.c"),
        "-o", str(t_dual),
    ], "host-dual-gate-compile", OUT)
    dual_out = run([str(t_dual)], "host-dual-gate-run", OUT)
    assert "PASSED" in dual_out.upper() and "0 FAILURES" in dual_out.upper()
    print(f"[OK] {dual_out.strip()}")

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

    run([
        sys.executable,
        str(AG_WORK / "virtualaudio-bypass-offline/verify_austrip_bypass.py"),
    ], "host-ag9-austrip-unittest", OUT)
    print("[OK] AG-9 verify_austrip_bypass.py PASSED")

    for name, cfiles, inc, extra in [
        ("charge_read", [pmic_dir / "ChargeRead.c", pmic_dir / "TestChargeRead.c"], [pmic_dir], ["-Wno-misleading-indentation"]),
        ("charge_poll", [pmic_dir / "ChargeRead.c", pmic_dir / "ChargePoll.c", pmic_dir / "TestChargePoll.c"], [pmic_dir], ["-Wno-misleading-indentation"]),
        ("battery_snapshot", [pmic_dir / "BatterySnapshot.c", pmic_dir / "TestBatterySnapshot.c"], [pmic_dir], ["-Wno-misleading-indentation"]),
        ("battery_gate", [pmic_dir / "BatterySnapshot.c", pmic_dir / "TestBatteryGate.c"], [pmic_dir], ["-Wno-misleading-indentation"]),
        ("charger_efcc_fsm", [pmic_dir / "EldenChargerEfccFsm.c", pmic_dir / "TestChargerEfccFsm.c"], [pmic_dir], []),
        ("appleid_compat", [appleid_dir / "EldenCompatInject.c", appleid_dir / "EldenAksCompat.c", appleid_dir / "TestEldenAppleIdCompat.c"], [appleid_dir], []),
        ("vfs_bulk_epoch", [xnu_patch_dir / "EldenVfsBulkEpoch.c", xnu_patch_dir / "TestEldenVfsBulkEpoch.c"], [xnu_patch_dir], []),
        ("wcd9395_mic_probe", [mic_dir / "Wcd9395MicProbe.c", mic_dir / "TestWcd9395MicProbe.c"], [mic_dir], []),
    ]:
        tbin = OUT / f"test_{name}"
        cmd = ["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", *extra]
        for d in inc:
            cmd += ["-I", str(d)]
        cmd += [str(p) for p in cfiles] + ["-o", str(tbin)]
        run(cmd, f"host-{name}-compile", OUT)
        tout = run([str(tbin)], f"host-{name}-run", OUT)
        assert "PASS" in tout.upper()
        print(f"[OK] {name} PASSED")

    # AG-26 full drivers/ guardrails scan
    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    gr_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert gr_data["finding_count"] == 0, f"Expected 0 guardrails findings, got {gr_data['finding_count']}"
    print(f"[OK] AG-26 guardrails PASSED ({gr_data['files_scanned']} driver files, 0 findings)")

    # 3. Verify Wave 28f/28g's TouchSource.py::route()-derived EldenNvtDmaRoute.o is intact
    w28f_lcmd = json.loads((WAVE28F_WORK / "kernel/link-command.json").read_text())
    disp_arg = next(s for s in w28f_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    disp_ar = Path(disp_arg.split(",", 2)[2])
    dma_check_dir = OUT / "dma_check"
    dma_check_dir.mkdir()
    run([LLVM_AR, "x", str(disp_ar), "EldenNvtDmaRoute.o"], "dma-verify-extract", OUT, cwd=dma_check_dir)
    dma_nm = subprocess.check_output([str(LLVM_NM), str(dma_check_dir / "EldenNvtDmaRoute.o")], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    print("[OK] Verified TouchSource.py::route()-derived EldenNvtDmaRoute.o preserved intact")

    # 4. Pure-scalar ARM64 incremental rebuild of ONLY libEldenRtc.a (Native.o)
    rtc_arg = next(s for s in w28f_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenRtc.a"))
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
        [rtc_dir, mic_dir, touch_dir, pen_dir, storage_dir, cam_dir, haptics_dir, audio_dir, appleid_dir],
        OUT,
        "rtc-native-wave36d",
    )
    assert sections(new_rtc_obj).get("__DATA/__mod_init_func") == sections(old_rtc_obj).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_rtc_obj, new_rtc_obj, "EldenRtc/Native.o")
    rtc_raw = new_rtc_obj.read_bytes()
    for m in (
        b"ELDEN_AUDIO_SAFETY_GATE ok=%u audio_out=%u attended_unlock=%u clamp_db_minus30=%u pcm_max_abs=%u pa_gain_mb=%d pa_atten_half_db=%u dc_guard_ok=%u kill_switch_ok=%u hw_pa_ready=%u hw_writes=0",
        b"ELDEN_HAPTICS_SAFETY_GATE ok=%u has_limits=%u max_gain=%u/%u attended_unlock=%u starts=0/0 hw_writes=0",
        b"elden-haptics-attended",
        b"elden-audio-attended",
        b"ELDEN_APPLEID_COMPAT_PREP ok=%u dormant=1 inject_active=0 dylib_count=0 fairplayd_untouched=1 aks_ok=%u",
        b"ELDEN_WCD9395_MIC_RO ok=%u",
    ):
        assert m in rtc_raw, f"Missing marker {m!r} in EldenRtc/Native.o"
    old_rtc_sha, new_rtc_sha = sha_file(old_rtc_obj), sha_file(new_rtc_obj)
    assert new_rtc_sha != old_rtc_sha
    rtc_members = sorted(p.name for p in rtc_ar_dir.iterdir() if p.is_file() and p.suffix == ".o")
    assert rtc_members == ["Core.o", "Native.o", "Owner.o", "Spmi.o"]
    new_rtc_ar = rtc_ar_dir / "libEldenRtc.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_rtc_ar, *rtc_members], "rtc-ar", OUT, cwd=rtc_ar_dir)
    print(f"[OK] libEldenRtc.a rebuilt (Wave 36d, 0 FP/SIMD, 0 new mod_init): {new_rtc_sha[:16]}...")

    # 5. Link native.macho (inheriting 100% of Wave 28f/28g except libEldenRtc.a)
    lcmd = [
        f"-Wl,-force_load,{new_rtc_ar}" if x == rtc_arg else x
        for x in w28f_lcmd
    ]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        NEW_CONSUMER_DESC,
        b"ELDEN_AUDIO_SAFETY_GATE ok=%u audio_out=%u attended_unlock=%u clamp_db_minus30=%u pcm_max_abs=%u pa_gain_mb=%d pa_atten_half_db=%u dc_guard_ok=%u kill_switch_ok=%u hw_pa_ready=%u hw_writes=0",
        b"ELDEN_HAPTICS_SAFETY_GATE ok=%u has_limits=%u max_gain=%u/%u attended_unlock=%u starts=0/0 hw_writes=0",
        b"MaximumCapacityPercent",
        b"ELDEN_BATTERY_HEALTH_RO",
        b"ELDEN_VFS_BULK_EPOCH ok=%u selftest=%u epoch=%u sentinel_ino=%llu",
        b"ELDEN_BOOT timezone=Asia/Hong_Kong ok=%d err=%d",
        b"ELDEN_CHARGER_EFCC_GATE",
        BUILTIN_BOOT_ARGS_STR.encode("ascii"),
        bytes.fromhex(PR84_ARTIFACTS["adrenoprobed"]["cdhash"]),
    ):
        assert marker in native_bytes, f"Missing marker {marker!r} in native.macho"
    w36d_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified: {w36d_native_sha}")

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
    w36d_entry_sha = sha_file(entry_kernel)
    for m in (
        b"ELDEN_AUDIO_SAFETY_GATE ok=%u audio_out=%u attended_unlock=%u clamp_db_minus30=%u pcm_max_abs=%u pa_gain_mb=%d pa_atten_half_db=%u dc_guard_ok=%u kill_switch_ok=%u hw_pa_ready=%u hw_writes=0",
        b"ELDEN_HAPTICS_SAFETY_GATE ok=%u has_limits=%u max_gain=%u/%u attended_unlock=%u starts=0/0 hw_writes=0",
        b"MaximumCapacityPercent",
    ):
        assert m in ek_bytes
    print(f"[OK] Prelink 30/30 & entry transform complete: {w36d_entry_sha}")

    # 7. Extract Wave 28g's UNMODIFIED ADT (with supports-lotx), TrustCache, PR #84 GPUAddon;
    #    inject minimal /product/haptics ONLY into this isolated supervised image
    w28g_img = WAVE28G_OUT_WIN / WAVE28G_IMG_NAME
    w28g_img_sha = sha_file(w28g_img)
    w28g_raw = w28g_img.read_bytes()
    w28g_ksz = struct.unpack_from("<I", w28g_raw, 8)[0]
    w28g_decomp = gzip.decompress(w28g_raw[4096:4096 + w28g_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28g_fat = Fat(w28g_decomp[len(shim) + len(uefi_bytes):])
    base_adt_bytes = w28g_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w28g_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w28g_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert bytes.fromhex(EXPECTED_ORIG_LC_CDHASH) in trust_bytes
    assert bytes.fromhex(STRIPPED_LC_CDHASH) not in trust_bytes

    patched_adt_bytes = inject_supervised_product_haptics_adt(base_adt_bytes)
    adt_meta = verify_supervised_adt(patched_adt_bytes, base_adt_bytes, "pre-package supervised ADT")
    print(
        f"[OK] Supervised ADT injected /product/haptics (3p=1, closed_loop=0, supports_lotx=1, "
        f"size {adt_meta['baseline_adt_bytes']}->{adt_meta['patched_adt_bytes']}B)"
    )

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

    # 8. Supervised-ONLY opt-in boot-args (strictly <= 1023 B, efcc=0 preserved)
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
        "elden-haptics-attended=1", "elden-audio-attended=1",
    ])
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 1023, f"boot_args too long: {boot_args_bytes} > 1023"
    for req_tok in MANDATORY_CMDLINE_TOKENS + (
        f"erto={RTC_OFFSET_SEC}",
        "elden-haptics-attended=1",
        "elden-audio-attended=1",
    ):
        assert req_tok in new_args.split(), f"Missing boot-arg token {req_tok}"
    assert "efcc=1" not in new_args.split()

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

    # 9. Full read-back verification of final AVB-signed supervised image
    rb_raw = out_img.read_bytes()
    rb_ksz = struct.unpack_from("<I", rb_raw, 8)[0]
    rb_decomp = gzip.decompress(rb_raw[4096:4096 + rb_ksz])
    assert rb_decomp[:len(shim)] == shim
    assert rb_decomp[len(shim):len(shim) + len(uefi_bytes)] == uefi_bytes
    rb_fat = Fat(rb_decomp[len(shim) + len(uefi_bytes):])
    assert rb_fat.read("EFI/UniXNU/Payloads/kernel.macho") == ek_bytes
    rb_adt = rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    assert rb_adt == patched_adt_bytes
    rb_adt_meta = verify_supervised_adt(rb_adt, base_adt_bytes, "final AVB-signed supervised read-back ADT")
    print("[OK] Final AVB-signed supervised image read-back hard assertions PASSED")

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "flashed_to_device": False,
        "supervised_only": True,
        "wave": "wave36d-haptics-audio-30db-supervised",
        "baseline_champion_wave": "wave28g (15a9d02)",
        "baseline_wave28g_sha256": w28g_img_sha,
        "supervised_adt": rb_adt_meta,
        "haptics_30db_gate": {
            "motors": "Dual AW86937 (0x5a / 0x5b)",
            "default_locked": {"has_limits": 0, "max_gain": [0, 0], "attended_unlock": False},
            "supervised_opt_in_arg": "elden-haptics-attended=1",
            "minus30db_q15_max_abs": 1035,
            "minus30db_int8_max_abs": 4,
            "max_pulse_frames_48k": 4800,
            "max_dc_run_samples": 192,
            "hw_writes_at_boot": 0,
        },
        "audio_30db_gate": {
            "speakers_dts": "Dual AW88461 (&i2c9 0x34 Left / 0x37 Right, awinic/y700-gen4-speakers.bin)",
            "default_locked": {"audio_out": 0, "attended_unlock": False},
            "supervised_opt_in_arg": "elden-audio-attended=1",
            "pcm_shift_bits": 5,
            "pcm_max_abs": 1023,
            "pa_max_gain_mb": -3000,
            "pa_min_atten_half_db": 60,
            "dc_guard_enabled": True,
            "single_frame_kill_switch": True,
            "hw_pa_ready": False,
            "hw_writes_at_boot": 0,
        },
        "AG-26_guardrails": {
            "files_scanned": gr_data["files_scanned"],
            "finding_count": gr_data["finding_count"],
        },
        "rebuilt_scalar_objects": {
            "EldenRtc/Native.o": new_rtc_sha,
            "native.macho": w36d_native_sha,
            "entry_kernel.macho": w36d_entry_sha,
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
        "efcc": 0,
        "writes": 0,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(
        f"[PASS] {IMG_NAME}: sha256={checked.sha256} session={session} "
        f"boot_args={boot_args_bytes}B guardrails_findings=0"
    )


if __name__ == "__main__":
    main()
