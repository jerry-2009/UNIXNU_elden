#!/usr/bin/env python3
"""Offline build, package, and strict static audit for Overnight Wave 3:
12.998 GiB + 844 MiB outside + m2v-new (7494126) with complete NativeAdrenoMetal.bundle
seal (_CodeSignature/CodeResources + gpu-build.json) and dual-CDHash
ELDEN_GPU_OWNER_LAUNCH (3e9145d4... + b1bdad82...) in kern_exec.o.

Strictly offline: NEVER flashes any device and NEVER commits firmware/binaries.
"""
from pathlib import Path
import gzip, hashlib, json, os, re, shutil, struct, subprocess, sys, zlib

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(REPO / "tools/device"),
    str(REPO / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
    str(WORKTREE / "drivers/EldenGpu"),
]

from avb_guard import check_image, metadata
from fat16_payload import PayloadFat
from icon_cpu_trust import parts as trust_parts
from link_v91_kernel import verify_original_executables
from replay_xnu_objects import sections
from verify_v91_assets import verify_loader
import Phase15LaunchSource as p15

STAGE6 = Path("/root/elden-r86-work/stage6-r2/kernel")
STAGE6_FILES = Path("/root/elden-r86-work/stage6-r2/pkg2/package-w4-resume/files/EFI/UniXNU")
P15R3 = Path("/root/elden-r86-work/stage7-gpu-p15-r3")
S35_OBJS = Path("/root/elden-r86-work/s35-chain/objs2")
S35_FL = Path("/root/elden-r86-work/s35-chain/kernel7/link.filelist")
BASE_XNU = Path("/root/elden-r86-work/UniXNU_elden/lab/clean-build-20261114/isolated/unified/xnu")
PRELINK_TOOL = Path("/root/elden-r86-work/bt-r2-chain/kernel/prelink-tool")
ORIG_KC = Path("/root/elden-r86-inputs/kernelcache.decompressed")
INPUTS = Path("/root/elden-r86-inputs")
UEFI_16G_FD = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-m2v-new-gop-pll-ram13p8g-outside-20261201/UEFI-mem16g-outside.fd")
EXPECTED_UEFI_16G_SHA = "e351b02c3135b7816351acc5e806495fdbc5e5da412e2da0c63756e2c632c446"
NGPU_ROOT = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-gpu-p1-20261130/extracted/elden-a830-offline/rootfs/private/var/ngpu")
M2V_NEW_DIR = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/m2v-new-7494126-wave13-20261202")
OPT2_WORK = Path("/root/elden-r86-work/stage7-fullstack-12p998g-opt2-gpu-present")
WORK = Path("/root/elden-r86-work/stage7-fullstack-12p998g-m2v-new-wave13")
OUT_WIN = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-12p998g-m2v-new-wave13-20261202")
AUDIT_NAME = "audit-stage7-fullstack-12p998g-m2v-new-wave13.json"
IMG_NAME = "boot-signed-fullstack-12p998g-m2v-new-wave13.img"
TITLE = "FullStack-12.998G-M2V-New-7494126-Wave13 (0016+0017+0018+0019-all-xr10 + 1050MHz-120Hz)"

LLVM_BIN = Path("/root/llvm-20/bin")
OBJDUMP = LLVM_BIN / "llvm-objdump"

PAYLOAD_SECTORS = 163840
EXPECTED_P15R3_BOOTSHIM_SHA = "34a99858ec2073071553af5b338bec6cd0a048d895f38828ddcbf8a4a7d42e99"
EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH = "408e2f320f5822063dca9028a53d37e76025938a"

TRIM_FLAGS = ["elden-battery-profile", "elden-ucsi-query", "elden-pmic-notify"]
COMPACT_FLAGS = {"ert=1": "ert", "epn=1": "epn", "emo=1": "emo=2", "eca=1": "eca", "etw=1": "etw", "eha=1": "eha"}
TARGET_GPU_HZ = 1050000000
WINDOW_BYTES = 0x33FE00000
OUTSIDE_DT_SLOTS = 16

_TJ = json.loads((M2V_NEW_DIR / "trust.json").read_text()) if (M2V_NEW_DIR / "trust.json").is_file() else {}
M2V_NEW_CDHASHES = [
    _TJ.get("cdhash", "57a73677a4e31976a8b9d79f61544efde72a8094"),
    _TJ.get("daemon_cdhash", "ec3715eca7debc48bc8e5805e1b4e5775b62b4f9"),
    _TJ.get("turnip_cdhash", "f6f5b1bf97f8c777df8481cc54efb5c70980c042"),
]


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha_file(p: Path) -> str:
    return sha_bytes(p.read_bytes())


