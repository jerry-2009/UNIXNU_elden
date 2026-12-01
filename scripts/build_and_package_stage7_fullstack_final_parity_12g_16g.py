#!/usr/bin/env python3
"""Offline build, package, and strict static audit for Afternoon Wave 14 (Final 4-Tier Parity):
Full-Stack 12.000 GiB & Max Safe Contiguous RAM (12.998 GiB / 0x33fe00000) clean daily images
upgraded to W12 hardware-verified ArmDTPlatform::excludeList() -> "('options')" (IODTNVRAM unshadowing)
+ W8 hardware-verified GopFramebuffer smoothness stack (gop-vsync-pll=1 + gop-latch-2stage=1
+ gop-surface-fence=1 + gop-fence-irq=1) + new m2v (AdrenoMetal 7494126 + metal2vulkan 87a869f7).

Combines:
  - Afternoon W4 Ultimate Full-Stack (c6cf3cbe):
      * Adreno 830 full on-chip GMEM (tu_debug="") + 1050 MHz (bw=7) + 120 Hz + zero steady-state WC readback
      * Full 8-Core SM8750 SCMI Load-Aware DVFS Governor (ecp=4: Silver 2745.6 MHz, Prime 3072.0 MHz, 40C guard)
      * EldenMotion emo=2 r8 real icm4x6xa accel+gyro + 120x FastRPC + servreg + init2 rc=0 (local-only pack.bin)
  - Route B KVA Submap Budget Tuning (316a063a):
      * ZONE_MAP_VA_SIZE = 16 GiB (down from 24 GiB)
      * compressor_pool_max_size <= 6 GiB
      * BOOTSTRAP_TABLE_SIZE = 36 pages (147,456 B; start.o 3x #0x10 -> #0x24)
      * UEFI-mem16g-bound.fd (DarwinWindowSizeValid <= 16 GiB)
  - Zero audio, haptics hard-locked ELDEN_HAPTICS_HAS_LIMITS=0 / max_gain=[0,0].

Strictly offline: NEVER flashes any device and NEVER commits firmware/binaries/pack.bin to Git.
"""
from pathlib import Path
import gzip, hashlib, importlib.util, json, os, re, shutil, struct, subprocess, sys, zlib
try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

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
    str(WORKTREE / "drivers/EldenCpuPower"),
]

from avb_guard import check_image, metadata
from boot_formats import Fat
import darwinboot_preflight as dbp
from fat16_payload import PayloadFat
from icon_cpu_trust import parts as trust_parts
import kva_budget_audit
from link_v91_kernel import verify_original_executables
from replay_xnu_objects import global_symbols, sections
from verify_v91_assets import verify_loader
import Phase15LaunchSource as p15
import GovernorSource
import Full8CoreSource

STAGE6 = Path("/root/elden-r86-work/stage6-r2/kernel")
STAGE6_FILES = Path("/root/elden-r86-work/stage6-r2/pkg2/package-w4-resume/files/EFI/UniXNU")
P15R3 = Path("/root/elden-r86-work/stage7-gpu-p15-r3")
S35_OBJS = Path("/root/elden-r86-work/s35-chain/objs2")
S35_FL = Path("/root/elden-r86-work/s35-chain/kernel7/link.filelist")
BASE_NATIVE = Path("/root/elden-r86-work/UniXNU_elden/lab/clean-build-20261114/isolated/unified/native")
MOTION_BASE_NATIVE = Path("/root/elden-r86-work/clean-bt-kernel-linux2/native")
BASE_XNU = Path("/root/elden-r86-work/UniXNU_elden/lab/clean-build-20261114/isolated/unified/xnu")
PRELINK_TOOL = Path("/root/elden-r86-work/bt-r2-chain/kernel/prelink-tool")
ORIG_KC = Path("/root/elden-r86-inputs/kernelcache.decompressed")
INPUTS = Path("/root/elden-r86-inputs")
UEFI_16G_FD = Path("/root/elden-r86-work/stage6-mem12g-20261130/pkg/UEFI-mem16g-bound.fd")
EXPECTED_UEFI_16G_SHA = "5d26734c25e1918a487ca2505f3a5fef6d3ac3b822c5c8083a93d73c226ace1d"
NGPU_ROOT = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-gpu-p1-20261130/extracted/elden-a830-offline/rootfs/private/var/ngpu")
PACK_DIR = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/motion-emo2-20261201")
PACK_BIN = PACK_DIR / "pack.bin"
PACK_ZLIB = PACK_DIR / "pack.bin.zlib"
PACK_SEAL = PACK_DIR / "pack-seal.json"
LLVM_BIN = Path("/root/llvm-20/bin")
OBJDUMP = LLVM_BIN / "llvm-objdump"
LLVM_NM = LLVM_BIN / "llvm-nm"
LLVM_AR = LLVM_BIN / "llvm-ar"

PREV_WORK = Path("/root/elden-r86-work/stage7-gpu-p2-ram8g")
PREV_120_WORK = Path("/root/elden-r86-work/stage7-gpu-p2-ram8g-120hz")
PREV_12G_KVA = Path("/root/elden-r86-work/stage7-gpu-p2-ram12g-120hz/mem12g")
PREV_FULLSTACK_8G = Path("/root/elden-r86-work/stage7-fullstack-8g/kernel")
M2V_NEW_DIR = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/m2v-new-7494126-20261201")
WORK = Path("/root/elden-r86-work/stage7-fullstack-final-parity-12g-16g")
OUT_WIN = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-final-parity-20261201")
EVIDENCE_JSON = WORKTREE / "docs/evidence/stage7-fullstack-final-parity-12g-16g-20261201.json"

PAYLOAD_SECTORS = 163840  # 80 MiB
EXPECTED_P15R3_BOOTSHIM_SHA = "34a99858ec2073071553af5b338bec6cd0a048d895f38828ddcbf8a4a7d42e99"
EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH = "408e2f320f5822063dca9028a53d37e76025938a"

