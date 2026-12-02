#!/usr/bin/env python3
"""Wave 21 (Neon): Single-variable P2 logical 90-degree landscape rotation
(sheng-fb-rotate=1 / compact alias sfr) on top of the 2/2 live-verified
Wave 20 champion chassis (commit fbade6b).

Single-variable changes over Wave 20 (all Wave 20 BT/Wi-Fi wiring + Wave 19
dual-layer 30s WDT handoff + sh=600 + 6 bindfs/APFS shutdown preserved):
  1. Pure-scalar ARM64 incremental rebuild (-target-feature -neon -fp-armv8 /
     -mgeneral-regs-only, 0 FP/SIMD regression, __mod_init_func invariant):
     - NativeLegacyDisplay.late.o (3040x1904 logical -> 1904x3040 panel GOP
       via 32x32 tiled CPU rotate + WC pair blit, video.v_rotate stays 0)
     - EldenNvtPoints.o + EldenNvtRuntime.o (inverse 90 deg touch transform
       on 19040x30400 raw coordinates)
     - mot_W2MotionProbe.o (SO(3) mount matrix {2, 1, -3} under sfr/rotate=1)
  2. Boot-args budget <= 1023 B:
     - Preserves EVERY Wave 20 flag verbatim (elden-gop-console,
       elden-early-wdt=1, sh=600, ebl=6, m2v-lazy-staging=0, etc.) and adds
       compact alias `sfr` (parses as 1 via PE_parse_boot_argn("sfr", ...)),
       bringing total boot_args to 1022 B <= 1023 B.
  3. Strict invariants:
     - /chosen/display-rotation stays 0 (NEVER 90)
     - Untouched UEFI-mem16g-outside-earlywdt.fd (22f6d1dd...)
     - 30/30 Apple executable regions preserved
     - AVB rollback_index=1738713600, footer_location=0, parent_chain=3
     - Zero audio, haptics 0/0, zero iPadOS 27 QcaBTType0.dylib shim.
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
OBJDUMP = LLVM_BIN / "llvm-objdump"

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
from build_and_package_stage7_fullstack_12p998g_opt2_gpu_present import (
    patch_adt_ram_gpuaddon_and_outside, verify_adt_outside_prop,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave15_early_wdt import (
    STAGE7_8G_WORK, LAYER1_PATCH, TRIM_FLAGS, verify_earlywdt_uefi_fd,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave19_earlywdt_handoff import (
    UEFI_EARLYWDT_FD, EXPECTED_UEFI_EARLYWDT_SHA, WORK as WAVE19_WORK,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave20_p2_wireless import (
    BT_HELPER_PATH, WIFI_SUPPLICANT_SRC, WIFI_JOB_PLIST_SRC,
    STOCK_LAUNCHD_SRC, ADRENOPROBED_JOB_SRC,
    verify_dts_wireless_nodes, verify_wave19_shutdown_bindfs,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-12p998g-m2v-new-wave21-p2-rotate")
OUT_WIN = EDL_WORK / "stage7-fullstack-12p998g-m2v-new-wave21-p2-rotate-20261202"
IMG_NAME = "boot-signed-fullstack-12p998g-m2v-new-wave21-p2-rotate.img"
AUDIT_NAME = "audit-stage7-fullstack-12p998g-m2v-new-wave21-p2-rotate.json"
TITLE = "FullStack-12.998G-M2V-New-7494126-Wave21 (P2-Rotate90+P2-Wireless+EarlyWDT+SMPHold+GOP)"


def verify_scalar_no_init(obj: Path, out: Path, label: str):
    dis = run([OBJDUMP, "--disassemble", "--no-show-raw-insn", obj], label + "-asm", out)
    ops = re.findall(r"^\s*[0-9a-fA-F]+:\s+(.+)$", dis, re.M)
    if not ops or any(re.search(r"\b[vsdqhb][0-9]+(?:\b|\.)", s) for s in ops):
        raise RuntimeError(f"Non-scalar FP/SIMD instruction in {label}: {obj}")
    if any(k.endswith("/__mod_init_func") for k in sections(obj)):
        raise RuntimeError(f"Forbidden __mod_init_func in {label}: {obj}")


def compile_cxx_cc1(base_native: Path, job_suffix: str, src: Path, obj: Path,
                    extra_includes, out: Path, label: str, extra_defines=None, after_includes=None):
    cap = json.loads((base_native / "capture.json").read_text())
    res = json.loads((base_native / "build/results.json").read_text())
    job_idx, job = next((i, j) for i, j in enumerate(cap["jobs"]) if j["file"].endswith(job_suffix))
    cmd = list(res[str(job_idx)]["command"])
    cmd[cmd.index("-o") + 1] = str(obj)
    if "-x" in cmd:
        cmd[cmd.index("-x") + 2] = str(src)
    else:
        cmd[-1] = str(src)
    if "-ivfsoverlay" in cmd:
        vi = cmd.index("-ivfsoverlay") + 1
        ov = json.loads(Path(cmd[vi]).read_text())
        ov["fallthrough"] = True
        ovp = out / (label + ".overlay.json")
        ovp.write_text(json.dumps(ov))
        cmd[vi] = str(ovp)
    ins = cmd.index("-cc1") + 1
    extra = []
    for d in (extra_defines or []):
        extra += ["-D", d]
    for inc in extra_includes:
        extra += ["-I", str(inc)]
    for inc in (after_includes or []):
        extra += ["-idirafter", str(inc)]
    extra += ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    cmd = cmd[:ins] + extra + cmd[ins:]
    old = job["file"].split("/research/", 1)[0]
    project = base_native / "build/project"
    cwd = Path(re.sub(re.escape(old) + r"/(research/)?", lambda m: str(project) + ("/records/" if m[1] else "/"), job["directory"]))
    if not cwd.exists():
        cwd = out
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    run(cmd, label + "-compile", out, cwd=cwd, env=env)


def main():
    OUT = WORK / "kernel"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 1. Verify untouched Layer 1 UEFI FD, DTS wireless, & shutdown chain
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
    # 2. Incremental pure-scalar ARM64 rebuild of the 4 rotation objects
    # ------------------------------------------------------------------
    w19_lcmd = json.loads((WAVE19_WORK / "kernel/link-command.json").read_text())
    disp_args = [s for s in w19_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a")]
    mot_args = [s for s in w19_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenMotion.a")]
    assert len(disp_args) == 1 and len(mot_args) == 1
    old_disp_ar = Path(disp_args[0].split(",", 2)[2])
    old_mot_ar = Path(mot_args[0].split(",", 2)[2])

    # 2a. NativeLegacyDisplay.late.o
    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    disp_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/NativeLegacyDisplay.cpp"))
    dcmd = list(res[str(disp_idx)]["command"])
    if "-ivfsoverlay" in dcmd:
        dvi = dcmd.index("-ivfsoverlay") + 1
        dov = json.loads(Path(dcmd[dvi]).read_text())
        dov["fallthrough"] = True
        dov_p = OUT / "NativeLegacyDisplay.overlay.json"
        dov_p.write_text(json.dumps(dov))
        dcmd[dvi] = str(dov_p)
    disp_src = WORKTREE / "profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp"
    old_dsrc = next(x for x in dcmd if x.endswith("/NativeLegacyDisplay.cpp"))
    dcmd[dcmd.index(old_dsrc)] = str(disp_src)
    raw_disp_obj = OUT / "NativeLegacyDisplay.o"
    new_disp_obj = OUT / "NativeLegacyDisplay.late.o"
    dcmd[dcmd.index("-o") + 1] = str(raw_disp_obj)
    ins_d = dcmd.index("-cc1") + 1
    dcmd = dcmd[:ins_d] + [
        "-I", str(WORKTREE / "profiles/v104-display-cache/sources"),
        "-I", str(WORKTREE / "profiles/v95-fbwc-pairs/sources"),
        "-idirafter", "/root/xnu-tree/iokit",
        "-target-feature", "-neon", "-target-feature", "-fp-armv8",
    ] + dcmd[ins_d:]
    disp_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/units/working/EldenDisplayGlue")
    if not disp_cwd.exists():
        disp_cwd = OUT
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    run(dcmd, "display-native-compile", OUT, cwd=disp_cwd, env=env)
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        raw_disp_obj, new_disp_obj,
    ], "display-native-late", OUT)
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert sections(new_disp_obj).get("__DATA/__mod_init_func") == sections(old_disp_obj).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    print(f"[OK] NativeLegacyDisplay.late.o rebuilt (0 FP/SIMD regression): {sha_file(new_disp_obj)}")

    # 2b. EldenNvtPoints.o (PointReport.c)
    touch_dir = WORKTREE / "drivers/EldenNvt36536"
    geni_dir = WORKTREE / "profiles/v91/reconstruction/cores/QcomGeniSpi"
    nvt_fw_dir = Path("/root/elden-r86-work/clean-bt-kernel-linux2/nvt")
    assert (nvt_fw_dir / "EldenNvtFirmware.h").is_file(), f"Missing EldenNvtFirmware.h in {nvt_fw_dir}"
    new_pts_obj = OUT / "EldenNvtPoints.o"
    run([
        CLANG, "--target=arm64-apple-ios17.0", "-O2", "-ffreestanding", "-fno-builtin",
        "-mgeneral-regs-only", "-c",
        "-I", str(touch_dir),
        str(touch_dir / "PointReport.c"), "-o", str(new_pts_obj),
    ], "touch-points-compile", OUT, env=env)
    verify_scalar_no_init(new_pts_obj, OUT, "EldenNvtPoints.o")
    old_pts_obj = OUT / "EldenNvtPoints.old.o"
    old_pts_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenNvtPoints.o"]))
    check_zero_fp_simd_diff(old_pts_obj, new_pts_obj, "EldenNvtPoints.o")
    print(f"[OK] EldenNvtPoints.o rebuilt (0 FP/SIMD): {sha_file(new_pts_obj)}")

    # 2c. EldenNvtRuntime.o (Runtime.cpp)
    new_rt_obj = OUT / "EldenNvtRuntime.o"
    touch_inc = [touch_dir, geni_dir, WORKTREE / "package", WORKTREE / "soc/sm8750/include", nvt_fw_dir]
    compile_cxx_cc1(BASE_NATIVE, "/NativeHidInput.cpp", touch_dir / "Runtime.cpp", new_rt_obj, touch_inc, OUT, "touch-runtime")
    verify_scalar_no_init(new_rt_obj, OUT, "EldenNvtRuntime.o")
    old_rt_obj = OUT / "EldenNvtRuntime.old.o"
    old_rt_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenNvtRuntime.o"]))
    check_zero_fp_simd_diff(old_rt_obj, new_rt_obj, "EldenNvtRuntime.o")
    print(f"[OK] EldenNvtRuntime.o rebuilt (0 FP/SIMD): {sha_file(new_rt_obj)}")

    # 2d. mot_W2MotionProbe.o (W2MotionProbe.cpp)
    motion_dir = WORKTREE / "drivers/EldenMotion"
    pmic_dir = WORKTREE / "drivers/EldenPmicGlink"
    smmu_dir = WORKTREE / "drivers/EldenSmmu"
    gen_dir = STAGE7_8G_WORK / "kernel/gen"
    motion_inc = [gen_dir, gen_dir / "motion", motion_dir, gen_dir / "qrtr", pmic_dir, smmu_dir, smmu_dir / "upstream"]
    bsd_after = [Path("/root/xnu-tree/bsd"), Path("/root/xnu-tree/libkern")]
    new_mot_obj = OUT / "mot_W2MotionProbe.o"
    compile_cxx_cc1(
        BASE_NATIVE, "/NativeUfs.cpp", motion_dir / "W2MotionProbe.cpp", new_mot_obj,
        motion_inc, OUT, "mot-W2MotionProbe",
        extra_defines=["ELDEN_MOTION_PACK_SEED=1", "ELDEN_ADSP_REAL_EPOCH=1"],
        after_includes=bsd_after,
    )
    verify_scalar_no_init(new_mot_obj, OUT, "mot_W2MotionProbe.o")
    old_mot_obj = OUT / "mot_W2MotionProbe.old.o"
    old_mot_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_mot_ar), "mot_W2MotionProbe.o"]))
    check_zero_fp_simd_diff(old_mot_obj, new_mot_obj, "mot_W2MotionProbe.o")
    print(f"[OK] mot_W2MotionProbe.o rebuilt (0 FP/SIMD): {sha_file(new_mot_obj)}")

    # ------------------------------------------------------------------
    # 3. Repack libNativeLegacyDisplay.late.a + libEldenMotion.a & link native.macho
    # ------------------------------------------------------------------
    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    shutil.copy2(new_pts_obj, disp_ar_dir / "EldenNvtPoints.o")
    shutil.copy2(new_rt_obj, disp_ar_dir / "EldenNvtRuntime.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar", OUT, cwd=disp_ar_dir)

    mot_ar_dir = OUT / "motion_ar"
    mot_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_mot_ar)], "mot-extract", OUT, cwd=mot_ar_dir)
    shutil.copy2(new_mot_obj, mot_ar_dir / "mot_W2MotionProbe.o")
    mot_members = sorted(p.name for p in mot_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_mot_ar = mot_ar_dir / "libEldenMotion.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_mot_ar, *mot_members], "mot-ar", OUT, cwd=mot_ar_dir)

    lcmd = list(w19_lcmd)
    lcmd[lcmd.index(disp_args[0])] = "-Wl,-force_load," + str(new_disp_ar)
    lcmd[lcmd.index(mot_args[0])] = "-Wl,-force_load," + str(new_mot_ar)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    nm_out = subprocess.check_output([str(LLVM_NM), "-n", str(OUT / "native.macho")], text=True)
    for sym in (
        "_elden_nvt_decode_rotated",
        "_elden_early_wdt_pet_now",
        "_elden_early_wdt_handoff_disable",
        "_elden_early_wdt_restore_time_rc",
        "_elden_panic_return_to_fastboot",
        "_native_adreno_connect_granted",
        "_native_kobj_map_grant",
        "_pmap_adopt_outside_page",
        "_arm_vm_outside_range",
    ):
        assert sym in nm_out, f"Missing symbol {sym} in native.macho"
    native_bytes = (OUT / "native.macho").read_bytes()
    for needle in (
        b"ELDEN_DISPLAY fb_rotate mode=%u logical=%ux%u panel=%ux%u v_rotate=%lu",
        b"ELDEN_DISPLAY rotate_copy count=%llu bytes=%llu ticks=%llu mode=%u",
        b"ELDEN_TOUCH real-input start gpio-irq=162 poll-ms=8 raw-max=19040,30400 normalized-max=32767 rotate=%u no-panel-reset=1",
        b"ELDEN_MOTION_EMO2 mount kind=%u fb_rot=%u mount=%d,%d,%d",
        b"sheng-fb-rotate\0",
        b"sfr\0",
        b"ELDEN_EARLY_WDT handoff_disable rc=%d; handoff_restore_time rc=%d bark=27000 bite=30000; autoreturn+REBOOT_FENCE active",
    ):
        assert needle in native_bytes, f"Missing string {needle!r} in native.macho"
    print(f"[OK] native.macho linked & audited: {sha_file(OUT / 'native.macho')}")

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
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {sha_file(entry_kernel)}")

    # ------------------------------------------------------------------
    # 5. Preserve ALL Wave 20 P2 wireless wiring + ADT (display-rotation=0)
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

    adt_12p998 = patch_adt_ram_gpuaddon_and_outside(base_adt_path.read_bytes(), WINDOW_BYTES, OUTSIDE_DT_SLOTS)
    adt_bytes, adt_p2_meta = wire_p2_bt_wifi_adt(adt_12p998)
    assert verify_adt_outside_prop(adt_bytes, OUTSIDE_DT_SLOTS * 16), "Outside DT prop lost"
    adt_tree = adt_decode(adt_bytes)
    chosen_node = _find_child(adt_tree, "chosen")
    arm_io_node = _find_child(adt_tree, "arm-io")
    rot_prop = _get_prop(chosen_node, "display-rotation")
    assert rot_prop is None or rot_prop == struct.pack("<I", 0), "display-rotation MUST remain 0"
    assert BT_TEXT_FIXUP in _get_prop(chosen_node, "text-fixups"), "Missing bluetoothd text-fixup"
    assert _find_child(arm_io_node, "wlan") is not None, "Missing /arm-io/wlan"
    assert _find_child(arm_io_node, "bluetooth") is not None, "Missing /arm-io/bluetooth"
    assert_no_ipados27_bt_shim(adt_bytes, "final ADT")

    w19_trust = append_cdhashes(base_trust_path.read_bytes(), M2V_NEW_CDHASHES + [EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH])
    trust_bytes, tc_p2_meta = wire_p2_bt_wifi_trustcache(
        w19_trust,
        [EXPECTED_BLUETOOL_CDHASH, EXPECTED_SUPPLICANT_CDHASH, launchd_cdhash],
    )
    gpuaddon_bytes, gpu_manifest = build_gpuaddon_m2v_new(NGPU_ROOT, M2V_NEW_DIR)

    # ------------------------------------------------------------------
    # 6. Boot-args (Wave 20 verbatim + compact `sfr` -> 1022 B <= 1023 B)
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
        "sfr",
    ])
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 1023, f"boot-args too long: {boot_args_bytes} B"
    toks = new_args.split()
    for req_tok in ("elden-gop-console", "elden-early-wdt=1", "sh=600", "ebl=6", "m2v-lazy-staging=0", "sfr"):
        assert req_tok in toks, f"Required boot-arg missing: {req_tok}"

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
        "wave": "wave21-p2-rotate90-single-variable",
        "baseline_commit": "fbade6b",
        "memory_layout": "12.998 GiB (Wave 13/14b/19/20 proven, no static outside-RAM)",
        "display_rotation": 0,
        "rotation_patch_applied": True,
        "rotation_boot_arg": "sfr (compact alias for sheng-fb-rotate=1, 90 deg CCW)",
        "ipados27_qcabttype0_forbidden": True,
        "rebuilt_scalar_objects": {
            "NativeLegacyDisplay.late.o": sha_file(new_disp_obj),
            "EldenNvtPoints.o": sha_file(new_pts_obj),
            "EldenNvtRuntime.o": sha_file(new_rt_obj),
            "mot_W2MotionProbe.o": sha_file(new_mot_obj),
            "libNativeLegacyDisplay.late.a": sha_file(new_disp_ar),
            "libEldenMotion.a": sha_file(new_mot_ar),
            "native.macho": sha_file(OUT / "native.macho"),
            "entry_kernel.macho": sha_file(entry_kernel),
            "zero_fp_simd_regression": True,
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
            "uefi_fd_untouched_from_wave18_19_20": True,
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
