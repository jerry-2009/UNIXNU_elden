#!/usr/bin/env python3
"""Wave 28g (ADT-Only IODeviceTree:/product/supports-lotx = <01 00 00 00>
Native 21H461 Settings -> Battery -> Battery Health UI Unlock, strictly
writes=0 / charger SET=0 / efcc=0, zero model spoofing / zero plist overlay /
zero dylib):
Built on top of Wave 28f champion (ec72834):
  - Preserves 100% of Wave 28f (ec72834) kernel binary, Prelink 30/30,
    TouchSource.py::route()-derived EldenNvtDmaRoute.o, TrustCache, PR #84
    GPUAddon, untouched UEFI-mem16g-outside-earlywdt.fd (22f6d1dd...),
    13.822 GiB RAM, 507 B boot-args + erto, and J317 / iPad8,1 ADT identity.
  - Patches ONLY IODeviceTree:/product in kernel.macho.adt to inject
    supports-lotx = <01 00 00 00> (4-byte little-endian uint32_t = 1),
    satisfying 21H461 libMobileGestalt MGGetBoolAnswer("DeviceSupports80ChargeLimit")
    (37NVydb//GP/GrhuTN+exg, handler 0x1a022b140, strict cmp x0, #0x4 check).
  - Strictly preserves all existing /product properties, root compatible /
    model / product-name (J317 / iPad8,1), and hard-asserts /product/haptics
    is NOT exposed.
  - Runs full host unit test suite + AG-26 full drivers/ guardrails scan
    (0 findings) + 0 FP/SIMD & 0 new __DATA,__mod_init_func verification +
    Prelink 30/30 + ADT static assertions on final AVB-signed image read-back.
"""
from pathlib import Path
import gzip, hashlib, json, os, re, shutil, struct, subprocess, sys

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")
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
    _set_prop,
    adt_decode,
    adt_encode,
    assert_no_ipados27_bt_shim,
    libexec_overlay_contract,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6, STAGE6_FILES, P15R3,
    PRELINK_TOOL, ORIG_KC, INPUTS,
    LLVM_AR, LLVM_NM,
    EXPECTED_P15R3_BOOTSHIM_SHA,
    COMPACT_FLAGS, TARGET_GPU_HZ,
    sha_bytes, sha_file, run,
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave25c4b_autorotate import (
    EXPECTED_NEW_LC_CDHASH as STRIPPED_LC_CDHASH,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave25c4i_autorotate import (
    EXPECTED_ORIG_LC_CDHASH,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BUILTIN_BOOT_ARG_KEYS,
    MANDATORY_CMDLINE_TOKENS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28f_battery_health_ro import (
    WORK as WAVE28F_WORK,
    OUT_WIN as WAVE28F_OUT_WIN,
    IMG_NAME as WAVE28F_IMG_NAME,
    AUDIT_NAME as WAVE28F_AUDIT_NAME,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave28g-battery-health-ui")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave28g-battery-health-ui-20261204"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave28g-battery-health-ui.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave28g-battery-health-ui.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave28g (Battery-Health-UI)"

SUPPORTS_LOTX_PROP = "supports-lotx"
SUPPORTS_LOTX_VALUE = struct.pack("<I", 1)  # b"\x01\x00\x00\x00"


def inject_product_supports_lotx_adt(adt_bytes: bytes) -> bytes:
    """Inject IODeviceTree:/product/supports-lotx = <01 00 00 00> (4B LE).

    Preserves all other properties and children untouched; strictly forbids
    /product/haptics and preserves J317 / iPad8,1 identity.
    """
    tree = adt_decode(adt_bytes)
    product = _find_child(tree, "product")
    if product is None:
        raise ValueError("ADT missing /product node")
    if _find_child(product, "haptics") is not None:
        raise ValueError("IRON LAW: /product/haptics MUST NOT be exposed!")
    _set_prop(product, SUPPORTS_LOTX_PROP, SUPPORTS_LOTX_VALUE)
    return adt_encode(tree)


def verify_product_supports_lotx_adt(
    patched_adt_bytes: bytes,
    baseline_adt_bytes: bytes,
    context: str = "patched ADT",
) -> dict:
    """Hard static assertions on patched ADT (including final image read-back)."""
    assert_no_ipados27_bt_shim(patched_adt_bytes, context)
    base_tree = adt_decode(baseline_adt_bytes)
    tree = adt_decode(patched_adt_bytes)

    # 1. Root identity preserved (J317 / iPad8,1; compatible & model untouched)
    base_compat = _get_prop(base_tree, "compatible")
    patched_compat = _get_prop(tree, "compatible")
    assert patched_compat == base_compat and patched_compat is not None, (
        f"Root compatible mutated in {context}: {patched_compat!r} != {base_compat!r}"
    )
    base_model = _get_prop(base_tree, "model")
    patched_model = _get_prop(tree, "model")
    assert patched_model == base_model == b"iPad8,1\x00", (
        f"Root model mutated in {context}: {patched_model!r}"
    )

    # 2. /chosen invariants preserved
    chosen = _find_child(tree, "chosen")
    assert chosen is not None, f"Missing /chosen in {context}"
    rot_prop = _get_prop(chosen, "display-rotation")
    assert rot_prop is None or rot_prop == struct.pack("<I", 0)
    assert BT_TEXT_FIXUP in _get_prop(chosen, "text-fixups")

    # 3. /product/supports-lotx exact 4-byte LE <01 00 00 00> assertion
    base_product = _find_child(base_tree, "product")
    product = _find_child(tree, "product")
    assert base_product is not None and product is not None, f"Missing /product in {context}"
    assert _find_child(product, "haptics") is None, f"IRON LAW: /product/haptics exposed in {context}!"
    assert len(product["children"]) == len(base_product["children"]) == 0, (
        f"Unexpected /product children in {context}"
    )

    lotx_entries = [(k, sz, v) for (k, sz, v) in product["props"] if k == SUPPORTS_LOTX_PROP]
    assert len(lotx_entries) == 1, f"Expected exactly 1 supports-lotx prop in {context}, got {len(lotx_entries)}"
    _, lotx_sz, lotx_val = lotx_entries[0]
    assert lotx_sz == 4 and len(lotx_val) == 4, (
        f"supports-lotx size MUST be exactly 4 bytes in {context}, got size={lotx_sz} len={len(lotx_val)}"
    )
    assert lotx_val == SUPPORTS_LOTX_VALUE == b"\x01\x00\x00\x00", (
        f"supports-lotx value mismatch in {context}: {lotx_val.hex()}"
    )

    # 4. Every existing /product property preserved byte-for-byte
    base_other = [(k, sz, v) for (k, sz, v) in base_product["props"] if k != SUPPORTS_LOTX_PROP]
    patched_other = [(k, sz, v) for (k, sz, v) in product["props"] if k != SUPPORTS_LOTX_PROP]
    assert patched_other == base_other, f"Existing /product properties mutated in {context}"
    assert _get_prop(product, "product-name") == b"iPad Pro (11-inch)\x00"
    assert _get_prop(product, "compatible-device-fallback") == b"iPad8,1\x00"

    # 5. Exact byte-size delta check (+40B for 32B name + 4B size + 4B aligned payload)
    if _get_prop(base_product, SUPPORTS_LOTX_PROP) is None:
        assert len(patched_adt_bytes) == len(baseline_adt_bytes) + 40, (
            f"Unexpected ADT size delta: {len(patched_adt_bytes)} - {len(baseline_adt_bytes)}"
        )

    return {
        "property_path": "IODeviceTree:/product/supports-lotx",
        "byte_length": lotx_sz,
        "hex_value": lotx_val.hex(),
        "uint32_le": struct.unpack("<I", lotx_val)[0],
        "haptics_node_absent": True,
        "root_compatible": patched_compat.rstrip(b"\x00").replace(b"\x00", b",").decode("ascii"),
        "root_model": patched_model.rstrip(b"\x00").decode("ascii"),
        "product_name": _get_prop(product, "product-name").rstrip(b"\x00").decode("ascii"),
        "baseline_adt_bytes": len(baseline_adt_bytes),
        "patched_adt_bytes": len(patched_adt_bytes),
        "baseline_adt_sha256": sha_bytes(baseline_adt_bytes),
        "patched_adt_sha256": sha_bytes(patched_adt_bytes),
    }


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

    # 2. Run full host unit test suite + AG-26 full drivers/ guardrails scan
    pmic_dir = WORKTREE / "drivers/EldenPmicGlink"
    appleid_dir = WORKTREE / "drivers/EldenAppleIdCompat"
    haptics_dir = WORKTREE / "drivers/EldenHaptics"
    xnu_patch_dir = WORKTREE / "patches/xnu"

    t_cr = OUT / "test_charge_read"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-misleading-indentation",
        "-I", str(pmic_dir),
        str(pmic_dir / "ChargeRead.c"),
        str(pmic_dir / "TestChargeRead.c"),
        "-o", str(t_cr),
    ], "host-charge-read-compile", OUT)
    cr_out = run([str(t_cr)], "host-charge-read-run", OUT)
    assert "PASS" in cr_out.upper()
    print(f"[OK] {cr_out.strip()}")

    t_cp = OUT / "test_charge_poll"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-misleading-indentation",
        "-I", str(pmic_dir),
        str(pmic_dir / "ChargeRead.c"),
        str(pmic_dir / "ChargePoll.c"),
        str(pmic_dir / "TestChargePoll.c"),
        "-o", str(t_cp),
    ], "host-charge-poll-compile", OUT)
    cp_out = run([str(t_cp)], "host-charge-poll-run", OUT)
    assert "PASS" in cp_out.upper()
    print(f"[OK] {cp_out.strip()}")

    t_bs = OUT / "test_battery_snapshot"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-misleading-indentation",
        "-I", str(pmic_dir),
        str(pmic_dir / "BatterySnapshot.c"),
        str(pmic_dir / "TestBatterySnapshot.c"),
        "-o", str(t_bs),
    ], "host-battery-snapshot-compile", OUT)
    bs_out = run([str(t_bs)], "host-battery-snapshot-run", OUT)
    assert "PASS" in bs_out.upper()
    print(f"[OK] {bs_out.strip()}")

    t_bg = OUT / "test_battery_gate"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-misleading-indentation",
        "-I", str(pmic_dir),
        str(pmic_dir / "BatterySnapshot.c"),
        str(pmic_dir / "TestBatteryGate.c"),
        "-o", str(t_bg),
    ], "host-battery-gate-compile", OUT)
    bg_out = run([str(t_bg)], "host-battery-gate-run", OUT)
    assert "PASS" in bg_out.upper()
    print(f"[OK] {bg_out.strip()}")

    t_efcc = OUT / "test_charger_efcc_fsm"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(pmic_dir),
        str(pmic_dir / "EldenChargerEfccFsm.c"),
        str(pmic_dir / "TestChargerEfccFsm.c"),
        "-o", str(t_efcc),
    ], "host-efcc-compile", OUT)
    efcc_out = run([str(t_efcc)], "host-efcc-run", OUT)
    assert "ALL WAVE 28E-1 CHARGER EFCC FSM HOST UNIT TESTS PASSED" in efcc_out
    print("[OK] EldenChargerEfccFsm host unit test PASSED")

    t_ag5 = OUT / "test_elden_appleid_compat"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(appleid_dir),
        str(appleid_dir / "EldenCompatInject.c"),
        str(appleid_dir / "EldenAksCompat.c"),
        str(appleid_dir / "TestEldenAppleIdCompat.c"),
        "-o", str(t_ag5),
    ], "host-ag5-compile", OUT)
    ag5_out = run([str(t_ag5)], "host-ag5-run", OUT)
    assert "68 CHECKS PASSED" in ag5_out.upper() and "0 FAILURES" in ag5_out.upper()
    print(f"[OK] {ag5_out.strip()}")

    t_ag2 = OUT / "test_elden_haptics_safety_gate"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(haptics_dir),
        str(haptics_dir / "EldenHapticsSafetyGate.c"),
        str(haptics_dir / "TestEldenHapticsSafetyGate.c"),
        "-lm",
        "-o", str(t_ag2),
    ], "host-ag2-compile", OUT)
    ag2_out = run([str(t_ag2)], "host-ag2-run", OUT)
    assert "PASSED" in ag2_out.upper() and "0 FAILURES" in ag2_out.upper()
    print(f"[OK] {ag2_out.strip()}")

    t_ag24 = OUT / "test_elden_vfs_bulk_epoch"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(xnu_patch_dir),
        str(xnu_patch_dir / "EldenVfsBulkEpoch.c"),
        str(xnu_patch_dir / "TestEldenVfsBulkEpoch.c"),
        "-o", str(t_ag24),
    ], "host-ag24-compile", OUT)
    ag24_out = run([str(t_ag24)], "host-ag24-run", OUT)
    assert "PASS" in ag24_out.upper()
    print(f"[OK] {ag24_out.strip()}")

    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    gr_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert gr_data["finding_count"] == 0, f"Expected 0 guardrails findings, got {gr_data['finding_count']}"
    print(f"[OK] AG-26 guardrails PASSED ({gr_data['files_scanned']} driver files, 0 findings)")

    # 3. Verify Wave 28f's TouchSource.py::route()-derived EldenNvtDmaRoute.o
    #    and zero-kernel-change inheritance (0 FP/SIMD, 0 new __DATA,__mod_init_func)
    w28f_audit = json.loads((WAVE28F_OUT_WIN / WAVE28F_AUDIT_NAME).read_text(encoding="utf-8"))
    assert w28f_audit["rebuilt_scalar_objects"]["zero_fp_simd_regression"] is True
    assert w28f_audit["rebuilt_scalar_objects"]["zero_new_mod_init_func"] is True
    w28f_lcmd = json.loads((WAVE28F_WORK / "kernel/link-command.json").read_text())
    disp_arg = next(s for s in w28f_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    disp_ar = Path(disp_arg.split(",", 2)[2])
    dma_check_dir = OUT / "dma_check"
    dma_check_dir.mkdir()
    run([LLVM_AR, "x", str(disp_ar), "EldenNvtDmaRoute.o"], "dma-verify-extract", OUT, cwd=dma_check_dir)
    dma_nm = subprocess.check_output([str(LLVM_NM), str(dma_check_dir / "EldenNvtDmaRoute.o")], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    print("[OK] Verified TouchSource.py::route()-derived EldenNvtDmaRoute.o preserved intact")

    # 4. Re-verify Prelink 30/30 + entry transform on untouched Wave 28f native.macho
    w28f_native = WAVE28F_WORK / "kernel/native.macho"
    w28f_native_sha = sha_file(w28f_native)
    assert w28f_native_sha == w28f_audit["rebuilt_scalar_objects"]["native.macho"]
    orig_meta = json.loads((STAGE6 / "kernel.json").read_text())
    plan = json.loads((REPO / "profiles/v91/image-build/plan.json").read_text())["prelink"]
    pre = [
        sys.executable, PRELINK_TOOL / "emit_prelink.py",
        "--kernel", w28f_native,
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
    w28g_entry_sha = sha_file(entry_kernel)
    assert w28g_entry_sha == w28f_audit["rebuilt_scalar_objects"]["entry_kernel.macho"], (
        "Wave 28g entry_kernel.macho must be bit-identical to Wave 28f!"
    )
    for m in (
        b"MaximumCapacityPercent",
        b"ELDEN_BATTERY_HEALTH_RO",
        b"ELDEN_APPLEID_COMPAT_PREP ok=%u dormant=1 inject_active=0 dylib_count=0 fairplayd_untouched=1 aks_ok=%u",
        b"ELDEN_HAPTICS_SAFETY_GATE ok=%u has_limits=%u max_gain=%u/%u attended_unlock=%u starts=0/0 hw_writes=0",
        b"ELDEN_VFS_BULK_EPOCH ok=%u selftest=%u epoch=%u sentinel_ino=%llu",
        b"ELDEN_BOOT timezone=Asia/Hong_Kong ok=%d err=%d",
    ):
        assert m in ek_bytes
    print(f"[OK] Prelink 30/30 & entry transform bit-identical to Wave 28f: {w28g_entry_sha}")

    # 5. Extract Wave 28f ADT, TrustCache, PR #84 GPUAddon; inject /product/supports-lotx = <01 00 00 00>
    w28f_img = WAVE28F_OUT_WIN / WAVE28F_IMG_NAME
    w28f_img_sha = sha_file(w28f_img)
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
    print(
        f"[OK] Patched ADT /product/supports-lotx={adt_meta['hex_value']} "
        f"(len={adt_meta['byte_length']}B, model={adt_meta['root_model']}, "
        f"haptics_absent={adt_meta['haptics_node_absent']}, "
        f"size {adt_meta['baseline_adt_bytes']}->{adt_meta['patched_adt_bytes']}B)"
    )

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

    # 6. Boot-args (identical 507 B champion default; strictly efcc=0 / writes=0)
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

    # 7. Full read-back verification of final AVB-signed image (kernel + patched ADT)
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
    print("[OK] Final AVB-signed image read-back ADT hard assertions PASSED")

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "flashed_to_device": False,
        "wave": "wave28g-battery-health-ui",
        "baseline_commit": "ec72834",
        "baseline_wave28f_sha256": w28f_img_sha,
        "adt_supports_lotx": rb_adt_meta,
        "battery_health_ui": {
            "mechanism": "IODeviceTree:/product/supports-lotx = <01 00 00 00> (4B LE)",
            "mobilegestalt_key": "DeviceSupports80ChargeLimit (37NVydb//GP/GrhuTN+exg)",
            "model_spoofing": False,
            "plist_overlay": False,
            "dylib_injection": False,
            "writes": 0,
            "charger_set": 0,
            "efcc": 0,
            "adt_identity_preserved": "J317 / iPad8,1",
            "haptics_node_absent": True,
        },
        "AG-26_guardrails": {
            "files_scanned": gr_data["files_scanned"],
            "finding_count": gr_data["finding_count"],
        },
        "kernel_inheritance": {
            "native.macho": w28f_native_sha,
            "entry_kernel.macho": w28g_entry_sha,
            "bit_identical_to_wave28f_kernel": True,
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
        "inject_active": 0,
        "dylib_count": 0,
        "fairplayd_untouched": True,
        "elden_haptics_has_limits": 0,
        "max_gain": [0, 0],
        "zero_audio": True,
        "no_hid_keyboard_collection": True,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(
        f"[PASS] {IMG_NAME}: sha256={checked.sha256} session={session} "
        f"boot_args={boot_args_bytes}B guardrails_findings=0 supports_lotx=01000000"
    )


if __name__ == "__main__":
    main()