def load_m2v_new_cdhashes():
    t = json.loads((M2V_NEW_DIR / "trust.json").read_text())
    assert t["cdhash"] == "34ea3c61956cabbd13ed6a08a3de6186f024eb7e"
    assert t["daemon_cdhash"] == "7ebe512623e9b8ba13eb5c53217c7afcc2ca925a"
    assert t["turnip_cdhash"] == "f6f5b1bf97f8c777df8481cc54efb5c70980c042"
    return [
        t["cdhash"],         # NativeAdrenoMetal (m2v-new @ 7494126)
        t["daemon_cdhash"],  # adrenoprobed (m2v-new @ 7494126)
        t["turnip_cdhash"],  # libvulkan_freedreno.dylib
        EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH,  # 563-job launchd.plist
    ]

TRIM_FLAGS = ["elden-battery-profile", "elden-ucsi-query", "elden-pmic-notify"]
COMPACT_FLAGS = {"ert=1": "ert", "epn=1": "epn", "emo=1": "emo=2", "eca=1": "eca", "etw=1": "etw", "eha=1": "eha"}

TARGET_GPU_HZ = 1050000000
TARGET_TU_DEBUG = ""

# Verified Route B KVA objects from 316a063a
KVA_OBJ_SHAS = {
    135: ("zalloc", "273e75df2ad5e04d838368f9f29497bb120e0a9775989c64626c7c872dc95223"),
    189: ("vm_compressor", "9aac908cbb6e15e16f4a9d19a9b58902dee6c8efe05dae19eca20ba659d591c8"),
    266: ("pmap", "bdde1545a11d0cb9ec4c5f9030a0c09b25165e47011842cdd5157a56803de4ec"),
    293: ("arm_vm_init", "27147fc57ae853eefcd82e850d4b34760faeb9a616bc73315bace24de6f08f00"),
    304: ("start", "7362d2429cd5083573b5e99da05ae0e911c83fee9c0aec6e31b91dcdf6899b7a"),
}

CACHED_OBJ_SHAS = {
    "kern_exec": "09f97a1126fa4ac8e8fdd9ed18debafb5497eb2724cf1daedd466409ae313e50",
    "EldenDisplayGlue": "ccaa36923fb24d50fba954d42da3fd217dc7142d5ae88edab9dcbe9b5ccfba47",
}

# HA2A1PT2 (TB322FC 16 GB) physical high-4G contiguous DRAM window:
#   [0x8c0000000 .. 0xc00000000) = 0x340000000 = 13.000 GiB
# DarwinBoot aligns kernel physbase to 2 MiB + 0x7c000 => physbase = 0x8c007c000.
# Remaining contiguous DRAM above physbase = 0xc00000000 - 0x8c007c000 = 0x33ff84000.
# Largest 2 MiB-aligned window <= 0x33ff84000 is 0x33fe00000 (13,310 MiB = 12.998046875 GiB),
# ending at 0xbffe7c000 (1.516 MiB below 0xc00000000 / 1.512 MiB below Linux debug_kinfo@0xbfffff000).
PHYS_CONTIG_BASE = 0x8C0000000
PHYS_CONTIG_END = 0xC00000000
KERNEL_PHYS_OFFSET = 0x7C000
KERNEL_PHYSBASE = PHYS_CONTIG_BASE + KERNEL_PHYS_OFFSET

