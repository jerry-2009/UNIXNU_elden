#!/usr/bin/env python3
"""Wave 28e-1 (Dual Type-C Charger Read-Only Closure + efcc=1 Gate): Single-variable
update on top of Wave 28d (28719fd) champion base:
  - Preserves 100% of Wave 28d (28719fd): zero AppleUserHIDEventDriver,
    5x IOProbeScore=10000 HID personalities, with_kbd_prefix=0, PMK8550 RTC
    wall-clock seed (erto=1793707239), PE_builtin_boot_args (507 B),
    ELDEN_BATTERY (PR #147 read-only), Wave 27 PR #84 3x 4K GPU + Wave 26b
    INTF_1 anti-tearing + 13.822 GiB RAM + 8/8 cores + kpi_vfs.o DataProtect +
    32-service disabled.plist + untouched UEFI-mem16g-outside-earlywdt.fd.
  - Pure-scalar ARM64 incremental rebuild of libEldenPmicClient.a ONLY
    (0 FP/SIMD regression, 0 new __DATA,__mod_init_func):
      1. ChargePolicy.o  <- LinkSource.header() + LinkSource.policy()
         (GLINK disconnect anti-sticky inhibit recovery).
      2. PdBootstrap.o   <- PdHighIclSource.pd_bootstrap().
      3. UsbIcl.o        <- PdHighIclSource.usb_icl().
      4. EldenChargerEfccFsm.o <- AG-22 pure scalar C11 efcc=1 gate FSM.
      5. PmicClient.o    <- PdHighIclSource.client() with independent efcc=1
         gate backed by EldenChargerEfccFsm (champion default efcc=0 enforces
         100% read-only charger SET=0 / writes=0).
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
    str(WORKTREE / "drivers/EldenPmicGlink"),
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
    verify_scalar_no_init,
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28d_vkbd_zero_dk import (
    WORK as WAVE28D_WORK,
    OUT_WIN as WAVE28D_OUT_WIN,
    IMG_NAME as WAVE28D_IMG_NAME,
)

import LinkSource
import PdHighIclSource

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28e1-charger-efcc")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28e1-charger-efcc-20261203"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28e1-charger-efcc.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28e1-charger-efcc.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28e1 (Charger-EFCC-Gate)"


def compile_pmic_unit(res, job_idx, src_path, out_obj, extra_incs, out_dir, tag, cwd, env):
    cmd = list(res[str(job_idx)]["command"])
    if "-ivfsoverlay" in cmd:
        vi = cmd.index("-ivfsoverlay") + 1
        ov = json.loads(Path(cmd[vi]).read_text())
        ov["fallthrough"] = True
        ov_p = out_dir / f"{tag}.overlay.json"
        ov_p.write_text(json.dumps(ov))
        cmd[vi] = str(ov_p)
    old_src = next(x for x in cmd if x.endswith((".c", ".cpp")) and "/" in x)
    cmd[cmd.index(old_src)] = str(src_path)
    cmd[cmd.index("-o") + 1] = str(out_obj)
    ins = cmd.index("-cc1") + 1
    inc_args = []
    for inc in extra_incs:
        inc_args += ["-I", str(inc)]
    cmd = cmd[:ins] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + inc_args + cmd[ins:]
    run(cmd, f"{tag}-compile", out_dir, cwd=cwd, env=env)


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

    # ------------------------------------------------------------------
    # 2. Run AG-22 host unit test (EldenChargerEfccFsm.c + TestChargerEfccFsm.c)
    # ------------------------------------------------------------------
    pmic_dir = WORKTREE / "drivers/EldenPmicGlink"
    wifi_dir = WORKTREE / "drivers/EldenWifi"
    fsm_h = pmic_dir / "EldenChargerEfccFsm.h"
    fsm_c = pmic_dir / "EldenChargerEfccFsm.c"
    fsm_test_c = pmic_dir / "TestChargerEfccFsm.c"
    for p in (fsm_h, fsm_c, fsm_test_c):
        assert p.is_file(), f"Missing Wave 28e-1 source: {p}"

    host_test_bin = OUT / "test_charger_efcc_fsm"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(pmic_dir),
        str(fsm_c), str(fsm_test_c),
        "-o", str(host_test_bin),
    ], "host-efcc-test-compile", OUT)
    test_out = run([str(host_test_bin)], "host-efcc-test-run", OUT)
    assert "ALL WAVE 28E-1 CHARGER EFCC FSM HOST UNIT TESTS PASSED" in test_out
    print("[OK] EldenChargerEfccFsm host unit test PASSED (10k efcc=0 zero-write fuzz + efcc=1 FSM)")

    # ------------------------------------------------------------------
    # 3. Generate LinkSource + PdHighIclSource (with efcc=1 gate) and
    #    rebuild libEldenPmicClient.a (pure scalar ARM64)
    # ------------------------------------------------------------------
    gen_src = OUT / "pmic_src"
    gen_src.mkdir()
    for hdr in pmic_dir.glob("*.h"):
        shutil.copy2(hdr, gen_src / hdr.name)
    charge_policy_h = gen_src / "ChargePolicy.h"
    charge_policy_c = gen_src / "ChargePolicy.c"
    pd_bootstrap_c = gen_src / "PdBootstrap.c"
    usb_icl_c = gen_src / "UsbIcl.c"
    pmic_client_cpp = gen_src / "PmicClient.cpp"

    charge_policy_h.write_bytes(LinkSource.header())
    charge_policy_c.write_bytes(LinkSource.policy())
    pd_bootstrap_c.write_bytes(PdHighIclSource.pd_bootstrap())
    usb_icl_c.write_bytes(PdHighIclSource.usb_icl())
    client_bytes = PdHighIclSource.client()
    for needle in (
        b'#include "EldenChargerEfccFsm.h"',
        b'PE_parse_boot_argn("efcc",&efccMode,sizeof(efccMode))',
        b"elden_chg_fsm_init(&efccFsm,efccMode==1",
        b"ELDEN_CHARGER_EFCC_GATE",
        b"ELDEN_CHARGER_EFCC_STATE",
        b"elden_chg_fsm_step(&efccFsm,&ev,&wantVal)",
        b"ELDEN_BATTERY_RUNTIME",
    ):
        assert needle in client_bytes, f"Missing expected Wave 28e-1 snippet in generated PmicClient.cpp: {needle!r}"
    pmic_client_cpp.write_bytes(client_bytes)
    shutil.copy2(fsm_c, gen_src / "EldenChargerEfccFsm.c")

    w28d_kdir = WAVE28D_WORK / "kernel"
    w28d_lcmd = json.loads((w28d_kdir / "link-command.json").read_text())
    pmic_args = [s for s in w28d_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPmicClient.a")]
    assert len(pmic_args) == 1, f"Expected 1 libEldenPmicClient.a in Wave 28d link command, got {pmic_args}"
    old_pmic_ar = Path(pmic_args[0].split(",", 2)[2])
    assert old_pmic_ar.is_file(), f"Missing Wave 28d libEldenPmicClient.a: {old_pmic_ar}"

    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    idx_client = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/PmicClient.cpp"))
    idx_usb_icl = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/UsbIcl.c"))
    idx_policy = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/ChargePolicy.c"))
    idx_pd_boot = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/PdBootstrap.c"))

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    pmic_cwd = BASE_NATIVE / "build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT"
    if not (pmic_cwd / "meta_features.h").is_file():
        pmic_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/native-before-archive-success/build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT")

    export_hdrs = BASE_NATIVE / "build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/EXPORT_HDRS"
    extra_incs_c = [
        gen_src, wifi_dir,
        export_hdrs / "osfmk", export_hdrs / "bsd",
        export_hdrs / "libkern", export_hdrs / "iokit",
    ]
    extra_incs_cxx = [gen_src, wifi_dir]

    rebuilt_objs = {}
    for name, jidx, spath, tag, has_old, incs in (
        ("ChargePolicy.o", idx_policy, charge_policy_c, "charge-policy", True, extra_incs_c),
        ("PdBootstrap.o", idx_pd_boot, pd_bootstrap_c, "pd-bootstrap", True, extra_incs_c),
        ("UsbIcl.o", idx_usb_icl, usb_icl_c, "usb-icl", True, extra_incs_c),
        ("EldenChargerEfccFsm.o", idx_policy, gen_src / "EldenChargerEfccFsm.c", "charger-efcc-fsm", False, extra_incs_c),
        ("PmicClient.o", idx_client, pmic_client_cpp, "pmic-client", True, extra_incs_cxx),
    ):
        new_obj = OUT / name
        compile_pmic_unit(res, jidx, spath, new_obj, incs, OUT, tag, pmic_cwd, env)
        verify_scalar_no_init(new_obj, OUT, name)
        if has_old:
            old_obj = OUT / f"{name}.old"
            old_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pmic_ar), name]))
            check_zero_fp_simd_diff(old_obj, new_obj, name)
        rebuilt_objs[name] = sha_file(new_obj)
        print(f"[OK] {name} rebuilt (0 FP/SIMD, 0 mod_init): {rebuilt_objs[name][:16]}...")

    pmic_client_raw = (OUT / "PmicClient.o").read_bytes()
    for marker in (
        b"ELDEN_CHARGER_EFCC_GATE",
        b"ELDEN_CHARGER_EFCC_STATE",
        b"ELDEN_FCC_LIM",
        b"ELDEN_PD_HIGH_ICL",
    ):
        assert marker in pmic_client_raw, f"Missing marker in PmicClient.o: {marker!r}"
    pmic_nm = subprocess.check_output([str(LLVM_NM), str(OUT / "PmicClient.o")], text=True)
    for sym in (
        "_elden_chg_fsm_init",
        "_elden_chg_fsm_step",
        "_elden_battery_runtime_configure",
        "_elden_battery_runtime_update",
        "_elden_wifi_battery_ready",
    ):
        assert sym in pmic_nm, f"Missing symbol {sym} in PmicClient.o"

    pmic_ar_dir = OUT / "pmic_ar"
    pmic_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pmic_ar)], "pmic-extract", OUT, cwd=pmic_ar_dir)
    for name in rebuilt_objs:
        shutil.copy2(OUT / name, pmic_ar_dir / name)
    pmic_members = sorted(p.name for p in pmic_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pmic_ar = pmic_ar_dir / "libEldenPmicClient.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pmic_ar, *pmic_members], "pmic-ar", OUT, cwd=pmic_ar_dir)
    print(f"[OK] libEldenPmicClient.a rebuilt ({len(pmic_members)} members): {sha_file(new_pmic_ar)[:16]}...")

    # ------------------------------------------------------------------
    # 4. Relink native.macho (swapping ONLY libEldenPmicClient.a on Wave 28d)
    # ------------------------------------------------------------------
    lcmd = [f"-Wl,-force_load,{new_pmic_ar}" if x == pmic_args[0] else x for x in w28d_lcmd]
    assert f"-Wl,-force_load,{new_pmic_ar}" in lcmd
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        NEW_CONSUMER_DESC,
        b"ELDEN_TOUCH_PERSONALITY",
        b"ELDEN_BUTTON_PERSONALITY",
        b"ELDEN_MOTION_PERSONALITY kind=%u(%s) add=%u score=%u vid=0x%04x pid=0x%04x usage=0x20,0x%02x",
        b"ELDEN_CHARGER_EFCC_GATE",
        b"ELDEN_CHARGER_EFCC_STATE",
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
    w28e1_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified: {w28e1_native_sha}")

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
    assert b"ELDEN_CHARGER_EFCC_GATE" in ek_bytes
    assert b"ELDEN_CHARGER_EFCC_STATE" in ek_bytes
    assert b"ELDEN_TOUCH_PERSONALITY" in ek_bytes
    assert b"ELDEN_RTC wall-clock" in ek_bytes
    w28e1_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w28e1_entry_sha}")

    # ------------------------------------------------------------------
    # 5. Reuse Wave 28d's UNMODIFIED ADT, TrustCache, and PR #84 GPUAddon
    # ------------------------------------------------------------------
    w28d_img = WAVE28D_OUT_WIN / WAVE28D_IMG_NAME
    assert w28d_img.is_file(), f"Missing Wave 28d image: {w28d_img}"
    w28d_img_sha = sha_file(w28d_img)
    w28d_raw = w28d_img.read_bytes()
    w28d_ksz = struct.unpack_from("<I", w28d_raw, 8)[0]
    w28d_decomp = gzip.decompress(w28d_raw[4096:4096 + w28d_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28d_fat = Fat(w28d_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w28d_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w28d_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w28d_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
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
    # 6. Boot-args: Champion default efcc=0 (read-only SET=0 / writes=0)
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
    assert "efcc=1" not in new_args.split(), "Champion default must keep efcc=0!"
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
    assert b"ELDEN_CHARGER_EFCC_GATE" in rb_kernel
    assert b"ELDEN_CHARGER_EFCC_STATE" in rb_kernel

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "flashed_to_device": False,
        "wave": "wave28e1-charger-efcc",
        "baseline_commit": "28719fd",
        "baseline_wave28d_sha256": w28d_img_sha,
        "charger_efcc_gate": {
            "default_efcc": 0,
            "default_charger_set": 0,
            "default_writes": 0,
            "link_source_integrated": True,
            "pd_high_icl_efcc_gated": True,
            "ag22_fsm_integrated": True,
            "host_unit_test_passed": True,
            "fsm_h_sha256": sha_file(fsm_h),
            "fsm_c_sha256": sha_file(fsm_c),
            "pd_high_icl_source_sha256": sha_file(pmic_dir / "PdHighIclSource.py"),
        },
        "rebuilt_scalar_objects": {
            **rebuilt_objs,
            "libEldenPmicClient.a": sha_file(new_pmic_ar),
            "native.macho": w28e1_native_sha,
            "entry_kernel.macho": w28e1_entry_sha,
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
        f"boot_args={boot_args_bytes}B efcc=0(default read-only SET=0)"
    )


if __name__ == "__main__":
    main()
