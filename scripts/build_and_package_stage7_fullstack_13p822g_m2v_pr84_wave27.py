#!/usr/bin/env python3
"""Wave 27 (Neon, offline build & static audit): Merge NativeAdrenoMetal
PR #77/#79/#84 (m2v-pr84-offline-20261203) on top of Wave 26b (4543f6e).

Changes over Wave 26b (4543f6e):
  1. drivers/EldenGpu/Phase15LaunchSource.py & kern_exec.o:
     - Add PR #84 adrenoprobed 4K CDHash (20b6ecc79b11401c77d3f7cf7c8362f9d5e7b42e)
       as expected_new in elden_gpu_owner_launch(), preserving Wave 13-26b
       (ec3715eca7debc48bc8e5805e1b4e5775b62b4f9) as expected_old.
     - Pure-scalar ARM64 rebuild of kern_exec.o ONLY (-target-feature -neon
       -fp-armv8, 0 FP/SIMD regression, 0 new __DATA,__mod_init_func), preserving
       Wave 24c/25c-1/26b EldenWatchdogPolicy.inc (locationd=disabled) and
       898,409 B P2 launchd.cache.
  2. Relink native.macho on top of Wave 26b (inheriting Wave 26b active INTF_1
     EldenMdpLineWaiter, Wave 25c-1 EldenMotion + SensorPageHid, Wave 24d
     read-only Battery/PMIC).
  3. Rebuild kernel.macho.gpuaddon (NGPUADD2) and kernel.macho.trustcache with
     the 3 verified 4K-signed PR #77/#79/#84 artifacts.
  4. Package & AVB-sign offline image (flashed_to_device=false).
"""
from pathlib import Path
import gzip, hashlib, importlib.util, json, os, re, shutil, struct, subprocess, sys, zlib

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
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6, STAGE6_FILES, P15R3,
    PRELINK_TOOL, ORIG_KC, INPUTS,
    EXPECTED_P15R3_BOOTSHIM_SHA,
    COMPACT_FLAGS, TARGET_GPU_HZ,
    sha_bytes, sha_file, run, check_zero_fp_simd_diff,
    build_fat16_80m, append_cdhashes, pad8,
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
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave26b_tearwait_active import (
    WORK as WAVE26B_WORK,
    OUT_WIN as WAVE26B_OUT_WIN,
    IMG_NAME as WAVE26B_IMG_NAME,
)

BASE_XNU = Path("/root/elden-r86-work/UniXNU_elden/lab/clean-build-20261114/isolated/unified/xnu")
PR84_DIR = EDL_WORK / "m2v-pr84-offline-20261203"
WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave27")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave27-20261203"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave27.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave27.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave27 (AdrenoMetal-PR77-79-84)"

PR84_ARTIFACTS = {
    "NativeAdrenoMetal": {
        "rel": "NativeAdrenoMetal.bundle/NativeAdrenoMetal",
        "sha256": "9cd165af713eebe55f4692803b3115d9bf17997fe258abe255b467cc36e0c6f3",
        "cdhash": "a6a3d094cf12aa8c648d50ff893f27d14476dce4",
    },
    "libvulkan_freedreno.dylib": {
        "rel": "NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib",
        "sha256": "a58533d61bcb0fef05aa8724cc3195d135b2dc900910cda004ca966ee6bb37d2",
        "cdhash": "f6f5b1bf97f8c777df8481cc54efb5c70980c042",
    },
    "adrenoprobed": {
        "rel": "adrenoprobed",
        "sha256": "646cc8484e251a7c5b287c71b5d81dcfc479f825b5d94cbada15ac26e0b1b9ce",
        "cdhash": "20b6ecc79b11401c77d3f7cf7c8362f9d5e7b42e",
    },
}
OLD_ADRENOPROBED_CDHASH = "ec3715eca7debc48bc8e5805e1b4e5775b62b4f9"
OLD_COMPAT_CDHASH = "caebbe1c673a1a0435eb94fdb3ac7b6b8744fe6d"


def hex_to_c_array(hex_str: str) -> str:
    raw = bytes.fromhex(hex_str)
    assert len(raw) == 20
    return ",".join(f"0x{b:02x}" for b in raw)


