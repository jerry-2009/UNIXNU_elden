#!/usr/bin/env python3
"""Wave 28d (Virtual Keyboard Fix + Zero AppleUserHIDEventDriver): Single-variable
update on top of Wave 28c (8eea8eb) champion base:
  - Preserves 100% of Wave 28c (8eea8eb): Touch IOProbeScore=10000 (0x17EF:0x3653),
    PMK8550 RTC wall-clock seed (erto=1793707239), PE_builtin_boot_args (507 B),
    ELDEN_BATTERY (PR #147 read-only, charger SET=0 / writes=0), Wave 27 PR #84
    3x 4K GPU + Wave 26b INTF_1 anti-tearing + 13.822 GiB RAM + 8/8 cores +
    kpi_vfs.o DataProtect + 32-service disabled.plist (locationd & bluetoothd
    ENABLED) + pure Consumer Control descriptor (no keyboard 0x01/0x06).
  - Pure-scalar ARM64 incremental rebuild of ONLY two objects (0 FP/SIMD
    regression, 0 new __DATA,__mod_init_func):
      1. mot_SensorPageNativeHid.o inside libEldenMotion.a:
         * Sets with_kbd_prefix=0 in newReportDescriptor() so none of the 3
           motion sensors (Accel / Gyro / Orientation) advertise a 0x01/0x06
           physical keyboard collection (fixing iPadOS hiding the on-screen
           virtual keyboard).
         * Assigns VendorID=0x17EF and ProductID=0x5105/0x5106/0x5107 to the 3
           motion sensors and injects strictly scoped IOProbeScore=10000
           IOHIDEventDriver personalities via gIOCatalogue->addDrivers() before
           IOHIDDevice::start().
      2. NativeHidInput.late.o inside libNativeLegacyDisplay.late.a:
         * For the Consumer Control button instance (touchOnly == false,
           0x0C/0x01), sets VendorID=0x17EF, ProductID=0x5102, Transport="GPIO",
           and injects a strictly scoped IOProbeScore=10000 IOHIDEventDriver
           personality so system-wide AppleUserHIDEventDriver drops to 0.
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
    STAGE7_8G_WORK, LAYER1_PATCH, TRIM_FLAGS, verify_earlywdt_uefi_fd,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave19_earlywdt_handoff import (
    UEFI_EARLYWDT_FD, EXPECTED_UEFI_EARLYWDT_SHA,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave20_p2_wireless import (
    verify_dts_wireless_nodes, verify_wave19_shutdown_bindfs,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave21_p2_rotate import (
    compile_cxx_cc1, verify_scalar_no_init,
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
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28c_touch_probescore import (
    WORK as WAVE28C_WORK,
    OUT_WIN as WAVE28C_OUT_WIN,
    IMG_NAME as WAVE28C_IMG_NAME,
    INCLUDE_OLD,
    INCLUDE_NEW,
    START_TOUCH_OLD,
    START_TOUCH_NEW,
    TOUCH_VID,
    TOUCH_PID,
    TOUCH_PROBE_SCORE,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28d-vkbd-zero-dk")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28d-vkbd-zero-dk-20261203"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28d-vkbd-zero-dk.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28d-vkbd-zero-dk.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28d (VKbd+ZeroDK)"

BUTTON_VID = 0x17EF
BUTTON_PID = 0x5102
BUTTON_PROBE_SCORE = 10000
SENSOR_VID = 0x17EF
SENSOR_PIDS = {"accel": 0x5105, "gyro": 0x5106, "orient": 0x5107}
SENSOR_PROBE_SCORE = 10000

PERSONALITY_HELPER_W28D = """}  // namespace edge
static constexpr uint32_t kEldenTouchVendorID=0x17efu;
static constexpr uint32_t kEldenTouchProductID=0x3653u;
static constexpr uint32_t kEldenTouchProbeScore=10000u;
static constexpr uint32_t kEldenButtonVendorID=0x17efu;
static constexpr uint32_t kEldenButtonProductID=0x5102u;
static constexpr uint32_t kEldenButtonProbeScore=10000u;
static bool registerScopedEventDriverPersonality(
    bool &registered,uint32_t vid,uint32_t pid,uint32_t usagePage,uint32_t usageVal,uint32_t probeScore,const char *tag
) {
    if(registered)return true;
    if(!gIOCatalogue)return false;
    OSDictionary *dict=OSDictionary::withCapacity(8);
    OSDictionary *pair=OSDictionary::withCapacity(2);
    OSArray *pairs=OSArray::withCapacity(1);
    OSArray *personalities=OSArray::withCapacity(1);
    const OSNumber *page=OSNumber::withNumber(usagePage,32);
    const OSNumber *usage=OSNumber::withNumber(usageVal,32);
    const OSNumber *vendor=OSNumber::withNumber(vid,32);
    const OSNumber *product=OSNumber::withNumber(pid,32);
    const OSNumber *score=OSNumber::withNumber(probeScore,32);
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
    int n=snprintf(line,sizeof(line),"\\n%s add=%u score=%u vid=0x%04x pid=0x%04x usage=0x%02x,0x%02x\\n",
        tag,(unsigned)ok,(unsigned)probeScore,(unsigned)vid,(unsigned)pid,(unsigned)usagePage,(unsigned)usageVal);
    if(n>0 && (unsigned)n<sizeof(line))edge::elden_usb_preview_line(line,(unsigned)n);
    return ok;
}
static bool registerTouchEventDriverPersonality() {
    static bool registered=false;
    return registerScopedEventDriverPersonality(registered,kEldenTouchVendorID,kEldenTouchProductID,0x0du,0x04u,kEldenTouchProbeScore,"ELDEN_TOUCH_PERSONALITY");
}
static bool registerButtonEventDriverPersonality() {
    static bool registered=false;
    return registerScopedEventDriverPersonality(registered,kEldenButtonVendorID,kEldenButtonProductID,0x0cu,0x01u,kEldenButtonProbeScore,"ELDEN_BUTTON_PERSONALITY");
}"""

TRANSPORT_OLD = 'OSString *newTransportString() const override {return OSString::withCString(touchOnly&&!secondaryHelper()?"SPI":"Virtual");}'
TRANSPORT_NEW = 'OSString *newTransportString() const override {return OSString::withCString(touchOnly&&!secondaryHelper()?"SPI":"GPIO");}'

START_BUTTON_ANCHOR = '        touchEnabled=PE_parse_boot_argn("sheng-touch-hid",&touch,sizeof(touch)) && touch==1;'
START_BUTTON_NEW = START_BUTTON_ANCHOR + """
        if(!touchOnly){
            setProperty("VendorID",(unsigned long long)kEldenButtonVendorID,32);
            setProperty("ProductID",(unsigned long long)kEldenButtonProductID,32);
            registerButtonEventDriverPersonality();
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

    # Verify worktree sources match Wave 28d contract
    gui_hid_path = WORKTREE / "profiles/gui-build/sources/a09dd7056f4855b4/NativeHidInput.cpp"
    gui_hid_text = gui_hid_path.read_text(encoding="utf-8")
    for needle in (
        NEW_HID_DESC_BLOCK,
        'setProperty("Built-In",true);',
        "kEldenTouchProbeScore=10000u",
        "kEldenButtonProductID=0x5102u",
        "kEldenButtonProbeScore=10000u",
        "registerTouchEventDriverPersonality()",
        "registerButtonEventDriverPersonality()",
        "ELDEN_TOUCH_PERSONALITY",
        "ELDEN_BUTTON_PERSONALITY",
        TRANSPORT_NEW,
    ):
        assert needle in gui_hid_text, f"Missing expected Wave 28d snippet in gui-build NativeHidInput.cpp: {needle[:64]}"
    print(f"[OK] Verified worktree NativeHidInput.cpp ({sha_file(gui_hid_path)[:16]}...)")

    motion_dir = WORKTREE / "drivers/EldenMotion"
    snh_path = motion_dir / "SensorPageNativeHid.cpp"
    snh_text = snh_path.read_text(encoding="utf-8")
    assert "elden_sensor_hid_build_descriptor(kind, 0, desc, sizeof(desc))" in snh_text
    assert "elden_sensor_hid_build_descriptor(kind, 1" not in snh_text
    for needle in (
        "kEldenSensorVendorID = 0x17efu",
        "kEldenSensorProbeScore = 10000u",
        "0x5105u",
        "0x5106u",
        "0x5107u",
        "registerSensorEventDriverPersonality(kind)",
        "ELDEN_MOTION_PERSONALITY",
    ):
        assert needle in snh_text, f"Missing expected Wave 28d snippet in SensorPageNativeHid.cpp: {needle}"
    print(f"[OK] Verified worktree SensorPageNativeHid.cpp ({sha_file(snh_path)[:16]}...)")

    # Run host unit test for SensorPageHid.c (verifying with_kbd_prefix=0 descriptor builder)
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

    # ------------------------------------------------------------------
    # 2. Pure-scalar ARM64 incremental rebuild of:
    #    (a) NativeHidInput.late.o inside libNativeLegacyDisplay.late.a
    #    (b) mot_SensorPageNativeHid.o inside libEldenMotion.a
    #    on top of Wave 28c (8eea8eb)
    # ------------------------------------------------------------------
    w28c_kdir = WAVE28C_WORK / "kernel"
    w28c_lcmd = json.loads((w28c_kdir / "link-command.json").read_text())
    disp_args = [s for s in w28c_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a")]
    mot_args = [s for s in w28c_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenMotion.a")]
    assert len(disp_args) == 1 and len(mot_args) == 1
    old_disp_ar = Path(disp_args[0].split(",", 2)[2])
    old_mot_ar = Path(mot_args[0].split(",", 2)[2])
    assert old_disp_ar.is_file(), f"Missing Wave 28c libNativeLegacyDisplay.late.a: {old_disp_ar}"
    assert old_mot_ar.is_file(), f"Missing Wave 28c libEldenMotion.a: {old_mot_ar}"

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    # 2a. NativeHidInput.late.o (Touch + Button IOProbeScore=10000 + GPIO transport)
    assert ACTIVE_HID_SRC.is_file(), f"Missing active NativeHidInput.cpp: {ACTIVE_HID_SRC}"
    assert sha_file(ACTIVE_HID_SRC) == EXPECTED_ACTIVE_HID_SHA, "Active NativeHidInput.cpp SHA256 mismatch"
    hid_src_text = ACTIVE_HID_SRC.read_text(encoding="utf-8")

    assert OLD_HID_DESC_BLOCK in hid_src_text
    hid_src_text = hid_src_text.replace(OLD_HID_DESC_BLOCK, NEW_HID_DESC_BLOCK, 1)
    old_start_hook = 'if(!setProperty("HIDDefaultBehavior",true))return false;'
    new_start_hook = 'if(!setProperty("HIDDefaultBehavior",true))return false;\n        setProperty("Built-In",true);'
    assert hid_src_text.count(old_start_hook) == 1
    hid_src_text = hid_src_text.replace(old_start_hook, new_start_hook, 1)

    assert hid_src_text.count(INCLUDE_OLD) == 1
    hid_src_text = hid_src_text.replace(INCLUDE_OLD, INCLUDE_NEW, 1)
    assert hid_src_text.count("}  // namespace edge") == 1
    hid_src_text = hid_src_text.replace("}  // namespace edge", PERSONALITY_HELPER_W28D, 1)
    old_tick_touch = "if(self->touchOnly){source->setTimeoutMS(1000);return;}"
    new_tick_touch = "if(self->touchOnly){self->hasEventDriverCached();source->setTimeoutMS(1000);return;}"
    assert hid_src_text.count(old_tick_touch) == 1
    hid_src_text = hid_src_text.replace(old_tick_touch, new_tick_touch, 1)
    assert hid_src_text.count(TRANSPORT_OLD) == 1
    hid_src_text = hid_src_text.replace(TRANSPORT_OLD, TRANSPORT_NEW, 1)
    assert hid_src_text.count(START_BUTTON_ANCHOR) == 1
    hid_src_text = hid_src_text.replace(START_BUTTON_ANCHOR, START_BUTTON_NEW, 1)
    assert hid_src_text.count(START_TOUCH_OLD) == 1
    hid_src_text = hid_src_text.replace(START_TOUCH_OLD, START_TOUCH_NEW, 1)

    new_hid_src = OUT / "NativeHidInput.cpp"
    new_hid_src.write_text(hid_src_text, encoding="utf-8")

    old_hid_obj = OUT / "NativeHidInput.late.old.o"
    old_hid_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeHidInput.late.o"]))
    assert NEW_CONSUMER_DESC in old_hid_obj.read_bytes()
    assert OLD_KBD_DESC_PREFIX not in old_hid_obj.read_bytes()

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
        b"ELDEN_TOUCH_PERSONALITY",
        b"ELDEN_BUTTON_PERSONALITY",
        b"GPIO",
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

    # 2b. mot_SensorPageNativeHid.o (with_kbd_prefix=0 + 3x IOProbeScore=10000)
    old_snh_obj = OUT / "mot_SensorPageNativeHid.old.o"
    old_snh_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_mot_ar), "mot_SensorPageNativeHid.o"]))
    gen_dir = STAGE7_8G_WORK / "kernel/gen"
    hid_abi_dir = WORKTREE / "profiles/v91/native-build/extra/47901aa7a085"
    assert (hid_abi_dir / "OriginalHidDeviceABI.h").is_file()
    raw_snh_obj = OUT / "mot_SensorPageNativeHid.raw.o"
    new_snh_obj = OUT / "mot_SensorPageNativeHid.o"
    hid_inc = [hid_abi_dir, motion_dir, gen_dir, gen_dir / "motion"]
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeHidInput.cpp",
        snh_path, raw_snh_obj,
        hid_inc, OUT, "mot-SensorPageNativeHid",
    )
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_SensorPageNativeHid.cpp",
        raw_snh_obj, new_snh_obj,
    ], "mot-SensorPageNativeHid-late", OUT)
    verify_scalar_no_init(new_snh_obj, OUT, "mot_SensorPageNativeHid.o")
    check_zero_fp_simd_diff(old_snh_obj, new_snh_obj, "mot_SensorPageNativeHid.o")
    new_snh_raw = new_snh_obj.read_bytes()
    for marker in (
        b"ELDEN_MOTION_PERSONALITY kind=%u(%s) add=%u score=%u vid=0x%04x pid=0x%04x usage=0x20,0x%02x",
        b"IOProbeScore",
        b"DeviceUsagePairs",
        b"com.apple.iokit.IOHIDFamily",
    ):
        assert marker in new_snh_raw, f"Missing marker in mot_SensorPageNativeHid.o: {marker!r}"
    snh_nm = subprocess.check_output([str(LLVM_NM), str(new_snh_obj)], text=True)
    for sym in (
        "__GLOBAL__sub_I_SensorPageNativeHid.cpp",
        "_gIOCatalogue",
        "__ZN11IOCatalogue10addDriversEP7OSArrayb",
    ):
        assert sym in snh_nm, f"Missing symbol {sym} in mot_SensorPageNativeHid.o"
    new_snh_sha = sha_file(new_snh_obj)
    old_snh_sha = sha_file(old_snh_obj)
    assert new_snh_sha != old_snh_sha

    mot_ar_dir = OUT / "motion_ar"
    mot_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_mot_ar)], "mot-extract", OUT, cwd=mot_ar_dir)
    shutil.copy2(new_snh_obj, mot_ar_dir / "mot_SensorPageNativeHid.o")
    mot_members = sorted(p.name for p in mot_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_mot_ar = mot_ar_dir / "libEldenMotion.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_mot_ar, *mot_members], "mot-ar", OUT, cwd=mot_ar_dir)
    print(
        f"[OK] libEldenMotion.a rebuilt (0 FP/SIMD diff, 0 new mod_init): "
        f"mot_SensorPageNativeHid.o={new_snh_sha[:16]}... (old={old_snh_sha[:16]}...)"
    )

    # ------------------------------------------------------------------
    # 3. Relink native.macho (swapping ONLY libNativeLegacyDisplay.late.a
    #    and libEldenMotion.a on top of Wave 28c)
    # ------------------------------------------------------------------
    lcmd = []
    for x in w28c_lcmd:
        if x == disp_args[0]:
            lcmd.append(f"-Wl,-force_load,{new_disp_ar}")
        elif x == mot_args[0]:
            lcmd.append(f"-Wl,-force_load,{new_mot_ar}")
        else:
            lcmd.append(x)
    assert f"-Wl,-force_load,{new_disp_ar}" in lcmd
    assert f"-Wl,-force_load,{new_mot_ar}" in lcmd
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        NEW_CONSUMER_DESC,
        b"ELDEN_TOUCH_PERSONALITY",
        b"ELDEN_BUTTON_PERSONALITY",
        b"ELDEN_MOTION_PERSONALITY kind=%u(%s) add=%u score=%u vid=0x%04x pid=0x%04x usage=0x20,0x%02x",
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
    w28d_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified: {w28d_native_sha}")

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
    assert b"ELDEN_TOUCH_PERSONALITY" in ek_bytes
    assert b"ELDEN_BUTTON_PERSONALITY" in ek_bytes
    assert b"ELDEN_MOTION_PERSONALITY kind=%u(%s) add=%u score=%u vid=0x%04x pid=0x%04x usage=0x20,0x%02x" in ek_bytes
    assert b"ELDEN_RTC wall-clock" in ek_bytes
    w28d_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w28d_entry_sha}")

    # ------------------------------------------------------------------
    # 4. Reuse Wave 28c's UNMODIFIED ADT, TrustCache, and PR #84 GPUAddon
    # ------------------------------------------------------------------
    w28c_img = WAVE28C_OUT_WIN / WAVE28C_IMG_NAME
    assert w28c_img.is_file(), f"Missing Wave 28c image: {w28c_img}"
    w28c_img_sha = sha_file(w28c_img)
    w28c_raw = w28c_img.read_bytes()
    w28c_ksz = struct.unpack_from("<I", w28c_raw, 8)[0]
    w28c_decomp = gzip.decompress(w28c_raw[4096:4096 + w28c_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28c_fat = Fat(w28c_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w28c_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w28c_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w28c_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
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
    # 5. Boot-args: Identical to Wave 28c (507 B, preserving erto=1793707239)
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
    assert b"ELDEN_TOUCH_PERSONALITY" in rb_kernel
    assert b"ELDEN_BUTTON_PERSONALITY" in rb_kernel
    assert b"ELDEN_MOTION_PERSONALITY kind=%u(%s) add=%u score=%u vid=0x%04x pid=0x%04x usage=0x20,0x%02x" in rb_kernel

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "flashed_to_device": False,
        "wave": "wave28d-vkbd-zero-dk",
        "baseline_commit": "8eea8eb",
        "baseline_wave28c_sha256": w28c_img_sha,
        "vkbd_zero_dk_fix": {
            "sensor_with_kbd_prefix": 0,
            "sensor_vendor_id": f"0x{SENSOR_VID:04X}",
            "sensor_product_ids": {k: f"0x{v:04X}" for k, v in SENSOR_PIDS.items()},
            "sensor_probe_score": SENSOR_PROBE_SCORE,
            "button_vendor_id": f"0x{BUTTON_VID:04X}",
            "button_product_id": f"0x{BUTTON_PID:04X}",
            "button_transport": "GPIO",
            "button_probe_score": BUTTON_PROBE_SCORE,
            "touch_vendor_id": f"0x{TOUCH_VID:04X}",
            "touch_product_id": f"0x{TOUCH_PID:04X}",
            "touch_probe_score": TOUCH_PROBE_SCORE,
            "keyboard_collection_excluded": True,
            "gui_native_hid_cpp_sha256": sha_file(gui_hid_path),
            "sensor_page_native_hid_cpp_sha256": sha_file(snh_path),
        },
        "rebuilt_scalar_objects": {
            "NativeHidInput.late.o": new_hid_sha,
            "NativeHidInput.late.old.o": old_hid_sha,
            "libNativeLegacyDisplay.late.a": sha_file(new_disp_ar),
            "mot_SensorPageNativeHid.o": new_snh_sha,
            "mot_SensorPageNativeHid.old.o": old_snh_sha,
            "libEldenMotion.a": sha_file(new_mot_ar),
            "native.macho": w28d_native_sha,
            "entry_kernel.macho": w28d_entry_sha,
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
        f"boot_args={boot_args_bytes}B sensor_kbd=0 button=0x{BUTTON_PID:04X}(GPIO)"
    )


if __name__ == "__main__":
    main()
