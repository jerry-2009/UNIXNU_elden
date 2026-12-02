#!/usr/bin/env python3
"""Wave 23 (Neon): Single-variable 13.822 GiB Outside-RAM (+844 MiB) on top of
Wave 22 champion (3d71866) under the live-proven 30s Gunyah WDT UEFI shield.

Single-variable changes over Wave 22 (3d71866):
  1. Pure-scalar ARM64 incremental rebuild (-target-feature -neon -fp-armv8,
     0 FP/SIMD regression) of 2 XNU objects:
     - sleh.o: arm64_platform_error() guards both PLAT_ERR_SRC_SYNC and
       PLAT_ERR_SRC_ASYNC (SError) during ml_memory_probe() (only advancing PC
       by 4 on SYNC, never skipping the next instruction on ASYNC).
     - machine_routines.o: ml_memory_probe() adds `dsb sy` after `ldr x9, [%0]`
       before `isb` so any async bus error completes inside the probe guard.
  2. Static ADT /chosen/darwinboot-memory-outside (+844 MiB):
     - (0x880000000, 0x2F700000) [759 MiB]
     - (0x8B0000000, 0x05500000) [85 MiB]
     paired with /chosen/darwinboot-memory-outside-kept listing firmware/gap
     exclusions. Because darwinboot-memory-outside is non-zero, DarwinBoot.efi
     FindOutsideTable() returns FALSE and leaves the static ranges intact.
  3. All Wave 22 invariants strictly preserved:
     - Untouched UEFI-mem16g-outside-earlywdt.fd (22f6d1dd..., dual-layer 30s WDT)
     - boot_args_bytes == 1022 <= 1023 (elden-gop-console, elden-early-wdt=1,
       sh=600, ebl=6, m2v-lazy-staging=0, sfr)
     - Adreno 830 A2D hardware 90-deg rotated present (libEldenGpu.a +
       libNativeLegacyDisplay.late.a from Wave 22 verbatim)
     - /chosen/display-rotation == 0, 30/30 Apple regions, AVB 1738713600/0/3,
       zero audio, haptics 0/0.
"""
from pathlib import Path
import gzip, hashlib, json, os, re, shutil, struct, subprocess, sys

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
LLVM_NM = LLVM_BIN / "llvm-nm"

sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(REPO / "tools/device"),
    str(REPO / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
    str(WORKTREE / "drivers/EldenGpu"),
]

