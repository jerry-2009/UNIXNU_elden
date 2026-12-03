#!/usr/bin/env python3
"""Wave 28c (Touch IOProbeScore=10000): Single-variable baseline touch fix on
top of Wave 28b RTC (5f5ce82) champion base:
  - Preserves 100% of Wave 28b (5f5ce82): PMK8550 RTC wall-clock seed
    (erto=1793707239), PE_builtin_boot_args (507 B cmdline), ELDEN_BATTERY
    (PR #147 read-only, charger SET=0 / writes=0), Wave 27 PR #84 3x 4K GPU +
    Wave 26b INTF_1 anti-tearing + 13.822 GiB RAM + 8/8 cores + SensorPageHid
    + kpi_vfs.o DataProtect + 32-service disabled.plist (locationd & bluetoothd
    ENABLED) + pure Consumer Control descriptor (no keyboard 0x01/0x06).
  - Pure-scalar ARM64 incremental rebuild of ONLY NativeHidInput.late.o inside
    libNativeLegacyDisplay.late.a (0 FP/SIMD regression, 0 new __DATA,__mod_init_func):
      * Sets exact VendorID=0x17EF + ProductID=0x3653 on NativeHidInput touch
        digitizer and registers a strictly scoped IOHIDEventDriver personality
        (IOProbeScore=10000, VendorID=0x17EF, ProductID=0x3653,
        DeviceUsagePairs=[{0x0D, 0x04}]) via gIOCatalogue->addDrivers() before
        IOHIDDevice::start(), beating DriverKit AppleUserHIDEventDriver (score 1)
        and default IOHIDEventDriver (score 0) without wildcarding or re-adding
        any keyboard collection.
      * Calls self->hasEventDriverCached() in touchOnly tick() so edge::install()
        hooks IOHIDEventDriver's vtable immediately upon attachment (edge=1,...).
  - Strictly excludes Wave 29 / 29b EldenPen/EldenCamera changes.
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
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave24c_kbd_bt import (
    ACTIVE_HID_SRC,
    EXPECTED_ACTIVE_HID_SHA,
    OLD_KBD_DESC_PREFIX,
    NEW_CONSUMER_DESC,
    OLD_HID_DESC_BLOCK,
    NEW_HID_DESC_BLOCK,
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
    WORK as WAVE28B_WORK,
    OUT_WIN as WAVE28B_OUT_WIN,
    IMG_NAME as WAVE28B_IMG_NAME,
    RTC_OFFSET_SEC,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28c-touch-probescore")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28c-touch-probescore-20261203"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28c-touch-probescore.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28c-touch-probescore.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28c (Touch-IOProbeScore10000)"

TOUCH_VID = 0x17EF
TOUCH_PID = 0x3653
TOUCH_PROBE_SCORE = 10000

INCLUDE_OLD = """#include <libkern/c++/OSString.h>
#include <libkern/c++/OSIterator.h>"""

INCLUDE_NEW = """#include <libkern/c++/OSArray.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSString.h>
#include <libkern/c++/OSIterator.h>
class IOCatalogue;
extern IOCatalogue *gIOCatalogue;
extern "C" bool elden_touch_catalogue_add(IOCatalogue *,OSArray *,bool) __asm__("__ZN11IOCatalogue10addDriversEP7OSArrayb");"""

