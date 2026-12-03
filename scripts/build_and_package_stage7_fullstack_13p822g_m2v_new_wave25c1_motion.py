#!/usr/bin/env python3
"""Wave 25c-1 (Neon): Single-variable root-cause fix for EldenMotion ADSP
`motion=6 (err=-84)` lockup + SensorPageHid bringup on top of Wave 24d (65841cc),
strictly preserving `locationd=disabled` for single-variable isolation.

Changes over Wave 24d (65841cc):
  1. drivers/EldenMotion/W2MotionProbe.cpp:
     - Select maximum `maxv` across `0..range_count-1` (with `EldenSscMaxRanges`
       bounds check) instead of hardcoding `attrs->ranges[0]`, preventing valid
       full-scale samples from failing range check with `-84`.
     - Serial-only `elden_motion_native_hid_*` stub removed so
       `SensorPageNativeHid.cpp` provides real Sensor Page IOHIDDevice dispatch.
  2. drivers/EldenMotion/Ssc.c:
     - Exempt `EldenMotionMalformed (-84)` from `held(s, n_samples)` at sample
       decode (matching L142/L145), so malformed/empty frames increment
       `s->rejected` & `c->dropped` instead of permanently locking `EldenSsc`
       in `EldenSscHeld` (`motion=6`).
  3. Pure-scalar ARM64 incremental rebuild (-mgeneral-regs-only / -target-feature
     -neon -fp-armv8, 0 FP/SIMD regression, 0 new __DATA,__mod_init_func):
     - mot_SensorPageHid.o (SensorPageHid.c)
     - mot_SensorPageNativeHid.o (SensorPageNativeHid.cpp, __mod_init_func stripped)
     - mot_W2MotionProbe.o (W2MotionProbe.cpp)
     - mot_Ssc.o (Ssc.c)
     Repacked into libEldenMotion.a and linked into Wave 24d native.macho.
  4. All Wave 24d invariants strictly preserved:
     - locationd=disabled (Wave 24d kern_exec.o untouched)
     - EldenBattery default contract + PR #147 read-only AppleRawExternalConnected
       & non-PD wattage validation (charger SET=0, writes=0)
     - Pure Consumer Control HID (0x05/0x0C, 0x09/0x01, Report ID 2, Built-In=true)
     - ADT /product/bluetooth-le == 1 + MobileGestalt cache cleanup
     - 13.822 GiB RAM, native portrait mode=0 A2D (~1.0 ms), 30s WDT,
       untouched UEFI-mem16g-outside-earlywdt.fd (22f6d1dd...), AVB 1738713600/0/3,
       30/30 Apple regions, zero audio, haptics 0/0.
"""
from pathlib import Path
import gzip, hashlib, json, os, re, shutil, struct, subprocess, sys

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
OBJCOPY = LLVM_BIN / "llvm-objcopy"

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(REPO / "tools/device"),
    str(REPO / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
]

