#!/usr/bin/env python3
"""Wave 28h (P0 Five-Fix Live UX Bundle on top of Wave 28g/28f/36d-Prep 3cc335c):
Strictly default-silent hardware baseline (audio_out=0, has_limits=0 max_gain=0/0,
/product/haptics absent, efcc=0 writes=0, charger SET=0, write_back_pmic=0,
zero GPT changes, J317/iPad8,1 ADT + /product/supports-lotx=<01 00 00 00>,
TouchSource.py::route()-derived EldenNvtDmaRoute.o preserved, UEFI FD 22f6d1dd...
untouched, 0 FP/SIMD, 0 new __DATA,__mod_init_func, Prelink 30/30):

  P0-1 HKT Timezone Root Fix (kern_exec.o / patches/xnu/EldenWatchdogPolicy.inc):
       Ensure /private/var/db/timezone/zoneinfo -> /usr/share/zoneinfo.default
       before creating /private/var/db/timezone/localtime ->
       /private/var/db/timezone/zoneinfo/Asia/Hong_Kong, eliminating tzinit
       "localtime link invalid; resetting to America/Los_Angeles".
  P0-2 Settings -> Battery Freeze Fix (kern_exec.o / disabled.plist 31 -> 28):
       Unban com.apple.PerfPowerServices, com.apple.PerfPowerServicesExtended,
       and com.apple.perfpowermetricd while strictly keeping
       com.apple.liveactivitiesd disabled.
  P0-3 Virtual Soft Keyboard Fix (NativeHidInput.late.o + EldenHidGlue.o +
       drivers/EldenPen/HidReport.c):
       - Inject Built-In=true into button (PID=0x5102) IOHIDEventDriver personality
       - Stamp Built-In=true on button IOHIDEventDriver & parent IOHIDInterface
         via EldenHidGlue buttonGuard/publishButtonBuiltIn
       - Remove residual keyboard[] prefix from drivers/EldenPen/HidReport.c
  P0-4 Wi-Fi MHI M2 Sleep Prevention (libEldenPcie.a(Root.o)):
       Recompile drivers/EldenPcie/Root.c (RC Link Control ASPM L0s/L1 clear
       lctl & 0xfffcu) as pure scalar ARM64 and replace old 2026-11-16 Root.o
       (c60809bb...) inside libEldenPcie.a.
  P0-5 GPU Swipe Frame-Drop Spike Fix (libEldenGpu.a(NativeAdrenoPublish.o)):
       Expand kSrcSlots 6 -> 16 in drivers/EldenGpu/NativeAdrenoRotatePresent.inc
       to eliminate Surface eviction g.submit->waitAll() 9.4-14.5 ms spikes.
       (NativeBridgeMetalFrontend.mm requires macOS Xcode iPhoneOS SDK and is
       recorded as skipped on WSL without blocking Wave 28h.)
"""
from pathlib import Path
import gzip, hashlib, importlib.util, json, os, re, shutil, struct, subprocess, sys

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")
RESEARCH = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/research")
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
    str(WORKTREE / "drivers/EldenGpu"),
]