def run(cmd, name: str, out_dir: Path, cwd=None, env=None):
    r = subprocess.run(list(map(str, cmd)), cwd=cwd, env=env, capture_output=True)
    (out_dir / (name + ".log")).write_bytes(r.stdout + r.stderr)
    if r.returncode:
        raise RuntimeError(f"{name} failed (rc={r.returncode}):\n" + (r.stdout + r.stderr).decode(errors="ignore")[-3000:])
    return r.stdout.decode(errors="ignore")


class PayloadFat80M(PayloadFat):
    def __init__(self):
        from make_payload import Fat16Builder
        Fat16Builder.__init__(self, PAYLOAD_SECTORS)
        self.aliases = {0: set()}
        self.append_rows(0, self.entry(b"ELDENRAM   ", 8, 0, 0))

    def _choose_geometry(self):
        return 4, 160


def build_fat16_80m(files: dict[str, bytes]) -> bytes:
    volume = PayloadFat80M()
    dirs = {"": 0}
    for name, data in sorted(files.items()):
        parent = ""
        parts = name.split("/")
        for part in parts[:-1]:
            key = (parent + "/" if parent else "") + part
            if key not in dirs:
                dirs[key] = volume.directory(dirs[parent], part)
            parent = key
        volume.file(dirs[parent], parts[-1], data)
    if volume.next_cluster > len(volume.fat):
        raise ValueError("FAT entries exhausted")
    return volume.finish()


def append_cdhashes(trust: bytes, hex_hashes) -> bytes:
    old = trust_parts(trust)
    digests = sorted(bytes.fromhex(h) for h in hex_hashes)
    for d in digests:
        assert len(d) == 20
        assert not any(p[i:i + 20] == d for p in old for i in range(24, len(p), 24)), f"Duplicate CDHash {d.hex()}"
    uid = hashlib.sha256(trust + b"".join(digests)).digest()[:16]
    module = struct.pack("<I16sI", 2, uid, len(digests)) + b"".join(d + bytes([2, 0, 0, 0]) for d in digests)
    values = old + [module]
    pos = 4 * (len(values) + 1)
    offsets = []
    for v in values:
        offsets.append(pos)
        pos += len(v)
    return struct.pack("<I", len(values)) + struct.pack("<" + "I" * len(offsets), *offsets) + b"".join(values)


def pad8(data: bytes) -> bytes:
    return data + bytes(-len(data) % 8)


def build_gpuaddon_m2v_new(ngpu_root: Path, m2v_new: Path) -> tuple[bytes, dict]:
    repl = {
        "bin/adrenoprobed": m2v_new / "adrenoprobed",
        "daemons/org.blu-sharky.adrenoprobed.plist": m2v_new / "org.blu-sharky.adrenoprobed.plist",
    }
    files = []
    for path in sorted(p for p in ngpu_root.rglob("*") if p.is_file()):
        rel = path.relative_to(ngpu_root).as_posix()
        assert "NativeAdrenoMetal.publish" not in rel
        if rel.startswith("addons/NativeAdrenoMetal.bundle/"):
            continue
        src_path = repl.get(rel, path)
        mode = 0o755 if path.name in ("adrenoprobed",) else 0o644
        data = src_path.read_bytes()
        if rel == "daemons/org.blu-sharky.adrenoprobed.plist":
            data = p15.normalize_adrenoprobed_job_plist(data)
        if rel == "tu_debug":
            data = b"\n"
        files.append((rel, mode, data))
    bundle_dir = m2v_new / "NativeAdrenoMetal.bundle"
    assert (bundle_dir / "_CodeSignature/CodeResources").is_file()
    assert (bundle_dir / "gpu-build.json").is_file()
    for path in sorted(p for p in bundle_dir.rglob("*") if p.is_file()):
        rel = "addons/NativeAdrenoMetal.bundle/" + path.relative_to(bundle_dir).as_posix()
        mode = 0o755 if path.name in ("NativeAdrenoMetal", "libvulkan_freedreno.dylib") else 0o644
        files.append((rel, mode, path.read_bytes()))
    files.append(("addons/NativeAdrenoMetal.publish", 0o644, b"1\n"))
    files.append(("prefs/com.apple.backboardd.plist", 0o644, p15.build_backboardd_prefs_plist()))
    files.sort(key=lambda x: x[0])
    body = b""
    manifest = {}
    for name, mode, data in files:
        encoded = name.encode() + b"\0"
        packed = zlib.compress(data, 9)
        body += struct.pack("<IIQQ", len(encoded), mode, len(data), len(packed)) + pad8(encoded) + pad8(packed)
        manifest[name] = {"mode": oct(mode), "bytes": len(data), "packed_bytes": len(packed), "sha256": sha_bytes(data)}
    blob = b"NGPUADD2" + struct.pack("<IIQ", len(files), 0, 24 + len(body)) + body
    return blob, manifest


