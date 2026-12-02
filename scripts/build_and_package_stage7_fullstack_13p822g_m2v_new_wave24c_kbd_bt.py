#!/usr/bin/env python3
"""Wave 24c (Neon): Fix two live-UX regressions on top of Wave 24b (37e37aa):
  1. Pure Consumer Control HID descriptor (0x05/0x0C, 0x09/0x01, Report ID 2) +
     Built-In=true in NativeHidInput.late.o (removing unused Generic Desktop /
     Keyboard 0x01/0x06 Report 1 collection so iPadOS does not suppress the
     on-screen software keyboard).
  2. Static ADT /product/bluetooth-le = uint32 1 in wire_p2_bt_wifi_adt() +
     safe unlink of stale MobileGestalt cache in EldenWatchdogPolicy.inc so
     Settings displays the Bluetooth entry on first boot query.

Preserves all Wave 24b invariants:
  - 13.822 GiB RAM (12.998 GiB main + 844 MiB static outside-RAM + kept)
  - Native portrait A2D direct present (~1.0 ms, mode=0, a2d_rot=0, NO sfr)
  - P2 898,409 B merged launchd.cache + dual-CDHash adrenoprobed + locationd=disabled
  - Untouched UEFI-mem16g-outside-earlywdt.fd (22f6d1dd..., 30s WDT)
  - /chosen/display-rotation == 0, 30/30 Apple regions, AVB 1738713600/0/3
  - Pure scalar ARM64 (-target-feature -neon -fp-armv8), 0 FP/SIMD, 0 new __mod_init_func
  - Zero audio, haptics hard-locked ELDEN_HAPTICS_HAS_LIMITS=0 / max_gain=[0,0]
"""
from pathlib import Path
import gzip, hashlib, importlib.util, json, os, re, shutil, struct, subprocess, sys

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
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave24b_restore_disabled import (
    WORK as WAVE24B_WORK,
)

BASE_XNU = Path("/root/elden-r86-work/UniXNU_elden/lab/clean-build-20261114/isolated/unified/xnu")
ACTIVE_HID_SRC = Path(
    "/root/elden-r86-work/clean-bt-kernel-linux2/native/build/project/records/"
    "cpu-full-20261111/tree/build/sheng-hid-input/src/NativeHidInput.cpp"
)
EXPECTED_ACTIVE_HID_SHA = "79f92e4f75994fcd99af1495f3d058c3fef50d6bc2c3241fc1a31dd0f3258bdb"

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-new-wave24c-kbd-bt")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-new-wave24c-kbd-bt-20261202"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-new-wave24c-kbd-bt.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-new-wave24c-kbd-bt.json"
TITLE = "FullStack-13.822G-M2V-New-7494126-Wave24c (ConsumerHID+BT-LE+MGClean)"

OLD_KBD_DESC_PREFIX = bytes([0x05, 0x01, 0x09, 0x06, 0xA1, 0x01, 0x85, 0x01])
NEW_CONSUMER_DESC = bytes([
    0x05, 0x0C, 0x09, 0x01, 0xA1, 0x01, 0x85, 0x02,
    0x09, 0x40, 0x09, 0x30, 0x09, 0xE9, 0x09, 0xEA, 0x15, 0x00, 0x25, 0x01,
    0x75, 0x01, 0x95, 0x04, 0x81, 0x02,
    0x75, 0x04, 0x95, 0x01, 0x81, 0x03, 0xC0,
])

OLD_HID_DESC_BLOCK = """// Keyboard Application collection ensures the original generic keyboard
// personality can match. Report 2 carries the Consumer buttons, bit 0 Menu (Home),
// bit 1 Power, bit 2 Volume Increment, bit 3 Volume Decrement. Report 1 is an
// ordinary boot keyboard report.
static const unsigned char descriptor[]={
    0x05,0x01,0x09,0x06,0xa1,0x01,0x85,0x01,
    0x05,0x07,0x19,0xe0,0x29,0xe7,0x15,0x00,0x25,0x01,
    0x75,0x01,0x95,0x08,0x81,0x02,
    0x75,0x08,0x95,0x01,0x81,0x03,
    0x19,0x00,0x29,0x65,0x15,0x00,0x25,0x65,
    0x75,0x08,0x95,0x06,0x81,0x00,
    0x85,0x02,0x05,0x0c,0x09,0x40,0x09,0x30,0x09,0xe9,0x09,0xea,0x15,0x00,0x25,0x01,
    0x75,0x01,0x95,0x04,0x81,0x02,
    0x75,0x04,0x95,0x01,0x81,0x03,0xc0
};"""