from avb_guard import check_image, metadata
from link_v91_kernel import verify_original_executables
from replay_xnu_objects import sections
from verify_v91_assets import verify_loader
from p2_wireless_runtime_wiring import (
    BT_TEXT_FIXUP,
    EXPECTED_BLUETOOL_CDHASH,
    EXPECTED_SUPPLICANT_CDHASH,
    _find_child,
    _get_prop,
    adt_decode,
    assert_no_ipados27_bt_shim,
    libexec_overlay_contract,
    verify_bt_helper,
    verify_wifi_supplicant,
    wire_p2_bt_wifi_adt,
    wire_p2_bt_wifi_trustcache,
    wire_p2_launchd_cache,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6, STAGE6_FILES, P15R3, BASE_NATIVE,
    PRELINK_TOOL, ORIG_KC, INPUTS,
    NGPU_ROOT, M2V_NEW_DIR,
    LLVM_AR, LLVM_NM,
    EXPECTED_P15R3_BOOTSHIM_SHA, EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH,
    COMPACT_FLAGS, TARGET_GPU_HZ, WINDOW_BYTES, OUTSIDE_DT_SLOTS, M2V_NEW_CDHASHES,
    sha_bytes, sha_file, run, check_zero_fp_simd_diff,
    build_fat16_80m, append_cdhashes, build_gpuaddon_m2v_new,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave15_early_wdt import (
    STAGE7_8G_WORK, LAYER1_PATCH, TRIM_FLAGS, verify_earlywdt_uefi_fd,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave19_earlywdt_handoff import (
    UEFI_EARLYWDT_FD, EXPECTED_UEFI_EARLYWDT_SHA,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave20_p2_wireless import (
    BT_HELPER_PATH, WIFI_SUPPLICANT_SRC, WIFI_JOB_PLIST_SRC,
    STOCK_LAUNCHD_SRC, ADRENOPROBED_JOB_SRC,
    verify_dts_wireless_nodes, verify_wave19_shutdown_bindfs,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave21_p2_rotate import (
    compile_cxx_cc1, verify_scalar_no_init,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave23_outside_ram import (
    STATIC_OUTSIDE_RANGES,
    STATIC_OUTSIDE_KEPT_RANGES,
    patch_adt_static_outside_with_kept,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave24c_kbd_bt import (
    NEW_CONSUMER_DESC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave24d_battery import (
    WORK as WAVE24D_WORK,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-new-wave25c1-motion")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-new-wave25c1-motion-20261202"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-new-wave25c1-motion.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-new-wave25c1-motion.json"
TITLE = "FullStack-13.822G-M2V-New-7494126-Wave25c1 (MotionFix+SensorHID)"


def main():
    OUT = WORK / "kernel"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 0. Run host unit tests first (SensorPageHid + Ssc -84 exemption check)
    # ------------------------------------------------------------------
    motion_dir = WORKTREE / "drivers/EldenMotion"
    host_test_bin = OUT / "test_sensor_page_hid"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(motion_dir),
        str(motion_dir / "SensorPageHid.c"),
        str(motion_dir / "test_sensor_page_hid.c"),
        "-o", str(host_test_bin),
    ], "host-unit-test-compile", OUT)
    test_out = run([str(host_test_bin)], "host-unit-test-run", OUT)
    assert "ALL WAVE 25 SENSOR PAGE HID HOST UNIT TESTS PASSED" in test_out
    print("[OK] SensorPageHid host unit test PASSED")

    # Verify Ssc.c and W2MotionProbe.cpp fixes are present in worktree source
    ssc_src = motion_dir / "Ssc.c"
    w2_src = motion_dir / "W2MotionProbe.cpp"
    ssc_text = ssc_src.read_text(encoding="utf-8")
    w2_text = w2_src.read_text(encoding="utf-8")
    assert "if(n_samples<0)return n_samples==EldenMotionMalformed?n_samples:held(s,n_samples);" in ssc_text, (
        "Ssc.c missing EldenMotionMalformed (-84) exemption on sample decode"
    )
    assert "for (unsigned ri = 0; ri < rcount; ++ri)" in w2_text and "qualify-range" in w2_text, (
        "W2MotionProbe.cpp missing max-range selection across 0..range_count-1"
    )
    assert "elden_motion_native_hid_start" not in w2_text, (
        "W2MotionProbe.cpp must not retain serial-only HID stub"
    )

    # ------------------------------------------------------------------
    # 1. Verify untouched Layer 1 UEFI FD (30s Gunyah WDT), DTS & shutdown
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
    # 2. Incremental pure-scalar ARM64 rebuild (4 EldenMotion objects)
    #    on top of Wave 24d (65841cc), keeping kern_exec.o (locationd=disabled)
    #    and libEldenPmicClient.a (Wave 24d Battery+PR147) untouched.
    # ------------------------------------------------------------------
    w24d_lcmd = json.loads((WAVE24D_WORK / "kernel/link-command.json").read_text())
    mot_args = [s for s in w24d_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenMotion.a")]
    assert len(mot_args) == 1, f"Expected 1 libEldenMotion.a in Wave 24d link command, got {mot_args}"
    old_mot_ar = Path(mot_args[0].split(",", 2)[2])

    pmic_dir = WORKTREE / "drivers/EldenPmicGlink"
    smmu_dir = WORKTREE / "drivers/EldenSmmu"
    gen_dir = STAGE7_8G_WORK / "kernel/gen"
    hid_abi_dir = WORKTREE / "profiles/v91/native-build/extra/47901aa7a085"
    assert (hid_abi_dir / "OriginalHidDeviceABI.h").is_file()

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    # 2a. mot_SensorPageHid.o (pure C, -mgeneral-regs-only)
    new_sph_obj = OUT / "mot_SensorPageHid.o"
    run([
        CLANG, "--target=arm64-apple-ios17.0", "-O2", "-ffreestanding", "-fno-builtin",
        "-mgeneral-regs-only", "-c",
        "-I", str(motion_dir),
        str(motion_dir / "SensorPageHid.c"), "-o", str(new_sph_obj),
    ], "mot-SensorPageHid-compile", OUT, env=env)
    verify_scalar_no_init(new_sph_obj, OUT, "mot_SensorPageHid.o")
    print(f"[OK] mot_SensorPageHid.o built (0 FP/SIMD, 0 mod_init): {sha_file(new_sph_obj)}")

    # 2b. mot_SensorPageNativeHid.o (C++ IOHIDDevice, __mod_init_func stripped)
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
    print(f"[OK] mot_SensorPageNativeHid.o built (0 FP/SIMD, 0 mod_init): {sha_file(new_snh_obj)}")

    # 2c. mot_Ssc.o (pure C, -mgeneral-regs-only, -84 exemption on sample decode)
    new_ssc_obj = OUT / "mot_Ssc.o"
    run([
        CLANG, "--target=arm64-apple-ios17.0", "-O2", "-ffreestanding", "-fno-builtin",
        "-mgeneral-regs-only", "-c",
        "-I", str(motion_dir),
        str(ssc_src), "-o", str(new_ssc_obj),
    ], "mot-Ssc-compile", OUT, env=env)
    verify_scalar_no_init(new_ssc_obj, OUT, "mot_Ssc.o")
    old_ssc_obj = OUT / "mot_Ssc.old.o"
    old_ssc_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_mot_ar), "mot_Ssc.o"]))
    assert sha_file(new_ssc_obj) != sha_file(old_ssc_obj), "mot_Ssc.o SHA256 did not change!"
    check_zero_fp_simd_diff(old_ssc_obj, new_ssc_obj, "mot_Ssc.o")
    print(f"[OK] mot_Ssc.o rebuilt (0 FP/SIMD, 0 mod_init): {sha_file(new_ssc_obj)} (old={sha_file(old_ssc_obj)[:16]}...)")

    # 2d. mot_W2MotionProbe.o (max-range qualify + stub removed)
    motion_inc = [gen_dir, gen_dir / "motion", motion_dir, gen_dir / "qrtr", pmic_dir, smmu_dir, smmu_dir / "upstream"]
    bsd_after = [Path("/root/xnu-tree/bsd"), Path("/root/xnu-tree/libkern")]
    new_mot_obj = OUT / "mot_W2MotionProbe.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeUfs.cpp", w2_src, new_mot_obj,
        motion_inc, OUT, "mot-W2MotionProbe",
        extra_defines=["ELDEN_MOTION_PACK_SEED=1", "ELDEN_ADSP_REAL_EPOCH=1"],
        after_includes=bsd_after,
    )
    verify_scalar_no_init(new_mot_obj, OUT, "mot_W2MotionProbe.o")
    old_mot_obj = OUT / "mot_W2MotionProbe.old.o"
    old_mot_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_mot_ar), "mot_W2MotionProbe.o"]))
    assert sha_file(new_mot_obj) != sha_file(old_mot_obj), "mot_W2MotionProbe.o SHA256 did not change!"
    check_zero_fp_simd_diff(old_mot_obj, new_mot_obj, "mot_W2MotionProbe.o")
    assert b"qualify-range" in new_mot_obj.read_bytes(), "Missing qualify-range log in mot_W2MotionProbe.o"
    print(f"[OK] mot_W2MotionProbe.o rebuilt (0 FP/SIMD, 0 mod_init): {sha_file(new_mot_obj)}")

    # ------------------------------------------------------------------
    # 3. Repack libEldenMotion.a & link native.macho (inheriting Wave 24d)
    # ------------------------------------------------------------------
    mot_ar_dir = OUT / "motion_ar"
    mot_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_mot_ar)], "mot-extract", OUT, cwd=mot_ar_dir)
    shutil.copy2(new_sph_obj, mot_ar_dir / "mot_SensorPageHid.o")
    shutil.copy2(new_snh_obj, mot_ar_dir / "mot_SensorPageNativeHid.o")
    shutil.copy2(new_ssc_obj, mot_ar_dir / "mot_Ssc.o")
    shutil.copy2(new_mot_obj, mot_ar_dir / "mot_W2MotionProbe.o")
    mot_members = sorted(p.name for p in mot_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_mot_ar = mot_ar_dir / "libEldenMotion.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_mot_ar, *mot_members], "mot-ar", OUT, cwd=mot_ar_dir)

    lcmd = list(w24d_lcmd)
    lcmd[lcmd.index(mot_args[0])] = "-Wl,-force_load," + str(new_mot_ar)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    nm_out = subprocess.check_output([str(LLVM_NM), "-n", str(OUT / "native.macho")], text=True)
    for sym in (
        "_elden_sensor_hid_build_descriptor",
        "_elden_sensor_hid_encode_accel",
        "_elden_sensor_hid_encode_gyro",
        "_elden_sensor_hid_encode_orient",
        "_elden_orient_update",
        "_elden_motion_native_hid_start",
        "_elden_motion_native_hid_bind",
        "_elden_motion_native_hid_packet",
        "_elden_motion_native_hid_stop",
        "__GLOBAL__sub_I_SensorPageNativeHid.cpp",
        "_elden_ssc_receive",
        "_elden_battery_runtime_configure",
        "_elden_battery_runtime_update",
        "_elden_gpu_rotate_present",
        "_elden_early_wdt_pet_now",
        "_elden_early_wdt_handoff_disable",
        "_pmap_adopt_outside_page",
    ):
        assert sym in nm_out, f"Missing symbol {sym} in native.macho"
    native_bytes = (OUT / "native.macho").read_bytes()
    assert NEW_CONSUMER_DESC in native_bytes, "Pure Consumer Control descriptor missing in native.macho"
    for needle in (
        b"ELDEN_MOTION_EMO2 qualify-range kind=%u count=%u max_abs_q16=%d",
        b"ELDEN_MOTION_HID published=%u/3 accel=0x20/0x73 gyro=0x20/0x7a orient=0x20/0x8a(ts=0xff15/0x02)",
        b"ELDEN_MOTION_HID driver-bound kind=%u(%s) clients=%u",
        b"ELDEN_MOTION_HID stats pub=%u/%u/%u bound=%u/%u/%u sent=%u/%u/%u err=%u/%u/%u drop=%u/%u/%u orient=%d(%s) cl=%u/%u/%u",
        b"AppleRawExternalConnected",
        b"EldenAdapterMeasuredWatts",
        b"charger SET=0",
        b"(nehelper; locationd=disabled)",
        b"<key>com.apple.locationd</key><true/>",
        b"ELDEN_BOOT mobilegestalt cache cleanup unlink=%d",
        b"ELDEN_GPU_PRESENT ok rotate_mode=%u a2d_rot=%u src=%ux%u(stride=%llu) dst=%ux%u(stride=%llu) pa=0x%llx fence=%u",
        b"memory outside the span: %u pages adopted, %u refused\n",
    ):
        assert needle in native_bytes, f"Missing string {needle!r} in native.macho"
    print(f"[OK] native.macho linked & binary-verified: {sha_file(OUT / 'native.macho')}")

    # ------------------------------------------------------------------
    # 4. Prelink (30/30 regions) & Entry transform
    # ------------------------------------------------------------------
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
    for needle in (
        NEW_CONSUMER_DESC,
        b"ELDEN_MOTION_EMO2 qualify-range kind=%u count=%u max_abs_q16=%d",
        b"ELDEN_MOTION_HID published=%u/3 accel=0x20/0x73 gyro=0x20/0x7a orient=0x20/0x8a(ts=0xff15/0x02)",
        b"AppleRawExternalConnected",
        b"(nehelper; locationd=disabled)",
    ):
        assert needle in ek_bytes, f"Missing {needle!r} in entry kernel.macho"
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {sha_file(entry_kernel)}")

    # ------------------------------------------------------------------
    # 5. ADT (13.822 GiB Outside-RAM + P2 wireless + /product/bluetooth-le=1)
    # ------------------------------------------------------------------
    bt_meta = verify_bt_helper(BT_HELPER_PATH.read_bytes())
    wifi_meta = verify_wifi_supplicant(WIFI_SUPPLICANT_SRC.read_bytes())
    launchd_bytes, launchd_sig, launchd_cdhash, launchd_meta = wire_p2_launchd_cache(
        STOCK_LAUNCHD_SRC.read_bytes(),
        wifi_job_plist=WIFI_JOB_PLIST_SRC.read_bytes(),
        adrenoprobed_job_plist=ADRENOPROBED_JOB_SRC.read_bytes(),
    )
    assert_no_ipados27_bt_shim(launchd_bytes, "merged launchd.plist")

    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    loader_path = INPUTS / "boot-assets/EldenPayloadLoader.efi"
    data_path = STAGE6_FILES / "Payloads/data.packed"
    base_adt_path = STAGE6_FILES / "Payloads/kernel.macho.adt"
    base_trust_path = STAGE6_FILES / "Payloads/kernel.macho.trustcache"
    stock_boot = INPUTS / "signing/stock-boot.img"
    stock_vbmeta = INPUTS / "signing/stock-vbmeta.img"
    avbtool = INPUTS / "signing/avbtool.py"
    key_path = INPUTS / "signing/signing-key.pem"
    verify_loader(loader_path)
    meta_avb = metadata(stock_boot)
    parent_boot_chain_location = metadata(stock_vbmeta)["chains"]["boot"][0]
    assert parent_boot_chain_location == 3

    adt_13p822 = patch_adt_static_outside_with_kept(
        base_adt_path.read_bytes(),
        WINDOW_BYTES,
        STATIC_OUTSIDE_RANGES,
        STATIC_OUTSIDE_KEPT_RANGES,
        OUTSIDE_DT_SLOTS,
    )
    adt_bytes, adt_p2_meta = wire_p2_bt_wifi_adt(adt_13p822)
    adt_tree = adt_decode(adt_bytes)
    chosen_node = _find_child(adt_tree, "chosen")
    arm_io_node = _find_child(adt_tree, "arm-io")
    product_node = _find_child(adt_tree, "product")
    rot_prop = _get_prop(chosen_node, "display-rotation")
    assert rot_prop is None or rot_prop == struct.pack("<I", 0), "display-rotation MUST remain 0"
    assert BT_TEXT_FIXUP in _get_prop(chosen_node, "text-fixups"), "Missing bluetoothd text-fixup"
    assert _find_child(arm_io_node, "wlan") is not None, "Missing /arm-io/wlan"
    assert _find_child(arm_io_node, "bluetooth") is not None, "Missing /arm-io/bluetooth"
    assert product_node is not None and _get_prop(product_node, "bluetooth-le") == struct.pack("<I", 1), (
        "ADT /product/bluetooth-le MUST equal uint32 1"
    )
    assert_no_ipados27_bt_shim(adt_bytes, "final ADT")

    w19_trust = append_cdhashes(base_trust_path.read_bytes(), M2V_NEW_CDHASHES + [EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH])
    trust_bytes, tc_p2_meta = wire_p2_bt_wifi_trustcache(
        w19_trust,
        [EXPECTED_BLUETOOL_CDHASH, EXPECTED_SUPPLICANT_CDHASH, launchd_cdhash],
    )
    gpuaddon_bytes, gpu_manifest = build_gpuaddon_m2v_new(NGPU_ROOT, M2V_NEW_DIR)

    # ------------------------------------------------------------------
    # 6. Boot-args: exact Wave 24d (993 B, <= 1023 B, unique session)
    # ------------------------------------------------------------------
    s6_toml = (STAGE6_FILES / "unixnu.toml").read_text(encoding="utf-8")
    s6_sessions = re.findall(r"elden-debug-session=([0-9a-f]{16})", s6_toml)
    base_template = s6_toml.replace(s6_sessions[0], "@SESSION@")
    old_args = re.search(r'^args\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    old_title = re.search(r'^title\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    trim_w25c1 = set(TRIM_FLAGS) | {"elden-battery-current"}
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w25c1]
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
    ])
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 1023, f"boot-args too long: {boot_args_bytes} B"
    toks = new_args.split()
    for req_tok in (
        "elden-gop-console",
        "elden-early-wdt=1",
        "sh=600",
        "ebl=6",
        "m2v-lazy-staging=0",
        "elden-autoreturn=900",
        "elden-battery",
    ):
        assert req_tok in toks, f"Required boot-arg missing: {req_tok}"
    assert "sfr" not in toks and not any(t.startswith("sheng-fb-rotate") for t in toks)

    template = base_template.replace(f'args = "{old_args}"', f'args = "{new_args}"', 1).replace(f'title = "{old_title}"', f'title = "{TITLE}"', 1)
    identity = entry_kernel.read_bytes() + template.encode() + adt_bytes + hashlib.sha256(trust_bytes).digest() + hashlib.sha256(gpuaddon_bytes).digest()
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
    raw = shim + UEFI_EARLYWDT_FD.read_bytes() + fat_img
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

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "wave": "wave25c1-motion",
        "baseline_commit": "65841cc",
        "memory_layout": "13.822 GiB (12.998 GiB main window + 844 MiB static outside-RAM)",
        "display_rotation": 0,
        "rotation_boot_arg": "none (default native portrait 1904x3040 mode=0, a2d_rot=0)",
        "locationd_policy": "disabled (single-variable isolation preserved from Wave 24d)",
        "fixes": {
            "w2_motion_probe_max_range": {
                "file": "drivers/EldenMotion/W2MotionProbe.cpp",
                "summary": "Select maximum maxv across 0..min(range_count, EldenSscMaxRanges)-1 instead of ranges[0]",
                "sha256": sha_file(w2_src),
            },
            "ssc_malformed_exemption": {
                "file": "drivers/EldenMotion/Ssc.c",
                "summary": "Return EldenMotionMalformed (-84) on sample decode without entering permanent EldenSscHeld (motion=6)",
                "sha256": sha_file(ssc_src),
            },
            "sensor_page_hid": {
                "accel": "0x20/0x73 (report 4, 7B, int16 mg, stamped 0xff00/3 + 0x20/0x73)",
                "gyro": "0x20/0x7a (report 6, 7B, int16 mrad/s, stamped 0xff00/9 + 0x20/0x7a)",
                "orient": "0x20/0x8a (report 5, 10B, 0xff0c/0x64..0x6a + 0xff00/0x23->0xff15/0x02 64-bit mach_absolute_time())",
                "host_unit_test_passed": True,
            },
            "wave24d_preserved": {
                "elden_battery_default_and_pr147": True,
                "charger_set_writes": 0,
                "pure_consumer_control_hid": True,
                "adt_product_bluetooth_le": 1,
                "mobilegestalt_cache_unlink_enabled": True,
                "locationd_disabled": True,
            },
        },
        "rebuilt_scalar_objects": {
            "mot_SensorPageHid.o": sha_file(new_sph_obj),
            "mot_SensorPageNativeHid.o": sha_file(new_snh_obj),
            "mot_Ssc.o": sha_file(new_ssc_obj),
            "mot_Ssc.old.o": sha_file(old_ssc_obj),
            "mot_W2MotionProbe.o": sha_file(new_mot_obj),
            "mot_W2MotionProbe.old.o": sha_file(old_mot_obj),
            "libEldenMotion.a": sha_file(new_mot_ar),
            "native.macho": sha_file(OUT / "native.macho"),
            "entry_kernel.macho": sha_file(entry_kernel),
            "zero_fp_simd_regression": True,
            "zero_new_mod_init_func": True,
            "original_regions_preserved": cnt,
        },
        "dts_wireless": dts_meta,
        "p2_wireless_wiring": {
            "bluetool": bt_meta,
            "unixnu_wpa_supplicant": wifi_meta,
            "launchd_cache": launchd_meta,
            "adt": adt_p2_meta,
            "trustcache": tc_p2_meta,
            "overlay_contract": libexec_overlay_contract(),
        },
        "shutdown_bindfs_verified": shutdown_meta,
        "layer1_darwinboot": {
            "uefi_fd_packaged_now": UEFI_EARLYWDT_FD.name,
            "uefi_fd_sha256": uefi_fd_sha,
            "uefi_fd_untouched": True,
            "uefi_fd_static_verify": uefi_fd_verify,
        },
        "elden_gop_console_preserved": True,
        "image_path": f"{out_win_display}\\{IMG_NAME}",
        "image_sha256": checked.sha256,
        "session": session,
        "boot_args": new_args.replace("@SESSION@", session),
        "boot_args_bytes": boot_args_bytes,
        "rollback_index": checked.index,
        "footer_location": checked.location,
        "parent_boot_chain_location": parent_boot_chain_location,
        "original_regions_preserved": cnt,
        "elden_haptics_has_limits": 0,
        "max_gain": [0, 0],
        "zero_audio": True,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] {IMG_NAME}: sha256={checked.sha256} session={session} boot_args={boot_args_bytes}B")


if __name__ == "__main__":
    main()