def unpack_ngpuadd2(blob: bytes) -> dict[str, tuple[int, bytes]]:
    magic, cnt, _rsv, tot = struct.unpack_from("<8sIIQ", blob, 0)
    assert magic == b"NGPUADD2" and tot == len(blob)
    out = {}
    off = 24
    for _ in range(cnt):
        nlen, mode, ulen, plen = struct.unpack_from("<IIQQ", blob, off)
        off += 24
        name = blob[off:off + nlen - 1].decode("utf-8")
        off += (nlen + 7) & ~7
        packed = blob[off:off + plen]
        off += (plen + 7) & ~7
        data = zlib.decompress(packed)
        assert len(data) == ulen, f"Uncompressed size mismatch for {name}"
        out[name] = (mode, data)
    return out


def build_ngpuadd2_from_base(base_blob: bytes, pr84_dir: Path) -> tuple[bytes, dict]:
    base_entries = unpack_ngpuadd2(base_blob)
    files = []
    for name, (mode, data) in base_entries.items():
        if name.startswith("addons/NativeAdrenoMetal.bundle/") or name == "bin/adrenoprobed":
            continue
        files.append((name, mode, data))
    files.append(("bin/adrenoprobed", 0o755, (pr84_dir / "adrenoprobed").read_bytes()))
    bundle_dir = pr84_dir / "NativeAdrenoMetal.bundle"
    assert (bundle_dir / "_CodeSignature/CodeResources").is_file()
    assert (bundle_dir / "gpu-build.json").is_file()
    assert (bundle_dir / "Info.plist").is_file()
    for path in sorted(p for p in bundle_dir.rglob("*") if p.is_file()):
        rel = "addons/NativeAdrenoMetal.bundle/" + path.relative_to(bundle_dir).as_posix()
        mode = 0o755 if path.name in ("NativeAdrenoMetal", "libvulkan_freedreno.dylib") else 0o644
        files.append((rel, mode, path.read_bytes()))
    files.sort(key=lambda x: x[0])
    body = b""
    manifest = {}
    for name, mode, data in files:
        encoded = name.encode("utf-8") + b"\0"
        packed = zlib.compress(data, 9)
        body += struct.pack("<IIQQ", len(encoded), mode, len(data), len(packed)) + pad8(encoded) + pad8(packed)
        manifest[name] = {
            "mode": oct(mode),
            "bytes": len(data),
            "packed_bytes": len(packed),
            "sha256": sha_bytes(data),
        }
    blob = b"NGPUADD2" + struct.pack("<IIQ", len(files), 0, 24 + len(body)) + body
    # Round-trip verify every packed entry
    unpacked = unpack_ngpuadd2(blob)
    assert len(unpacked) == len(files)
    for name, mode, data in files:
        umode, udata = unpacked[name]
        assert umode == mode and udata == data
    return blob, manifest