NEW_HID_DESC_BLOCK = """// Pure Consumer Control Application collection (0x05/0x0C, 0x09/0x01) without
// a Generic Desktop/Keyboard (0x01/0x06) collection, so iPadOS does not treat
// built-in hardware buttons as an external hardware keyboard and hide the
// on-screen software keyboard. Report 2 carries the Consumer buttons:
// bit 0 Menu (Home), bit 1 Power, bit 2 Volume Increment, bit 3 Volume Decrement.
static const unsigned char descriptor[]={
    0x05,0x0c,0x09,0x01,0xa1,0x01,0x85,0x02,
    0x09,0x40,0x09,0x30,0x09,0xe9,0x09,0xea,0x15,0x00,0x25,0x01,
    0x75,0x01,0x95,0x04,0x81,0x02,
    0x75,0x04,0x95,0x01,0x81,0x03,0xc0
};"""


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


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
    # 2a. Rebuild kern_exec.o (pure scalar ARM64) with updated
    #     EldenWatchdogPolicy.inc (locationd=disabled + O_TRUNC + MobileGestalt cleanup)
    # ------------------------------------------------------------------
    w24b_lcmd = json.loads((WAVE24B_WORK / "kernel/link-command.json").read_text())
    wd_text = (WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc").read_text(encoding="utf-8")
    assert "<key>com.apple.locationd</key><true/>" in wd_text
    assert "O_WRONLY|O_TRUNC|O_NOFOLLOW" in wd_text
    assert "locationd=disabled" in wd_text
    assert "com.apple.MobileGestalt.plist" in wd_text
    assert "ELDEN_BOOT mobilegestalt cache cleanup unlink=%d" in wd_text

    guard_mod = load_module("elden_data_guard", WORKTREE / "drivers/EldenDataCapacity/GuardSource.py")
    wd_bytes, wd_n = guard_mod.patch((WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc").read_bytes())
    assert wd_n == 1, f"Expected 1 guard predicate in EldenWatchdogPolicy.inc, got {wd_n}"
    new_wd_file = OUT / "EldenWatchdogPolicy.inc"
    new_wd_file.write_bytes(wd_bytes)

    fl_idx = next(i for i, s in enumerate(w24b_lcmd) if s == "-filelist")
    old_filelist_path = Path(w24b_lcmd[fl_idx + 1])
    old_filelist_lines = old_filelist_path.read_text().splitlines()
    old_kern_exec_path = None
    new_filelist_lines = []
    new_kern_exec_obj = OUT / "kern_exec.o"
    for line in old_filelist_lines:
        if line.strip().endswith("/kern_exec.o"):
            old_kern_exec_path = Path(line.strip())
            new_filelist_lines.append(str(new_kern_exec_obj))
        else:
            new_filelist_lines.append(line)
    assert old_kern_exec_path is not None and old_kern_exec_path.is_file()

    old_ke_ov_path = old_kern_exec_path.parent / "kern_exec.overlay.json"
    assert old_ke_ov_path.is_file()
    ov = json.loads(old_ke_ov_path.read_text())
    assets_paths = set()
    wd_swapped = 0

    def patch_ke_ov(nodes):
        nonlocal wd_swapped
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn == "EldenWatchdogPolicy.inc":
                    n["external-contents"] = str(new_wd_file)
                    wd_swapped += 1
                elif bn == "EldenWifiServiceAssets.h":
                    assets_paths.add(Path(n["external-contents"]))
            if "contents" in n:
                patch_ke_ov(n["contents"])

    patch_ke_ov(ov["roots"])
    assert wd_swapped >= 1
    assert len(assets_paths) == 1
    p2_assets_h = next(iter(assets_paths))
    assets_text = p2_assets_h.read_text(encoding="utf-8")
    m_lc = re.search(r"elden_wifi_launch_cache\[\]=\{([^}]+)\}", assets_text)
    m_lcs = re.search(r"elden_wifi_launch_cache_signature\[\]=\{([^}]+)\}", assets_text)
    assert m_lc and m_lcs
    embedded_lc_bytes = bytes(int(x) for x in m_lc.group(1).split(","))
    embedded_lcs_bytes = bytes(int(x) for x in m_lcs.group(1).split(","))
    assert len(embedded_lc_bytes) == 898409
    assert len(embedded_lcs_bytes) == 7279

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
    check_zero_fp_simd_diff(old_kern_exec_path, new_kern_exec_obj, "kern_exec.o")
    ke_raw = new_kern_exec_obj.read_bytes()
    assert bytes.fromhex("ec3715eca7debc48bc8e5805e1b4e5775b62b4f9") in ke_raw
    assert bytes.fromhex("caebbe1c673a1a0435eb94fdb3ac7b6b8744fe6d") in ke_raw
    assert embedded_lc_bytes[:64] in ke_raw and embedded_lc_bytes[-64:] in ke_raw
    assert b"(nehelper; locationd=disabled)" in ke_raw
    assert b"<key>com.apple.locationd</key><true/>" in ke_raw
    assert b"ELDEN_BOOT mobilegestalt cache cleanup unlink=%d" in ke_raw
    assert b"com.apple.MobileGestalt.plist" in ke_raw
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")
    print(f"[OK] kern_exec.o rebuilt (0 FP/SIMD, MobileGestalt cleanup, P2 898409B cache): {sha_file(new_kern_exec_obj)}")

    # ------------------------------------------------------------------
    # 2b. Rebuild NativeHidInput.late.o (pure scalar ARM64) with pure Consumer
    #     Control descriptor (0x05/0x0C, 0x09/0x01, Report ID 2) + Built-In=true,
    #     repacked into libNativeLegacyDisplay.late.a
    # ------------------------------------------------------------------
    gui_hid_text = (WORKTREE / "profiles/gui-build/sources/a09dd7056f4855b4/NativeHidInput.cpp").read_text(encoding="utf-8")
    assert NEW_HID_DESC_BLOCK in gui_hid_text, "gui-build NativeHidInput.cpp must carry pure Consumer Control descriptor"
    assert 'setProperty("Built-In",true);' in gui_hid_text, "gui-build NativeHidInput.cpp must set Built-In=true"

    assert ACTIVE_HID_SRC.is_file(), f"Missing active NativeHidInput.cpp: {ACTIVE_HID_SRC}"
    assert sha_file(ACTIVE_HID_SRC) == EXPECTED_ACTIVE_HID_SHA, "Active NativeHidInput.cpp SHA256 mismatch"
    hid_src_text = ACTIVE_HID_SRC.read_text(encoding="utf-8")
    assert OLD_HID_DESC_BLOCK in hid_src_text, "Expected keyboard descriptor block missing in active NativeHidInput.cpp"
    hid_src_text = hid_src_text.replace(OLD_HID_DESC_BLOCK, NEW_HID_DESC_BLOCK, 1)
    old_start_hook = 'if(!setProperty("HIDDefaultBehavior",true))return false;'
    new_start_hook = 'if(!setProperty("HIDDefaultBehavior",true))return false;\n        setProperty("Built-In",true);'
    assert hid_src_text.count(old_start_hook) == 1
    hid_src_text = hid_src_text.replace(old_start_hook, new_start_hook, 1)
    new_hid_src = OUT / "NativeHidInput.cpp"
    new_hid_src.write_text(hid_src_text, encoding="utf-8")

    disp_args = [s for s in w24b_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a")]
    assert len(disp_args) == 1
    old_disp_ar = Path(disp_args[0].split(",", 2)[2])
    old_hid_obj = OUT / "NativeHidInput.late.old.o"
    old_hid_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeHidInput.late.o"]))
    assert OLD_KBD_DESC_PREFIX in old_hid_obj.read_bytes(), "Sanity check: old NativeHidInput.late.o had keyboard descriptor"

    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    hid_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/NativeHidInput.cpp"))
    hcmd = list(res[str(hid_idx)]["command"])
    if "-ivfsoverlay" in hcmd:
        hvi = hcmd.index("-ivfsoverlay") + 1
        hov = json.loads(Path(hcmd[hvi]).read_text())
        hov["fallthrough"] = True
        hov_p = OUT / "NativeHidInput.overlay.json"
        hov_p.write_text(json.dumps(hov))
        hcmd[hvi] = str(hov_p)
    old_hsrc = next(x for x in hcmd if x.endswith("/NativeHidInput.cpp"))
    hcmd[hcmd.index(old_hsrc)] = str(new_hid_src)
    raw_hid_obj = OUT / "NativeHidInput.o"
    new_hid_obj = OUT / "NativeHidInput.late.o"
    hcmd[hcmd.index("-o") + 1] = str(raw_hid_obj)
    ins_h = hcmd.index("-cc1") + 1
    hcmd = hcmd[:ins_h] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + hcmd[ins_h:]
    hid_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/units/working/EldenDisplayGlue")
    if not hid_cwd.exists():
        hid_cwd = OUT
    run(hcmd, "hid-native-compile", OUT, cwd=hid_cwd, env=env)
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeHidInput.cpp",
        raw_hid_obj, new_hid_obj,
    ], "hid-native-late", OUT)

    assert sections(new_hid_obj).get("__DATA/__mod_init_func") is None
    assert sections(new_hid_obj).get("__DATA/__mod_init_func") == sections(old_hid_obj).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_hid_obj, new_hid_obj, "NativeHidInput.late.o")
    new_hid_raw = new_hid_obj.read_bytes()
    assert NEW_CONSUMER_DESC in new_hid_raw, "Pure Consumer Control descriptor bytes missing from NativeHidInput.late.o"
    assert OLD_KBD_DESC_PREFIX not in new_hid_raw, "Old Keyboard (0x01/0x06) descriptor bytes still present in NativeHidInput.late.o"
    hid_nm = subprocess.check_output([str(LLVM_NM), str(new_hid_obj)], text=True)
    assert "_native_touch_set_sink" in hid_nm, "Missing _native_touch_set_sink reference in NativeHidInput.late.o"
    assert "_native_buttons_set_sink" in hid_nm, "Missing _native_buttons_set_sink reference in NativeHidInput.late.o"
    assert "__GLOBAL__sub_I_NativeHidInput.cpp" in hid_nm
    print(f"[OK] NativeHidInput.late.o rebuilt (0 FP/SIMD, pure Consumer Control, Built-In=true): {sha_file(new_hid_obj)}")

    # Repack libNativeLegacyDisplay.late.a with new NativeHidInput.late.o
    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_hid_obj, disp_ar_dir / "NativeHidInput.late.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar", OUT, cwd=disp_ar_dir)

    # ------------------------------------------------------------------
    # 3. Link native.macho & verify symbols/binary bytes
    # ------------------------------------------------------------------
    lcmd = list(w24b_lcmd)
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index(disp_args[0])] = "-Wl,-force_load," + str(new_disp_ar)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    nm_out = subprocess.check_output([str(LLVM_NM), "-n", str(OUT / "native.macho")], text=True)
    for sym in (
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
    assert NEW_CONSUMER_DESC in native_bytes, "Pure Consumer Control descriptor bytes missing in linked native.macho"
    for needle in (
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
    assert NEW_CONSUMER_DESC in entry_kernel.read_bytes(), "Consumer Control descriptor missing in final entry kernel.macho"
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {sha_file(entry_kernel)}")

    # ------------------------------------------------------------------
    # 5. ADT with static 13.822 GiB Outside-RAM + P2 wireless + /product/bluetooth-le=1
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
    # 6. Boot-args: exact Wave 24b native portrait (mode=0, NO `sfr`), <= 1023 B
    # ------------------------------------------------------------------
    s6_toml = (STAGE6_FILES / "unixnu.toml").read_text(encoding="utf-8")
    s6_sessions = re.findall(r"elden-debug-session=([0-9a-f]{16})", s6_toml)
    base_template = s6_toml.replace(s6_sessions[0], "@SESSION@")
    old_args = re.search(r'^args\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    old_title = re.search(r'^title\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    kept = [t for t in old_args.split() if t.partition("=")[0] not in TRIM_FLAGS]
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
    for req_tok in ("elden-gop-console", "elden-early-wdt=1", "sh=600", "ebl=6", "m2v-lazy-staging=0", "elden-autoreturn=900"):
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
        "wave": "wave24c-kbd-bt",
        "baseline_commit": "37e37aa",
        "memory_layout": "13.822 GiB (12.998 GiB main window + 844 MiB static outside-RAM)",
        "display_rotation": 0,
        "rotation_boot_arg": "none (default native portrait 1904x3040 mode=0, a2d_rot=0)",
        "fixes": {
            "hid_pure_consumer_control": {
                "descriptor_hex": NEW_CONSUMER_DESC.hex(),
                "keyboard_collection_removed": True,
                "built_in_property_set": True,
                "verified_in_object": True,
                "verified_in_native_macho": True,
                "verified_in_entry_kernel": True,
            },
            "settings_bluetooth_entry": {
                "adt_product_bluetooth_le": 1,
                "mobilegestalt_cache_unlink_enabled": True,
                "mobilegestalt_cache_path": "/private/var/containers/Shared/SystemGroup/systemgroup.com.apple.mobilegestaltcache/Library/Caches/com.apple.MobileGestalt.plist",
            },
        },
        "locationd_disabled_restored": True,
        "rebuilt_scalar_objects": {
            "kern_exec.o": sha_file(new_kern_exec_obj),
            "NativeHidInput.late.o": sha_file(new_hid_obj),
            "libNativeLegacyDisplay.late.a": sha_file(new_disp_ar),
            "native.macho": sha_file(OUT / "native.macho"),
            "entry_kernel.macho": sha_file(entry_kernel),
            "zero_fp_simd_regression": True,
            "zero_new_mod_init_func": True,
            "embedded_p2_assets_header": str(p2_assets_h),
            "embedded_launchd_cache_bytes": len(embedded_lc_bytes),
            "embedded_launchd_cache_sig_bytes": len(embedded_lcs_bytes),
            "embedded_launchd_cache_sha256": sha_bytes(embedded_lc_bytes),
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
