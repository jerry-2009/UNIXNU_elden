#!/usr/bin/env python3
"""Wave 30e (AG-3 Wallpaper.plist 'any' + com.apple.chronod widget unban +
Asia/Hong_Kong default timezone + AG-8 empty AVCaptureSession.plist +
AG-26 jetsamproperties.J317.plist):
Pure-scalar ARM64 incremental kernel update on top of Wave 36b-Cam (75c2873) champion:
  - Preserves 100% of Wave 36b-Cam (75c2873):
      * TouchSource.py::route()-derived EldenNvtDmaRoute.o (hard-verified in archive!)
      * NativeHidInput 5x IOProbeScore=10000 & zero keyboard collection
      * Wave 36b-Cam AG-4 S5KJNS/GC08A8 CCI + VFE-Gen4 RDI safe kernel base
      * Wave 32a AG-27 LUN0 persistent Data expand guard & REBOOT_FENCE FSM
      * Wave 29c-Prep AG-17 165Hz Touch Filter + AG-23 AP501U Palm/BLE
      * Wave 36a AG-20 TP0Z CLTM & shutdown FSM + AG-1 WCD9395 mic RO
      * Wave 35a AG-29 RTC NVRAM persist (write_back_pmic=0) + sleep DAG + DTW
      * Wave 33a AG-18a Dual-Slot NVRAM + AG-15/16/28 Wi-Fi SPSC & BTCOEX
      * Wave 31a AG-14/18b/25B Display 165Hz pacing + PeriodEstimator + FlipFSM
      * Wave 30d AG-10 monotonicclock + AG-13 bindfs identity + AG-8 icon_cache
      * Wave 30c AG-7 VFS Seqlock kpi_vfs.o (ELDEN_VFS_PROTCACHE)
      * Wave 30b AG-12 sched_clutch 8-core DF cap
      * Wave 28e-1 AG-22 efcc=0 charger gate (SET=0 / writes=0)
      * Untouched UEFI-mem16g-outside-earlywdt.fd (22f6d1dd...), 13.822 GiB RAM,
        Wave 27 PR #84 GPU, Wave 26b INTF_1 anti-tearing, 507 B boot-args + erto
  - Pure-scalar ARM64 incremental rebuild of ONLY kern_exec.o (unit 584):
      1. Default timezone Asia/Hong_Kong symlink in EldenWatchdogPolicy.inc
      2. Widget unban: LITE_DISABLED_SERVICES reduced 32 -> 31 (removes com.apple.chronod,
         keeps com.apple.liveactivitiesd etc.; supports --disable-chronod fast rollback)
      3. Three read-only bindfs static plist overlays in EldenWave30eUiOverlays.inc:
         - AG-3: 21H461 Wallpaper.plist patched to logicalScreenClass/screenClass='any'
         - AG-8: Empty AVCaptureSession.plist on CMCapture.framework/J317/
         - AG-26: Merged 21H461 jetsamproperties.J317.plist on LaunchDaemons bindfs union
"""
from pathlib import Path
import argparse, gzip, hashlib, importlib.util, json, os, plistlib, re, shutil, struct, subprocess, sys

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
ROOTFS_MNT = Path("/tmp/wave30e-mnt/root")
ROOTFS_DMG = Path("/tmp/wave30e-ipsw/044-76040-038.dmg")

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
    STAGE6, STAGE6_FILES, P15R3,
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
    LITE_DISABLED_SERVICES as BASE_32_DISABLED_SERVICES,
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave36b_camera_cci_rdi import (
    WORK as WAVE36B_WORK,
    OUT_WIN as WAVE36B_OUT_WIN,
    IMG_NAME as WAVE36B_IMG_NAME,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30e-ui-wallpaper-chronod-tz")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave30e-ui-wallpaper-chronod-tz-20261204"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave30e-ui-wallpaper-chronod-tz.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave30e-ui-wallpaper-chronod-tz.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave30e (WallpaperAny+Chronod+HKT+AVCap+Jetsam)"

WALLPAPER_REL = (
    "Library/Wallpaper/Collections/iPadOS_17~ipad.wallpaperCollection/"
    "Wallpapers/7570.iPadOS_17-834w-1112h@2x~ipad.wallpaper/Wallpaper.plist"
)
WALLPAPER_POINT = (
    "/Library/Wallpaper/Collections/iPadOS_17~ipad.wallpaperCollection/"
    "Wallpapers/7570.iPadOS_17-834w-1112h@2x~ipad.wallpaper"
)
WALLPAPER_LOWER = (
    "/Library/Wallpaper/Collections/iPadOS_17~ipad.wallpaperCollection/"
    "Wallpapers/7570.iPadOS_17-834w-1112h@2x~ipad.wallpaper/"
    "7570.iPadOS_17_Background-834w-1112h@2x~ipad.ca"
)
WALLPAPER_OWN = WALLPAPER_POINT + "/Wallpaper.plist"

AVCAPTURE_POINT = "/System/Library/PrivateFrameworks/CMCapture.framework"
AVCAPTURE_LOWER = "/System/Library/PrivateFrameworks/CMCapture.framework/Info.plist"
AVCAPTURE_OWN = "/System/Library/PrivateFrameworks/CMCapture.framework/J317/AVCaptureSession.plist"

JETSAM_BASE_REL = "System/Library/LaunchDaemons/com.apple.jetsamproperties.J207.plist"
JETSAM_OWN = "/System/Library/LaunchDaemons/com.apple.jetsamproperties.J317.plist"
JETSAM_OVERRIDES = {
    "com.apple.SpringBoard": {
        "ActiveSoftMemoryLimit": 1536,
        "InactiveHardMemoryLimit": 2048,
    },
    "com.apple.backboardd": {
        "ActiveSoftMemoryLimit": 1024,
        "InactiveHardMemoryLimit": 1536,
    },
    "org.blu-sharky.adrenoprobed": {
        "ActiveSoftMemoryLimit": 1024,
        "InactiveHardMemoryLimit": 1536,
    },
}


def load_py_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def format_c_array(name: str, data: bytes) -> str:
    lines = [f"static const unsigned char {name}[] = {{"]
    for i in range(0, len(data), 16):
        chunk = ",".join(f"0x{b:02x}" for b in data[i:i + 16])
        lines.append(f"    {chunk},")
    lines.append("};")
    return "\n".join(lines)


def build_wave30e_watchdog_policy(wd_text: str, disable_chronod: bool):
    if disable_chronod:
        disabled_services = list(BASE_32_DISABLED_SERVICES)
        log_marker = "(nehelper+lite27+fairplaydA2+chronod+liveactivitiesd; locationd+bluetoothd=enabled)"
        assert len(disabled_services) == 32
    else:
        disabled_services = [s for s in BASE_32_DISABLED_SERVICES if s != "com.apple.chronod"]
        log_marker = "(nehelper+lite27+fairplaydA2+liveactivitiesd; locationd+bluetoothd+chronod=enabled)"
        assert "com.apple.chronod" not in disabled_services
        assert "com.apple.liveactivitiesd" in disabled_services
        assert len(disabled_services) == len(set(disabled_services)) == 31

    for forbidden in ("com.apple.locationd", "com.apple.bluetoothd"):
        assert forbidden not in disabled_services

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

    assert "ELDEN_BOOT timezone=Asia/Hong_Kong ok=%d err=%d" in out, "Missing timezone injection in EldenWatchdogPolicy.inc"

    builtin_decl = (
        '\n/* Wave 28/30e: Board-static kernel-only boot-args (overridden by DarwinBoot cmdline). */\n'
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


def build_ui_overlays_header(out_dir: Path):
    assert ROOTFS_MNT.is_dir(), f"21H461 rootfs not mounted at {ROOTFS_MNT}"

    wp_mod = load_py_module("wallpaper_any_overlay", AG_WORK / "ui-amfi-cleanup/wallpaper_any_overlay.py")
    av_mod = load_py_module("avcapture_empty_overlay", AG_WORK / "boot-cache-offline/avcapture_empty_overlay.py")
    js_mod = load_py_module("jetsam_overlay", AG_WORK / "repo-guardrails-tooling-offline/jetsam_overlay.py")

    # 1. AG-3: Real 21H461 Wallpaper.plist -> screenClass='any' + logicalScreenClass='any'
    wp_src_path = ROOTFS_MNT / WALLPAPER_REL
    assert wp_src_path.is_file(), f"Missing 21H461 Wallpaper.plist: {wp_src_path}"
    wp_orig_bytes = wp_src_path.read_bytes()
    wp_patched_step1 = wp_mod.patch_wallpaper_plist_to_any(wp_orig_bytes)
    wp_dict = plistlib.loads(wp_patched_step1)
    wp_dict["logicalScreenClass"] = "any"
    wp_bytes = plistlib.dumps(wp_dict, fmt=plistlib.FMT_BINARY)
    wp_check = plistlib.loads(wp_bytes)
    assert wp_check["screenClass"] == "any" and wp_check["logicalScreenClass"] == "any"

    # 2. AG-8 Part 2: Empty AVCaptureSession.plist
    av_bytes = av_mod.build_empty_avcapture_session_plist()
    assert plistlib.loads(av_bytes) == {} and av_bytes.startswith(b"bplist00")

    # 3. AG-26 Part 3: Merged 21H461 jetsamproperties.J207.plist -> J317.plist
    js_src_path = ROOTFS_MNT / JETSAM_BASE_REL
    assert js_src_path.is_file(), f"Missing 21H461 jetsam plist: {js_src_path}"
    js_full = plistlib.loads(js_src_path.read_bytes())
    daemon_ov = js_full["Version4"]["Daemon"]["Override"]
    wrapped_in = plistlib.dumps({"Process": daemon_ov}, fmt=plistlib.FMT_BINARY)
    wrapped_out = js_mod.merge_jetsam_overlay(wrapped_in, JETSAM_OVERRIDES)
    js_full["Version4"]["Daemon"]["Override"] = plistlib.loads(wrapped_out)["Process"]
    js_bytes = plistlib.dumps(js_full, fmt=plistlib.FMT_BINARY, sort_keys=True)
    js_check = plistlib.loads(js_bytes)["Version4"]["Daemon"]["Override"]
    assert js_check["com.apple.SpringBoard"]["ActiveSoftMemoryLimit"] == 1536
    assert js_check["com.apple.SpringBoard"]["InactiveHardMemoryLimit"] == 2048
    assert js_check["com.apple.backboardd"]["ActiveSoftMemoryLimit"] == 1024
    assert js_check["org.blu-sharky.adrenoprobed"]["ActiveSoftMemoryLimit"] == 1024

    hdr = "\n".join([
        "#pragma once",
        f'#define ELDEN_W30E_WALLPAPER_POINT "{WALLPAPER_POINT}"',
        f'#define ELDEN_W30E_WALLPAPER_LOWER "{WALLPAPER_LOWER}"',
        f'#define ELDEN_W30E_WALLPAPER_OWN "{WALLPAPER_OWN}"',
        f'#define ELDEN_W30E_AVCAPTURE_POINT "{AVCAPTURE_POINT}"',
        f'#define ELDEN_W30E_AVCAPTURE_LOWER "{AVCAPTURE_LOWER}"',
        f'#define ELDEN_W30E_AVCAPTURE_OWN "{AVCAPTURE_OWN}"',
        f'#define ELDEN_W30E_JETSAM_OWN "{JETSAM_OWN}"',
        format_c_array("elden_w30e_wallpaper_plist", wp_bytes),
        format_c_array("elden_w30e_avcapture_plist", av_bytes),
        format_c_array("elden_w30e_jetsam_plist", js_bytes),
        "",
    ])
    hdr_path = out_dir / "EldenWave30eUiPayload.h"
    hdr_path.write_text(hdr, encoding="utf-8")
    meta = {
        "wallpaper_any": {
            "source_21h461": "/" + WALLPAPER_REL,
            "mount_point": WALLPAPER_POINT,
            "target_path": WALLPAPER_OWN,
            "orig_bytes": len(wp_orig_bytes),
            "patched_bytes": len(wp_bytes),
            "sha256": sha_bytes(wp_bytes),
        },
        "avcapture_empty": {
            "mount_point": AVCAPTURE_POINT,
            "target_path": AVCAPTURE_OWN,
            "bytes": len(av_bytes),
            "sha256": sha_bytes(av_bytes),
        },
        "jetsam_j317": {
            "source_21h461": "/" + JETSAM_BASE_REL,
            "target_path": JETSAM_OWN,
            "backing_path": "/private/var/ngpu/daemons/com.apple.jetsamproperties.J317.plist",
            "bytes": len(js_bytes),
            "sha256": sha_bytes(js_bytes),
            "overrides": JETSAM_OVERRIDES,
        },
    }
    return hdr_path, meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--disable-chronod", action="store_true", help="Fallback mode: keep com.apple.chronod disabled (32 services)")
    args = ap.parse_args()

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

    # 2. Run AG-3 / AG-8 / AG-26 Python unit tests + AG-26 full drivers/ scan
    for script_rel in (
        "ui-amfi-cleanup/wallpaper_any_overlay.py",
        "boot-cache-offline/avcapture_empty_overlay.py",
        "repo-guardrails-tooling-offline/jetsam_overlay.py",
    ):
        run([sys.executable, str(AG_WORK / script_rel)], f"test-{Path(script_rel).stem}", OUT)
    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    gr_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert gr_data["finding_count"] == 0, f"Expected 0 guardrails findings, got {gr_data['finding_count']}"
    print(f"[OK] AG-3/8/26 unit tests + AG-26 guardrails PASSED ({gr_data['files_scanned']} driver files, 0 findings)")

    # 3. Verify Wave 36b-Cam TouchSource.py::route()-derived EldenNvtDmaRoute.o is intact
    w36b_lcmd = json.loads((WAVE36B_WORK / "kernel/link-command.json").read_text())
    disp_arg = next(s for s in w36b_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    disp_ar = Path(disp_arg.split(",", 2)[2])
    dma_check_dir = OUT / "dma_check"
    dma_check_dir.mkdir()
    run([LLVM_AR, "x", str(disp_ar), "EldenNvtDmaRoute.o"], "dma-verify-extract", OUT, cwd=dma_check_dir)
    dma_nm = subprocess.check_output([str(LLVM_NM), str(dma_check_dir / "EldenNvtDmaRoute.o")], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    print("[OK] Verified TouchSource.py::route()-derived EldenNvtDmaRoute.o preserved intact")

    # 4. Generate EldenWave30eUiPayload.h + EldenWatchdogPolicy.inc + patched EldenIconCpuStage.inc
    hdr_path, overlays_meta = build_ui_overlays_header(OUT)
    print(
        f"[OK] Built 21H461 UI overlays: wallpaper_any={overlays_meta['wallpaper_any']['patched_bytes']}B, "
        f"avcapture_empty={overlays_meta['avcapture_empty']['bytes']}B, "
        f"jetsam_j317={overlays_meta['jetsam_j317']['bytes']}B"
    )

    wd_src = WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc"
    wd_w30e_text, rendered_policy, policy_bytes_len, disabled_services, log_marker = build_wave30e_watchdog_policy(
        wd_src.read_text(encoding="utf-8"), disable_chronod=args.disable_chronod
    )
    guard_mod = load_py_module("elden_data_guard", WORKTREE / "drivers/EldenDataCapacity/GuardSource.py")
    wd_bytes, wd_n = guard_mod.patch(wd_w30e_text.encode("utf-8"))
    assert wd_n == 1, f"Expected 1 guard predicate in EldenWatchdogPolicy.inc, got {wd_n}"
    new_wd_file = OUT / "EldenWatchdogPolicy.inc"
    new_wd_file.write_bytes(wd_bytes)

    s35_icon_stage = Path("/root/elden-r86-work/s35-chain/objs2/kern_exec_src/EldenIconCpuStage.inc")
    assert s35_icon_stage.is_file()
    icon_stage_text = s35_icon_stage.read_text(encoding="utf-8")
    assert "UINT64_C(2147483648)" in icon_stage_text
    assert "native_data_persist_state==2" in icon_stage_text
    hook_anchor = '    printf("ELDEN_ICON_CPU stage=%s error=%d overlay-stage=%d library=%lu agent=%lu normal-dependency=1\\n",\n        error?"refused":"ready",error,mount_stage,(unsigned long)sizeof(elden_icon_cpu_payload),(unsigned long)sizeof(elden_icon_agent_payload));\n}'
    assert hook_anchor in icon_stage_text, "Unexpected end of EldenIconCpuStage.inc"
    new_icon_stage_text = (
        '#include "EldenWave30eUiOverlays.inc"\n'
        + icon_stage_text.replace(
            hook_anchor,
            hook_anchor[:-1] + "    elden_wave30e_ui_overlays_prepare(p, scratch);\n}",
            1,
        )
    )
    new_icon_stage_file = OUT / "EldenIconCpuStage.inc"
    new_icon_stage_file.write_text(new_icon_stage_text, encoding="utf-8")
    print(
        f"[OK] Prepared Wave 30e EldenWatchdogPolicy.inc ({len(disabled_services)} disabled services, "
        f"chronod={'disabled' if args.disable_chronod else 'enabled'}, tz=Asia/Hong_Kong) + EldenIconCpuStage.inc"
    )

    # 5. Pure-scalar ARM64 incremental rebuild of ONLY kern_exec.o (unit 584)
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
    assert wd_swapped >= 1 and icon_swapped >= 1, f"Overlay swap failed: wd={wd_swapped} icon={icon_swapped}"
    ov["fallthrough"] = True
    ke_ov = OUT / "kern_exec.overlay.json"
    ke_ov.write_text(json.dumps(ov, indent=2) + "\n")

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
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
    run(kcmd, "kern-exec-compile-wave30e", OUT, cwd=ke_cwd, env=env)

    assert not any(k.endswith("/__mod_init_func") for k in sections(new_kern_exec_obj))
    w28_ke_obj = WAVE28_WORK / "kernel/kern_exec.o"
    assert w28_ke_obj.is_file()
    check_zero_fp_simd_diff(w28_ke_obj, new_kern_exec_obj, "kern_exec.o")
    old_ke_sha, new_ke_sha = sha_file(w28_ke_obj), sha_file(new_kern_exec_obj)
    assert new_ke_sha != old_ke_sha
    ke_raw = new_kern_exec_obj.read_bytes()
    for m in (
        b"ELDEN_BOOT timezone=Asia/Hong_Kong ok=%d err=%d",
        b"ELDEN_W30E_OVERLAY name=wallpaper_any stage=%d error=%d bytes=%lu",
        b"ELDEN_W30E_OVERLAY name=avcapture_empty stage=%d error=%d bytes=%lu",
        b"ELDEN_W30E_OVERLAY name=jetsam_j317 stage=%d error=%d bytes=%lu",
        BUILTIN_BOOT_ARGS_STR.encode("ascii"),
        log_marker.encode("ascii"),
        rendered_policy.encode("ascii"),
    ):
        assert m in ke_raw, f"Missing marker {m!r} in kern_exec.o"
    if not args.disable_chronod:
        assert b"<key>com.apple.chronod</key><true/>" not in ke_raw
    assert b"<key>com.apple.liveactivitiesd</key><true/>" in ke_raw
    print(f"[OK] kern_exec.o rebuilt (0 FP/SIMD, 0 mod_init): {new_ke_sha[:16]}... (w28={old_ke_sha[:16]}...)")

    # 6. Link native.macho (inheriting 100% of Wave 36b-Cam except kern_exec.o)
    fl_idx = next(i for i, s in enumerate(w36b_lcmd) if s == "-filelist")
    old_filelist_lines = Path(w36b_lcmd[fl_idx + 1]).read_text().splitlines()
    swapped_ke = False
    new_filelist_lines = []
    for line in old_filelist_lines:
        if line.strip().endswith("/kern_exec.o"):
            new_filelist_lines.append(str(new_kern_exec_obj))
            swapped_ke = True
        else:
            new_filelist_lines.append(line)
    assert swapped_ke, "kern_exec.o not found in Wave 36b link.filelist"
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")

    lcmd = list(w36b_lcmd)
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        NEW_CONSUMER_DESC,
        b"ELDEN_BOOT timezone=Asia/Hong_Kong ok=%d err=%d",
        b"ELDEN_W30E_OVERLAY name=wallpaper_any stage=%d error=%d bytes=%lu",
        b"ELDEN_W30E_OVERLAY name=avcapture_empty stage=%d error=%d bytes=%lu",
        b"ELDEN_W30E_OVERLAY name=jetsam_j317 stage=%d error=%d bytes=%lu",
        b"ELDEN_CAMERA_CCI_RDI ok=%u mmio_writes=0 ldo_writes=0",
        b"ELDEN_DATA_EXPAND_GUARD ok=%u gpt_untouched=1 userdata_protected=1",
        b"ELDEN_VFS_PROTCACHE hits=%llu misses=%llu stores=%llu stale=%llu",
        b"ELDEN_BINDFS_IDENTITY path=%s",
        b"ELDEN_CHARGER_EFCC_GATE",
        BUILTIN_BOOT_ARGS_STR.encode("ascii"),
        log_marker.encode("ascii"),
        bytes.fromhex(PR84_ARTIFACTS["adrenoprobed"]["cdhash"]),
    ):
        assert marker in native_bytes, f"Missing marker {marker!r} in native.macho"
    w30e_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified: {w30e_native_sha}")

    # 7. Prelink 30/30 + entry transform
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
    w30e_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w30e_entry_sha}")

    # 8. Reuse Wave 36b-Cam's UNMODIFIED ADT, TrustCache, and PR #84 GPUAddon
    w36b_img = WAVE36B_OUT_WIN / WAVE36B_IMG_NAME
    w36b_img_sha = sha_file(w36b_img)
    w36b_raw = w36b_img.read_bytes()
    w36b_ksz = struct.unpack_from("<I", w36b_raw, 8)[0]
    w36b_decomp = gzip.decompress(w36b_raw[4096:4096 + w36b_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w36b_fat = Fat(w36b_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w36b_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w36b_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w36b_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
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

    # 9. Boot-args (identical 507 B champion default)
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
        "wave": "wave30e-ui-wallpaper-chronod-tz",
        "baseline_commit": "75c2873",
        "baseline_wave36b_sha256": w36b_img_sha,
        "chronod_enabled": not args.disable_chronod,
        "disabled_service_count": len(disabled_services),
        "disabled_services": disabled_services,
        "timezone_default": "Asia/Hong_Kong",
        "ui_bindfs_overlays": overlays_meta,
        "AG26_guardrails": {
            "files_scanned": gr_data["files_scanned"],
            "finding_count": gr_data["finding_count"],
        },
        "rebuilt_scalar_objects": {
            "kern_exec.o": new_ke_sha,
            "kern_exec.old.o": old_ke_sha,
            "native.macho": w30e_native_sha,
            "entry_kernel.macho": w30e_entry_sha,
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
        "elden_haptics_has_limits": 0,
        "max_gain": [0, 0],
        "zero_audio": True,
        "no_hid_keyboard_collection": True,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(
        f"[PASS] {IMG_NAME}: sha256={checked.sha256} session={session} "
        f"boot_args={boot_args_bytes}B chronod={'enabled' if not args.disable_chronod else 'disabled'} "
        f"disabled={len(disabled_services)} guardrails_findings=0"
    )


if __name__ == "__main__":
    main()