PERSONALITY_HELPER = """}  // namespace edge
static constexpr uint32_t kEldenTouchVendorID=0x17efu;
static constexpr uint32_t kEldenTouchProductID=0x3653u;
static constexpr uint32_t kEldenTouchProbeScore=10000u;
static bool registerTouchEventDriverPersonality() {
    static bool registered=false;
    if(registered)return true;
    if(!gIOCatalogue)return false;
    OSDictionary *dict=OSDictionary::withCapacity(8);
    OSDictionary *pair=OSDictionary::withCapacity(2);
    OSArray *pairs=OSArray::withCapacity(1);
    OSArray *personalities=OSArray::withCapacity(1);
    const OSNumber *page=OSNumber::withNumber(0x0du,32);
    const OSNumber *usage=OSNumber::withNumber(0x04u,32);
    const OSNumber *vendor=OSNumber::withNumber(kEldenTouchVendorID,32);
    const OSNumber *product=OSNumber::withNumber(kEldenTouchProductID,32);
    const OSNumber *score=OSNumber::withNumber(kEldenTouchProbeScore,32);
    const OSString *ioClass=OSString::withCString("IOHIDEventDriver");
    const OSString *provider=OSString::withCString("IOHIDInterface");
    const OSString *bundle=OSString::withCString("com.apple.iokit.IOHIDFamily");
    bool ok=dict && pair && pairs && personalities && page && usage &&
            vendor && product && score && ioClass && provider && bundle;
    if(ok) {
        ok=pair->setObject("DeviceUsagePage",page) &&
           pair->setObject("DeviceUsage",usage) &&
           pairs->setObject(pair) &&
           dict->setObject("IOClass",ioClass) &&
           dict->setObject("IOProviderClass",provider) &&
           dict->setObject("CFBundleIdentifier",bundle) &&
           dict->setObject("IOProbeScore",score) &&
           dict->setObject("VendorID",vendor) &&
           dict->setObject("ProductID",product) &&
           dict->setObject("DeviceUsagePairs",pairs) &&
           personalities->setObject(dict) &&
           elden_touch_catalogue_add(gIOCatalogue,personalities,false);
    }
    OSSafeReleaseNULL(personalities);OSSafeReleaseNULL(dict);OSSafeReleaseNULL(pair);OSSafeReleaseNULL(pairs);
    OSSafeReleaseNULL(page);OSSafeReleaseNULL(usage);OSSafeReleaseNULL(vendor);OSSafeReleaseNULL(product);
    OSSafeReleaseNULL(score);OSSafeReleaseNULL(ioClass);OSSafeReleaseNULL(provider);OSSafeReleaseNULL(bundle);
    if(ok)registered=true;
    char line[160];
    int n=snprintf(line,sizeof(line),"\\nELDEN_TOUCH_PERSONALITY add=%u score=%u vid=0x%04x pid=0x%04x usage=0x0d,0x04\\n",
        (unsigned)ok,(unsigned)kEldenTouchProbeScore,(unsigned)kEldenTouchVendorID,(unsigned)kEldenTouchProductID);
    if(n>0 && (unsigned)n<sizeof(line))edge::elden_usb_preview_line(line,(unsigned)n);
    return ok;
}"""