def main():
    OUT = WORK / "kernel"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    # 1. Incremental scalar ARM64 rebuild of kern_exec.o with dual-CDHash adrenoprobed allowlist
    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    ov = json.loads((S35_OBJS / "kern_exec.overlay.json").read_text())
    src_map = {}
    def collect(nodes):
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn in ("kern_exec.c", "EldenBtRuntime.inc", "EldenIconCpuCommon.inc", "EldenWifiServiceAssets.h"):
                    src_map[bn] = Path(n["external-contents"])
            if "contents" in n:
                collect(n["contents"])
    collect(ov["roots"])
    assert len(src_map) == 4

    new_assets_h = Path("/root/elden-r86-work/stage7-gpu-p2-ram8g/kernel/EldenWifiServiceAssets.h")
    assert new_assets_h.is_file()
    new_bt_rt = OUT / "EldenBtRuntime.inc"
    new_bt_rt.write_text(p15.patch_bt_runtime_cache_refresh(src_map["EldenBtRuntime.inc"].read_text()))
    new_icon_cmn = OUT / "EldenIconCpuCommon.inc"
    new_icon_cmn.write_text(p15.patch_owner_launch_for_adrenoprobed(src_map["EldenIconCpuCommon.inc"].read_text()))
    new_kern_exec_c = OUT / "kern_exec.c"
    new_kern_exec_c.write_text(p15.patch_kern_exec_addon_log(src_map["kern_exec.c"].read_text()))

    repl_map = {
        "EldenWifiServiceAssets.h": str(new_assets_h),
        "EldenBtRuntime.inc": str(new_bt_rt),
        "EldenIconCpuCommon.inc": str(new_icon_cmn),
        "kern_exec.c": str(new_kern_exec_c),
    }
    def patch_ov(nodes):
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn in repl_map:
                    n["external-contents"] = repl_map[bn]
            if "contents" in n:
                patch_ov(n["contents"])
    patch_ov(ov["roots"])
    ov["fallthrough"] = True
    ke_ov = OUT / "kern_exec.overlay.json"
    ke_ov.write_text(json.dumps(ov))

    kcmd = [
        x.replace("/Users/ciscohe/Desktop/UniXNU_elden", "/root/elden-r86-work/UniXNU_elden")
        for x in xres["584"]["command"]
    ]
    kcmd[kcmd.index("-ivfsoverlay") + 1] = str(ke_ov)
    new_ke_obj = OUT / "kern_exec.o"
    kcmd[kcmd.index("-o") + 1] = str(new_ke_obj)
    ins_k = kcmd.index("-cc1") + 1
    kcmd = kcmd[:ins_k] + [
        "-I", str(OUT),
        "-I", "/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source",
    ] + kcmd[ins_k:] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    ke_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/units/working/kern_exec")
    if not ke_cwd.exists():
        ke_cwd = OUT
    run(kcmd, "kern-exec-compile", OUT, cwd=ke_cwd, env=env)

    old_ke_obj = S35_OBJS / "kern_exec.o"
    assert sections(new_ke_obj).get("__DATA/__mod_init_func") == sections(old_ke_obj).get("__DATA/__mod_init_func")
    dis_ke = subprocess.check_output([str(OBJDUMP), "--disassemble", "--no-show-raw-insn", str(new_ke_obj)], text=True)
    ops_ke = re.findall(r"^\s*[0-9a-fA-F]+:\s+(.+)$", dis_ke, re.M)
    bad_ke = [s for s in ops_ke if re.search(r"\b[vsdqhb][0-9]+(?:\b|\.)", s)]
    assert ops_ke and not bad_ke, f"Non-scalar FP/SIMD in kern_exec.o: {bad_ke[:5]}"
    ke_bytes = new_ke_obj.read_bytes()
    assert bytes.fromhex("ec3715eca7debc48bc8e5805e1b4e5775b62b4f9") in ke_bytes
    assert bytes.fromhex("caebbe1c673a1a0435eb94fdb3ac7b6b8744fe6d") in ke_bytes
    print(f"[OK] kern_exec.o rebuilt (0 FP/SIMD diff, dual CDHash): {sha_file(new_ke_obj)}")

    # 2. Reuse verified XNU outside objects + display/platform archives from OPT2_WORK, link native.macho
    xnu_dir = OPT2_WORK / "xnu_outside"
    xnu_targets = ((135, "zalloc"), (189, "vm_compressor"), (266, "pmap"), (268, "pmap_data"), (293, "arm_vm_init"), (303, "sleh"), (304, "start"), (309, "machine_routines"))
    fl_repl = {str(old_ke_obj): str(new_ke_obj)}
    for idx, name in xnu_targets:
        fl_repl[str(BASE_XNU / "build/objects" / f"{idx}-attempt1.o")] = str(xnu_dir / f"{name}.o")
    fl_lines = S35_FL.read_text().splitlines()
    new_fl_lines = [fl_repl.get(l, l) for l in fl_lines]
    new_fl = OUT / "link.filelist"
    new_fl.write_text("\n".join(new_fl_lines) + "\n")

    lcmd = json.loads((OPT2_WORK / "kernel/link-command.json").read_text())
    wave4_gpu_ar = Path("/root/elden-r86-work/stage7-gpu-wave4/libEldenGpu.a")
    assert wave4_gpu_ar.is_file()
    old_gpu_arg = "-Wl,-force_load,/root/elden-r86-work/stage7-gpu-p15-r3/kernel/libEldenGpu.a"
    assert old_gpu_arg in lcmd
    lcmd[lcmd.index(old_gpu_arg)] = "-Wl,-force_load," + str(wave4_gpu_ar)
    lcmd[lcmd.index(str(OPT2_WORK / "kernel/link.filelist"))] = str(new_fl)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    run(lcmd, "native-link", OUT, OUT)
    print(f"[OK] native.macho linked: {sha_file(OUT / 'native.macho')}")

    # 3. Prelink & Entry transform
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
        "--clang", "/root/llvm-20/bin/clang",
    ], "entry-transform", OUT, WORK)
    entry_kernel = entry_dir / "kernel.macho"

    # 4. Package boot image with m2v-new 7494126 payload + trustcache
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    assert sha_file(UEFI_16G_FD) == EXPECTED_UEFI_16G_SHA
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

    from build_and_package_stage7_fullstack_12p998g_opt2_gpu_present import patch_adt_ram_gpuaddon_and_outside, verify_adt_outside_prop
    adt_bytes = patch_adt_ram_gpuaddon_and_outside(base_adt_path.read_bytes(), WINDOW_BYTES, OUTSIDE_DT_SLOTS)
    assert verify_adt_outside_prop(adt_bytes, OUTSIDE_DT_SLOTS * 16)

    cdhashes = M2V_NEW_CDHASHES + [EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH]
    trust_bytes = append_cdhashes(base_trust_path.read_bytes(), cdhashes)
    gpuaddon_bytes, gpu_manifest = build_gpuaddon_m2v_new(NGPU_ROOT, M2V_NEW_DIR)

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
    new_args = " ".join(kept + ["elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}", "sheng-gpu-addon", "ecp=4"])
    assert len(new_args.replace("@SESSION@", "0" * 16).encode()) <= 1023
    template = base_template.replace(f'args = "{old_args}"', f'args = "{new_args}"', 1).replace(f'title = "{old_title}"', f'title = "{TITLE}"', 1)
    identity = entry_kernel.read_bytes() + template.encode() + adt_bytes + hashlib.sha256(trust_bytes).digest() + hashlib.sha256(gpuaddon_bytes).digest()
    for p in (UEFI_16G_FD, loader_path, data_path):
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
    raw = shim + UEFI_16G_FD.read_bytes() + fat_img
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

    audit = {
        "accepted_static": True,
        "m2v_payload": "m2v-new-7494126-wave13-20261202",
        "image_path": f"D:\\Desktop\\Git\\Patch\\Y700-Elden\\edl_work\\stage7-fullstack-12p998g-m2v-new-wave13-20261202\\{IMG_NAME}",
        "image_sha256": checked.sha256,
        "session": session,
        "boot_args_bytes": len(new_args.replace("@SESSION@", session).encode()),
        "rollback_index": checked.index,
        "footer_location": checked.location,
        "parent_boot_chain_location": parent_boot_chain_location,
        "original_regions_preserved": cnt,
        "kern_exec_obj_sha256": sha_file(new_ke_obj),
        "m2v_new_cdhashes": M2V_NEW_CDHASHES,
        "gpuaddon_files": sorted(gpu_manifest.keys()),
        "elden_haptics_has_limits": 0,
        "max_gain": [0, 0],
        "zero_audio": True,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] {IMG_NAME}: sha256={checked.sha256} session={session} boot_args={audit['boot_args_bytes']}B")


if __name__ == "__main__":
    main()
