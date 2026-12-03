#!/usr/bin/env python3
"""Wave 28 (Neon): PE_builtin_boot_args slimming + EldenBattery/PR #147 verification
on top of Wave 25c-4i (e8329d4) champion base:
  - Preserves 100% of Wave 25c-4i (e8329d4): Wave 27 PR #84 3x 4K GPU + Wave 26b
    INTF_1 anti-tearing + 13.822 GiB RAM + SensorPageHid + kpi_vfs.o DataProtect +
    32-service disabled.plist (locationd & bluetoothd ENABLED, chronod &
    liveactivitiesd DISABLED) + Wave 24d BatteryRuntime.o (default contract
    profile=1, multiplier=-1 + UniXNU-sheng PR #147 AppleRawExternalConnected &
    read-only non-PD adapter power validation, charger SET=0 / writes=0).
  - Ports UniXNU-sheng PE_builtin_boot_args mechanism into pexpert/gen/bootargs.c
    (unit 968, weak fallback) and defines strong char PE_builtin_boot_args[] in
    EldenWatchdogPolicy.inc (unit 584 kern_exec.o) carrying 28 static kernel-only
    board switches, slashing DarwinBoot command-line boot_args from 1011 B to
    ~505 B (>500 B headroom freed under 1023 B ceiling) while keeping all
    mandatory, DarwinBoot, userspace/m2v, and per-build flags on the command line.
  - Pure-scalar ARM64 incremental rebuild of bootargs.o (unit 968) + kern_exec.o
    (unit 584) ONLY (0 FP/SIMD regression, 0 new __DATA,__mod_init_func).
"""
from pathlib import Path
import gzip, hashlib, json, os, plistlib, re, shutil, struct, subprocess, sys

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
    STAGE6, STAGE6_FILES, P15R3,
    PRELINK_TOOL, ORIG_KC, INPUTS,
    LLVM_NM,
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
    NEW_CONSUMER_DESC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave27 import (
    WORK as WAVE27_WORK,
    OUT_WIN as WAVE27_OUT_WIN,
    IMG_NAME as WAVE27_IMG_NAME,
    PR84_ARTIFACTS,
    OLD_ADRENOPROBED_CDHASH,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave25c3_autorotate import (
    load_module,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave25c4b_autorotate import (
    EXPECTED_NEW_LC_CDHASH as STRIPPED_LC_CDHASH,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave25c4i_autorotate import (
    WORK as WAVE25C4I_WORK,
    OUT_WIN as WAVE25C4I_OUT_WIN,
    IMG_NAME as WAVE25C4I_IMG_NAME,
    EXPECTED_ORIG_LC_CDHASH,
    EXPECTED_ORIG_LC_BYTES,
    EXPECTED_ORIG_LCS_BYTES,
    EXPECTED_ORIG_LC_JOBS,
    LITE_DISABLED_SERVICES,
    LOG_MARKER,
    build_wave25c4i_watchdog_policy,
    compute_cdhash_from_detached_sig,
)

BASE_XNU = Path("/root/elden-r86-work/UniXNU_elden/lab/clean-build-20261114/isolated/unified/xnu")
WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28-battery")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28-battery-20261203"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28-battery.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28-battery.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28 (Battery-PR147-BuiltinBootArgs)"

ORIG_BOOTARGS_C = Path(
    "/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records/"
    "cpu-guard-20261111/tree/.cache/xnu-work/pexpert/gen/bootargs.c"
)
ORIG_BOOTARGS_OV = Path("/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/source-overlay.json")

# Strictly kernel-only static board switches (all parsed exclusively via
# PE_parse_boot_argn(); never read by UEFI DarwinBoot or userspace/m2v).
# Any flag present on the DarwinBoot command line overrides these.
BUILTIN_KERNEL_ARGS = [
    # Offline legacy display/graphics pipeline (8 tokens)
    "offline-mobile-graphics-load",
    "offline-legacy-register",
    "offline-legacy-phase=4",
    "offline-legacy-gop",
    "offline-legacy-pm",
    "offline-legacy-validate",
    "offline-legacy-transfer",
    "offline-legacy-cpu-present",
    # ADSP / PMIC / read-only battery telemetry (6 tokens; charger SET=0)
    "elden-adsp=2",
    "elden-pmic",
    "elden-ucsi-init=2",
    "elden-usb-icl=2",
    "elden-charge-control",
    "elden-battery",
    # Touch / Keys / HID (7 tokens)
    "elden-key-events",
    "elden-key-state=2",
    "elden-hid",
    "elden-touch=7",
    "elden-touch-hid",
    "elden-touch-helper",
    "elden-touch-id-base",
    # WatchdogPolicy / Thermal / Icon-CPU / Wireless PCIe-WCN (7 tokens)
    "elden-disable-watchdogd",
    "elden-thermal=3",
    "elden-icon-cpu",
    "elden-pcie-root",
    "elden-wlan-power",
    "elden-pcie-full-on",
    "elden-wcn-power=4",
]
BUILTIN_BOOT_ARGS_STR = " ".join(BUILTIN_KERNEL_ARGS)
BUILTIN_BOOT_ARG_KEYS = {t.partition("=")[0] for t in BUILTIN_KERNEL_ARGS}

MANDATORY_CMDLINE_TOKENS = (
    "elden-gop-console",
    "elden-early-wdt=1",
    "sh=600",
    "ebl=6",
    "m2v-lazy-staging=0",
    "elden-tear-wait=1",
)


def patch_bootargs_c(src_text: str) -> str:
    """Apply UniXNU-sheng PE_builtin_boot_args weak-fallback patch to pexpert/gen/bootargs.c."""
    old_argn = (
        "boolean_t\n"
        "PE_parse_boot_argn(\n"
        "\tconst char      *arg_string,\n"
        "\tvoid            *arg_ptr,\n"
        "\tint                     max_len)\n"
        "{\n"
        "\treturn PE_parse_boot_argn_internal(PE_boot_args(), arg_string, arg_ptr, max_len, FALSE);\n"
        "}"
    )
    new_argn = (
        "__attribute__((weak)) char PE_builtin_boot_args[] = \"\";\n\n"
        "boolean_t\n"
        "PE_parse_boot_argn(\n"
        "\tconst char      *arg_string,\n"
        "\tvoid            *arg_ptr,\n"
        "\tint                     max_len)\n"
        "{\n"
        "\treturn PE_parse_boot_argn_internal(PE_boot_args(), arg_string, arg_ptr, max_len, FALSE) ||\n"
        "\t       PE_parse_boot_argn_internal(PE_builtin_boot_args, arg_string, arg_ptr, max_len, FALSE);\n"
        "}"
    )
    assert old_argn in src_text, "Unexpected PE_parse_boot_argn block in bootargs.c"
    out = src_text.replace(old_argn, new_argn, 1)

    old_str = (
        "boolean_t\n"
        "PE_parse_boot_arg_str(\n"
        "\tconst char      *arg_string,\n"
        "\tchar            *arg_ptr,\n"
        "\tint                     strlen)\n"
        "{\n"
        "\treturn PE_parse_boot_argn_internal(PE_boot_args(), arg_string, arg_ptr, strlen, TRUE);\n"
        "}"
    )
    new_str = (
        "boolean_t\n"
        "PE_parse_boot_arg_str(\n"
        "\tconst char      *arg_string,\n"
        "\tchar            *arg_ptr,\n"
        "\tint                     strlen)\n"
        "{\n"
        "\treturn PE_parse_boot_argn_internal(PE_boot_args(), arg_string, arg_ptr, strlen, TRUE) ||\n"
        "\t       PE_parse_boot_argn_internal(PE_builtin_boot_args, arg_string, arg_ptr, strlen, TRUE);\n"
        "}"
    )
    assert old_str in out, "Unexpected PE_parse_boot_arg_str block in bootargs.c"
    out = out.replace(old_str, new_str, 1)
    return out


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

    # Verify worktree BatteryRuntime.cpp carries default contract + PR #147 read-only logic
    batt_src = (WORKTREE / "drivers/EldenPmicGlink/BatteryRuntime.cpp").read_text(encoding="utf-8")
    assert "unsigned enable=0,profile=1;int multiplier=-1;" in batt_src
    assert 'flag("AppleRawExternalConnected",s.external);' in batt_src
    assert "validateAdapterPower" in batt_src
    assert "charger SET=0" in batt_src
    print("[OK] Verified worktree BatteryRuntime.cpp (default profile=1/multiplier=-1 + PR #147 read-only)")

    # ------------------------------------------------------------------
    # 2. Pure-scalar ARM64 rebuild of bootargs.o (unit 968) with PE_builtin_boot_args
    # ------------------------------------------------------------------
    assert ORIG_BOOTARGS_C.is_file(), f"Missing original bootargs.c: {ORIG_BOOTARGS_C}"
    assert ORIG_BOOTARGS_OV.is_file(), f"Missing source-overlay.json: {ORIG_BOOTARGS_OV}"
    patched_bootargs_c = OUT / "bootargs.c"
    patched_bootargs_c.write_text(patch_bootargs_c(ORIG_BOOTARGS_C.read_text(encoding="utf-8")), encoding="utf-8")

    b_ov = json.loads(ORIG_BOOTARGS_OV.read_text())
    ba_swapped = 0
    def patch_ba_ov(nodes):
        nonlocal ba_swapped
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "bootargs.c":
                n["external-contents"] = str(patched_bootargs_c)
                ba_swapped += 1
            if "contents" in n:
                patch_ba_ov(n["contents"])
    patch_ba_ov(b_ov["roots"])
    assert ba_swapped >= 1, "Failed to swap bootargs.c in source-overlay.json"
    b_ov["fallthrough"] = True
    ba_ov_path = OUT / "bootargs.overlay.json"
    ba_ov_path.write_text(json.dumps(b_ov, indent=2) + "\n")

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    new_bootargs_obj = OUT / "bootargs.o"
    bcmd = list(xres["968"]["command"])
    bcmd[bcmd.index("-ivfsoverlay") + 1] = str(ba_ov_path)
    bcmd[bcmd.index("-o") + 1] = str(new_bootargs_obj)
    pexpert_dev_dir = Path(
        "/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records/"
        "cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/pexpert/DEVELOPMENT"
    )
    ins_b = bcmd.index("-cc1") + 1
    bcmd = bcmd[:ins_b] + ["-I", str(pexpert_dev_dir)] + bcmd[ins_b:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    run(bcmd, "bootargs-compile", OUT, cwd=pexpert_dev_dir if pexpert_dev_dir.is_dir() else OUT, env=env)

    assert not any(k.endswith("/__mod_init_func") for k in sections(new_bootargs_obj))
    orig_bootargs_obj = BASE_XNU / "build/objects/968-attempt1.o"
    assert orig_bootargs_obj.is_file(), f"Missing original 968-attempt1.o: {orig_bootargs_obj}"
    check_zero_fp_simd_diff(orig_bootargs_obj, new_bootargs_obj, "bootargs.o")
    new_ba_sha = sha_file(new_bootargs_obj)
    old_ba_sha = sha_file(orig_bootargs_obj)
    assert new_ba_sha != old_ba_sha, "bootargs.o SHA256 did not change!"
    ba_nm = subprocess.check_output([str(LLVM_NM), str(new_bootargs_obj)], text=True)
    assert "PE_builtin_boot_args" in ba_nm, "PE_builtin_boot_args symbol missing in bootargs.o"
    print(f"[OK] bootargs.o rebuilt (0 FP/SIMD, 0 mod_init): {new_ba_sha} (orig={old_ba_sha[:16]}...)")

    # ------------------------------------------------------------------
    # 3. Prepare Wave 28 EldenWatchdogPolicy.inc (Wave 25c-4i 32-job policy +
    #    strong char PE_builtin_boot_args[] definition)
    # ------------------------------------------------------------------
    wd_src = WORKTREE / "patches/xnu/EldenWatchdogPolicy.inc"
    wd_wave25c4i_text, rendered_policy, policy_bytes_len = build_wave25c4i_watchdog_policy(
        wd_src.read_text(encoding="utf-8")
    )
    builtin_decl = (
        '\n/* Wave 28: Board-static kernel-only boot-args (overridden by DarwinBoot cmdline). */\n'
        f'char PE_builtin_boot_args[] = "{BUILTIN_BOOT_ARGS_STR}";\n'
    )
    wd_wave28_text = wd_wave25c4i_text + builtin_decl
    guard_mod = load_module("elden_data_guard", WORKTREE / "drivers/EldenDataCapacity/GuardSource.py")
    wd_bytes, wd_n = guard_mod.patch(wd_wave28_text.encode("utf-8"))
    assert wd_n == 1, f"Expected 1 guard predicate in EldenWatchdogPolicy.inc, got {wd_n}"
    new_wd_file = OUT / "EldenWatchdogPolicy.inc"
    new_wd_file.write_bytes(wd_bytes)
    print(
        f"[OK] Prepared Wave 28 EldenWatchdogPolicy.inc: {len(LITE_DISABLED_SERVICES)} disabled services "
        f"({policy_bytes_len} B) + PE_builtin_boot_args ({len(BUILTIN_KERNEL_ARGS)} tokens, {len(BUILTIN_BOOT_ARGS_STR)} B)"
    )

    # ------------------------------------------------------------------
    # 4. Locate Wave 27's ORIGINAL unmodified EldenWifiServiceAssets.h (563 jobs)
    # ------------------------------------------------------------------
    w27_ke_ov_path = WAVE27_WORK / "kernel/kern_exec.overlay.json"
    assert w27_ke_ov_path.is_file(), f"Missing Wave 27 kern_exec.overlay.json: {w27_ke_ov_path}"
    w27_ov = json.loads(w27_ke_ov_path.read_text())
    orig_assets_paths = set()
    def find_orig_assets(nodes):
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "EldenWifiServiceAssets.h":
                orig_assets_paths.add(Path(n["external-contents"]))
            if "contents" in n:
                find_orig_assets(n["contents"])
    find_orig_assets(w27_ov["roots"])
    assert len(orig_assets_paths) == 1
    orig_assets_h = next(iter(orig_assets_paths))
    orig_assets_text = orig_assets_h.read_text(encoding="utf-8")
    m_lc = re.search(r"elden_wifi_launch_cache\[\]=\{([^}]+)\}", orig_assets_text)
    m_lcs = re.search(r"elden_wifi_launch_cache_signature\[\]=\{([^}]+)\}", orig_assets_text)
    assert m_lc and m_lcs
    orig_lc_bytes = bytes(int(x) for x in m_lc.group(1).split(","))
    orig_lcs_bytes = bytes(int(x) for x in m_lcs.group(1).split(","))
    assert len(orig_lc_bytes) == EXPECTED_ORIG_LC_BYTES
    assert len(orig_lcs_bytes) == EXPECTED_ORIG_LCS_BYTES
    orig_lc_cdhash = compute_cdhash_from_detached_sig(orig_lcs_bytes)
    assert orig_lc_cdhash == EXPECTED_ORIG_LC_CDHASH

    # ------------------------------------------------------------------
    # 5. Pure-scalar ARM64 rebuild of kern_exec.o (unit 584)
    # ------------------------------------------------------------------
    ov = json.loads(w27_ke_ov_path.read_text())
    wd_swapped = 0
    def patch_ke_ov(nodes):
        nonlocal wd_swapped
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "EldenWatchdogPolicy.inc":
                n["external-contents"] = str(new_wd_file)
                wd_swapped += 1
            if "contents" in n:
                patch_ke_ov(n["contents"])
    patch_ke_ov(ov["roots"])
    assert wd_swapped >= 1
    ov["fallthrough"] = True
    ke_ov = OUT / "kern_exec.overlay.json"
    ke_ov.write_text(json.dumps(ov, indent=2) + "\n")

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
        "-I", "/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source",
    ] + kcmd[ins_k:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    ke_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/units/working/kern_exec")
    if not ke_cwd.exists():
        ke_cwd = OUT
    run(kcmd, "kern-exec-compile", OUT, cwd=ke_cwd, env=env)

    assert not any(k.endswith("/__mod_init_func") for k in sections(new_kern_exec_obj))
    w25c4i_ke_obj = WAVE25C4I_WORK / "kernel/kern_exec.o"
    assert w25c4i_ke_obj.is_file(), f"Missing Wave 25c-4i kern_exec.o: {w25c4i_ke_obj}"
    check_zero_fp_simd_diff(w25c4i_ke_obj, new_kern_exec_obj, "kern_exec.o")
    new_ke_sha = sha_file(new_kern_exec_obj)
    old_ke_sha = sha_file(w25c4i_ke_obj)
    assert new_ke_sha != old_ke_sha
    ke_raw = new_kern_exec_obj.read_bytes()
    assert BUILTIN_BOOT_ARGS_STR.encode("ascii") in ke_raw
    assert rendered_policy.encode("ascii") in ke_raw
    assert LOG_MARKER.encode("ascii") in ke_raw
    print(f"[OK] kern_exec.o rebuilt (0 FP/SIMD, 0 mod_init): {new_ke_sha} (w25c4i={old_ke_sha[:16]}...)")

    # ------------------------------------------------------------------
    # 6. Relink native.macho (swapping ONLY bootargs.o + kern_exec.o on top of Wave 25c-4i)
    # ------------------------------------------------------------------
    w25c4i_lcmd = json.loads((WAVE25C4I_WORK / "kernel/link-command.json").read_text())
    fl_idx = next(i for i, s in enumerate(w25c4i_lcmd) if s == "-filelist")
    old_filelist_lines = Path(w25c4i_lcmd[fl_idx + 1]).read_text().splitlines()
    swapped_ba = False
    swapped_ke = False
    new_filelist_lines = []
    for line in old_filelist_lines:
        s = line.strip()
        if s.endswith("/968-attempt1.o"):
            new_filelist_lines.append(str(new_bootargs_obj))
            swapped_ba = True
        elif s.endswith("/kern_exec.o"):
            new_filelist_lines.append(str(new_kern_exec_obj))
            swapped_ke = True
        else:
            new_filelist_lines.append(line)
    assert swapped_ba, "968-attempt1.o not found in Wave 25c-4i link.filelist"
    assert swapped_ke, "kern_exec.o not found in Wave 25c-4i link.filelist"

    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")
    lcmd = list(w25c4i_lcmd)
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_nm = subprocess.check_output([str(LLVM_NM), str(OUT / "native.macho")], text=True)
    pe_sym_lines = [l for l in native_nm.splitlines() if "PE_builtin_boot_args" in l]
    assert pe_sym_lines and any(" D _PE_builtin_boot_args" in l for l in pe_sym_lines), (
        f"Strong _PE_builtin_boot_args not found in native.macho: {pe_sym_lines}"
    )
    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        NEW_CONSUMER_DESC,
        b"com.unixnu.dataprotect-class",
        b"AppleRawExternalConnected",
        b"EldenAdapterMeasuredWatts",
        b"ELDEN_BATTERY published cycle=",
        BUILTIN_BOOT_ARGS_STR.encode("ascii"),
        rendered_policy.encode("ascii"),
        LOG_MARKER.encode("ascii"),
        orig_lc_bytes,
        orig_lcs_bytes,
        bytes.fromhex(PR84_ARTIFACTS["adrenoprobed"]["cdhash"]),
    ):
        assert marker in native_bytes, f"Missing expected marker in native.macho: {marker[:64]!r}"
    w28_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified ({pe_sym_lines[0]}): {w28_native_sha}")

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
    assert BUILTIN_BOOT_ARGS_STR.encode("ascii") in ek_bytes
    assert b"AppleRawExternalConnected" in ek_bytes
    assert b"EldenAdapterMeasuredWatts" in ek_bytes
    w28_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w28_entry_sha}")

    # ------------------------------------------------------------------
    # 7. Reuse Wave 27's UNMODIFIED ADT, TrustCache, and PR #84 GPUAddon
    # ------------------------------------------------------------------
    w27_img = WAVE27_OUT_WIN / WAVE27_IMG_NAME
    w25c4i_img = WAVE25C4I_OUT_WIN / WAVE25C4I_IMG_NAME
    assert w27_img.is_file() and w25c4i_img.is_file()
    w25c4i_img_sha = sha_file(w25c4i_img)
    w27_raw = w27_img.read_bytes()
    w27_ksz = struct.unpack_from("<I", w27_raw, 8)[0]
    w27_decomp = gzip.decompress(w27_raw[4096:4096 + w27_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w27_fat = Fat(w27_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w27_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w27_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w27_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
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
    # 8. Slimmed Boot-args: move BUILTIN_KERNEL_ARGS out of DarwinBoot cmdline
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
    ])
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    saved_bytes = 1011 - boot_args_bytes
    assert boot_args_bytes <= 1023, f"boot-args too long: {boot_args_bytes} B"
    assert saved_bytes > 400, f"Expected >400 B saved via PE_builtin_boot_args, got {saved_bytes} B"
    for req_tok in MANDATORY_CMDLINE_TOKENS:
        assert req_tok in new_args.split(), f"Required boot-arg missing: {req_tok}"
    for moved_key in BUILTIN_BOOT_ARG_KEYS:
        assert moved_key not in {t.partition("=")[0] for t in new_args.split()}, (
            f"Moved built-in arg still on cmdline: {moved_key}"
        )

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
    assert BUILTIN_BOOT_ARGS_STR.encode("ascii") in rb_kernel
    assert b"AppleRawExternalConnected" in rb_kernel
    assert b"EldenAdapterMeasuredWatts" in rb_kernel

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "flashed_to_device": False,
        "wave": "wave28-battery-builtin-bootargs",
        "baseline_commit": "e8329d4",
        "baseline_wave25c4i_sha256": w25c4i_img_sha,
        "pe_builtin_boot_args": {
            "enabled": True,
            "token_count": len(BUILTIN_KERNEL_ARGS),
            "bytes": len(BUILTIN_BOOT_ARGS_STR),
            "value": BUILTIN_BOOT_ARGS_STR,
            "cmdline_before_bytes": 1011,
            "cmdline_after_bytes": boot_args_bytes,
            "cmdline_saved_bytes": saved_bytes,
            "symbol_line": pe_sym_lines[0],
        },
        "battery_contract": {
            "default_profile": 1,
            "default_current_multiplier": -1,
            "apple_raw_external_connected": True,
            "non_pd_power_validation": True,
            "charger_set_writes": 0,
        },
        "rebuilt_scalar_objects": {
            "bootargs.o": new_ba_sha,
            "bootargs.orig.o": old_ba_sha,
            "kern_exec.o": new_ke_sha,
            "kern_exec.w25c4i.o": old_ke_sha,
            "native.macho": w28_native_sha,
            "entry_kernel.macho": w28_entry_sha,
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
        f"boot_args={boot_args_bytes}B (saved {saved_bytes}B vs 1011B) "
        f"builtin={len(BUILTIN_KERNEL_ARGS)} tokens ({len(BUILTIN_BOOT_ARGS_STR)}B)"
    )


if __name__ == "__main__":
    main()
