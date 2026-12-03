#!/usr/bin/env python3
"""Wave 30a (Cross-SKU SMMU-500 CR0 Key-Bit Mask + AG-26 Guardrails Tooling):
Single-variable update on top of Wave 28e-1 (c69c965) champion base:
  - Preserves 100% of Wave 28e-1 (c69c965): AG-22 efcc=1 charger gate (default
    efcc=0 read-only SET=0 / writes=0), zero AppleUserHIDEventDriver, 5x
    IOProbeScore=10000 HID personalities, with_kbd_prefix=0, PMK8550 RTC
    wall-clock seed, PE_builtin_boot_args (507 B), Wave 27 PR #84 3x 4K GPU +
    Wave 26b INTF_1 anti-tearing + 13.822 GiB RAM + 8/8 cores + untouched UEFI FD.
  - Pure-scalar ARM64 incremental rebuild of ONLY two SMMU objects
    (0 FP/SIMD regression, 0 new __DATA,__mod_init_func):
      1. EldenNvtDmaRoute.o inside libNativeLegacyDisplay.late.a
         (drivers/EldenNvt36536/DmaRoute.c)
      2. smmu_Select.o inside libEldenPcie.a
         (drivers/EldenSmmu/Select.c)
    Replaces hardcoded CR0 == 0x00230406u with AG-24 elden_smmu_cr0_valid()
    key-bit mask validator (CLIENTPD==0, GFIE|GFRE|USFCFG|SMCFCFG|GCFGFIE==1,
    allowing 12GB/16GB SKU firmware variance such as VMIDPNE).
  - Runs AG-24 host unit test (TestSmmuCr0Mask.c) and AG-26 guardrails scanner
    + jetsam_overlay unit tests.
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28e1_charger_efcc import (
    WORK as WAVE28E1_WORK,
    OUT_WIN as WAVE28E1_OUT_WIN,
    IMG_NAME as WAVE28E1_IMG_NAME,
    compile_pmic_unit,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30a-smmu-cr0")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave30a-smmu-cr0-20261203"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave30a-smmu-cr0.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave30a-smmu-cr0.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave30a (SMMU-CR0-Mask)"


def main():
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

    # 2. Run AG-24 SMMU CR0 host unit test & AG-26 guardrails tooling tests
    smmu_dir = WORKTREE / "drivers/EldenSmmu"
    nvt_dir = WORKTREE / "drivers/EldenNvt36536"
    guard_dir = WORKTREE / "tools/guardrails"
    host_test = OUT / "test_smmu_cr0_mask"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(smmu_dir),
        str(smmu_dir / "TestSmmuCr0Mask.c"),
        "-o", str(host_test),
    ], "host-smmu-cr0-test-compile", OUT)
    t_out = run([str(host_test)], "host-smmu-cr0-test-run", OUT)
    assert "ALL WAVE 30A SMMU CR0 MASK HOST UNIT TESTS PASSED" in t_out
    print("[OK] TestSmmuCr0Mask host unit test PASSED")

    run([sys.executable, str(guard_dir / "elden_guardrails_scan.py")], "guardrails-unittest", OUT)
    run([sys.executable, str(guard_dir / "jetsam_overlay.py")], "jetsam-overlay-unittest", OUT)
    scan_out = OUT / "guardrails-scan.json"
    scan_stdout = run([
        sys.executable, str(guard_dir / "elden_guardrails_scan.py"),
        "--scan", str(smmu_dir), str(scan_out),
    ], "guardrails-scan-smmu", OUT)
    scan_res = json.loads(scan_out.read_text(encoding="utf-8"))
    assert scan_res["finding_count"] == 0, f"Guardrail findings in EldenSmmu: {scan_res}"
    print(f"[OK] AG-26 guardrails scanner & jetsam_overlay tests PASSED ({scan_stdout.strip()})")

    # 3. Rebuild ONLY EldenNvtDmaRoute.o (in libNativeLegacyDisplay.late.a)
    #    and smmu_Select.o (in libEldenPcie.a) using pure scalar ARM64 C11
    w28e1_lcmd = json.loads((WAVE28E1_WORK / "kernel/link-command.json").read_text())
    disp_args = [s for s in w28e1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a")]
    pcie_args = [s for s in w28e1_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a")]
    assert len(disp_args) == 1 and len(pcie_args) == 1
    old_disp_ar = Path(disp_args[0].split(",", 2)[2])
    old_pcie_ar = Path(pcie_args[0].split(",", 2)[2])

    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    idx_c = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/ChargePolicy.c"))

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    cwd = BASE_NATIVE / "build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT"
    if not (cwd / "meta_features.h").is_file():
        cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/native-before-archive-success/build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT")
    export_hdrs = BASE_NATIVE / "build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/EXPORT_HDRS"
    common_incs = [
        smmu_dir, nvt_dir, WORKTREE / "package", WORKTREE / "soc/sm8750/include",
        export_hdrs / "osfmk", export_hdrs / "bsd",
        export_hdrs / "libkern", export_hdrs / "iokit",
    ]

    # 3a. EldenNvtDmaRoute.o
    new_dma_obj = OUT / "EldenNvtDmaRoute.o"
    old_dma_obj = OUT / "EldenNvtDmaRoute.old.o"
    old_dma_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "EldenNvtDmaRoute.o"]))
    compile_pmic_unit(res, idx_c, nvt_dir / "DmaRoute.c", new_dma_obj, common_incs, OUT, "nvt-dma-route", cwd, env)
    verify_scalar_no_init(new_dma_obj, OUT, "EldenNvtDmaRoute.o")
    check_zero_fp_simd_diff(old_dma_obj, new_dma_obj, "EldenNvtDmaRoute.o")
    dma_nm = subprocess.check_output([str(LLVM_NM), str(new_dma_obj)], text=True)
    assert "_elden_touch_route_attach" in dma_nm and "_elden_touch_route_detach" in dma_nm
    assert sha_file(new_dma_obj) != sha_file(old_dma_obj)
    print(f"[OK] EldenNvtDmaRoute.o rebuilt (0 FP/SIMD, 0 mod_init): {sha_file(new_dma_obj)[:16]}...")

    # 3b. smmu_Select.o
    new_sel_obj = OUT / "smmu_Select.o"
    old_sel_obj = OUT / "smmu_Select.old.o"
    old_sel_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_pcie_ar), "smmu_Select.o"]))
    compile_pmic_unit(res, idx_c, smmu_dir / "Select.c", new_sel_obj, common_incs, OUT, "smmu-select", cwd, env)
    verify_scalar_no_init(new_sel_obj, OUT, "smmu_Select.o")
    check_zero_fp_simd_diff(old_sel_obj, new_sel_obj, "smmu_Select.o")
    sel_nm = subprocess.check_output([str(LLVM_NM), str(new_sel_obj)], text=True)
    assert "_elden_smmu_select_boot_domain" in sel_nm
    assert sha_file(new_sel_obj) != sha_file(old_sel_obj)
    print(f"[OK] smmu_Select.o rebuilt (0 FP/SIMD, 0 mod_init): {sha_file(new_sel_obj)[:16]}...")

    # Repack archives
    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_dma_obj, disp_ar_dir / "EldenNvtDmaRoute.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar", OUT, cwd=disp_ar_dir)

    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pcie_ar)], "pcie-extract", OUT, cwd=pcie_ar_dir)
    shutil.copy2(new_sel_obj, pcie_ar_dir / "smmu_Select.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pcie_ar, *pcie_members], "pcie-ar", OUT, cwd=pcie_ar_dir)

    # 4. Relink native.macho
    lcmd = []
    for x in w28e1_lcmd:
        if x == disp_args[0]:
            lcmd.append(f"-Wl,-force_load,{new_disp_ar}")
        elif x == pcie_args[0]:
            lcmd.append(f"-Wl,-force_load,{new_pcie_ar}")
        else:
            lcmd.append(x)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        NEW_CONSUMER_DESC,
        b"ELDEN_TOUCH_PERSONALITY",
        b"ELDEN_CHARGER_EFCC_GATE",
        b"ELDEN_BATTERY published cycle=",
        BUILTIN_BOOT_ARGS_STR.encode("ascii"),
        LOG_MARKER.encode("ascii"),
        b"ELDEN_RTC wall-clock",
        bytes.fromhex(PR84_ARTIFACTS["adrenoprobed"]["cdhash"]),
    ):
        assert marker in native_bytes
    w30a_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified: {w30a_native_sha}")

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
    w30a_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w30a_entry_sha}")

    # 5. Reuse Wave 28e-1's UNMODIFIED ADT, TrustCache, and PR #84 GPUAddon
    w28e1_img = WAVE28E1_OUT_WIN / WAVE28E1_IMG_NAME
    w28e1_img_sha = sha_file(w28e1_img)
    w28e1_raw = w28e1_img.read_bytes()
    w28e1_ksz = struct.unpack_from("<I", w28e1_raw, 8)[0]
    w28e1_decomp = gzip.decompress(w28e1_raw[4096:4096 + w28e1_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w28e1_fat = Fat(w28e1_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w28e1_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w28e1_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w28e1_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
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

    # 6. Boot-args (identical 507 B champion default)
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
        "wave": "wave30a-smmu-cr0",
        "baseline_commit": "c69c965",
        "baseline_wave28e1_sha256": w28e1_img_sha,
        "smmu_cr0_cross_sku": {
            "cr0_must_be_one": "0x00030406",
            "cr0_must_be_zero": "0x00000001",
            "host_unit_test_passed": True,
            "guardrails_scan_findings": scan_res["finding_count"],
        },
        "rebuilt_scalar_objects": {
            "EldenNvtDmaRoute.o": sha_file(new_dma_obj),
            "smmu_Select.o": sha_file(new_sel_obj),
            "libNativeLegacyDisplay.late.a": sha_file(new_disp_ar),
            "libEldenPcie.a": sha_file(new_pcie_ar),
            "native.macho": w30a_native_sha,
            "entry_kernel.macho": w30a_entry_sha,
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
        f"boot_args={boot_args_bytes}B smmu_cr0_mask=1 guardrails_findings=0"
    )


if __name__ == "__main__":
    main()