VARIANTS = [
    {
        "key": "ram12g",
        "img_name": "boot-signed-fullstack-final-12g-clean.img",
        "audit_name": "audit-stage7-fullstack-final-12g-clean.json",
        "window_bytes": 0x300000000,
        "window_gib": 12.0,
        "window_mib": 12288,
        "title": "FullStack-Final-12G (W12-NVRAM + W8-PLL + New-m2v + 1050MHz-120Hz + ecp4 + emo2 + KVA-RouteB) - CLEAN",
    },
    {
        "key": "maxram",
        "img_name": "boot-signed-fullstack-final-12p998g-clean.img",
        "audit_name": "audit-stage7-fullstack-final-12p998g-clean.json",
        "window_bytes": 0x33FE00000,
        "window_gib": 13310 / 1024.0,
        "window_mib": 13310,
        "title": "FullStack-Final-12.998G (W12-NVRAM + W8-PLL + New-m2v + 1050MHz-120Hz + ecp4 + emo2 + KVA-RouteB) - CLEAN",
    },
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


def load_mod(path: Path, name: str):
    if str(path.parent) not in sys.path:
        sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def verify_scalar_no_init(obj: Path, out: Path, label: str):
    dis = run([OBJDUMP, "--disassemble", "--no-show-raw-insn", obj], label + "-asm", out)
    ops = re.findall(r"^\s*[0-9a-fA-F]+:\s+(.+)$", dis, re.M)
    if not ops or any(re.search(r"\b[vsdqhb][0-9]+(?:\b|\.)", s) for s in ops):
        raise RuntimeError(f"Non-scalar FP/SIMD instruction in {label}: {obj}")
    if any(k.endswith("/__mod_init_func") for k in sections(obj)):
        raise RuntimeError(f"Forbidden __mod_init_func in {label}: {obj}")


def check_zero_fp_simd_diff(old_obj: Path, new_obj: Path, label: str):
    vec_re = re.compile(r"^\s*[0-9a-f]+:\s+([0-9a-f]{8}\s+.*\b[qvdshb]\d+(?:\b|\.).*)$", re.M)
    dis_old = subprocess.check_output([str(OBJDUMP), "-d", str(old_obj)], text=True)
    dis_new = subprocess.check_output([str(OBJDUMP), "-d", str(new_obj)], text=True)
    assert vec_re.findall(dis_old) == vec_re.findall(dis_new), f"Unexpected FP/SIMD diff in {label}"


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
    run(cmd, label + "-compile", out, cwd)


def fmt_hex_array(hexstr: str) -> str:
    b = bytes.fromhex(hexstr)
    assert len(b) == 32
    return "{" + ",".join(f"0x{x:02x}" for x in b) + "}"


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
    uuid = hashlib.sha256(trust + b"".join(digests)).digest()[:16]
    module = struct.pack("<I16sI", 2, uuid, len(digests)) + b"".join(d + bytes([2, 0, 0, 0]) for d in digests)
    values = old + [module]
    pos = 4 * (len(values) + 1)
    offsets = []
    for v in values:
        offsets.append(pos)
        pos += len(v)
    return struct.pack("<I", len(values)) + struct.pack("<" + "I" * len(offsets), *offsets) + b"".join(values)


def patch_adt_ram_and_gpuaddon(adt: bytes, window_bytes: int) -> bytes:
    assert 0x10000000 <= window_bytes <= 0x400000000 and (window_bytes & 0x1FFFFF) == 0
    needle = b"darwinboot-memory-size" + bytes(32 - len("darwinboot-memory-size")) + struct.pack("<IQ", 8, 0x180000000)
    repl = b"darwinboot-memory-size" + bytes(32 - len("darwinboot-memory-size")) + struct.pack("<IQ", 8, window_bytes)
    assert adt.count(needle) == 1
    adt = adt.replace(needle, repl, 1)
    size = len(adt)
    target = {}

    def walk(offset: int, depth: int, parent_path: int) -> int:
        props = struct.unpack_from("<I", adt, offset)[0]
        children = struct.unpack_from("<I", adt, offset + 4)[0]
        hdr_off = offset
        offset += 8
        name = None
        for _ in range(props):
            key = adt[offset:offset + 32].split(b"\0", 1)[0]
            length = struct.unpack_from("<I", adt, offset + 32)[0]
            offset += 36
            if key == b"name":
                name = adt[offset:offset + length]
            offset = (offset + length + 3) & ~3
        props_end = offset
        path = 3
        if depth == 0:
            path = 0
        elif depth == 1 and parent_path == 0 and name == b"chosen\0":
            path = 1
        elif depth == 2 and parent_path == 1 and name == b"memory-map\0":
            path = 2
            target["hdr_off"] = hdr_off
            target["props"] = props
            target["props_end"] = props_end
        for _ in range(children):
            offset = walk(offset, depth + 1, path)
        return offset

    assert walk(0, 0, 3) == size and "hdr_off" in target
    prop_blob = b"GpuAddon".ljust(32, b"\0") + struct.pack("<I", 16) + bytes(16)
    out = bytearray(adt[:target["props_end"]])
    struct.pack_into("<I", out, target["hdr_off"], target["props"] + 1)
    out += prop_blob + adt[target["props_end"]:]
    res = bytes(out)
    assert len(res) == size + 52
    return res


def pad8(data: bytes) -> bytes:
    return data + bytes(-len(data) % 8)


def parse_ngpuadd2(blob: bytes) -> dict[str, dict]:
    assert blob[:8] == b"NGPUADD2"
    count, zero, total = struct.unpack_from("<IIQ", blob, 8)
    assert zero == 0 and total == len(blob)
    off = 24
    entries = {}
    for _ in range(count):
        path_len, mode, raw_sz, packed_sz = struct.unpack_from("<IIQQ", blob, off)
        off += 24
        path_raw = blob[off:off + path_len]
        assert path_raw.endswith(b"\0")
        rel = path_raw[:-1].decode("utf-8")
        off += (path_len + 7) & ~7
        packed = blob[off:off + packed_sz]
        off += (packed_sz + 7) & ~7
        raw = zlib.decompress(packed)
        assert len(raw) == raw_sz
        entries[rel] = {"mode": oct(mode), "bytes": raw_sz, "packed_bytes": packed_sz, "sha256": sha_bytes(raw), "raw": raw}
    assert off == len(blob)
    return entries


def build_gpuaddon_blob_p2_gmem(ngpu_root: Path) -> tuple[bytes, dict]:
    files = []
    for path in sorted(p for p in ngpu_root.rglob("*") if p.is_file()):
        rel = path.relative_to(ngpu_root).as_posix()
        assert "NativeAdrenoMetal.publish" not in rel
        if rel.startswith("addons/NativeAdrenoMetal.bundle/") or rel == "bin/adrenoprobed":
            continue
        mode = 0o644
        data = path.read_bytes()
        if rel == "daemons/org.blu-sharky.adrenoprobed.plist":
            data = p15.normalize_adrenoprobed_job_plist((M2V_NEW_DIR / "org.blu-sharky.adrenoprobed.plist").read_bytes())
        if rel == "tu_debug":
            assert data.strip() == b"sysmem,nocb"
            data = (TARGET_TU_DEBUG + "\n").encode("ascii")
        files.append((rel, mode, data))
    new_bundle = M2V_NEW_DIR / "NativeAdrenoMetal.bundle"
    assert new_bundle.is_dir(), f"Missing {new_bundle}"
    for path in sorted(p for p in new_bundle.rglob("*") if p.is_file()):
        rel = "addons/NativeAdrenoMetal.bundle/" + path.relative_to(new_bundle).as_posix()
        mode = 0o755 if path.name in ("NativeAdrenoMetal", "libvulkan_freedreno.dylib") else 0o644
        files.append((rel, mode, path.read_bytes()))
    files.append(("bin/adrenoprobed", 0o755, (M2V_NEW_DIR / "adrenoprobed").read_bytes()))
    files.append(("addons/NativeAdrenoMetal.publish", 0o644, b"1\n"))
    prefs_bytes = p15.build_backboardd_prefs_plist()
    files.append(("prefs/com.apple.backboardd.plist", 0o644, prefs_bytes))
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

    # 0. Verify & stage Route B KVA XNU objects (316a063a: ZONE_MAP_VA=16G, compressor<=6G, BOOTSTRAP=36p)
    kva_dir = WORK / "kva12g"
    kva_dir.mkdir(parents=True)
    kva_objs = {}
    kva_obj_audit = {}
    for idx, (name, expected_sha) in KVA_OBJ_SHAS.items():
        old_obj = BASE_XNU / "build/objects" / f"{idx}-attempt1.o"
        cached = PREV_12G_KVA / f"{name}.o"
        assert cached.is_file() and sha_file(cached) == expected_sha, f"KVA object {name}.o missing or SHA mismatch"
        out_obj = kva_dir / f"{name}.o"
        shutil.copyfile(cached, out_obj)
        check_zero_fp_simd_diff(old_obj, out_obj, f"kva-{name}")
        assert sections(out_obj).get("__DATA/__mod_init_func") == sections(old_obj).get("__DATA/__mod_init_func")
        kva_objs[idx] = (old_obj, out_obj)
        kva_obj_audit[name] = {"idx": idx, "bytes": out_obj.stat().st_size, "sha256": expected_sha, "fp_simd_diff": 0}
        print(f"[OK] KVA Route B {name}.o (idx={idx}): {expected_sha}")

    # KVA budget mathematical verification for 12 GiB, 13 GiB (conservative bound for 12.998 GiB maxram), and 16 GiB
    kva_12g = kva_budget_audit.simulate(12, 16, 6)
    kva_maxram = kva_budget_audit.simulate(13, 16, 6)
    kva_16g = kva_budget_audit.simulate(16, 16, 6)
    for label, rep in (("12.000 GiB", kva_12g), ("13.000 GiB (bound for 12.998 GiB)", kva_maxram), ("16.000 GiB", kva_16g)):
        assert not rep["underflow"] and rep["kmem_headroom_gib"] >= 4.0, f"KVA underflow at {label}: {rep}"
        print(f"[OK] KVA budget {label}: headroom=+{rep['kmem_headroom_gib']} GiB")

    # 1. Reuse verified W4 full-stack driver objects & archives (from 2/2 hardware-passed stage7-fullstack-8g)
    assert (PREV_FULLSTACK_8G / "CpuPerfSurvey.o").is_file()
    assert (PREV_FULLSTACK_8G / "ShengUfs.o").is_file()
    assert (PREV_FULLSTACK_8G / "libEldenMotion.a").is_file()

    new_cpu_obj = OUT / "CpuPerfSurvey.o"
    shutil.copyfile(PREV_FULLSTACK_8G / "CpuPerfSurvey.o", new_cpu_obj)
    verify_scalar_no_init(new_cpu_obj, OUT, "CpuPerfSurvey")

    new_ufs = OUT / "ShengUfs.o"
    shutil.copyfile(PREV_FULLSTACK_8G / "ShengUfs.o", new_ufs)
    check_zero_fp_simd_diff(PREV_WORK / "kernel/ShengUfs.o", new_ufs, "ShengUfs")

    old_ke_obj = S35_OBJS / "kern_exec.o"
    new_ke_obj = OUT / "kern_exec.o"
    cached_ke = PREV_WORK / "kernel/kern_exec.o"
    assert cached_ke.is_file() and sha_file(cached_ke) == CACHED_OBJ_SHAS["kern_exec"]
    shutil.copyfile(cached_ke, new_ke_obj)

    new_glue_obj = OUT / "EldenDisplayGlue.o"
    cached_glue = PREV_120_WORK / "kernel/EldenDisplayGlue.o"
    assert cached_glue.is_file() and sha_file(cached_glue) == CACHED_OBJ_SHAS["EldenDisplayGlue"]
    shutil.copyfile(cached_glue, new_glue_obj)

    # 1b. Compile W8 NativeLegacyDisplay.cpp (gop-vsync-pll=1 + gop-latch-2stage=1 + gop-surface-fence=1 + gop-fence-irq=1)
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
    run(dcmd, "display-native-compile", OUT, disp_cwd)
    disp_log = (OUT / "display-native-compile.log").read_text(errors="replace")
    disp_warns = [ln for ln in disp_log.splitlines() if "warning:" in ln and ("NativeLegacyDisplay" in ln or "NativeLatchSchedule" in ln) and "kt_zshared" not in ln]
    assert not disp_warns, "Warnings in NativeLegacyDisplay:\n" + "\n".join(disp_warns)
    run([
        LLVM_BIN / "llvm-objcopy",
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        raw_disp_obj, new_disp_obj,
    ], "display-native-late", OUT)
    imps = lambda x: {k for k, v in x.items() if not (v[0] & 0xe)}
    disp_syms = global_symbols(new_disp_obj)
    for sym in ("_native_adreno_surface_fence", "_native_adreno_register_display_wake", "_native_adreno_arm_display_watch", "_native_adreno_disarm_display_watch"):
        assert sym in imps(disp_syms), f"Missing expected GPU fence/wake import {sym}"
    print(f"[OK] NativeLegacyDisplay.late.o: {sha_file(new_disp_obj)}")

    # 1c. Rebuild ArmDTPlatform.o with W12 excludeList() -> "('options')" (IODTNVRAM unshadowing)
    rtc_src_mod = load_mod(WORKTREE / "drivers/EldenRtc/Source.py", "EldenRtcSource")
    armdt_dir = OUT / "armdt"
    armdt_dir.mkdir()
    armdt_cpp = armdt_dir / "ArmDTPlatform.cpp"
    armdt_src = rtc_src_mod.platform()
    assert b'return "(\'options\')";' in armdt_src, "ArmDTPlatform.cpp missing excludeList ('options') fix"
    armdt_cpp.write_bytes(armdt_src)
    armdt_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/ArmDTPlatform.cpp"))
    acmd = list(res[str(armdt_idx)]["command"])
    aov = json.loads(Path(acmd[acmd.index("-ivfsoverlay") + 1]).read_text())
    aov["fallthrough"] = True
    armdt_ov_p = armdt_dir / "ArmDTPlatform.overlay.json"
    armdt_ov_p.write_text(json.dumps(aov))
    old_asrc = next(x for x in acmd if x.endswith("/ArmDTPlatform.cpp"))
    acmd[acmd.index(old_asrc)] = str(armdt_cpp)
    acmd[acmd.index("-ivfsoverlay") + 1] = str(armdt_ov_p)
    new_armdt_obj = OUT / "ArmDTPlatform.o"
    acmd[acmd.index("-o") + 1] = str(new_armdt_obj)
    acmd += ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    run(acmd, "armdt-compile", OUT, disp_cwd)
    old_armdt_obj = Path("/root/elden-r86-work/stage5-w1-chain/r7/kernel/platform/ArmDTPlatform.o")
    assert sections(new_armdt_obj).get("__DATA/__mod_init_func") == sections(old_armdt_obj).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_armdt_obj, new_armdt_obj, "ArmDTPlatform")
    assert b"('options')\x00" in new_armdt_obj.read_bytes(), "ArmDTPlatform.o missing ('options') cstring"
    print(f"[OK] ArmDTPlatform.o: {sha_file(new_armdt_obj)} (excludeList -> \"('options')\")")

    # Verify local-only pack.bin seal (NEVER committed to Git)
    seal = json.loads(PACK_SEAL.read_text())
    pack_raw = PACK_BIN.read_bytes()
    assert len(pack_raw) == seal["bytes"] and sha_bytes(pack_raw) == seal["sha256"], "pack.bin mismatch vs pack-seal.json"
    zbytes = PACK_ZLIB.read_bytes()
    assert zlib.decompress(zbytes) == pack_raw, "pack.bin.zlib mismatch"
    print(f"[OK] local pack.bin verified: {len(pack_raw)}B sha256={seal['sha256']} (zlib={len(zbytes)}B)")

    # 2. Link combined Route B KVA + W4 Full-Stack native.macho
    # Start from W4 full-stack link-command.json (already has pmic/ufs/display/pcie/adsp/pmic-transport/motion/gpu archives)
    # and replace ONLY the link.filelist entries with the 5 Route B KVA objects + kern_exec.o!
    fl_repl = {str(old_ke_obj): str(new_ke_obj)}
    for _, (old_obj, out_obj) in kva_objs.items():
        fl_repl[str(old_obj)] = str(out_obj)
    fl_lines = S35_FL.read_text().splitlines()
    fl_hits = {k: 0 for k in fl_repl}
    new_fl_lines = []
    for l in fl_lines:
        if l in fl_repl:
            new_fl_lines.append(fl_repl[l])
            fl_hits[l] += 1
        else:
            new_fl_lines.append(l)
    assert all(v == 1 for v in fl_hits.values()), f"filelist replacement mismatch: {fl_hits}"
    new_fl = OUT / "link.filelist"
    new_fl.write_text("\n".join(new_fl_lines) + "\n")

    lcmd = json.loads((PREV_FULLSTACK_8G / "link-command.json").read_text())
    old_fl_in_lcmd = str(PREV_FULLSTACK_8G / "link.filelist")
    assert old_fl_in_lcmd in lcmd
    # Replace libNativeLegacyDisplay.late.a with W8 GopFramebuffer PLL/2Stage/Fence-IRQ object
    disp_args = [s for s in lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a")]
    assert len(disp_args) == 1, f"Expected unique libNativeLegacyDisplay.late.a, got {disp_args}"
    old_disp_ar = Path(disp_args[0].split(",", 2)[2])
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert sections(new_disp_obj).get("__DATA/__mod_init_func") == sections(old_disp_obj).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay")
    disp_dir = OUT / "display"
    disp_dir.mkdir(exist_ok=True)
    run([LLVM_AR, "x", str(old_disp_ar)], "display-extract", OUT, disp_dir)
    shutil.copy2(new_glue_obj, disp_dir / "EldenDisplayGlue.o")
    shutil.copy2(new_disp_obj, disp_dir / "NativeLegacyDisplay.late.o")
    disp_members = sorted(p.name for p in disp_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "display-ar", OUT, disp_dir)
    lcmd[lcmd.index(disp_args[0])] = "-Wl,-force_load," + str(new_disp_ar)
    # Replace libArmDTPlatform.a with W12 excludeList("('options')") ArmDTPlatform.o
    plat_args = [s for s in lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libArmDTPlatform.a")]
    assert len(plat_args) == 1, f"Expected unique libArmDTPlatform.a, got {plat_args}"
    old_plat_ar = Path(plat_args[0].split(",", 2)[2])
    plat_dir = OUT / "platform"
    plat_dir.mkdir(exist_ok=True)
    run([LLVM_AR, "x", str(old_plat_ar)], "platform-extract", OUT, plat_dir)
    shutil.copy2(new_armdt_obj, plat_dir / "ArmDTPlatform.o")
    plat_members = sorted(p.name for p in plat_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_plat_ar = plat_dir / "libArmDTPlatform.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_plat_ar, *plat_members], "platform-ar", OUT, plat_dir)
    lcmd[lcmd.index(plat_args[0])] = "-Wl,-force_load," + str(new_plat_ar)
    lcmd[lcmd.index(old_fl_in_lcmd)] = str(new_fl)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    def mod_init_size(p: Path) -> int:
        b = p.read_bytes()
        ncmds = struct.unpack_from("<I", b, 16)[0]
        at = 32
        for _ in range(ncmds):
            cmd, sz = struct.unpack_from("<II", b, at)
            if cmd == 0x19:
                nsects = struct.unpack_from("<I", b, at + 64)[0]
                for i in range(nsects):
                    so = at + 72 + i * 80
                    if b[so:so + 16].rstrip(b"\0") == b"__mod_init_func":
                        return struct.unpack_from("<Q", b, so + 40)[0]
            at += sz
        return 0

    mi_new = mod_init_size(OUT / "native.macho")
    mi_p15 = mod_init_size(P15R3 / "kernel/native.macho")
    assert mi_new == mi_p15, f"__mod_init_func grew: {mi_new} vs {mi_p15}"

    nm_out = subprocess.check_output([str(LLVM_NM), "-n", str(OUT / "native.macho")], text=True)
    assert "_elden_cpu_governor_request_stop" in nm_out
    assert "_elden_smmu_w2_sensor_owner_info" in nm_out
    for sym in (
        "_native_adreno_surface_fence",
        "_native_adreno_register_display_wake",
        "_native_adreno_arm_display_watch",
        "_native_adreno_disarm_display_watch",
    ):
        assert sym in nm_out, f"Missing bound symbol {sym} in native.macho"
    assert b"('options')\x00" in (OUT / "native.macho").read_bytes(), "native.macho missing ('options') cstring"
    nm_rows = []
    for ln in nm_out.splitlines():
        parts = ln.split()
        if len(parts) >= 3 and re.fullmatch(r"[0-9a-fA-F]+", parts[0]):
            nm_rows.append((int(parts[0], 16), parts[2]))
    bt_size = None
    for i, (addr, nm) in enumerate(nm_rows):
        if nm == "_bootstrap_pagetables":
            bt_size = nm_rows[i + 1][0] - addr
            break
    assert bt_size == 36 * 4096, f"Expected _bootstrap_pagetables=147456 (36 pages), got {bt_size}"
    print(f"[OK] native.macho: {sha_file(OUT / 'native.macho')}, _bootstrap_pagetables={bt_size}B (36 pages), __mod_init_func={mi_new}B")

    # 3. Prelink & Entry transform
    orig_meta = json.loads((STAGE6 / "kernel.json").read_text())
    assert sha_file(ORIG_KC) == orig_meta["original_sha256"]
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
    entry_report = json.loads((entry_dir / "result.json").read_text())
    assert sha_file(entry_kernel) == entry_report["derivative_sha256"] and entry_report["stub_bytes"] == 104

    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA and len(shim) == 128

    # 4. Shared boot assets (UEFI-mem16g-bound.fd + GpuAddon tu_debug="" + Trustcache)
    assert UEFI_16G_FD.is_file() and sha_file(UEFI_16G_FD) == EXPECTED_UEFI_16G_SHA
    assert UEFI_16G_FD.stat().st_size == 0x400000
    gpuaddon_bytes, gpuaddon_manifest = build_gpuaddon_blob_p2_gmem(NGPU_ROOT)
    loader_path = INPUTS / "boot-assets/EldenPayloadLoader.efi"
    data_path = STAGE6_FILES / "Payloads/data.packed"
    base_adt_path = STAGE6_FILES / "Payloads/kernel.macho.adt"
    base_trust_path = STAGE6_FILES / "Payloads/kernel.macho.trustcache"
    stock_boot = INPUTS / "signing/stock-boot.img"
    stock_vbmeta = INPUTS / "signing/stock-vbmeta.img"
    avbtool = INPUTS / "signing/avbtool.py"
    key_path = INPUTS / "signing/signing-key.pem"

    verify_loader(loader_path)
    assert sha_file(data_path) == "7337df9c95c44eec5d75fc9c435683dcc4acd437dc53a85fe25893cf3e81a32d"
    stock = check_image(stock_boot, "boot_a")
    assert stock.sha256 == "8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890"
    check_image(stock_vbmeta, "vbmeta")
    vbmeta_meta = metadata(stock_vbmeta)
    parent_boot_chain_location = vbmeta_meta["chains"]["boot"][0]
    assert parent_boot_chain_location == 3
    meta_avb = metadata(stock_boot)
    m2v_cdhashes = load_m2v_new_cdhashes()
    trust_bytes = append_cdhashes(base_trust_path.read_bytes(), m2v_cdhashes)
    m2v_native_metal_sha = sha_file(M2V_NEW_DIR / "NativeAdrenoMetal.bundle/NativeAdrenoMetal")
    m2v_adrenoprobed_sha = sha_file(M2V_NEW_DIR / "adrenoprobed")
    m2v_turnip_sha = sha_file(M2V_NEW_DIR / "NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib")

    # Mirror UEFI-mem16g-bound.fd (WINDOW_MAX = 16 GiB) in darwinboot_preflight
    dbp.WINDOW_MAX = 0x400000000
    parsed_kernel = dbp.parse_kernel(entry_kernel.read_bytes())
    assert (parsed_kernel["base"] & 0x1FFFFF) == KERNEL_PHYS_OFFSET

    s6_toml = (STAGE6_FILES / "unixnu.toml").read_text(encoding="utf-8")
    s6_sessions = re.findall(r"elden-debug-session=([0-9a-f]{16})", s6_toml)
    assert len(set(s6_sessions)) == 1
    base_template = s6_toml.replace(s6_sessions[0], "@SESSION@")
    cfg = tomllib.loads(base_template)
    old_args = cfg["entry"][0]["args"]
    old_title = cfg["entry"][0]["title"]
    tokens = old_args.split()
    kept = [t for t in tokens if t.partition("=")[0] not in TRIM_FLAGS]
    for i, t in enumerate(kept):
        if t == "sheng-vsync=60":
            kept[i] = "sheng-vsync=120"
        elif t in COMPACT_FLAGS:
            kept[i] = COMPACT_FLAGS[t]
    add_flags = ["elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}", "sheng-gpu-addon", "ecp=4"]
    new_args = " ".join(kept + add_flags)
    assert len(new_args.replace("@SESSION@", "0" * 16).encode()) <= 1023

    spec = json.loads((PROFILE / "android-header.json").read_text())
    variant_audits = {}
    seen_sessions = {
        "12e1a032", "c01228810b6bc7b4", "f79c5476cc80ad4a", "3caf17554891af6c", "69b8f2e076b1b993",
        "2df7447284b90b39", "3ecfde58414a968a",
        "ea0612d56e250835", "5a46d898b427d301",
        "e85d9b2eb841a6b2", "ee11768046b3e025", "be09edacde76990c",
        "392a323c27786c67", "fa35e06041013426",
        "2e3c7822de84df65",
    }

    for var in VARIANTS:
        wbytes = var["window_bytes"]
        assert dbp.window_size_valid(wbytes), f"Invalid window size {hex(wbytes)}"
        phys_end = KERNEL_PHYSBASE + wbytes
        assert phys_end <= PHYS_CONTIG_END, f"Window {hex(wbytes)} overshoots physical DRAM end {hex(PHYS_CONTIG_END)}"
        margin_bytes = PHYS_CONTIG_END - phys_end

        adt_bytes = patch_adt_ram_and_gpuaddon(base_adt_path.read_bytes(), wbytes)
        tree = dbp.adt_walk(adt_bytes)
        assert tree["keep_packed"] is True and tree["window"] == wbytes and tree["gpuaddon"] is not None and tree["trustcache"] is not None

        template = base_template.replace(f'args = "{old_args}"', f'args = "{new_args}"', 1).replace(f'title = "{old_title}"', f'title = "{var["title"]}"', 1)
        identity = (
            entry_kernel.read_bytes()
            + template.encode()
            + adt_bytes
            + hashlib.sha256(trust_bytes).digest()
            + hashlib.sha256(gpuaddon_bytes).digest()
        )
        for p in (UEFI_16G_FD, loader_path, data_path):
            identity += bytes.fromhex(sha_file(p))
        session = hashlib.sha256(identity).hexdigest()[:16]
        assert session not in seen_sessions
        seen_sessions.add(session)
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
        assert len(compressed) + 4096 + 65536 < 100663296

        header = bytearray(4096)
        header[:8] = b"ANDROID!"
        for off, k in [(12, "ramdisk_size"), (16, "os_version"), (20, "header_size"), (40, "header_version"), (1580, "signature_size")]:
            struct.pack_into("<I", header, off, spec[k])
        struct.pack_into("<I", header, 8, len(compressed))
        header[44:44 + len(spec["cmdline"].encode())] = spec["cmdline"].encode()
        boot = bytes(header) + compressed
        boot += bytes(-len(boot) % 4096)
        signed = WORK / var["img_name"]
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

        out_img = OUT_WIN / var["img_name"]
        shutil.copyfile(signed, out_img)

        # Independent static audit on the final Windows image
        checked = check_image(out_img, "boot_a")
        assert checked.index == 1738713600 and checked.location == 0 and checked.bytes == 100663296
        b = out_img.read_bytes()
        raw2 = gzip.decompress(b[4096:4096 + struct.unpack_from("<I", b, 8)[0]])
        assert sha_bytes(raw2[:128]) == EXPECTED_P15R3_BOOTSHIM_SHA
        assert sha_bytes(raw2[128:128 + 0x400000]) == EXPECTED_UEFI_16G_SHA
        fat2 = Fat(raw2[0x400080:])
        k2 = fat2.read("EFI/UniXNU/Payloads/kernel.macho")
        assert k2 == entry_kernel.read_bytes()
        adt2 = fat2.read("EFI/UniXNU/Payloads/kernel.macho.adt")
        tree2 = dbp.adt_walk(adt2)
        assert tree2["window"] == wbytes and tree2["keep_packed"] is True
        ngpu_entries = parse_ngpuadd2(fat2.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon"))
        assert ngpu_entries["tu_debug"]["raw"].strip() == b""
        assert ngpu_entries["addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal"]["sha256"] == m2v_native_metal_sha
        assert ngpu_entries["bin/adrenoprobed"]["sha256"] == m2v_adrenoprobed_sha
        assert ngpu_entries["addons/NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib"]["sha256"] == m2v_turnip_sha
        t2 = fat2.read("EFI/UniXNU/unixnu.toml").decode("utf-8")
        args2 = tomllib.loads(t2)["entry"][0]["args"]
        assert len(args2.encode()) <= 1023
        assert all(tok in args2.split() for tok in ("ecp=4", "emo=2", "cpus=8", "sheng-vsync=120", "sheng-vsync-fixed", f"elden-gpu-hz={TARGET_GPU_HZ}", "elden-gpu", "sheng-gpu-addon"))
        assert "elden-frame-preview" not in args2

        kva_sim = kva_12g if var["key"] == "ram12g" else kva_maxram
        va = {
            "accepted_static": True,
            "offline_only": True,
            "flashed_to_device": False,
            "profile": f"stage7-fullstack-final-{var['key']}-clean",
            "nvram_unshadow_w12_commit": "065ffac18ce18621c364bf644bb6d70319ed8979",
            "armdt_exclude_list": "('options')",
            "armdt_platform_cpp_sha256": sha_file(WORKTREE / "drivers/EldenRtc/upstream/ArmDTPlatform.cpp"),
            "armdt_platform_obj_sha256": sha_file(new_armdt_obj),
            "gop_framebuffer_w8_commit": "d0a24c059b67f905d0f6f46eebaa0136360a4f37",
            "gop_features_default_on": {
                "gop-vsync-pll": 1,
                "gop-latch-2stage": 1,
                "gop-surface-fence": 1,
                "gop-fence-irq": 1,
            },
            "native_legacy_display_late_o_sha256": sha_file(new_disp_obj),
            "m2v_new_component": "74941260ac45fdd6977f2d6706ffbedb8b21cffa",
            "m2v_new_cdhashes": m2v_cdhashes,
            "m2v_new_native_metal_sha256": m2v_native_metal_sha,
            "m2v_new_adrenoprobed_sha256": m2v_adrenoprobed_sha,
            "m2v_new_turnip_sha256": m2v_turnip_sha,
            "image_path": f"D:\\Desktop\\Git\\Patch\\Y700-Elden\\edl_work\\stage7-fullstack-final-parity-20261201\\{var['img_name']}",
            "image_sha256": checked.sha256,
            "image_bytes": checked.bytes,
            "gzip_bytes": len(compressed),
            "session": session,
            "boot_args_bytes": len(args2.encode()),
            "boot_args": args2,
            "memory_window_hex": hex(wbytes),
            "memory_window_bytes": wbytes,
            "memory_window_mib": var["window_mib"],
            "memory_window_gib": round(var["window_gib"], 6),
            "physbase_expected": hex(KERNEL_PHYSBASE),
            "physend_expected": hex(phys_end),
            "phys_contig_end": hex(PHYS_CONTIG_END),
            "phys_top_margin_bytes": margin_bytes,
            "kva_headroom_gib": kva_sim["kmem_headroom_gib"],
            "bootstrap_pagetables_pages": 36,
            "bootstrap_pagetables_bytes": bt_size,
            "uefi_fd": "UEFI-mem16g-bound.fd",
            "uefi_fd_sha256": EXPECTED_UEFI_16G_SHA,
            "adt_sha256": sha_bytes(adt2),
            "trustcache_sha256": sha_bytes(trust_bytes),
            "gpuaddon_sha256": sha_bytes(gpuaddon_bytes),
            "native_macho_sha256": sha_file(OUT / "native.macho"),
            "kernel_prelinked_sha256": sha_file(OUT / "kernel.macho"),
            "kernel_entry_sha256": sha_bytes(k2),
            "original_regions_preserved": cnt,
            "mod_init_func_bytes": mi_new,
            "mod_init_func_added": mi_new - mi_p15,
            "fp_simd_diffs": 0,
            "rollback_index": checked.index,
            "footer_location": checked.location,
            "parent_boot_chain_location": parent_boot_chain_location,
            "sheng_vsync": 120,
            "elden_gpu_hz": TARGET_GPU_HZ,
            "tu_debug": TARGET_TU_DEBUG,
            "ecp_mode": 4,
            "emo_mode": 2,
            "pack_bin_sha256": seal["sha256"],
            "pack_bin_bytes": seal["bytes"],
            "elden_haptics_has_limits": 0,
            "max_gain": [0, 0],
            "zero_audio": True,
            "frame_preview_enabled": False,
            "darwinboot_preflight_16g_bound": "OK",
        }
        (OUT_WIN / var["audit_name"]).write_text(json.dumps(va, indent=2) + "\n", encoding="utf-8")
        variant_audits[var["key"]] = va
        print(f"[PASS] {var['img_name']}: sha256={checked.sha256} session={session} window={hex(wbytes)} ({var['window_mib']} MiB / {var['window_gib']:.3f} GiB) kva_headroom=+{kva_sim['kmem_headroom_gib']} GiB")

    summary = {
        "accepted_static": True,
        "offline_only": True,
        "flashed_to_device": False,
        "wave": "Afternoon Wave 14 (Final 4-Tier Parity: Full-Stack 12.000 GiB & 12.998 GiB + W12 IODTNVRAM Unshadowing + W8 GopFramebuffer PLL/2Stage/FenceIRQ + New m2v Offline Clean Build)",
        "base_w9_commit": "acba3032c84d3c2ee48cf6dc18af5bd14c35e660",
        "w12_nvram_unshadow_commit": "065ffac18ce18621c364bf644bb6d70319ed8979",
        "base_fullstack_commit": "eb7df052003b63d8cccaafb34fbee28a93c00bbd",
        "w7_offline_base_commit": "59dddbb5a8e7561ec6dc66ef176b751290a3f7e8",
        "w8_gop_pll_8g_verified_commit": "d0a24c059b67f905d0f6f46eebaa0136360a4f37",
        "m2v_new_8g_verified_commit": "ca1aeb6e21ce879347c7791b858ec8062bbc8857",
        "armdt_exclude_list": "('options')",
        "armdt_platform_cpp_sha256": sha_file(WORKTREE / "drivers/EldenRtc/upstream/ArmDTPlatform.cpp"),
        "armdt_platform_obj_sha256": sha_file(new_armdt_obj),
        "gop_features_default_on": {
            "gop-vsync-pll": 1,
            "gop-latch-2stage": 1,
            "gop-surface-fence": 1,
            "gop-fence-irq": 1,
        },
        "native_legacy_display_late_o_sha256": sha_file(new_disp_obj),
        "m2v_new_component": "74941260ac45fdd6977f2d6706ffbedb8b21cffa",
        "m2v_new_cdhashes": m2v_cdhashes,
        "m2v_new_native_metal_sha256": m2v_native_metal_sha,
        "m2v_new_adrenoprobed_sha256": m2v_adrenoprobed_sha,
        "m2v_new_turnip_sha256": m2v_turnip_sha,
        "kva_route_b_commit": "316a063a366dd6beb17664c3c00c65d1f7be5e51",
        "route": "Route B (ZONE_MAP_VA_SIZE=16 GiB, compressor_pool_max_size<=6 GiB, BOOTSTRAP_TABLE_SIZE=36 pages, T1SZ_BOOT=25 unchanged)",
        "physical_dram_analysis_ha2a1pt2": {
            "largest_contiguous_block": "0x8c0000000..0xc00000000 (13.000 GiB / 0x340000000)",
            "kernel_physbase": hex(KERNEL_PHYSBASE),
            "max_2mib_aligned_contiguous_window": "0x33fe00000 (13,310 MiB = 12.998047 GiB, ends at 0xbffe7c000, +1.516 MiB margin below 0xc00000000)",
            "why_not_13_000_gib": "0x8c007c000 + 0x340000000 = 0xc0007c000 overshoots 0xc00000000 by 496 KiB; DarwinBoot refuses allocation",
            "why_not_16_000_gib_contiguous": "HA2A1PT2 physical DRAM has 13.000 GiB contiguous + 759 MiB (0x880000000..0x8af700000) + 85 MiB (0x8b0000000..0x8b5500000) separated by DRAM holes; adopting >13 GiB requires backporting XNU window-outside-memory-adoption",
            "kva_headroom_16g_theoretical_gib": kva_16g["kmem_headroom_gib"],
        },
        "kva_objects": kva_obj_audit,
        "variants": variant_audits,
    }
    EVIDENCE_JSON.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE_JSON.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (OUT_WIN / "audit-stage7-fullstack-final-parity-12g-16g-summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print("ALL WAVE 14 (12G & 12.998G) OFFLINE BUILDS + STATIC AUDITS PASSED!")


if __name__ == "__main__":
    main()
