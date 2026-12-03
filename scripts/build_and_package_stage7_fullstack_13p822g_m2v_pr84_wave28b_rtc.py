#!/usr/bin/env python3
"""Wave 28b (RTC): Single-variable PMK8550 RTC wall-clock offset seed on top of
Wave 28 (ba15986) champion base:
  - Preserves 100% of Wave 28 (ba15986): PE_builtin_boot_args (28 static kernel
    tokens), ELDEN_BATTERY (PR #147 read-only, charger SET=0 / writes=0),
    Wave 27 PR #84 3x 4K GPU + Wave 26b INTF_1 anti-tearing + 13.822 GiB RAM +
    8/8 cores + SensorPageHid + kpi_vfs.o DataProtect + 32-service
    disabled.plist (locationd & bluetoothd ENABLED).
  - Pure-scalar ARM64 incremental rebuild of ONLY EldenRtc Native.o inside
    libEldenRtc.a (0 FP/SIMD regression, 0 new __DATA,__mod_init_func):
      * Reads opt-in erto=<u32> / elden-rtc-offset=<u32> boot-arg in prepare()
        and seeds elden_rtc_core_learn(&rtc, raw0 + bootOffset) with zero PMIC
        or SDAM writes so ArmDTPlatform::getGMTTimeOfDay() returns live wall
        time instead of falling back to the kernel build floor (2026-11-10).
  - Adds erto=1793707239 (calibrated from Wave 28 Boot #1/#2 & Stage 5 W1
    continuous PMK8550 1-Hz counter) to DarwinBoot cmdline (491 B -> 507 B).
  - Strictly excludes Wave 29 EldenPen/EldenCamera changes.
"""
from pathlib import Path
import gzip, hashlib, json, os, re, shutil, struct, subprocess, sys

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
    STAGE6, STAGE6_FILES, P15R3, BASE_NATIVE,
    PRELINK_TOOL, ORIG_KC, INPUTS,
    LLVM_AR, LLVM_NM,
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
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave21_p2_rotate import (
    compile_cxx_cc1,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave24c_kbd_bt import (
    NEW_CONSUMER_DESC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave27 import (
    WORK as WAVE27_WORK,
    OUT_WIN as WAVE27_OUT_WIN,
    IMG_NAME as WAVE27_IMG_NAME,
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
    WORK as WAVE28_WORK,
    OUT_WIN as WAVE28_OUT_WIN,
    IMG_NAME as WAVE28_IMG_NAME,
    BUILTIN_KERNEL_ARGS,
    BUILTIN_BOOT_ARGS_STR,
    BUILTIN_BOOT_ARG_KEYS,
    MANDATORY_CMDLINE_TOKENS,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28b-rtc")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28b-rtc-20261203"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28b-rtc.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28b-rtc.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28b (RTC-WallClock-Seed)"

# Measured PMK8550 continuous 1-Hz counter offset (unix_utc - raw0):
#   2026-11-29 16:54:29Z (Stage 5 W1): raw0=0x00228bdc -> 1793707241
#   2026-12-03 11:10:09Z (Wave 28 B1): raw0=0x0027812a -> 1793707239
#   2026-12-03 11:15:25Z (Wave 28 B2): raw0=0x00278266 -> 1793707239
RTC_OFFSET_SEC = 1793707239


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

    # Verify worktree EldenRtc/Native.cpp has opt-in erto offset seeding
    rtc_src = WORKTREE / "drivers/EldenRtc/Native.cpp"
    rtc_text = rtc_src.read_text(encoding="utf-8")
    for needle in (
        'PE_parse_boot_argn("elden-rtc-offset"',
        'PE_parse_boot_argn("erto"',
        "elden_rtc_core_learn(&rtc,seeded)",
        "ELDEN_RTC offset-seed",
        "ELDEN_RTC wall-clock",
    ):
        assert needle in rtc_text, f"Missing expected RTC offset-seed code in Native.cpp: {needle}"
    print(f"[OK] Verified worktree EldenRtc/Native.cpp ({sha_file(rtc_src)[:16]}...)")

    # ------------------------------------------------------------------
    # 2. Pure-scalar ARM64 rebuild of ONLY Native.o inside libEldenRtc.a
    # ------------------------------------------------------------------
    w28_kdir = WAVE28_WORK / "kernel"
    w28_lcmd = json.loads((w28_kdir / "link-command.json").read_text())
    rtc_force_arg = next(x for x in w28_lcmd if x.endswith("/libEldenRtc.a"))
    old_rtc_ar = Path(rtc_force_arg.split("-Wl,-force_load,", 1)[1])
    assert old_rtc_ar.is_file(), f"Missing Wave 28 libEldenRtc.a: {old_rtc_ar}"

    rtc_ar_dir = OUT / "rtc_ar"
    rtc_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_rtc_ar)], "rtc-extract", OUT, cwd=rtc_ar_dir)
    old_native_obj = OUT / "Native.old.o"
    shutil.copy2(rtc_ar_dir / "Native.o", old_native_obj)

    new_native_obj = rtc_ar_dir / "Native.o"
    compile_cxx_cc1(
        BASE_NATIVE,
        "/NativeHidInput.cpp",
        rtc_src,
        new_native_obj,
        [WORKTREE / "drivers/EldenRtc"],
        OUT,
        "rtc-native",
    )

    # Verify 0 new __DATA,__mod_init_func and 0 FP/SIMD regression vs baseline Native.o
    old_init = sections(old_native_obj).get("__DATA/__mod_init_func")
    new_init = sections(new_native_obj).get("__DATA/__mod_init_func")
    assert new_init == old_init, f"__DATA,__mod_init_func changed: old={old_init}, new={new_init}"
    check_zero_fp_simd_diff(old_native_obj, new_native_obj, "EldenRtc/Native.o")
    new_native_bytes = new_native_obj.read_bytes()
    assert b"ELDEN_RTC offset-seed" in new_native_bytes
    assert b"ELDEN_RTC wall-clock" in new_native_bytes
    new_native_sha = sha_file(new_native_obj)
    old_native_sha = sha_file(old_native_obj)
    assert new_native_sha != old_native_sha, "Native.o SHA256 did not change!"

    rtc_members = sorted(
        p.name for p in rtc_ar_dir.iterdir()
        if p.is_file() and p.suffix == ".o"
    )
    assert rtc_members == ["Core.o", "Native.o", "Owner.o", "Spmi.o"], f"Unexpected rtc_ar members: {rtc_members}"
    new_rtc_ar = rtc_ar_dir / "libEldenRtc.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_rtc_ar, *rtc_members], "rtc-ar", OUT, cwd=rtc_ar_dir)
    print(
        f"[OK] libEldenRtc.a rebuilt (0 FP/SIMD diff, 0 new mod_init): "
        f"Native.o={new_native_sha[:16]}... (old={old_native_sha[:16]}...)"
    )

    # ------------------------------------------------------------------
    # 3. Relink native.macho (swapping ONLY libEldenRtc.a on top of Wave 28)
    # ------------------------------------------------------------------
    lcmd = [
        (f"-Wl,-force_load,{new_rtc_ar}" if x == rtc_force_arg else x)
        for x in w28_lcmd
    ]
    assert f"-Wl,-force_load,{new_rtc_ar}" in lcmd
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        NEW_CONSUMER_DESC,
        b"com.unixnu.dataprotect-class",
        b"AppleRawExternalConnected",
        b"EldenAdapterMeasuredWatts",
        b"ELDEN_BATTERY published cycle=",
        BUILTIN_BOOT_ARGS_STR.encode("ascii"),
        LOG_MARKER.encode("ascii"),
        b"ELDEN_RTC offset-seed",
        b"ELDEN_RTC wall-clock",
        bytes.fromhex(PR84_ARTIFACTS["adrenoprobed"]["cdhash"]),
    ):
        assert marker in native_bytes, f"Missing expected marker in native.macho: {marker[:64]!r}"
    w28b_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified: {w28b_native_sha}")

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
    assert b"ELDEN_RTC offset-seed" in ek_bytes
    assert b"ELDEN_RTC wall-clock" in ek_bytes
    w28b_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w28b_entry_sha}")

    # ------------------------------------------------------------------
    # 4. Reuse Wave 28's UNMODIFIED ADT, TrustCache, and PR #84 GPUAddon
    # ------------------------------------------------------------------
    w28_img = WAVE28_OUT_WIN / WAVE28_IMG_NAME
    assert w28_img.is_file(), f"Missing Wave 28 image: {w28_img}"
    w28_img_sha = sha_file(w28_img)
    w28_raw = w28_img.read_bytes()
    w28_ksz = struct.unpack_from("<I", w28_raw, 8)[0]
    w28_decomp = gzip.decompress(w28_raw[4096:4096 + w28_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28_fat = Fat(w28_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w28_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w28_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w28_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert bytes.fromhex(EXPECTED_ORIG_LC_CDHASH) in trust_bytes
    assert bytes.fromhex(STRIPPED_LC_CDHASH) not in trust_bytes
    for label, spec in PR84_ARTIFACTS.items():
        assert bytes.fromhex(spec["cdhash"]) in trust_bytes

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
    # 5. Boot-args: Wave 28 slimmed cmdline + erto=<RTC_OFFSET_SEC>
    # ------------------------------------------------------------------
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
        "sh=600",
        "elden-gpu",
        f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon",
        "ecp=4",
        "m2v-lazy-staging=0",
        "elden-early-wdt=1",
        "elden-tear-wait=1",
        f"erto={RTC_OFFSET_SEC}",
    ])
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 1023, f"boot-args too long: {boot_args_bytes} B"
    for req_tok in MANDATORY_CMDLINE_TOKENS + (f"erto={RTC_OFFSET_SEC}",):
        assert req_tok in new_args.split(), f"Required boot-arg missing: {req_tok}"
    assert any(t in new_args.split() for t in ("ert", "ert=1", "elden-rtc", "elden-rtc=1")), f"RTC boot-arg missing in {new_args}"
    assert "epn=1" not in new_args.split() and "elden-pen=1" not in new_args.split()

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
    assert b"ELDEN_RTC offset-seed" in rb_kernel
    assert b"ELDEN_RTC wall-clock" in rb_kernel

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "flashed_to_device": False,
        "wave": "wave28b-rtc-wallclock",
        "baseline_commit": "ba15986",
        "baseline_wave28_sha256": w28_img_sha,
        "rtc_wallclock_seed": {
            "boot_arg": f"erto={RTC_OFFSET_SEC}",
            "offset_seconds": RTC_OFFSET_SEC,
            "pmic_writes": 0,
            "sdam_writes": 0,
            "native_cpp_sha256": sha_file(rtc_src),
        },
        "rebuilt_scalar_objects": {
            "EldenRtc/Native.o": new_native_sha,
            "EldenRtc/Native.old.o": old_native_sha,
            "libEldenRtc.a": sha_file(new_rtc_ar),
            "native.macho": w28b_native_sha,
            "entry_kernel.macho": w28b_entry_sha,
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
        f"boot_args={boot_args_bytes}B erto={RTC_OFFSET_SEC}"
    )


if __name__ == "__main__":
    main()
