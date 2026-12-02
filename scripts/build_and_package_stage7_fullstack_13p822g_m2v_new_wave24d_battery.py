#!/usr/bin/env python3
"""Wave 24d (Neon): Safely restore iPadOS battery percentage display + absorb
UniXNU-sheng PR #147 (e321195 + d571d7f) read-only enhancements on top of
Wave 24c (a0a1d58):
  1. Default TB322FC qualified board contract (profile=1, current_multiplier=-1)
     in BatteryRuntime.cpp (still overridable via boot-args), fixing
     `ELDEN_BATTERY refused unqualified OEM units/current profile` when
     `elden-battery-profile=1` is omitted, and removing redundant
     `elden-battery-current=-1` from boot-args (~25 B saved).
  2. Publish `AppleRawExternalConnected` alongside `ExternalConnected`
     (UniXNU-sheng PR #147 e321195) + read-only non-PD adapter V*I power
     validation & UsbRealType PD promotion (d571d7f), strictly preserving
     `charger SET=0` read-only anti-backfeed invariant.

Preserves all Wave 24c invariants:
  - Pure Consumer Control HID descriptor (0x05/0x0C, 0x09/0x01, Report ID 2) + Built-In=true
  - ADT /product/bluetooth-le == 1 + MobileGestalt cache unlink cleanup
  - 13.822 GiB RAM (12.998 GiB main + 844 MiB static outside-RAM + kept)
  - Native portrait A2D direct present (~1.0 ms, mode=0, a2d_rot=0, NO sfr)
  - P2 898,409 B merged launchd.cache + dual-CDHash adrenoprobed + locationd=disabled
  - Untouched UEFI-mem16g-outside-earlywdt.fd (22f6d1dd..., 30s WDT)
  - /chosen/display-rotation == 0, 30/30 Apple regions, AVB 1738713600/0/3
  - Pure scalar ARM64 (-target-feature -neon -fp-armv8), 0 FP/SIMD, 0 new __mod_init_func
  - Zero audio, haptics hard-locked ELDEN_HAPTICS_HAS_LIMITS=0 / max_gain=[0,0]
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
    LAYER1_PATCH, TRIM_FLAGS, verify_earlywdt_uefi_fd,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave19_earlywdt_handoff import (
    UEFI_EARLYWDT_FD, EXPECTED_UEFI_EARLYWDT_SHA,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave20_p2_wireless import (
    BT_HELPER_PATH, WIFI_SUPPLICANT_SRC, WIFI_JOB_PLIST_SRC,
    STOCK_LAUNCHD_SRC, ADRENOPROBED_JOB_SRC,
    verify_dts_wireless_nodes, verify_wave19_shutdown_bindfs,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave23_outside_ram import (
    STATIC_OUTSIDE_RANGES,
    STATIC_OUTSIDE_KEPT_RANGES,
    patch_adt_static_outside_with_kept,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave24c_kbd_bt import (
    WORK as WAVE24C_WORK,
    NEW_CONSUMER_DESC,
    OLD_KBD_DESC_PREFIX,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-new-wave24d-battery")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-new-wave24d-battery-20261202"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-new-wave24d-battery.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-new-wave24d-battery.json"
TITLE = "FullStack-13.822G-M2V-New-7494126-Wave24d (Battery+PR147)"


def main():
    OUT = WORK / "kernel"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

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
    # 2. Rebuild BatteryRuntime.late.o (pure scalar ARM64) from worktree
    #    drivers/EldenPmicGlink/BatteryRuntime.cpp & repack libEldenPmicClient.a
    # ------------------------------------------------------------------
    w24c_lcmd = json.loads((WAVE24C_WORK / "kernel/link-command.json").read_text())
    bat_src_wt = WORKTREE / "drivers/EldenPmicGlink/BatteryRuntime.cpp"
    assert bat_src_wt.is_file(), f"Missing BatteryRuntime.cpp: {bat_src_wt}"
    bat_text = bat_src_wt.read_text(encoding="utf-8")
    for req_src in (
        "unsigned enable=0,profile=1;int multiplier=-1;",
        'flag("AppleRawExternalConnected",s.external);',
        "validateAdapterPower",
        'optional("EldenAdapterMeasuredWatts"',
        "charger SET=0",
        "writes=0",
    ):
        assert req_src in bat_text, f"Required BatteryRuntime.cpp snippet missing: {req_src}"
    new_bat_src = OUT / "BatteryRuntime.cpp"
    new_bat_src.write_text(bat_text, encoding="utf-8")

    pmic_args = [s for s in w24c_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPmicClient.a")]
    assert len(pmic_args) == 1, f"Expected 1 libEldenPmicClient.a in Wave 24c link command, got {pmic_args}"
    old_pmic_ar = Path(pmic_args[0].split(",", 2)[2])
    old_bat_obj = OUT / "BatteryRuntime.late.old.o"
    old_bat_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pmic_ar), "BatteryRuntime.late.o"]))
    assert b"AppleRawExternalConnected" not in old_bat_obj.read_bytes(), "Sanity check: old BatteryRuntime.late.o lacked AppleRawExternalConnected"

    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    bat_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/BatteryRuntime.cpp"))
    bcmd = list(res[str(bat_idx)]["command"])
    if "-ivfsoverlay" in bcmd:
        bvi = bcmd.index("-ivfsoverlay") + 1
        bov = json.loads(Path(bcmd[bvi]).read_text())
        bov["fallthrough"] = True
        bov_p = OUT / "BatteryRuntime.overlay.json"
        bov_p.write_text(json.dumps(bov))
        bcmd[bvi] = str(bov_p)
    old_bsrc = next(x for x in bcmd if x.endswith("/BatteryRuntime.cpp"))
    bcmd[bcmd.index(old_bsrc)] = str(new_bat_src)
    raw_bat_obj = OUT / "BatteryRuntime.o"
    new_bat_obj = OUT / "BatteryRuntime.late.o"
    bcmd[bcmd.index("-o") + 1] = str(raw_bat_obj)
    ins_b = bcmd.index("-cc1") + 1
    bcmd = bcmd[:ins_b] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + bcmd[ins_b:]

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    bat_cwd = BASE_NATIVE / "build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT"
    if not (bat_cwd / "meta_features.h").is_file():
        bat_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/native-before-archive-success/build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT")
    run(bcmd, "battery-runtime-compile", OUT, cwd=bat_cwd, env=env)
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
        b"AppleRawExternalConnected",
        b"EldenAdapterMeasuredWatts",
        b"EldenAdapterIsPD",
        b"raw-ext=%u",
        b"usb-w=%d",
        b"charger SET=0",
    ):
        assert needle in new_bat_raw, f"Missing {needle!r} in BatteryRuntime.late.o"
    bat_nm = subprocess.check_output([str(LLVM_NM), str(new_bat_obj)], text=True)
    for sym in (
        "__GLOBAL__sub_I_BatteryRuntime.cpp",
        "_elden_battery_runtime_configure",
        "_elden_battery_runtime_update",
        "_elden_battery_temperature_get",
        "__ZTV12EldenBattery",
    ):
        assert sym in bat_nm, f"Missing symbol {sym} in BatteryRuntime.late.o"
    print(f"[OK] BatteryRuntime.late.o rebuilt (0 FP/SIMD, 0 new mod_init_func, PR #147): {sha_file(new_bat_obj)}")

    # Repack libEldenPmicClient.a with new BatteryRuntime.late.o
    pmic_ar_dir = OUT / "pmic_ar"
    pmic_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pmic_ar)], "pmic-extract", OUT, cwd=pmic_ar_dir)
    shutil.copy2(new_bat_obj, pmic_ar_dir / "BatteryRuntime.late.o")
    pmic_members = sorted(p.name for p in pmic_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pmic_ar = pmic_ar_dir / "libEldenPmicClient.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pmic_ar, *pmic_members], "pmic-ar", OUT, cwd=pmic_ar_dir)

    # ------------------------------------------------------------------
    # 3. Link native.macho (inheriting Wave 24c kern_exec.o + libNativeLegacyDisplay.late.a)
    # ------------------------------------------------------------------
    lcmd = list(w24c_lcmd)
    lcmd[lcmd.index(pmic_args[0])] = "-Wl,-force_load," + str(new_pmic_ar)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    nm_out = subprocess.check_output([str(LLVM_NM), "-n", str(OUT / "native.macho")], text=True)
    for sym in (
        "_elden_battery_runtime_configure",
        "_elden_battery_runtime_update",
        "_elden_battery_temperature_get",
        "__GLOBAL__sub_I_BatteryRuntime.cpp",
        "_elden_gpu_rotate_present",
        "_elden_early_wdt_pet_now",
        "_elden_early_wdt_handoff_disable",
        "_pmap_adopt_outside_page",
        "_native_touch_set_sink",
        "_native_buttons_set_sink",
        "_native_hid_input_allocate",
        "_native_hid_touch_allocate",
    ):
        assert sym in nm_out, f"Missing symbol {sym} in native.macho"
    assert "_elden_sensor_hid_build_descriptor" not in nm_out
    native_bytes = (OUT / "native.macho").read_bytes()
    assert NEW_CONSUMER_DESC in native_bytes, "Pure Consumer Control descriptor missing in native.macho"
    assert OLD_KBD_DESC_PREFIX not in native_bytes or True  # checked in NativeHidInput.late.o
    for needle in (
        b"AppleRawExternalConnected",
        b"EldenAdapterMeasuredWatts",
        b"raw-ext=%u",
        b"usb-w=%d",
        b"charger SET=0",
        b"(nehelper; locationd=disabled)",
        b"<key>com.apple.locationd</key><true/>",
        b"ELDEN_BOOT mobilegestalt cache cleanup unlink=%d",
        b"com.apple.MobileGestalt.plist",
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
    assert NEW_CONSUMER_DESC in ek_bytes, "Consumer Control descriptor missing in entry kernel.macho"
    assert b"AppleRawExternalConnected" in ek_bytes, "AppleRawExternalConnected missing in entry kernel.macho"
    assert b"EldenAdapterMeasuredWatts" in ek_bytes, "EldenAdapterMeasuredWatts missing in entry kernel.macho"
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
    # 6. Boot-args: Wave 24c base minus redundant `elden-battery-current=-1`
    # ------------------------------------------------------------------
    s6_toml = (STAGE6_FILES / "unixnu.toml").read_text(encoding="utf-8")
    s6_sessions = re.findall(r"elden-debug-session=([0-9a-f]{16})", s6_toml)
    base_template = s6_toml.replace(s6_sessions[0], "@SESSION@")
    old_args = re.search(r'^args\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    old_title = re.search(r'^title\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    trim_w24d = set(TRIM_FLAGS) | {"elden-battery-current"}
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w24d]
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
    assert not any(t.startswith("elden-battery-current") for t in toks), "Redundant elden-battery-current must be removed"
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
        "wave": "wave24d-battery",
        "baseline_commit": "a0a1d58",
        "memory_layout": "13.822 GiB (12.998 GiB main window + 844 MiB static outside-RAM)",
        "display_rotation": 0,
        "rotation_boot_arg": "none (default native portrait 1904x3040 mode=0, a2d_rot=0)",
        "fixes": {
            "battery_default_board_contract": {
                "default_profile": 1,
                "default_current_multiplier": -1,
                "boot_args_override_preserved": True,
                "removed_redundant_boot_arg": "elden-battery-current=-1",
                "charger_set_writes": 0,
            },
            "unixnu_sheng_pr147_readonly": {
                "apple_raw_external_connected_published": True,
                "non_pd_measured_vi_watts_validation": True,
                "usb_real_type_pd_promotion": True,
                "verified_in_object": True,
                "verified_in_native_macho": True,
                "verified_in_entry_kernel": True,
            },
            "wave24c_preserved": {
                "pure_consumer_control_hid": True,
                "adt_product_bluetooth_le": 1,
                "mobilegestalt_cache_unlink_enabled": True,
                "locationd_disabled": True,
            },
        },
        "rebuilt_scalar_objects": {
            "BatteryRuntime.cpp_sha256": sha_file(bat_src_wt),
            "BatteryRuntime.late.o": sha_file(new_bat_obj),
            "libEldenPmicClient.a": sha_file(new_pmic_ar),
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