START_TOUCH_OLD = '        if(touchOnly||touchEnabled){setProperty("Built-In",true);setProperty("DisplayIntegrated",true);setProperty("DigitizerCollectionDispatch",true);}'
START_TOUCH_NEW = """        if(touchOnly||touchEnabled){
            setProperty("VendorID",(unsigned long long)kEldenTouchVendorID,32);
            setProperty("ProductID",(unsigned long long)kEldenTouchProductID,32);
            setProperty("Built-In",true);
            setProperty("DisplayIntegrated",true);
            setProperty("DigitizerCollectionDispatch",true);
            registerTouchEventDriverPersonality();
        }"""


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

    # Verify worktree gui-build NativeHidInput.cpp matches Wave 28c contract
    gui_hid_path = WORKTREE / "profiles/gui-build/sources/a09dd7056f4855b4/NativeHidInput.cpp"
    gui_hid_text = gui_hid_path.read_text(encoding="utf-8")
    for needle in (
        NEW_HID_DESC_BLOCK,
        'setProperty("Built-In",true);',
        "kEldenTouchProbeScore=10000u",
        "registerTouchEventDriverPersonality()",
        "ELDEN_TOUCH_PERSONALITY",
    ):
        assert needle in gui_hid_text, f"Missing expected Wave 28c snippet in gui-build NativeHidInput.cpp: {needle[:64]}"
    print(f"[OK] Verified worktree NativeHidInput.cpp ({sha_file(gui_hid_path)[:16]}...)")

    # ------------------------------------------------------------------
    # 2. Pure-scalar ARM64 rebuild of ONLY NativeHidInput.late.o inside
    #    libNativeLegacyDisplay.late.a on top of Wave 28b (5f5ce82)
    # ------------------------------------------------------------------
    w28b_kdir = WAVE28B_WORK / "kernel"
    w28b_lcmd = json.loads((w28b_kdir / "link-command.json").read_text())
    disp_args = [s for s in w28b_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a")]
    assert len(disp_args) == 1
    old_disp_ar = Path(disp_args[0].split(",", 2)[2])
    assert old_disp_ar.is_file(), f"Missing Wave 28b libNativeLegacyDisplay.late.a: {old_disp_ar}"

    assert ACTIVE_HID_SRC.is_file(), f"Missing active NativeHidInput.cpp: {ACTIVE_HID_SRC}"
    assert sha_file(ACTIVE_HID_SRC) == EXPECTED_ACTIVE_HID_SHA, "Active NativeHidInput.cpp SHA256 mismatch"
    hid_src_text = ACTIVE_HID_SRC.read_text(encoding="utf-8")

    # Apply Wave 24c pure Consumer Control + Built-In=true
    assert OLD_HID_DESC_BLOCK in hid_src_text
    hid_src_text = hid_src_text.replace(OLD_HID_DESC_BLOCK, NEW_HID_DESC_BLOCK, 1)
    old_start_hook = 'if(!setProperty("HIDDefaultBehavior",true))return false;'
    new_start_hook = 'if(!setProperty("HIDDefaultBehavior",true))return false;\n        setProperty("Built-In",true);'
    assert hid_src_text.count(old_start_hook) == 1
    hid_src_text = hid_src_text.replace(old_start_hook, new_start_hook, 1)

    # Apply Wave 28c exact IOProbeScore=10000 personality + tick edge::install
    assert hid_src_text.count(INCLUDE_OLD) == 1
    hid_src_text = hid_src_text.replace(INCLUDE_OLD, INCLUDE_NEW, 1)
    assert hid_src_text.count("}  // namespace edge") == 1
    hid_src_text = hid_src_text.replace("}  // namespace edge", PERSONALITY_HELPER, 1)
    old_tick_touch = "if(self->touchOnly){source->setTimeoutMS(1000);return;}"
    new_tick_touch = "if(self->touchOnly){self->hasEventDriverCached();source->setTimeoutMS(1000);return;}"
    assert hid_src_text.count(old_tick_touch) == 1
    hid_src_text = hid_src_text.replace(old_tick_touch, new_tick_touch, 1)
    assert hid_src_text.count(START_TOUCH_OLD) == 1
    hid_src_text = hid_src_text.replace(START_TOUCH_OLD, START_TOUCH_NEW, 1)

    new_hid_src = OUT / "NativeHidInput.cpp"
    new_hid_src.write_text(hid_src_text, encoding="utf-8")

    old_hid_obj = OUT / "NativeHidInput.late.old.o"
    old_hid_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeHidInput.late.o"]))
    assert NEW_CONSUMER_DESC in old_hid_obj.read_bytes()
    assert OLD_KBD_DESC_PREFIX not in old_hid_obj.read_bytes()

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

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
    assert NEW_CONSUMER_DESC in new_hid_raw
    assert OLD_KBD_DESC_PREFIX not in new_hid_raw
    for marker in (
        b"ELDEN_TOUCH_PERSONALITY add=%u score=%u vid=0x%04x pid=0x%04x usage=0x0d,0x04",
        b"IOProbeScore",
        b"DeviceUsagePairs",
        b"com.apple.iokit.IOHIDFamily",
    ):
        assert marker in new_hid_raw, f"Missing marker in NativeHidInput.late.o: {marker!r}"
    hid_nm = subprocess.check_output([str(LLVM_NM), str(new_hid_obj)], text=True)
    for sym in (
        "_native_touch_set_sink",
        "_native_buttons_set_sink",
        "__GLOBAL__sub_I_NativeHidInput.cpp",
        "_gIOCatalogue",
        "__ZN11IOCatalogue10addDriversEP7OSArrayb",
    ):
        assert sym in hid_nm, f"Missing symbol {sym} in NativeHidInput.late.o"
    new_hid_sha = sha_file(new_hid_obj)
    old_hid_sha = sha_file(old_hid_obj)
    assert new_hid_sha != old_hid_sha

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_hid_obj, disp_ar_dir / "NativeHidInput.late.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar", OUT, cwd=disp_ar_dir)
    print(
        f"[OK] libNativeLegacyDisplay.late.a rebuilt (0 FP/SIMD diff, 0 new mod_init): "
        f"NativeHidInput.late.o={new_hid_sha[:16]}... (old={old_hid_sha[:16]}...)"
    )

    # ------------------------------------------------------------------
    # 3. Relink native.macho (swapping ONLY libNativeLegacyDisplay.late.a on top of Wave 28b)
    # ------------------------------------------------------------------
    lcmd = [
        (f"-Wl,-force_load,{new_disp_ar}" if x == disp_args[0] else x)
        for x in w28b_lcmd
    ]
    assert f"-Wl,-force_load,{new_disp_ar}" in lcmd
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        NEW_CONSUMER_DESC,
        b"ELDEN_TOUCH_PERSONALITY add=%u score=%u vid=0x%04x pid=0x%04x usage=0x0d,0x04",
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
    w28c_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified: {w28c_native_sha}")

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
    assert b"ELDEN_TOUCH_PERSONALITY add=%u score=%u vid=0x%04x pid=0x%04x usage=0x0d,0x04" in ek_bytes
    assert b"ELDEN_RTC wall-clock" in ek_bytes
    w28c_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w28c_entry_sha}")

    # ------------------------------------------------------------------
    # 4. Reuse Wave 28b's UNMODIFIED ADT, TrustCache, and PR #84 GPUAddon
    # ------------------------------------------------------------------
    w28b_img = WAVE28B_OUT_WIN / WAVE28B_IMG_NAME
    assert w28b_img.is_file(), f"Missing Wave 28b image: {w28b_img}"
    w28b_img_sha = sha_file(w28b_img)
    w28b_raw = w28b_img.read_bytes()
    w28b_ksz = struct.unpack_from("<I", w28b_raw, 8)[0]
    w28b_decomp = gzip.decompress(w28b_raw[4096:4096 + w28b_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28b_fat = Fat(w28b_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w28b_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w28b_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w28b_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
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
    # 5. Boot-args: Identical to Wave 28b (507 B, preserving erto=1793707239)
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
    assert b"ELDEN_TOUCH_PERSONALITY add=%u score=%u vid=0x%04x pid=0x%04x usage=0x0d,0x04" in rb_kernel

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "flashed_to_device": False,
        "wave": "wave28c-touch-probescore",
        "baseline_commit": "5f5ce82",
        "baseline_wave28b_sha256": w28b_img_sha,
        "touch_probescore_fix": {
            "io_class": "IOHIDEventDriver",
            "io_provider_class": "IOHIDInterface",
            "cf_bundle_identifier": "com.apple.iokit.IOHIDFamily",
            "io_probe_score": TOUCH_PROBE_SCORE,
            "vendor_id": f"0x{TOUCH_VID:04X}",
            "product_id": f"0x{TOUCH_PID:04X}",
            "device_usage_pairs": [{"DeviceUsagePage": "0x0D", "DeviceUsage": "0x04"}],
            "keyboard_collection_excluded": True,
            "tick_edge_install_eager": True,
            "gui_native_hid_cpp_sha256": sha_file(gui_hid_path),
        },
        "rebuilt_scalar_objects": {
            "NativeHidInput.late.o": new_hid_sha,
            "NativeHidInput.late.old.o": old_hid_sha,
            "libNativeLegacyDisplay.late.a": sha_file(new_disp_ar),
            "native.macho": w28c_native_sha,
            "entry_kernel.macho": w28c_entry_sha,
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
        f"boot_args={boot_args_bytes}B score={TOUCH_PROBE_SCORE} vid=0x{TOUCH_VID:04X} pid=0x{TOUCH_PID:04X}"
    )


if __name__ == "__main__":
    main()