from avb_guard import check_image, metadata
from link_v91_kernel import verify_original_executables
from mem13p8g_outside_patch import derive_outside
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
    STAGE6, STAGE6_FILES, P15R3, BASE_XNU,
    PRELINK_TOOL, ORIG_KC, INPUTS,
    NGPU_ROOT, M2V_NEW_DIR,
    EXPECTED_P15R3_BOOTSHIM_SHA, EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH,
    COMPACT_FLAGS, TARGET_GPU_HZ, WINDOW_BYTES, OUTSIDE_DT_SLOTS, M2V_NEW_CDHASHES,
    sha_bytes, sha_file, run, check_zero_fp_simd_diff,
    build_fat16_80m, append_cdhashes, build_gpuaddon_m2v_new,
)
from build_and_package_stage7_fullstack_12p998g_opt2_gpu_present import (
    patch_adt_ram_gpuaddon_and_outside, verify_adt_outside_prop,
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
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave22_gpu_rotate import (
    WORK as WAVE22_WORK,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-new-wave23-outside-ram")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-new-wave23-outside-ram-20261202"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-new-wave23-outside-ram.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-new-wave23-outside-ram.json"
TITLE = "FullStack-13.822G-M2V-New-7494126-Wave23 (Outside844M+GPU-Rot90+EarlyWDT)"

STATIC_OUTSIDE_RANGES = [
    (0x880000000, 0x2F700000),  # 759 MiB (0x880000000..0x8af700000, 2 MiB below 0x8af900000)
    (0x8B0000000, 0x05500000),  # 85 MiB  (0x8b0000000..0x8b5500000, 32 MiB below 0x8b7500000)
]

# Explicit firmware-kept / gap exclusions written into /chosen/darwinboot-memory-outside-kept
# so arm_vm_outside_init() has both properties populated and can never adopt reserved gaps.
STATIC_OUTSIDE_KEPT_RANGES = [
    (0x080000000, 0x080000000),  # Entire low-4G firmware / TZ / PIL / GOP / UEFI region
    (0x8AF700000, 0x000900000),  # Safety guard + gap between run 0 and run 1
    (0x8B5500000, 0x00AB7C000),  # Safety guard + gap between run 1 and gPhysBase (0x8c007c000)
]


def insert_chosen_prop(blob: bytes, prop_name: bytes, prop_val: bytes) -> bytes:
    """Insert a property into /chosen in a flattened Apple Device Tree."""
    size = len(blob)
    target = {}

    def walk(offset: int, depth: int, parent_path: int) -> int:
        props = struct.unpack_from("<I", blob, offset)[0]
        children = struct.unpack_from("<I", blob, offset + 4)[0]
        hdr_off = offset
        offset += 8
        name = None
        for _ in range(props):
            key = blob[offset:offset + 32].split(b"\0", 1)[0]
            length = struct.unpack_from("<I", blob, offset + 32)[0]
            offset += 36
            if key == b"name":
                name = blob[offset:offset + length]
            offset = (offset + length + 3) & ~3
        props_end = offset
        path = 3
        if depth == 0:
            path = 0
        elif depth == 1 and parent_path == 0 and name == b"chosen\0":
            path = 1
        if path == 1:
            target["hdr_off"] = hdr_off
            target["props"] = props
            target["props_end"] = props_end
        for _ in range(children):
            offset = walk(offset, depth + 1, path)
        return offset

    assert walk(0, 0, 3) == size and "hdr_off" in target
    padded_val = prop_val + bytes(-len(prop_val) % 4)
    prop_blob = prop_name.ljust(32, b"\0") + struct.pack("<I", len(prop_val)) + padded_val
    out = bytearray(blob[:target["props_end"]])
    struct.pack_into("<I", out, target["hdr_off"], target["props"] + 1)
    out += prop_blob + blob[target["props_end"]:]
    return bytes(out)


def patch_adt_static_outside_with_kept(
    adt: bytes,
    window_bytes: int,
    ranges: list[tuple[int, int]],
    kept_ranges: list[tuple[int, int]],
    slots: int = OUTSIDE_DT_SLOTS,
) -> bytes:
    """Set /chosen/darwinboot-memory-size, expand dram-base/dram-size, add GpuAddon,
    statically populate /chosen/darwinboot-memory-outside, and add /chosen/darwinboot-memory-outside-kept."""
    adt = patch_adt_ram_gpuaddon_and_outside(adt, window_bytes, slots)
    placeholder = b"darwinboot-memory-outside".ljust(32, b"\0") + struct.pack("<I", slots * 16) + bytes(slots * 16)
    payload = b"".join(struct.pack("<QQ", base, size) for base, size in ranges)
    payload = payload + bytes(slots * 16 - len(payload))
    replacement = b"darwinboot-memory-outside".ljust(32, b"\0") + struct.pack("<I", slots * 16) + payload
    assert adt.count(placeholder) == 1, "darwinboot-memory-outside placeholder not unique"
    adt = adt.replace(placeholder, replacement, 1)
    assert replacement in adt
    kept_payload = b"".join(struct.pack("<QQ", base, size) for base, size in kept_ranges)
    adt = insert_chosen_prop(adt, b"darwinboot-memory-outside-kept", kept_payload)
    return adt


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
    # 2. Incremental pure-scalar ARM64 rebuild of sleh.o + machine_routines.o
    # ------------------------------------------------------------------
    xnu_dir = WORK / "xnu_outside_w23"
    xnu_src = xnu_dir / "source"
    xnu_src.mkdir(parents=True)
    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    xcap = json.loads((BASE_XNU / "capture.json").read_text())
    clean_xnu = Path("/root/elden-r86-work/clean-bt-kernel-linux2/xnu")

    base_ov_path = Path(xres["303"]["command"][xres["303"]["command"].index("-ivfsoverlay") + 1])
    base_ov = json.loads(base_ov_path.read_text())
    # Include all outside/KVA headers so declarations match Wave 22's xnu_outside objects
    suffixes = {
        "pmap.h": "/arm/pmap/pmap.h",
        "vm_pmap.h": "/osfmk/vm/pmap.h",
        "pmap_data.h": "/arm/pmap/pmap_data.h",
        "sleh.c": "/arm64/sleh.c",
        "machine_routines.c": "/arm64/machine_routines.c",
    }
    derived = {}
    for name, suffix in suffixes.items():
        paths = sorted({x["external-contents"] for x in base_ov["roots"] if x["name"].endswith(suffix)})
        assert len(paths) >= 1, f"Missing {name} in XNU VFS overlay"
        orig = Path(paths[0])
        patched = derive_outside(name, orig.read_bytes())
        dst = xnu_src / name
        dst.write_bytes(patched)
        for p in paths:
            derived[p] = str(dst)

    sleh_txt = (xnu_src / "sleh.c").read_text()
    assert "PLAT_ERR_SRC_ASYNC" in sleh_txt and "ml_memory_probe_fault()" in sleh_txt
    mr_txt = (xnu_src / "machine_routines.c").read_text()
    assert "dsb sy" in mr_txt and "ml_adopt_outside_memory" in mr_txt

    new_ov = json.loads(json.dumps(base_ov))
    for entry in new_ov["roots"]:
        if entry["external-contents"] in derived:
            entry["external-contents"] = derived[entry["external-contents"]]
    ov_path = xnu_dir / "wave23-outside-overlay.json"
    ov_path.write_text(json.dumps(new_ov, indent=2) + "\n")

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    rebuilt_objs = {}
    for idx, name, old_rel in (
        (303, "sleh", "/root/elden-r86-work/stage7-fullstack-12p998g-opt2-gpu-present/xnu_outside/sleh.o"),
        (309, "machine_routines", "/root/elden-r86-work/stage7-fullstack-12p998g-opt2-gpu-present/xnu_outside/machine_routines.o"),
    ):
        out_obj = xnu_dir / f"{name}.o"
        cmd = list(xres[str(idx)]["command"])
        cmd[cmd.index("-ivfsoverlay") + 1] = str(ov_path)
        cmd[cmd.index("-o") + 1] = str(out_obj)
        ins = cmd.index("-o")
        cmd = cmd[:ins] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + cmd[ins:]
        for flag in ("-dependency-file", "-serialize-diagnostic-file"):
            if flag in cmd:
                cmd[cmd.index(flag) + 1] = str(xnu_dir / f"{name}{flag}.out")
        cwd = clean_xnu / "build/project/records" / xcap["jobs"][idx]["directory"].split("/research/", 1)[1]
        run(cmd, f"xnu-{name}", OUT, cwd=cwd, env=env)
        check_zero_fp_simd_diff(Path(old_rel), out_obj, f"{name}.o")
        rebuilt_objs[old_rel] = str(out_obj)
        print(f"[OK] {name}.o rebuilt (0 FP/SIMD): {sha_file(out_obj)}")

    # ------------------------------------------------------------------
    # 3. Clone Wave 22 link.filelist & link-command, substitute sleh.o + machine_routines.o
    # ------------------------------------------------------------------
    w22_lcmd = json.loads((WAVE22_WORK / "kernel/link-command.json").read_text())
    fl_idx = w22_lcmd.index("-filelist") + 1
    old_fl = Path(w22_lcmd[fl_idx])
    old_fl_lines = old_fl.read_text().splitlines()
    new_fl_lines = []
    replaced = set()
    for line in old_fl_lines:
        if line in rebuilt_objs:
            new_fl_lines.append(rebuilt_objs[line])
            replaced.add(line)
        else:
            new_fl_lines.append(line)
    assert replaced == set(rebuilt_objs.keys()), f"Not all objects replaced in filelist: {replaced}"
    new_fl = OUT / "link.filelist"
    new_fl.write_text("\n".join(new_fl_lines) + "\n")

    lcmd = list(w22_lcmd)
    lcmd[fl_idx] = str(new_fl)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    nm_out = subprocess.check_output([str(LLVM_NM), "-n", str(OUT / "native.macho")], text=True)
    for sym in (
        "_elden_gpu_rotate_present",
        "_elden_nvt_decode_rotated",
        "_elden_early_wdt_pet_now",
        "_elden_early_wdt_handoff_disable",
        "_elden_early_wdt_restore_time_rc",
        "_elden_panic_return_to_fastboot",
        "_native_adreno_connect_granted",
        "_native_kobj_map_grant",
        "_pmap_adopt_outside_page",
        "_arm_vm_outside_range",
        "_ml_memory_probe",
        "_ml_memory_probe_fault",
    ):
        assert sym in nm_out, f"Missing symbol {sym} in native.macho"
    native_bytes = (OUT / "native.macho").read_bytes()
    for needle in (
        b"ELDEN_GPU_PRESENT ok rotate_mode=%u a2d_rot=%u src=%ux%u(stride=%llu) dst=%ux%u(stride=%llu) pa=0x%llx fence=%u",
        b"memory outside the span: %u pages adopted, %u refused\n",
        b"darwinboot-memory-outside\0",
        b"darwinboot-memory-outside-kept\0",
        b"sfr\0",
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
    # 5. ADT with static 13.822 GiB Outside-RAM + kept + P2 wireless wiring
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
    rot_prop = _get_prop(chosen_node, "display-rotation")
    assert rot_prop is None or rot_prop == struct.pack("<I", 0), "display-rotation MUST remain 0"
    outside_val = _get_prop(chosen_node, "darwinboot-memory-outside")
    kept_val = _get_prop(chosen_node, "darwinboot-memory-outside-kept")
    assert outside_val is not None and len(outside_val) == OUTSIDE_DT_SLOTS * 16
    assert struct.unpack_from("<QQQQ", outside_val, 0) == (
        STATIC_OUTSIDE_RANGES[0][0], STATIC_OUTSIDE_RANGES[0][1],
        STATIC_OUTSIDE_RANGES[1][0], STATIC_OUTSIDE_RANGES[1][1],
    )
    assert outside_val[32:] == bytes(OUTSIDE_DT_SLOTS * 16 - 32), "Unexpected trailing bytes in darwinboot-memory-outside"
    assert kept_val is not None and len(kept_val) == len(STATIC_OUTSIDE_KEPT_RANGES) * 16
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
    # 6. Boot-args (Wave 22 verbatim: 1022 B <= 1023 B)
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
        "wave": "wave23-outside-ram-13p822g-single-variable",
        "baseline_commit": "3d71866",
        "memory_layout": "13.822 GiB (12.998 GiB main window + 844 MiB static outside-RAM)",
        "static_outside_ranges": [{"base": hex(b), "size": hex(s), "mib": s // (1024 * 1024)} for b, s in STATIC_OUTSIDE_RANGES],
        "static_outside_kept_ranges": [{"base": hex(b), "size": hex(s)} for b, s in STATIC_OUTSIDE_KEPT_RANGES],
        "sleh_plat_err_src_async_guarded": True,
        "ml_memory_probe_dsb_sy": True,
        "display_rotation": 0,
        "rotation_boot_arg": "sfr (compact alias for sheng-fb-rotate=1, 90 deg CCW)",
        "ipados27_qcabttype0_forbidden": True,
        "rebuilt_scalar_objects": {
            "sleh.o": sha_file(xnu_dir / "sleh.o"),
            "machine_routines.o": sha_file(xnu_dir / "machine_routines.o"),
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
            "uefi_fd_untouched_from_wave18_19_20_21_22": True,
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