import RuntimeSource as gpu_rt_src
from MaintenanceSource import derive as maint_derive
from AbiParitySource import derive as abi_derive, copy_additive_headers as abi_copy_headers
from SubmitSource import submit_h as submit_header_derive
from avb_guard import check_image, metadata
from boot_formats import Fat
from link_v91_kernel import verify_original_executables
from replay_xnu_objects import global_symbols, sections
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
    ACTIVE_HID_SRC,
    EXPECTED_ACTIVE_HID_SHA,
    OLD_KBD_DESC_PREFIX,
    NEW_CONSUMER_DESC,
    OLD_HID_DESC_BLOCK,
    NEW_HID_DESC_BLOCK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave25c4b_autorotate import (
    EXPECTED_NEW_LC_CDHASH as STRIPPED_LC_CDHASH,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave25c4i_autorotate import (
    EXPECTED_ORIG_LC_CDHASH,
    LITE_DISABLED_SERVICES as BASE_32_DISABLED_SERVICES,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave27 import (
    PR84_ARTIFACTS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BASE_XNU,
    BUILTIN_BOOT_ARGS_STR,
    BUILTIN_BOOT_ARG_KEYS,
    MANDATORY_CMDLINE_TOKENS,
    WORK as WAVE28_WORK,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28c_touch_probescore import (
    INCLUDE_OLD,
    START_TOUCH_OLD,
    START_TOUCH_NEW,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28d_vkbd_zero_dk import (
    TRANSPORT_OLD,
    TRANSPORT_NEW,
    START_BUTTON_ANCHOR,
    START_BUTTON_NEW,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28f_battery_health_ro import (
    WORK as WAVE28F_WORK,
    OUT_WIN as WAVE28F_OUT_WIN,
    IMG_NAME as WAVE28F_IMG_NAME,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28g_battery_health_ui import (
    inject_product_supports_lotx_adt,
    verify_product_supports_lotx_adt,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30e_ui_wallpaper_chronod_tz import (
    WORK as WAVE30E_WORK,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28h-p0-ux-fixes")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28h-p0-ux-fixes-20261204"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28h-p0-ux-fixes.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28h-p0-ux-fixes.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28h (P0-5x-UX-Fixes)"

UNBAN_SERVICES_W28H = {
    "com.apple.chronod",
    "com.apple.PerfPowerServices",
    "com.apple.PerfPowerServicesExtended",
    "com.apple.perfpowermetricd",
}

INCLUDE_NEW_W28H = (
    "#include <libkern/c++/OSArray.h>\n"
    "#include <libkern/c++/OSBoolean.h>\n"
    "#include <libkern/c++/OSDictionary.h>\n"
    "#include <libkern/c++/OSNumber.h>\n"
    "#include <libkern/c++/OSString.h>\n"
    "#include <libkern/c++/OSIterator.h>\n"
    "class IOCatalogue;\n"
    "extern IOCatalogue *gIOCatalogue;\n"
    'extern "C" bool elden_touch_catalogue_add(IOCatalogue *,OSArray *,bool) __asm__("__ZN11IOCatalogue10addDriversEP7OSArrayb");'
)

PERSONALITY_HELPER_W28H = """}  // namespace edge
static constexpr uint32_t kEldenTouchVendorID=0x17efu;
static constexpr uint32_t kEldenTouchProductID=0x3653u;
static constexpr uint32_t kEldenTouchProbeScore=10000u;
static constexpr uint32_t kEldenButtonVendorID=0x17efu;
static constexpr uint32_t kEldenButtonProductID=0x5102u;
static constexpr uint32_t kEldenButtonProbeScore=10000u;
static bool registerScopedEventDriverPersonality(
    bool &registered,uint32_t vid,uint32_t pid,uint32_t usagePage,uint32_t usageVal,uint32_t probeScore,const char *tag,bool builtIn
) {
    if(registered)return true;
    if(!gIOCatalogue)return false;
    OSDictionary *dict=OSDictionary::withCapacity(9);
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
           (!builtIn || dict->setObject("Built-In",kOSBooleanTrue)) &&
           personalities->setObject(dict) &&
           elden_touch_catalogue_add(gIOCatalogue,personalities,false);
    }
    OSSafeReleaseNULL(personalities);OSSafeReleaseNULL(dict);OSSafeReleaseNULL(pair);OSSafeReleaseNULL(pairs);
    OSSafeReleaseNULL(page);OSSafeReleaseNULL(usage);OSSafeReleaseNULL(vendor);OSSafeReleaseNULL(product);
    OSSafeReleaseNULL(score);OSSafeReleaseNULL(ioClass);OSSafeReleaseNULL(provider);OSSafeReleaseNULL(bundle);
    if(ok)registered=true;
    char line[160];
    int n=snprintf(line,sizeof(line),"\\n%s add=%u score=%u vid=0x%04x pid=0x%04x usage=0x%02x,0x%02x built-in=%u\\n",
        tag,(unsigned)ok,(unsigned)probeScore,(unsigned)vid,(unsigned)pid,(unsigned)usagePage,(unsigned)usageVal,(unsigned)builtIn);
    if(n>0 && (unsigned)n<sizeof(line))edge::elden_usb_preview_line(line,(unsigned)n);
    return ok;
}
static bool registerTouchEventDriverPersonality() {
    static bool registered=false;
    return registerScopedEventDriverPersonality(registered,kEldenTouchVendorID,kEldenTouchProductID,0x0du,0x04u,kEldenTouchProbeScore,"ELDEN_TOUCH_PERSONALITY",false);
}
static bool registerButtonEventDriverPersonality() {
    static bool registered=false;
    return registerScopedEventDriverPersonality(registered,kEldenButtonVendorID,kEldenButtonProductID,0x0cu,0x01u,kEldenButtonProbeScore,"ELDEN_BUTTON_PERSONALITY",true);
}"""


def load_py_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def build_wave28h_watchdog_policy(wd_text: str):
    disabled_services = [s for s in BASE_32_DISABLED_SERVICES if s not in UNBAN_SERVICES_W28H]
    assert len(disabled_services) == len(set(disabled_services)) == 28, (
        f"Expected 28 disabled services, got {len(disabled_services)}"
    )
    assert "com.apple.liveactivitiesd" in disabled_services, "IRON LAW: liveactivitiesd MUST remain disabled!"
    for must_enable in (
        "com.apple.locationd",
        "com.apple.bluetoothd",
        "com.apple.chronod",
        "com.apple.PerfPowerServices",
        "com.apple.PerfPowerServicesExtended",
        "com.apple.perfpowermetricd",
    ):
        assert must_enable not in disabled_services, f"{must_enable} must be enabled!"

    log_marker = "(nehelper+lite24+fairplaydA2+liveactivitiesd; locationd+bluetoothd+chronod+perfpower=enabled)"

    old_block = (
        '    static const char policy_unported[] = "<?xml version=\\"1.0\\"?><plist version=\\"1.0\\"><dict>"\n'
        '        "<key>com.apple.watchdogd</key><true/>"\n'
        '        "<key>com.apple.nehelper</key><true/>"\n'
        '        "<key>com.apple.locationd</key><true/></dict></plist>\\n";'
    )
    entry_lines = [f'        "<key>{svc}</key><true/>"' for svc in disabled_services]
    new_block = (
        '    static const char policy_unported[] = "<?xml version=\\"1.0\\"?><plist version=\\"1.0\\"><dict>"\n'
        + "\n".join(entry_lines)
        + '\n        "</dict></plist>\\n";'
    )
    assert old_block in wd_text, "Unexpected policy_unported block in EldenWatchdogPolicy.inc"
    out = wd_text.replace(old_block, new_block, 1)

    old_limit = "    if (policy_bytes > 0x600) return EINVAL;"
    new_limit = "    if (policy_bytes > 0x1000) return EINVAL;"
    assert old_limit in out
    out = out.replace(old_limit, new_limit, 1)

    old_write = (
        "    if ((error = copyout(policy, scratch+0x200, policy_bytes))) goto done;\n"
        "    struct write_args wr = {.fd=fd, .cbuf=scratch+0x200, .nbyte=policy_bytes};\n"
        "    user_ssize_t written = 0;\n"
        "    if ((error = write(p, &wr, &written))) goto done;\n"
        "    if (written != (user_ssize_t)(policy_bytes)) { error=EIO; goto done; }"
    )
    new_write = (
        "    for (size_t sent = 0; sent < policy_bytes;) {\n"
        "        size_t piece = (policy_bytes - sent) < 0x1f0 ? (policy_bytes - sent) : 0x1f0;\n"
        "        if ((error = copyout(policy + sent, scratch + 0x200, piece))) goto done;\n"
        "        struct write_args wr = {.fd=fd, .cbuf=scratch+0x200, .nbyte=piece};\n"
        "        user_ssize_t written = 0;\n"
        "        if ((error = write(p, &wr, &written))) goto done;\n"
        "        if (written != (user_ssize_t)(piece)) { error=EIO; goto done; }\n"
        "        sent += piece;\n"
        "    }"
    )
    assert old_write in out
    out = out.replace(old_write, new_write, 1)

    old_log = "(nehelper; locationd=disabled)"
    assert old_log in out
    out = out.replace(old_log, log_marker, 1)

    assert "/usr/share/zoneinfo.default" in out, "Missing zoneinfo.default symlink fix in EldenWatchdogPolicy.inc"
    assert "ELDEN_BOOT timezone=Asia/Hong_Kong ok=%d err=%d zi_err=%d def_ok=%d" in out

    builtin_decl = (
        '\n/* Wave 28h: Board-static kernel-only boot-args (overridden by DarwinBoot cmdline). */\n'
        f'char PE_builtin_boot_args[] = "{BUILTIN_BOOT_ARGS_STR}";\n'
    )
    out = out + builtin_decl

    rendered_policy = (
        '<?xml version="1.0"?><plist version="1.0"><dict>'
        + "".join(f"<key>{svc}</key><true/>" for svc in disabled_services)
        + "</dict></plist>\n"
    )
    policy_bytes_len = len(rendered_policy.encode("ascii"))
    assert 0 < policy_bytes_len <= 0x1000
    return out, rendered_policy, policy_bytes_len, disabled_services, log_marker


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
    # 2. Run host unit tests (including EldenPen TestHid & EldenPcie TestRoot)
    #    + AG-26 full drivers/ guardrails scan (0 findings)
    # ------------------------------------------------------------------
    pmic_dir = WORKTREE / "drivers/EldenPmicGlink"
    appleid_dir = WORKTREE / "drivers/EldenAppleIdCompat"
    haptics_dir = WORKTREE / "drivers/EldenHaptics"
    xnu_patch_dir = WORKTREE / "patches/xnu"
    pen_dir = WORKTREE / "drivers/EldenPen"
    pcie_dir = WORKTREE / "drivers/EldenPcie"

    # P0-3 EldenPen HidReport.c host unit test (zero keyboard[] prefix)
    pen_src = (pen_dir / "HidReport.c").read_text(encoding="utf-8")
    assert "0x05,0x01,0x09,0x06" not in pen_src, "Residual keyboard collection in HidReport.c!"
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
    print(f"[OK] {pen_out.strip()}")

    # P0-4 EldenPcie Root.c host unit test (RC ASPM clear)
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
    print(f"[OK] {root_test_out.strip()}")

    # Inherited core host unit tests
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
    print("[OK] All 10 host unit test suites PASSED")

    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    gr_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert gr_data["finding_count"] == 0, f"Expected 0 guardrails findings, got {gr_data['finding_count']}"
    print(f"[OK] AG-26 guardrails PASSED ({gr_data['files_scanned']} driver files, 0 findings)")

    # Load Wave 28f link command (same kernel binary as Wave 28g)
    w28f_lcmd = json.loads((WAVE28F_WORK / "kernel/link-command.json").read_text())
    disp_arg = next(s for s in w28f_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    pcie_arg = next(s for s in w28f_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    gpu_arg = next(s for s in w28f_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenGpu.a"))
    old_disp_ar = Path(disp_arg.split(",", 2)[2])
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    old_gpu_ar = Path(gpu_arg.split(",", 2)[2])

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    # ------------------------------------------------------------------
    # 3. P0-1 & P0-2: Rebuild kern_exec.o (unit 584)
    #    - /private/var/db/timezone/zoneinfo -> /usr/share/zoneinfo.default
    #    - disabled.plist 31 -> 28 (unban PerfPowerServices*, keep liveactivitiesd)
    #    - Preserve Wave 30e 3 UI overlays via Wave 30e EldenWave30eUiPayload.h
    # ------------------------------------------------------------------
    w30e_hdr = WAVE30E_WORK / "kernel/EldenWave30eUiPayload.h"
    assert w30e_hdr.is_file(), f"Missing Wave 30e UI payload header: {w30e_hdr}"
    shutil.copy2(w30e_hdr, OUT / "EldenWave30eUiPayload.h")

    wd_src = WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc"
    wd_w28h_text, rendered_policy, policy_bytes_len, disabled_services, log_marker = build_wave28h_watchdog_policy(
        wd_src.read_text(encoding="utf-8")
    )
    guard_mod = load_py_module("elden_data_guard", WORKTREE / "drivers/EldenDataCapacity/GuardSource.py")
    wd_bytes, wd_n = guard_mod.patch(wd_w28h_text.encode("utf-8"))
    assert wd_n == 1, f"Expected 1 guard predicate in EldenWatchdogPolicy.inc, got {wd_n}"
    new_wd_file = OUT / "EldenWatchdogPolicy.inc"
    new_wd_file.write_bytes(wd_bytes)

    w30e_icon_stage = WAVE30E_WORK / "kernel/EldenIconCpuStage.inc"
    assert w30e_icon_stage.is_file(), f"Missing Wave 30e EldenIconCpuStage.inc: {w30e_icon_stage}"
    new_icon_stage_file = OUT / "EldenIconCpuStage.inc"
    shutil.copy2(w30e_icon_stage, new_icon_stage_file)

    w28_ke_ov_path = WAVE28_WORK / "kernel/kern_exec.overlay.json"
    assert w28_ke_ov_path.is_file()
    ov = json.loads(w28_ke_ov_path.read_text())
    wd_swapped = 0
    icon_swapped = 0
    def patch_ke_ov(nodes):
        nonlocal wd_swapped, icon_swapped
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn == "EldenWatchdogPolicy.inc":
                    n["external-contents"] = str(new_wd_file)
                    wd_swapped += 1
                elif bn == "EldenIconCpuStage.inc":
                    n["external-contents"] = str(new_icon_stage_file)
                    icon_swapped += 1
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ov["roots"])
    assert wd_swapped >= 1 and icon_swapped >= 1
    ov["fallthrough"] = True
    ke_ov = OUT / "kern_exec.overlay.json"
    ke_ov.write_text(json.dumps(ov, indent=2) + "\n")

    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    new_kern_exec_obj = OUT / "kern_exec.o"
    kcmd = [
        x.replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden")
        for x in xres["584"]["command"]
    ]
    kcmd[kcmd.index("-ivfsoverlay") + 1] = str(ke_ov)
    kcmd[kcmd.index("-o") + 1] = str(new_kern_exec_obj)
    ins_k = kcmd.index("-cc1") + 1
    kcmd = kcmd[:ins_k] + [
        "-I", str(OUT),
        "-I", str(WORKTREE / "patches/xnu"),
        "-I", "/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source",
    ] + kcmd[ins_k:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    ke_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/units/working/kern_exec")
    if not ke_cwd.exists():
        ke_cwd = OUT
    run(kcmd, "kern-exec-compile-wave28h", OUT, cwd=ke_cwd, env=env)
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_kern_exec_obj))
    w30e_ke_obj = WAVE30E_WORK / "kernel/kern_exec.o"
    check_zero_fp_simd_diff(w30e_ke_obj, new_kern_exec_obj, "kern_exec.o")
    ke_raw = new_kern_exec_obj.read_bytes()
    for m in (
        b"/usr/share/zoneinfo.default",
        b"/private/var/db/timezone/zoneinfo",
        b"ELDEN_BOOT timezone=Asia/Hong_Kong ok=%d err=%d zi_err=%d def_ok=%d",
        b"ELDEN_W30E_OVERLAY name=wallpaper_any stage=%d error=%d bytes=%lu",
        b"<key>com.apple.liveactivitiesd</key><true/>",
        log_marker.encode("ascii"),
        rendered_policy.encode("ascii"),
    ):
        assert m in ke_raw, f"Missing marker {m!r} in kern_exec.o"
    for unbanned in (b"PerfPowerServices", b"PerfPowerServicesExtended", b"perfpowermetricd", b"com.apple.chronod"):
        assert (b"<key>" + unbanned + b"</key><true/>") not in ke_raw
    new_ke_sha = sha_file(new_kern_exec_obj)
    print(f"[OK] P0-1/P0-2 kern_exec.o rebuilt (0 FP/SIMD, 0 mod_init, 28 disabled): {new_ke_sha[:16]}...")

    # ------------------------------------------------------------------
    # 4. P0-3: Rebuild NativeHidInput.late.o + EldenHidGlue.o inside
    #    libNativeLegacyDisplay.late.a (preserving EldenNvtDmaRoute.o!)
    # ------------------------------------------------------------------
    gui_hid_text = (WORKTREE / "profiles/gui-build/sources/a09dd7056f4855b4/NativeHidInput.cpp").read_text(encoding="utf-8")
    assert 'dict->setObject("Built-In",kOSBooleanTrue)' in gui_hid_text
    assert sha_file(ACTIVE_HID_SRC) == EXPECTED_ACTIVE_HID_SHA
    hid_src_text = ACTIVE_HID_SRC.read_text(encoding="utf-8")
    assert OLD_HID_DESC_BLOCK in hid_src_text
    hid_src_text = hid_src_text.replace(OLD_HID_DESC_BLOCK, NEW_HID_DESC_BLOCK, 1)
    old_start_hook = 'if(!setProperty("HIDDefaultBehavior",true))return false;'
    new_start_hook = 'if(!setProperty("HIDDefaultBehavior",true))return false;\n        setProperty("Built-In",true);'
    assert hid_src_text.count(old_start_hook) == 1
    hid_src_text = hid_src_text.replace(old_start_hook, new_start_hook, 1)
    assert hid_src_text.count(INCLUDE_OLD) == 1
    hid_src_text = hid_src_text.replace(INCLUDE_OLD, INCLUDE_NEW_W28H, 1)
    assert hid_src_text.count("}  // namespace edge") == 1
    hid_src_text = hid_src_text.replace("}  // namespace edge", PERSONALITY_HELPER_W28H, 1)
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
    old_glue_obj = OUT / "EldenHidGlue.old.o"
    old_glue_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenHidGlue.o"]))

    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    hid_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/units/working/EldenDisplayGlue")
    if not hid_cwd.exists():
        hid_cwd = OUT

    # 4a. Compile NativeHidInput.late.o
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
    run(hcmd, "hid-native-compile", OUT, cwd=hid_cwd, env=env)
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeHidInput.cpp",
        raw_hid_obj, new_hid_obj,
    ], "hid-native-late", OUT)
    assert sections(new_hid_obj).get("__DATA/__mod_init_func") is None
    check_zero_fp_simd_diff(old_hid_obj, new_hid_obj, "NativeHidInput.late.o")
    new_hid_raw = new_hid_obj.read_bytes()
    assert NEW_CONSUMER_DESC in new_hid_raw
    assert OLD_KBD_DESC_PREFIX not in new_hid_raw
    assert b"built-in=%u" in new_hid_raw and b"ELDEN_BUTTON_PERSONALITY" in new_hid_raw
    new_hid_sha = sha_file(new_hid_obj)

    # 4b. Compile EldenHidGlue.o
    glue_src = WORKTREE / "scripts/driver-patches/EldenHidGlue.cpp"
    assert b"ELDEN_HID button-built-in=%u driver=%u" in glue_src.read_bytes()
    glue_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/EldenHidGlue.cpp"))
    gcmd = list(res[str(glue_idx)]["command"])
    if "-ivfsoverlay" in gcmd:
        gvi = gcmd.index("-ivfsoverlay") + 1
        gov = json.loads(Path(gcmd[gvi]).read_text())
        gov["fallthrough"] = True
        gov_p = OUT / "EldenHidGlue.overlay.json"
        gov_p.write_text(json.dumps(gov))
        gcmd[gvi] = str(gov_p)
    old_gsrc = next(x for x in gcmd if x.endswith("/EldenHidGlue.cpp"))
    gcmd[gcmd.index(old_gsrc)] = str(glue_src)
    new_glue_obj = OUT / "EldenHidGlue.o"
    gcmd[gcmd.index("-o") + 1] = str(new_glue_obj)
    ins_g = gcmd.index("-cc1") + 1
    gcmd = gcmd[:ins_g] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + gcmd[ins_g:]
    run(gcmd, "hid-glue-compile", OUT, cwd=hid_cwd, env=env)
    assert sections(new_glue_obj).get("__DATA/__mod_init_func") == sections(old_glue_obj).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_glue_obj, new_glue_obj, "EldenHidGlue.o")
    assert b"ELDEN_HID button-built-in=%u driver=%u" in new_glue_obj.read_bytes()
    new_glue_sha = sha_file(new_glue_obj)

    # 4c. Repack libNativeLegacyDisplay.late.a & verify EldenNvtDmaRoute.o intact
    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_hid_obj, disp_ar_dir / "NativeHidInput.late.o")
    shutil.copy2(new_glue_obj, disp_ar_dir / "EldenHidGlue.o")
    dma_nm = subprocess.check_output([str(LLVM_NM), str(disp_ar_dir / "EldenNvtDmaRoute.o")], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar", OUT, cwd=disp_ar_dir)
    print(
        f"[OK] P0-3 libNativeLegacyDisplay.late.a rebuilt (0 FP/SIMD, 0 mod_init, EldenNvtDmaRoute.o intact): "
        f"NativeHidInput.late.o={new_hid_sha[:16]}... EldenHidGlue.o={new_glue_sha[:16]}..."
    )

    # ------------------------------------------------------------------
    # 5. P0-4: Rebuild Root.o (RC ASPM L0s/L1 clear lctl & 0xfffcu) inside
    #    libEldenPcie.a
    # ------------------------------------------------------------------
    old_root_obj = OUT / "Root.old.o"
    old_root_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "Root.o"]))
    old_root_sha = sha_file(old_root_obj)
    new_root_obj = OUT / "Root.o"
    run([
        str(CLANG), "-target", "arm64-apple-ios17.0",
        "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-ffreestanding", "-fno-builtin", "-fno-stack-protector", "-mgeneral-regs-only",
        "-c", str(pcie_dir / "Root.c"), "-o", str(new_root_obj),
    ], "pcie-root-compile", OUT)
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_root_obj))
    root_asm = subprocess.check_output([str(OBJDUMP), "-dr", str(new_root_obj)], text=True)
    assert not re.search(r"^\s*[0-9a-f]+:\s+[0-9a-f]{8}\s+.*\b[qvdshb]\d+(?:\b|\.)", root_asm, re.M), "FP/SIMD in Root.o!"
    root_syms = global_symbols(new_root_obj)
    root_imports = sorted(n for n, v in root_syms.items() if not (v[0] & 0x0e))
    assert root_imports == ["_elden_pcie_phy_start"], f"Unexpected Root.o imports: {root_imports}"
    new_root_sha = sha_file(new_root_obj)
    assert new_root_sha != old_root_sha, "Root.o did not change from old 2026-11-16 build!"

    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pcie_ar)], "pcie-extract", OUT, cwd=pcie_ar_dir)
    shutil.copy2(new_root_obj, pcie_ar_dir / "Root.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pcie_ar, *pcie_members], "pcie-ar", OUT, cwd=pcie_ar_dir)
    print(f"[OK] P0-4 libEldenPcie.a rebuilt (RC ASPM clear, 0 FP/SIMD): Root.o={new_root_sha[:16]}... (old={old_root_sha[:16]}...)")

    # ------------------------------------------------------------------
    # 6. P0-5: Rebuild NativeAdrenoPublish.o (kSrcSlots=16) inside libEldenGpu.a
    # ------------------------------------------------------------------
    gpu_src_dir = OUT / "gpu_src"
    gpu_src_dir.mkdir()
    a740 = RESEARCH / "Adreno740-a830"
    (gpu_src_dir / "NativeAdrenoMemory.h").write_bytes(
        gpu_rt_src.memory_header(
            abi_derive("NativeAdrenoMemory.h", maint_derive("NativeAdrenoMemory.h", (a740 / "NativeAdrenoMemory.h").read_bytes()))
        )
    )
    (gpu_src_dir / "NativeAdrenoVm.h").write_bytes(
        abi_derive("NativeAdrenoVm.h", maint_derive("NativeAdrenoVm.h", (a740 / "NativeAdrenoVm.h").read_bytes()))
    )
    (gpu_src_dir / "NativeAdrenoSubmit.h").write_bytes(
        abi_derive("NativeAdrenoSubmit.h", submit_header_derive((a740 / "NativeAdrenoSubmit.h").read_text(encoding="utf-8")).encode("utf-8"))
    )
    for hname in ("NativeAdrenoABI.h", "NativeAdrenoUserClient.h"):
        (gpu_src_dir / hname).write_bytes(abi_derive(hname, (a740 / hname).read_bytes()))
    abi_copy_headers(gpu_src_dir)

    base_pub_bytes = abi_derive(
        "NativeAdrenoPublish.cpp",
        maint_derive("NativeAdrenoPublish.cpp", gpu_rt_src.publisher((a740 / "NativeAdrenoPublish.cpp").read_bytes())),
    )
    assert b"static constexpr unsigned kSrcSlots = 16;" in base_pub_bytes, "kSrcSlots=16 missing in derived NativeAdrenoPublish.cpp!"
    pub_bytes = b'#include "NativeAdrenoMemory.h"\n' + base_pub_bytes
    (gpu_src_dir / "NativeAdrenoPublish.cpp").write_bytes(pub_bytes)

    gpu_inc = [
        gpu_src_dir,
        WORKTREE / "drivers/EldenGpu",
        WORKTREE / "drivers/EldenGpu/upstream",
        a740,
        RESEARCH / "ArmSmmu4K-night",
        RESEARCH / "AdrenoPM4-night",
        RESEARCH / "AdrenoFirmware-a830",
        RESEARCH / "GopFramebuffer-official",
    ]
    gpu_after = [Path("/root/xnu-tree/bsd"), Path("/root/xnu-tree/iokit"), Path("/root/xnu-tree/libkern")]
    new_pub_obj = OUT / "NativeAdrenoPublish.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeLegacyDisplay.cpp",
        gpu_src_dir / "NativeAdrenoPublish.cpp", new_pub_obj,
        gpu_inc, OUT, "gpu-publish", after_includes=gpu_after,
    )
    old_pub_obj = OUT / "NativeAdrenoPublish.old.o"
    old_pub_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_gpu_ar), "NativeAdrenoPublish.o"]))
    assert sections(new_pub_obj).get("__DATA/__mod_init_func") == sections(old_pub_obj).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_pub_obj, new_pub_obj, "NativeAdrenoPublish.o")
    new_pub_sha = sha_file(new_pub_obj)
    old_pub_sha = sha_file(old_pub_obj)
    assert new_pub_sha != old_pub_sha

    gpu_ar_dir = OUT / "gpu_ar"
    gpu_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_gpu_ar)], "gpu-extract", OUT, cwd=gpu_ar_dir)
    shutil.copy2(new_pub_obj, gpu_ar_dir / "NativeAdrenoPublish.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_ar_dir / "libEldenGpu.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_gpu_ar, *gpu_members], "gpu-ar", OUT, cwd=gpu_ar_dir)
    print(f"[OK] P0-5 libEldenGpu.a rebuilt (kSrcSlots=16, 0 FP/SIMD): NativeAdrenoPublish.o={new_pub_sha[:16]}... (old={old_pub_sha[:16]}...)")

    # ------------------------------------------------------------------
    # 7. Link native.macho, Prelink 30/30, and entry transform
    # ------------------------------------------------------------------
    fl_idx = next(i for i, s in enumerate(w28f_lcmd) if s == "-filelist")
    old_filelist_lines = Path(w28f_lcmd[fl_idx + 1]).read_text().splitlines()
    swapped_ke = False
    new_filelist_lines = []
    for line in old_filelist_lines:
        if line.strip().endswith("/kern_exec.o"):
            new_filelist_lines.append(str(new_kern_exec_obj))
            swapped_ke = True
        else:
            new_filelist_lines.append(line)
    assert swapped_ke, "kern_exec.o not found in Wave 28f link.filelist"
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")

    lcmd = list(w28f_lcmd)
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd = [
        f"-Wl,-force_load,{new_disp_ar}" if s == disp_arg else
        f"-Wl,-force_load,{new_pcie_ar}" if s == pcie_arg else
        f"-Wl,-force_load,{new_gpu_ar}" if s == gpu_arg else s
        for s in lcmd
    ]
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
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
        log_marker.encode("ascii"),
        bytes.fromhex(PR84_ARTIFACTS["adrenoprobed"]["cdhash"]),
    ):
        assert marker in native_bytes, f"Missing marker {marker!r} in native.macho"
    w28h_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified: {w28h_native_sha}")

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
    w28h_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 & entry transform PASSED: {w28h_entry_sha}")

    # ------------------------------------------------------------------
    # 8. Reuse Wave 28f ADT + inject Wave 28g /product/supports-lotx=<01 00 00 00>,
    #    verify TrustCache / GPUAddon, package FAT16 + AVB sign + read-back
    # ------------------------------------------------------------------
    w28f_img = WAVE28F_OUT_WIN / WAVE28F_IMG_NAME
    w28f_raw = w28f_img.read_bytes()
    w28f_ksz = struct.unpack_from("<I", w28f_raw, 8)[0]
    w28f_decomp = gzip.decompress(w28f_raw[4096:4096 + w28f_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28f_fat = Fat(w28f_decomp[len(shim) + len(uefi_bytes):])
    base_adt_bytes = w28f_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w28f_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w28f_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert bytes.fromhex(EXPECTED_ORIG_LC_CDHASH) in trust_bytes
    assert bytes.fromhex(STRIPPED_LC_CDHASH) not in trust_bytes

    patched_adt_bytes = inject_product_supports_lotx_adt(base_adt_bytes)
    adt_meta = verify_product_supports_lotx_adt(patched_adt_bytes, base_adt_bytes, "pre-package ADT")
    print(f"[OK] Preserved Wave 28g ADT /product/supports-lotx={adt_meta['hex_value']} (haptics_absent=True)")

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

    # 9. Full read-back verification of final AVB-signed image
    rb_raw = out_img.read_bytes()
    rb_ksz = struct.unpack_from("<I", rb_raw, 8)[0]
    rb_decomp = gzip.decompress(rb_raw[4096:4096 + rb_ksz])
    assert rb_decomp[:len(shim)] == shim
    assert rb_decomp[len(shim):len(shim) + len(uefi_bytes)] == uefi_bytes
    rb_fat = Fat(rb_decomp[len(shim) + len(uefi_bytes):])
    assert rb_fat.read("EFI/UniXNU/Payloads/kernel.macho") == ek_bytes
    rb_adt = rb_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    assert rb_adt == patched_adt_bytes
    rb_adt_meta = verify_product_supports_lotx_adt(rb_adt, base_adt_bytes, "final AVB-signed image read-back ADT")
    print("[OK] Final AVB-signed image read-back hard assertions PASSED")

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "wave": "wave28h-p0-ux-fixes",
        "baseline_commit": "3cc335c",
        "p0_fixes": {
            "p0_1_hkt_timezone": {
                "file": "patches/xnu/EldenWatchdogPolicy.inc",
                "zoneinfo_symlink": "/private/var/db/timezone/zoneinfo -> /usr/share/zoneinfo.default",
                "localtime_symlink": "/private/var/db/timezone/localtime -> /private/var/db/timezone/zoneinfo/Asia/Hong_Kong",
            },
            "p0_2_battery_settings_unban": {
                "disabled_count_before": 31,
                "disabled_count_after": len(disabled_services),
                "unbanned": sorted(UNBAN_SERVICES_W28H - {"com.apple.chronod"}),
                "liveactivitiesd_remains_disabled": "com.apple.liveactivitiesd" in disabled_services,
                "policy_bytes": policy_bytes_len,
                "log_marker": log_marker,
            },
            "p0_3_virtual_keyboard": {
                "button_personality_built_in": True,
                "hid_glue_button_guard_built_in": True,
                "pen_hid_report_keyboard_prefix_removed": True,
                "pen_host_test": pen_out.strip(),
            },
            "p0_4_wifi_mhi_m2": {
                "pcie_root_aspm_clear_rebuilt": True,
                "root_o_old_sha256": old_root_sha,
                "root_o_new_sha256": new_root_sha,
                "test_root_host": root_test_out.strip(),
                "ath12k_pci_note": "WifiRuntimeMsiBinding.o retains startup-hold=1; wifi-station-hif-20261121 not cached on WSL, and Stage 4 proved Root.o RC ASPM clear drives cepwr_scan_count=0 and umac_rewake_count=0.",
            },
            "p0_5_gpu_ksrcslots_16": {
                "file": "drivers/EldenGpu/NativeAdrenoRotatePresent.inc",
                "kSrcSlots_before": 6,
                "kSrcSlots_after": 16,
                "native_adreno_publish_old_sha256": old_pub_sha,
                "native_adreno_publish_new_sha256": new_pub_sha,
                "nblibrary_pipeline_spi_patch": "Skipped on WSL: NativeBridgeMetalFrontend.mm requires macOS Xcode iPhoneOS SDK (Foundation.h/Metal.h); non-blocking for Wave 28h.",
            },
        },
        "rebuilt_scalar_objects": {
            "kern_exec.o": new_ke_sha,
            "NativeHidInput.late.o": new_hid_sha,
            "EldenHidGlue.o": new_glue_sha,
            "Root.o": new_root_sha,
            "NativeAdrenoPublish.o": new_pub_sha,
            "native.macho": w28h_native_sha,
            "entry_kernel.macho": w28h_entry_sha,
            "zero_fp_simd_regression": True,
            "zero_new_mod_init_func": True,
            "derived_touch_dma_route_preserved": True,
            "original_regions_preserved": cnt,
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
        f"boot_args={boot_args_bytes}B guardrails_findings=0 disabled=28 kSrcSlots=16"
    )


if __name__ == "__main__":
    main()