def main():
    OUT = WORK / "kernel"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 1. Verify PR #77/#79/#84 pre-signed 4K artifacts & Phase15LaunchSource.py
    # ------------------------------------------------------------------
    trust_meta = json.loads((PR84_DIR / "trust.json").read_text(encoding="utf-8"))
    assert trust_meta["cdhash"] == PR84_ARTIFACTS["NativeAdrenoMetal"]["cdhash"]
    assert trust_meta["turnip_cdhash"] == PR84_ARTIFACTS["libvulkan_freedreno.dylib"]["cdhash"]
    assert trust_meta["daemon_cdhash"] == PR84_ARTIFACTS["adrenoprobed"]["cdhash"]
    for label, spec in PR84_ARTIFACTS.items():
        p = PR84_DIR / spec["rel"]
        assert p.is_file(), f"Missing PR #84 artifact: {p}"
        actual_sha = sha_file(p)
        assert actual_sha == spec["sha256"], f"SHA256 mismatch for {label}: {actual_sha}"
    print("[OK] Verified all 3 PR #77/#79/#84 4K artifacts (SHA256 + trust.json CDHashes)")

    p15_spec = importlib.util.spec_from_file_location(
        "phase15_launch_source", WORKTREE / "drivers/EldenGpu/Phase15LaunchSource.py"
    )
    p15_mod = importlib.util.module_from_spec(p15_spec)
    p15_spec.loader.exec_module(p15_mod)
    new_daemon_cd = PR84_ARTIFACTS["adrenoprobed"]["cdhash"]
    assert p15_mod.ADRENOPROBED_CDHASH == new_daemon_cd
    assert p15_mod.ADRENOPROBED_COMPAT_CDHASHES[0] == new_daemon_cd
    assert p15_mod.ADRENOPROBED_COMPAT_CDHASHES[1] == OLD_ADRENOPROBED_CDHASH

    dts_meta = verify_dts_wireless_nodes()
    shutdown_meta = verify_wave19_shutdown_bindfs()
    assert LAYER1_PATCH.is_file() and UEFI_EARLYWDT_FD.is_file()
    uefi_fd_sha = sha_file(UEFI_EARLYWDT_FD)
    assert uefi_fd_sha == EXPECTED_UEFI_EARLYWDT_SHA
    verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified untouched Layer 1 UEFI FD: {UEFI_EARLYWDT_FD.name} ({uefi_fd_sha[:16]}...)")

    # ------------------------------------------------------------------
    # 2. Pure-scalar ARM64 rebuild of kern_exec.o ONLY on top of Wave 26b
    # ------------------------------------------------------------------
    w26b_lcmd = json.loads((WAVE26B_WORK / "kernel/link-command.json").read_text())
    fl_idx = next(i for i, s in enumerate(w26b_lcmd) if s == "-filelist")
    old_filelist_path = Path(w26b_lcmd[fl_idx + 1])
    old_filelist_lines = old_filelist_path.read_text().splitlines()
    old_kern_exec_path = None
    new_filelist_lines = []
    new_kern_exec_obj = OUT / "kern_exec.o"
    for line in old_filelist_lines:
        if line.strip().endswith("/kern_exec.o"):
            old_kern_exec_path = Path(line.strip())
            new_filelist_lines.append(str(new_kern_exec_obj))
        else:
            new_filelist_lines.append(line)
    assert old_kern_exec_path is not None and old_kern_exec_path.is_file()

    old_ke_ov_path = old_kern_exec_path.parent / "kern_exec.overlay.json"
    assert old_ke_ov_path.is_file(), f"Missing kern_exec.overlay.json: {old_ke_ov_path}"
    ov = json.loads(old_ke_ov_path.read_text())
    inc_paths = set()
    assets_paths = set()

    def collect_ov(nodes):
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn == "EldenIconCpuCommon.inc":
                    inc_paths.add(Path(n["external-contents"]))
                elif bn == "EldenWifiServiceAssets.h":
                    assets_paths.add(Path(n["external-contents"]))
            if "contents" in n:
                collect_ov(n["contents"])

    collect_ov(ov["roots"])
    assert len(inc_paths) == 1, f"Expected single EldenIconCpuCommon.inc, got {inc_paths}"
    assert len(assets_paths) == 1, f"Expected single EldenWifiServiceAssets.h, got {assets_paths}"
    orig_inc = next(iter(inc_paths))
    inc_text = orig_inc.read_text(encoding="utf-8")

    old_new_line = f"static const unsigned char expected_new[20]={{{hex_to_c_array(OLD_ADRENOPROBED_CDHASH)}}};"
    old_old_line = f"static const unsigned char expected_old[20]={{{hex_to_c_array(OLD_COMPAT_CDHASH)}}};"
    new_new_line = f"static const unsigned char expected_new[20]={{{hex_to_c_array(new_daemon_cd)}}};"
    new_old_line = f"static const unsigned char expected_old[20]={{{hex_to_c_array(OLD_ADRENOPROBED_CDHASH)}}};"
    assert old_new_line in inc_text, "expected_new array not found in EldenIconCpuCommon.inc"
    assert old_old_line in inc_text, "expected_old array not found in EldenIconCpuCommon.inc"
    patched_inc_text = inc_text.replace(old_new_line, new_new_line, 1).replace(old_old_line, new_old_line, 1)
    new_inc_file = OUT / "EldenIconCpuCommon.inc"
    new_inc_file.write_text(patched_inc_text, encoding="utf-8")

    inc_swapped = 0
    def swap_inc(nodes):
        nonlocal inc_swapped
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "EldenIconCpuCommon.inc":
                n["external-contents"] = str(new_inc_file)
                inc_swapped += 1
            if "contents" in n:
                swap_inc(n["contents"])
    swap_inc(ov["roots"])
    assert inc_swapped >= 1

    p2_assets_h = next(iter(assets_paths))
    assets_text = p2_assets_h.read_text(encoding="utf-8")
    m_lc = re.search(r"elden_wifi_launch_cache\[\]=\{([^}]+)\}", assets_text)
    m_lcs = re.search(r"elden_wifi_launch_cache_signature\[\]=\{([^}]+)\}", assets_text)
    assert m_lc and m_lcs
    embedded_lc_bytes = bytes(int(x) for x in m_lc.group(1).split(","))
    embedded_lcs_bytes = bytes(int(x) for x in m_lcs.group(1).split(","))
    assert len(embedded_lc_bytes) == 898409 and len(embedded_lcs_bytes) == 7279

    ov["fallthrough"] = True
    ke_ov = OUT / "kern_exec.overlay.json"
    ke_ov.write_text(json.dumps(ov, indent=2) + "\n")

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    xres = json.loads((BASE_XNU / "build/results.json").read_text())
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
    old_ke_sha = sha_file(old_kern_exec_path)
    new_ke_sha = sha_file(new_kern_exec_obj)
    assert new_ke_sha != old_ke_sha
    check_zero_fp_simd_diff(old_kern_exec_path, new_kern_exec_obj, "kern_exec.o")
    ke_raw = new_kern_exec_obj.read_bytes()
    assert bytes.fromhex(new_daemon_cd) in ke_raw, "New PR #84 adrenoprobed CDHash missing in kern_exec.o"
    assert bytes.fromhex(OLD_ADRENOPROBED_CDHASH) in ke_raw, "Compat Wave13-26b adrenoprobed CDHash missing in kern_exec.o"
    assert embedded_lc_bytes[:64] in ke_raw and embedded_lc_bytes[-64:] in ke_raw
    assert b"(nehelper; locationd=disabled)" in ke_raw
    assert b"<key>com.apple.fairplayd.A2</key><true/>" not in ke_raw
    print(f"[OK] kern_exec.o rebuilt (0 FP/SIMD, 0 mod_init): {new_ke_sha} (old={old_ke_sha[:16]}...)")

    # ------------------------------------------------------------------
    # 3. Relink native.macho -> kernel.macho -> entry/kernel.macho
    # ------------------------------------------------------------------
    new_filelist_path = OUT / "link.filelist"
    new_filelist_path.write_text("\n".join(new_filelist_lines) + "\n")
    lcmd = list(w26b_lcmd)
    lcmd[fl_idx + 1] = str(new_filelist_path)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    assert NEW_CONSUMER_DESC in native_bytes
    assert bytes.fromhex(new_daemon_cd) in native_bytes
    assert bytes.fromhex(OLD_ADRENOPROBED_CDHASH) in native_bytes
    assert b"ELDEN_TEAR_WAIT probe intf=%u phys=0x%llx" in native_bytes
    assert b"(nehelper; locationd=disabled)" in native_bytes
    w27_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified: {w27_native_sha}")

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
    assert bytes.fromhex(new_daemon_cd) in ek_bytes
    assert b"ELDEN_TEAR_WAIT probe intf=%u phys=0x%llx" in ek_bytes
    assert b"(nehelper; locationd=disabled)" in ek_bytes
    w27_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w27_entry_sha}")

    # ------------------------------------------------------------------
    # 4. Rebuild trustcache & NGPUADD2 from verified Wave 26b base
    # ------------------------------------------------------------------
    w26b_img = WAVE26B_OUT_WIN / WAVE26B_IMG_NAME
    w26b_raw = w26b_img.read_bytes()
    w26b_ksz = struct.unpack_from("<I", w26b_raw, 8)[0]
    w26b_decomp = gzip.decompress(w26b_raw[4096:4096 + w26b_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w26b_fat = Fat(w26b_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w26b_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    base_trust_bytes = w26b_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    base_gpuaddon_bytes = w26b_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")

    pr84_cdhashes = [
        PR84_ARTIFACTS["NativeAdrenoMetal"]["cdhash"],
        PR84_ARTIFACTS["libvulkan_freedreno.dylib"]["cdhash"],
        PR84_ARTIFACTS["adrenoprobed"]["cdhash"],
    ]
    new_cdhashes = [h for h in pr84_cdhashes if bytes.fromhex(h) not in base_trust_bytes]
    trust_bytes = append_cdhashes(base_trust_bytes, new_cdhashes) if new_cdhashes else base_trust_bytes
    for h in pr84_cdhashes:
        assert bytes.fromhex(h) in trust_bytes, f"Missing CDHash {h} in rebuilt trustcache"
    gpuaddon_bytes, gpu_manifest = build_ngpuadd2_from_base(base_gpuaddon_bytes, PR84_DIR)
    assert gpu_manifest["addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal"]["sha256"] == PR84_ARTIFACTS["NativeAdrenoMetal"]["sha256"]
    assert gpu_manifest["addons/NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib"]["sha256"] == PR84_ARTIFACTS["libvulkan_freedreno.dylib"]["sha256"]
    assert gpu_manifest["bin/adrenoprobed"]["sha256"] == PR84_ARTIFACTS["adrenoprobed"]["sha256"]
    print(f"[OK] Rebuilt trustcache ({len(trust_bytes)} B, +{len(new_cdhashes)} new / 3 total PR84 CDHashes hit) & NGPUADD2 ({len(gpuaddon_bytes)} B, {len(gpu_manifest)} files)")

    # ------------------------------------------------------------------
    # 5. Package FAT16 + AVB sign + Full Static Audit
    # ------------------------------------------------------------------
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

    s6_toml = (STAGE6_FILES / "unixnu.toml").read_text(encoding="utf-8")
    s6_sessions = re.findall(r"elden-debug-session=([0-9a-f]{16})", s6_toml)
    base_template = s6_toml.replace(s6_sessions[0], "@SESSION@")
    old_args = re.search(r'^args\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    old_title = re.search(r'^title\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    trim_w27 = set(TRIM_FLAGS) | {"elden-battery-current"}
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w27]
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
    assert boot_args_bytes <= 1023, f"boot-args too long: {boot_args_bytes} B"
    for req_tok in ("elden-gop-console", "elden-early-wdt=1", "sh=600", "ebl=6", "m2v-lazy-staging=0", "elden-tear-wait=1"):
        assert req_tok in new_args.split(), f"Missing required boot-arg: {req_tok}"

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

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "flashed_to_device": False,
        "wave": "wave27-m2v-pr84-offline",
        "baseline_commit": "4543f6e",
        "image_path": f"{out_win_display}\\{IMG_NAME}",
        "image_sha256": checked.sha256,
        "image_bytes": checked.bytes,
        "session": session,
        "boot_args_bytes": boot_args_bytes,
        "avb": {
            "rollback_index": checked.index,
            "rollback_index_location": checked.location,
            "parent_boot_chain_location": parent_boot_chain_location,
        },
        "pr84_artifacts": PR84_ARTIFACTS,
        "trustcache_all_3_cdhashes_hit": True,
        "kernel_owner_launch_allowlist_hit": {
            "expected_new": new_daemon_cd,
            "expected_old": OLD_ADRENOPROBED_CDHASH,
        },
        "rebuilt_scalar_objects": {
            "kern_exec.o": new_ke_sha,
            "kern_exec.old.o": old_ke_sha,
            "native.macho": w27_native_sha,
            "entry_kernel.macho": w27_entry_sha,
            "zero_fp_simd_regression": True,
            "zero_new_mod_init_func": True,
            "original_regions_preserved": cnt,
        },
        "ngpuadd2_manifest": gpu_manifest,
        "safety_invariants": {
            "zero_audio": True,
            "haptics_max_gain": [0, 0],
            "charger_read_only": True,
            "display_rotation": 0,
            "elden_tear_wait": 1,
            "uefi_fd_sha256": uefi_fd_sha,
            "uefi_fd_untouched": True,
        },
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] {IMG_NAME}: sha256={checked.sha256} session={session} boot_args={boot_args_bytes}B flashed_to_device=false")


if __name__ == "__main__":
    main()
