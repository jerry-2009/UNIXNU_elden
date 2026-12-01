#!/usr/bin/env python3
"""Build, package, and strictly statically audit Afternoon Wave 16:
8.000 GiB Ultimate Full-Stack (W13 10c6175) + EldenVideo V2 (Iris VPU 3.5 PAS 9 + SMMU + HFI Gen2 SYS_INIT):
  - Local-only vpu35_4v.mbn (NEVER in Git) ELF32 MDT load + PAS 9 + MP_VIDEO_VAR + Apps SMMU 0x1940/0x1947 + HFI Gen2 SYS_INIT + clean shutdown (`ELDEN_VIDEO_V2`)
  - 8.000 GiB RAM (physbase=8c007c000 physsize=200000000)
  - ArmDTPlatform::excludeList() -> "('options')" so IODTPlatformExpert::processTopLevel() does not shadow IODTNVRAM
  - New m2v (7494126) + GopFramebuffer PLL/2-stage/surface-fence/fence-irq + Adreno 830 GMEM 1050 MHz (bw=7) + 120 Hz
  - Full 8-Core SM8750 SCMI Load-Aware DVFS Governor (ecp=4: Silver 960-2745.6 MHz, Prime 1017.6-3072.0 MHz, 40C guard)
  - EldenMotion emo=2 r8 real icm4x6xa accel+gyro + 120x FastRPC + servreg + init2 rc=0 (local-only pack.bin, NEVER in Git)
  - Zero audio, haptics hard-locked ELDEN_HAPTICS_HAS_LIMITS=0 / max_gain=[0,0]
"""
from pathlib import Path
import argparse, gzip, hashlib, importlib.util, json, os, re, shutil, struct, subprocess, sys, zlib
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
from darwinboot_preflight import adt_walk
from fat16_payload import PayloadFat
from firmware_contract import verify_firmware
from icon_cpu_trust import parts as trust_parts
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
M2V_NEW_DIR = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/m2v-new-7494126-20261201")
VPU_FW_PATH = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/vpu35-firmware-20261201/vpu35_4v.mbn")
VPU_FW_EXPECTED_BYTES = 2392776
VPU_FW_EXPECTED_SHA256 = "602adecf46773eed44fe1f0a78d9fb024e5a08e8152d16d9d2fb2df42546dc8c"
WORK = Path("/root/elden-r86-work/stage7-elden-video-v3-h264-8g")
OUT_WIN = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-elden-video-v3-h264-8g-20261201")

PAYLOAD_SECTORS = 163840  # 80 MiB
EXPECTED_P15R3_BOOTSHIM_SHA = "34a99858ec2073071553af5b338bec6cd0a048d895f38828ddcbf8a4a7d42e99"
EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH = "408e2f320f5822063dca9028a53d37e76025938a"

def load_m2v_new_cdhashes():
    t = json.loads((M2V_NEW_DIR / "trust.json").read_text())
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

CACHED_OBJ_SHAS = {
    "pmap": "df4864ccf858764d161f2cd12dea564fd776b61fd50a21f7d9550f36873291c6",
    "arm_vm_init": "483e826233a2d9d1739f525d15df25580c94554fd8833d434d5dce4221ae82ba",
    "start": "312ce69af6b426b375078b814e5b6b106a7b37b245548cff0f60876fba9fa616",
    "kern_exec": "09f97a1126fa4ac8e8fdd9ed18debafb5497eb2724cf1daedd466409ae313e50",
    "EldenDisplayGlue": "ccaa36923fb24d50fba954d42da3fd217dc7142d5ae88edab9dcbe9b5ccfba47",
}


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


def patch_adt_ram8g_and_gpuaddon(adt: bytes) -> bytes:
    needle = b"darwinboot-memory-size" + bytes(32 - len("darwinboot-memory-size")) + struct.pack("<IQ", 8, 0x180000000)
    repl = b"darwinboot-memory-size" + bytes(32 - len("darwinboot-memory-size")) + struct.pack("<IQ", 8, 0x200000000)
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


def check_zero_fp_simd_diff(old_obj: Path, new_obj: Path, label: str):
    vec_re = re.compile(r"^\s*[0-9a-f]+:\s+([0-9a-f]{8}\s+.*\b[qvdshb]\d+(?:\b|\.).*)$", re.M)
    dis_old = subprocess.check_output([str(OBJDUMP), "-d", str(old_obj)], text=True)
    dis_new = subprocess.check_output([str(OBJDUMP), "-d", str(new_obj)], text=True)
    assert vec_re.findall(dis_old) == vec_re.findall(dis_new), f"Unexpected FP/SIMD diff in {label}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=("preview", "clean"), default="clean")
    cli = ap.parse_args()
    is_preview = cli.mode == "preview"
    OUT = WORK / "kernel"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    img_name = "boot-signed-elden-video-v3-h264-8g.img" if is_preview else "boot-signed-elden-video-v3-h264-8g-clean.img"
    audit_name = "audit-stage7-elden-video-v3-h264-8g.json" if is_preview else "audit-stage7-elden-video-v3-h264-8g-clean.json"

    # 0. Reuse verified 8 GiB XNU bootstrap objects
    mem_dir = WORK / "mem8g"
    mem_dir.mkdir(parents=True)
    mem_objs = {}
    for idx, name in ((266, "pmap"), (293, "arm_vm_init"), (304, "start")):
        old_obj = BASE_XNU / "build/objects" / f"{idx}-attempt1.o"
        out_obj = mem_dir / f"{name}.o"
        cached = PREV_WORK / "mem8g" / f"{name}.o"
        assert cached.is_file() and sha_file(cached) == CACHED_OBJ_SHAS[name]
        shutil.copyfile(cached, out_obj)
        mem_objs[idx] = (old_obj, out_obj)
        print(f"[OK] mem8g {name}.o: {sha_file(out_obj)}")

    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    defs = lambda x: {k for k, v in x.items() if v[0] & 0xe}
    imps = lambda x: {k for k, v in x.items() if not (v[0] & 0xe)}

    # 1a. Build CpuPerfSurvey.o (ecp=4 full 8-core SCMI DVFS)
    cpu_dir = OUT / "cpupower"
    cpu_dir.mkdir()
    (cpu_dir / "EldenCpuFreqPolicy.h").write_bytes(GovernorSource.policy())
    for fname, ext_path in [
        ("CpuLoad.h", WORKTREE / "drivers/EldenCpuPower/CpuLoad.h"),
        ("PdObservation.h", WORKTREE / "drivers/EldenPmicGlink/PdObservation.h"),
        ("GovernorControl.h", WORKTREE / "drivers/EldenCpuPower/GovernorControl.h"),
    ]:
        shutil.copyfile(ext_path, cpu_dir / fname)
    cpu_cpp = cpu_dir / "CpuPerfSurvey.cpp"
    cpu_text = Full8CoreSource.source().decode("utf-8")
    video_hook_anchor = 'extern "C" void elden_cpu_perf_survey_start(void){'
    assert cpu_text.count(video_hook_anchor) == 1, "CpuPerfSurvey start anchor missing"
    cpu_text = cpu_text.replace(
        video_hook_anchor,
        'extern "C" void elden_video_v2_start(void) __attribute__((weak_import));\n'
        + video_hook_anchor + '\n    if(elden_video_v2_start)elden_video_v2_start();',
        1,
    )
    cpu_cpp.write_text(cpu_text, encoding="utf-8")

    cpu_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/CpuPerfSurvey.cpp"))
    ccmd = list(res[str(cpu_idx)]["command"])
    cov = json.loads(Path(ccmd[ccmd.index("-ivfsoverlay") + 1]).read_text())
    cov["fallthrough"] = True
    cpu_ov_p = cpu_dir / "CpuPerfSurvey.overlay.json"
    cpu_ov_p.write_text(json.dumps(cov))
    old_csrc = next(x for x in ccmd if x.endswith("/CpuPerfSurvey.cpp"))
    ccmd[ccmd.index(old_csrc)] = str(cpu_cpp)
    ccmd[ccmd.index("-ivfsoverlay") + 1] = str(cpu_ov_p)
    new_cpu_obj = OUT / "CpuPerfSurvey.o"
    ccmd[ccmd.index("-o") + 1] = str(new_cpu_obj)
    ins_c = ccmd.index("-cc1") + 1
    ccmd = ccmd[:ins_c] + ["-I", str(cpu_dir), "-I", str(WORKTREE / "profiles/v91/sources/power")] + ccmd[ins_c:]
    ccmd += ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    cpu_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/native/build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT")
    if not cpu_cwd.exists():
        cpu_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/units/working/EldenDisplayGlue")
    run(ccmd, "cpu-perf-compile", OUT, cpu_cwd)
    cpu_log = (OUT / "cpu-perf-compile.log").read_text(errors="replace")
    our_warns = [ln for ln in cpu_log.splitlines() if "warning:" in ln and ("CpuPerfSurvey" in ln or "cpupower/" in ln or "EldenCpuPower" in ln)]
    assert not our_warns, "Warnings in our CPU governor code:\n" + "\n".join(our_warns)
    verify_scalar_no_init(new_cpu_obj, OUT, "CpuPerfSurvey")
    cpu_syms = global_symbols(new_cpu_obj)
    assert "_elden_cpu_perf_survey_start" in defs(cpu_syms)
    assert "_elden_cpu_governor_request_stop" in defs(cpu_syms)
    print(f"[OK] CpuPerfSurvey.o: {sha_file(new_cpu_obj)}")

    # 1a-video. Generate local-only EldenVideoFirmwareSeed.h (NEVER in Git) and compile EldenVideoV2.cpp
    assert VPU_FW_PATH.is_file(), f"Missing local firmware {VPU_FW_PATH}"
    vpu_fw_raw = VPU_FW_PATH.read_bytes()
    assert len(vpu_fw_raw) == VPU_FW_EXPECTED_BYTES and sha_bytes(vpu_fw_raw) == VPU_FW_EXPECTED_SHA256, "vpu35_4v.mbn mismatch"
    vpu_fw_zlib = zlib.compress(vpu_fw_raw, 9)
    assert zlib.decompress(vpu_fw_zlib) == vpu_fw_raw
    vpu_gen = OUT / "video_gen"
    vpu_gen.mkdir()
    (vpu_gen / "EldenVideoFirmwareSeed.h").write_text(
        "#pragma once\n"
        f"#define ELDEN_VIDEO_FW_RAW_BYTES {len(vpu_fw_raw)}u\n"
        f"static const unsigned char elden_video_fw_sha256[32] = {fmt_hex_array(VPU_FW_EXPECTED_SHA256)};\n"
        "static const unsigned char elden_video_fw_seed_zlib[] = {\n"
        + ",".join(str(b) for b in vpu_fw_zlib) + "\n};\n",
        encoding="utf-8",
    )
    print(f"[OK] local vpu35_4v.mbn verified: {len(vpu_fw_raw)}B sha256={VPU_FW_EXPECTED_SHA256} (zlib={len(vpu_fw_zlib)}B)")

    video_dir = WORKTREE / "drivers/EldenVideo"
    video_cpp = video_dir / "EldenVideoV2.cpp"
    assert video_cpp.is_file(), f"Missing {video_cpp}"
    vcmd = list(res[str(cpu_idx)]["command"])
    vov = json.loads(Path(vcmd[vcmd.index("-ivfsoverlay") + 1]).read_text())
    vov["fallthrough"] = True
    video_ov_p = OUT / "EldenVideoV2.overlay.json"
    video_ov_p.write_text(json.dumps(vov))
    old_vsrc = next(x for x in vcmd if x.endswith("/CpuPerfSurvey.cpp"))
    vcmd[vcmd.index(old_vsrc)] = str(video_cpp)
    vcmd[vcmd.index("-ivfsoverlay") + 1] = str(video_ov_p)
    new_video_obj = OUT / "EldenVideoV2.o"
    vcmd[vcmd.index("-o") + 1] = str(new_video_obj)
    ins_v = vcmd.index("-cc1") + 1
    vcmd = vcmd[:ins_v] + ["-D", "ELDEN_VIDEO_FW_SEED=1", "-I", str(vpu_gen), "-I", str(video_dir), "-idirafter", "/root/xnu-tree/libkern"] + vcmd[ins_v:]
    vcmd += ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    run(vcmd, "video-v2-compile", OUT, cpu_cwd)
    video_log = (OUT / "video-v2-compile.log").read_text(errors="replace")
    video_warns = [ln for ln in video_log.splitlines() if "warning:" in ln and ("EldenVideo" in ln or "VideoV2" in ln or "VideoMdt" in ln or "VideoSurvey" in ln or "VideoHw" in ln)]
    assert not video_warns, "Warnings in EldenVideo V2:\n" + "\n".join(video_warns)
    verify_scalar_no_init(new_video_obj, OUT, "EldenVideoV2")
    video_syms = global_symbols(new_video_obj)
    assert "_elden_video_v2_start" in defs(video_syms)
    assert "_elden_video_v2_stop_for_reboot" in defs(video_syms)
    print(f"[OK] EldenVideoV2.o: {sha_file(new_video_obj)}")

    # 1a-nvram. Rebuild ArmDTPlatform.o with excludeList() -> "('options')"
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
    run(acmd, "armdt-compile", OUT, cpu_cwd)
    old_armdt_obj = Path("/root/elden-r86-work/stage5-w1-chain/r7/kernel/platform/ArmDTPlatform.o")
    assert sections(new_armdt_obj).get("__DATA/__mod_init_func") == sections(old_armdt_obj).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_armdt_obj, new_armdt_obj, "ArmDTPlatform")
    assert b"('options')\x00" in new_armdt_obj.read_bytes(), "ArmDTPlatform.o missing ('options') cstring"
    print(f"[OK] ArmDTPlatform.o: {sha_file(new_armdt_obj)} (excludeList -> \"('options')\")")

    # 1b. Rebuild ShengUfs.o with elden_cpu_governor_request_stop() hook before radio/GPU/UFS shutdown
    base_sdam = (PREV_WORK / "kernel/EldenSdamRecovery.inc").read_text(encoding="utf-8")
    assert "eldenShutdownPersistentData()" in base_sdam and "elden_gpu_quiesce_for_reboot" in base_sdam
    decl_anchor = 'extern "C" int elden_wcn_request_stop(void) __attribute__((weak_import));'
    stop_anchor = "static void eldenRecoveryShutdown(void){\n  __atomic_store_n(&gEldenRpcHoldLogs,0,__ATOMIC_RELEASE);"
    assert base_sdam.count(decl_anchor) == 1 and base_sdam.count(stop_anchor) == 1
    new_sdam_text = base_sdam.replace(
        decl_anchor,
        'extern "C" int elden_video_v2_stop_for_reboot(void) __attribute__((weak_import));\n'
        'extern "C" int elden_cpu_governor_request_stop(void) __attribute__((weak_import));\n' + decl_anchor,
        1,
    ).replace(
        stop_anchor,
        stop_anchor + '''
  if(elden_video_v2_stop_for_reboot){
    int vrc=elden_video_v2_stop_for_reboot();
    char vline[128];snprintf(vline,sizeof(vline),"\\nELDEN_VIDEO_V2 RPC stop=%d\\n",vrc);eldenSdamLog(vline);
  }
  if(elden_cpu_governor_request_stop){
    int stopped=elden_cpu_governor_request_stop();
    eldenSdamLog(stopped?"\\nELDEN_CPU_GOV RPC stop=1; original levels confirmed or no writes\\n":
        "\\nELDEN_CPU_GOV RPC stop=0; restore/owner unconfirmed, continuing reset\\n");
  }''',
        1,
    )
    new_sdam = OUT / "EldenSdamRecovery.inc"
    new_sdam.write_text(new_sdam_text, encoding="utf-8")

    ufs_ov = json.loads((STAGE6 / "ShengUfs.overlay.json").read_text())
    ufs_replaced = []
    def patch_ufs_ov(nodes):
        for n in nodes:
            if n.get("type") == "file" and n.get("name", "").endswith("/EldenSdamRecovery.inc"):
                n["external-contents"] = str(new_sdam)
                ufs_replaced.append(n["name"])
            if "contents" in n:
                patch_ufs_ov(n["contents"])
    patch_ufs_ov(ufs_ov["roots"])
    assert ufs_replaced
    ufs_ov_p = OUT / "ShengUfs.overlay.json"
    ufs_ov_p.write_text(json.dumps(ufs_ov))

    ufs_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/NativeUfs.cpp"))
    ucmd = list(res[str(ufs_idx)]["command"])
    ucmd[ucmd.index("-ivfsoverlay") + 1] = str(ufs_ov_p)
    new_ufs = OUT / "ShengUfs.o"
    ucmd[ucmd.index("-o") + 1] = str(new_ufs)
    ins_u = ucmd.index("-cc1") + 1
    ucmd = ucmd[:ins_u] + [
        "-D", "ELDEN_DATA_STORE=1",
        "-I", str(STAGE6),
        "-I", str(REPO / "scripts/driver-patches"),
        "-I", str(REPO / "drivers"),
        "-I", str(REPO / "package"),
    ] + ucmd[ins_u:]
    ufs_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/units/working/ShengUfs")
    if not ufs_cwd.exists():
        ufs_cwd = OUT
    run(ucmd, "shengufs-compile", OUT, ufs_cwd)
    old_ufs = PREV_WORK / "kernel/ShengUfs.o"
    assert defs(global_symbols(new_ufs)) == defs(global_symbols(old_ufs))
    assert imps(global_symbols(new_ufs)) - imps(global_symbols(old_ufs)) == {"_elden_cpu_governor_request_stop", "_elden_video_v2_stop_for_reboot"}
    assert sections(new_ufs).get("__DATA/__mod_init_func") == sections(old_ufs).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_ufs, new_ufs, "ShengUfs")
    print(f"[OK] ShengUfs.o: {sha_file(new_ufs)}")

    # 1c. Reuse verified kern_exec.o and EldenDisplayGlue.o (120 Hz)
    old_ke_obj = S35_OBJS / "kern_exec.o"
    new_ke_obj = OUT / "kern_exec.o"
    cached_ke = PREV_WORK / "kernel/kern_exec.o"
    assert cached_ke.is_file() and sha_file(cached_ke) == CACHED_OBJ_SHAS["kern_exec"]
    shutil.copyfile(cached_ke, new_ke_obj)

    new_glue_obj = OUT / "EldenDisplayGlue.o"
    cached_glue = PREV_120_WORK / "kernel/EldenDisplayGlue.o"
    assert cached_glue.is_file() and sha_file(cached_glue) == CACHED_OBJ_SHAS["EldenDisplayGlue"]
    shutil.copyfile(cached_glue, new_glue_obj)

    # 1c2. Incrementally compile NativeLegacyDisplay.cpp (gop-vsync-pll=1 + gop-latch-2stage=1 + gop-surface-fence=1 + gop-fence-irq=1)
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
    disp_syms = global_symbols(new_disp_obj)
    assert "_native_adreno_surface_fence" in imps(disp_syms)
    assert "_native_adreno_register_display_wake" in imps(disp_syms)
    assert "_native_adreno_arm_display_watch" in imps(disp_syms)
    assert "_native_adreno_disarm_display_watch" in imps(disp_syms)
    print(f"[OK] NativeLegacyDisplay.late.o: {sha_file(new_disp_obj)}")

    # 1d. Build EldenMotion emo=2 r8 (SMMU + ADSP/QRTR + GLINK + libEldenMotion.a) with local-only pack.bin
    resource = run([LLVM_BIN / "clang", "-print-resource-dir"], "clang-resource", OUT).strip()
    fs_inc = OUT / "freestanding_inc"
    fs_inc.mkdir()
    (fs_inc / "string.h").write_text(
        "#pragma once\n#include <stddef.h>\n"
        "void *memcpy(void *, const void *, size_t);\n"
        "void *memmove(void *, const void *, size_t);\n"
        "void *memset(void *, int, size_t);\n"
        "int memcmp(const void *, const void *, size_t);\n"
        "size_t strlen(const char *);\n"
        "int strcmp(const char *, const char *);\n"
    )
    cbase = [
        LLVM_BIN / "clang", "-target", "arm64-apple-ios17.0", "-std=c11", "-O2",
        "-ffreestanding", "-fno-builtin", "-fno-stack-protector", "-mgeneral-regs-only",
        "-nostdinc", "-isystem", Path(resource) / "include", "-isystem", fs_inc,
        "-Wall", "-Wextra", "-Werror", "-c",
    ]

    def compile_c(src: Path, obj: Path, includes, label: str, extra_defines=None):
        cmd = list(cbase)
        for d in (extra_defines or []):
            cmd += ["-D" + d]
        for inc in includes:
            cmd += ["-I", str(inc)]
        cmd += [src, "-o", obj]
        run(cmd, label + "-compile", OUT)
        verify_scalar_no_init(obj, OUT, label)
        return obj

    smmu_dir = WORKTREE / "drivers/EldenSmmu"
    motion_dir = WORKTREE / "drivers/EldenMotion"
    wifi_dir = WORKTREE / "drivers/EldenWifi"
    cam_dir = WORKTREE / "drivers/EldenCamera"
    pmic_dir = WORKTREE / "drivers/EldenPmicGlink"
    gen = OUT / "gen"
    gen.mkdir()

    # Verify local-only pack.bin against pack-seal.json and pack.bin.zlib (NEVER committed to Git)
    seal = json.loads(PACK_SEAL.read_text())
    pack_raw = PACK_BIN.read_bytes()
    assert len(pack_raw) == seal["bytes"] and sha_bytes(pack_raw) == seal["sha256"], "pack.bin mismatch vs pack-seal.json"
    zbytes = PACK_ZLIB.read_bytes()
    assert zlib.decompress(zbytes) == pack_raw, "pack.bin.zlib does not decompress to pack.bin"
    (gen / "EldenSensorPackSeed.h").write_text(
        '#pragma once\n#include "NativePack.h"\n'
        f'#define ELDEN_PACK_RAW_BYTES {seal["bytes"]}u\n'
        "static const unsigned char elden_sensor_pack_seed_zlib[]={\n"
        + ",".join(str(b) for b in zbytes) + "\n};\n"
        "static const EldenSensorPackSeal elden_sensor_pack_seal={\n"
        f'  {seal["version"]}u, {seal["bytes"]}ULL,\n'
        f'  {fmt_hex_array(seal["sha256"])},\n'
        f'  {fmt_hex_array(seal["namespace_sha256"])},\n'
        "  {\n"
        f'    {fmt_hex_array(seal["device_sha256"])},\n'
        f'    {fmt_hex_array(seal["build_sha256"])},\n'
        f'    {fmt_hex_array(seal["adsp_sha256"])},\n'
        f'    {fmt_hex_array(seal["adsp_dtb_sha256"])},\n'
        f'    {fmt_hex_array(seal["registry_sha256"])}\n'
        "  }\n};\n"
    )
    print(f"[OK] local pack.bin verified: {len(pack_raw)}B sha256={seal['sha256']} (zlib={len(zbytes)}B)")

    smmu_inc = [gen, smmu_dir, smmu_dir / "upstream", motion_dir, wifi_dir, cam_dir, WORKTREE / "package", WORKTREE / "soc/sm8750/include"]
    smmu_objs = []
    for name, src in [
        ("BootRoute", smmu_dir / "BootRoute.c"),
        ("Select", smmu_dir / "Select.c"),
        ("Domain", smmu_dir / "Domain.c"),
        ("DmaTables", smmu_dir / "DmaTables.c"),
        ("Shared", smmu_dir / "Shared.c"),
        ("Peripheral", smmu_dir / "Peripheral.c"),
        ("DmaArena", wifi_dir / "DmaArena.c"),
        ("Smmu4K", smmu_dir / "upstream/EldenWifiSmmu4K.c"),
        ("Smmu4KAudit", smmu_dir / "upstream/EldenWifiSmmu4KAudit.c"),
        ("Smmu4KContext", smmu_dir / "upstream/EldenWifiSmmu4KContext.c"),
        ("Smmu4KProgram", smmu_dir / "upstream/EldenWifiSmmu4KProgram.c"),
        ("Smmu4KTableMemory", smmu_dir / "upstream/EldenWifiSmmu4KTableMemory.c"),
    ]:
        smmu_objs.append(compile_c(src, OUT / ("smmu_" + name + ".o"), smmu_inc, "smmu-" + name, extra_defines=["ELDEN_SMMU_WITH_CAMERA=1"]))

    prefault_mod = load_mod(smmu_dir / "PrefaultSource.py", "prefault_source")
    (gen / "DmaMemory.cpp").write_bytes(prefault_mod.source())
    dmamem_o = OUT / "smmu_DmaMemory.o"
    compile_cxx_cc1(MOTION_BASE_NATIVE, "/NativeHidInput.cpp", gen / "DmaMemory.cpp", dmamem_o, [smmu_dir, smmu_dir / "upstream"], OUT, "smmu-DmaMemory")
    verify_scalar_no_init(dmamem_o, OUT, "smmu-DmaMemory")
    smmu_objs.append(dmamem_o)

    shnat_o = OUT / "smmu_SharedNative.o"
    compile_cxx_cc1(MOTION_BASE_NATIVE, "/NativeHidInput.cpp", smmu_dir / "SharedNative.cpp", shnat_o, [smmu_dir, smmu_dir / "upstream"], OUT, "smmu-SharedNative")
    verify_scalar_no_init(shnat_o, OUT, "smmu-SharedNative")
    smmu_objs.append(shnat_o)

    dmanat_mod = load_mod(smmu_dir / "DmaNativeSource.py", "dma_native_source")
    (gen / "EldenWifiDmaArena.h").write_bytes((wifi_dir / "DmaArena.h").read_bytes())
    (gen / "Native.cpp").write_bytes(dmanat_mod.source())
    native_o = OUT / "smmu_Native.o"
    compile_cxx_cc1(MOTION_BASE_NATIVE, "/NativeHidInput.cpp", gen / "Native.cpp", native_o,
                    smmu_inc, OUT, "smmu-Native", extra_defines=["ELDEN_SMMU_WITH_CAMERA=1"])
    verify_scalar_no_init(native_o, OUT, "smmu-Native")
    smmu_objs.append(native_o)
    print(f"[OK] SMMU objs: {len(smmu_objs)}")

    mot_gen = gen / "motion"
    mot_gen.mkdir()
    core_src, core_hdr, _ = load_mod(motion_dir / "Source.py", "mot_core").derive()
    (mot_gen / "SscPrivate.h").write_text(core_hdr, encoding="utf-8")
    (mot_gen / "Core.c").write_text(core_src, encoding="utf-8")
    (mot_gen / "MotionDescriptors.inc").write_bytes(load_mod(motion_dir / "HidSource.py", "mot_hid").descriptors())
    rpc_data, _ = load_mod(motion_dir / "RpcSource.py", "mot_rpc").derive()
    for fname, content in rpc_data.items():
        (mot_gen / fname).write_text(content, encoding="utf-8")
    ssc_data, _ = load_mod(motion_dir / "SscSource.py", "mot_ssc").derive()
    for fname, content in ssc_data.items():
        (mot_gen / fname).write_text(content, encoding="utf-8")
    adsp_gen = gen / "adsp"
    adsp_gen.mkdir()
    adsp_data, _ = load_mod(motion_dir / "AdspChannelSource.py", "mot_adsp").derive()
    for fname, content in adsp_data.items():
        (adsp_gen / fname).write_text(content, encoding="utf-8")
    qrtr_gen = gen / "qrtr"
    qrtr_gen.mkdir()
    qrtr_data, _ = load_mod(motion_dir / "QrtrSource.py", "mot_qrtr").derive()
    for fname, content in qrtr_data.items():
        (qrtr_gen / fname).write_text(content, encoding="utf-8")

    adsp_inc = [adsp_gen, qrtr_gen, motion_dir, pmic_dir, WORKTREE / "soc/sm8750/include"]
    adsp_objs = [
        compile_c(qrtr_gen / "QcomQrtr.c", OUT / "QcomQrtr.o", adsp_inc, "qrtr-QcomQrtr"),
        compile_c(qrtr_gen / "ShengQrtr.c", OUT / "ShengQrtr.o", adsp_inc, "qrtr-ShengQrtr"),
    ]
    glink_o = compile_c(adsp_gen / "QcomGlink.c", OUT / "QcomGlink.o", adsp_inc, "adsp-QcomGlink")
    adsp_probe_o = OUT / "AdspProbe.o"
    compile_cxx_cc1(MOTION_BASE_NATIVE, "/AdspProbe.cpp", adsp_gen / "AdspProbe.cpp", adsp_probe_o, adsp_inc, OUT, "adsp-AdspProbe")
    verify_scalar_no_init(adsp_probe_o, OUT, "adsp-AdspProbe")
    adsp_objs.append(adsp_probe_o)

    motion_inc = [gen, mot_gen, motion_dir, qrtr_gen, pmic_dir, smmu_dir, smmu_dir / "upstream"]
    bsd_after = [Path("/root/xnu-tree/bsd"), Path("/root/xnu-tree/libkern")]
    motion_objs = []
    for name, src in [
        ("Core", mot_gen / "Core.c"),
        ("RpcCore", mot_gen / "RpcCore.c"),
        ("RpcPack", mot_gen / "RpcPack.c"),
        ("SscWire", mot_gen / "SscWire.c"),
        ("SscPb", mot_gen / "SscPb.c"),
        ("Hid", motion_dir / "Hid.c"),
        ("Orientation", motion_dir / "Orientation.c"),
        ("QrtrPorts", motion_dir / "QrtrPorts.c"),
        ("QrtrTransport", motion_dir / "QrtrTransport.c"),
        ("SensorRpc", motion_dir / "SensorRpc.c"),
        ("PackBinding", motion_dir / "PackBinding.c"),
        ("MemoryBinding", motion_dir / "MemoryBinding.c"),
        ("Ssc", motion_dir / "Ssc.c"),
        ("SscCodec", motion_dir / "SscCodec.c"),
    ]:
        motion_objs.append(compile_c(src, OUT / ("mot_" + name + ".o"), motion_inc, "mot-" + name))

    for name, src, job_suf, defs_extra in [
        ("NativeMemory", motion_dir / "NativeMemory.cpp", "/NativeHidInput.cpp", None),
        ("NativePack", motion_dir / "NativePack.cpp", "/NativeUfs.cpp", None),
        ("AdspEndpoint", motion_dir / "AdspEndpoint.cpp", "/NativeHidInput.cpp", None),
        ("NativeSsc", motion_dir / "NativeSsc.cpp", "/NativeHidInput.cpp", None),
        ("SensorRuntimeNative", motion_dir / "SensorRuntimeNative.cpp", "/NativeHidInput.cpp", None),
        ("W2MotionProbe", motion_dir / "W2MotionProbe.cpp", "/NativeUfs.cpp", ["ELDEN_MOTION_PACK_SEED=1", "ELDEN_ADSP_REAL_EPOCH=1"]),
    ]:
        o = OUT / ("mot_" + name + ".o")
        after = bsd_after if job_suf == "/NativeUfs.cpp" else None
        compile_cxx_cc1(MOTION_BASE_NATIVE, job_suf, src, o, motion_inc, OUT, "mot-" + name, extra_defines=defs_extra, after_includes=after)
        verify_scalar_no_init(o, OUT, "mot-" + name)
        motion_objs.append(o)

    motion_ar = OUT / "libEldenMotion.a"
    run([LLVM_AR, "--format=darwin", "rcs", motion_ar, *motion_objs], "motion-ar", OUT)
    print(f"[OK] libEldenMotion.a: {sha_file(motion_ar)} ({len(motion_objs)} objs)")

    # 2. Link combined native.macho (8G + GPU + 120Hz + ecp=4 CPU + emo=2 r8 Motion)
    p15r3_gpu_ar = P15R3 / "kernel/libEldenGpu.a"
    fl_repl = {str(old_ke_obj): str(new_ke_obj)}
    for _, (old_obj, out_obj) in mem_objs.items():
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
    assert all(v == 1 for v in fl_hits.values())
    new_fl = OUT / "link.filelist"
    new_fl.write_text("\n".join(new_fl_lines) + "\n")

    lcmd = json.loads((STAGE6 / "link-command.json").read_text())
    lcmd[lcmd.index(str(S35_FL))] = str(new_fl)

    def replace_ar(suffix, repl, label):
        args_l = [s for s in lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/" + suffix)]
        assert len(args_l) == 1
        old = Path(args_l[0].split(",", 2)[2])
        names = [n for n in subprocess.check_output([str(LLVM_AR), "t", str(old)], text=True).splitlines() if not n.startswith("__.SYMDEF")]
        assert set(repl) <= set(names)
        d = OUT / label
        d.mkdir(exist_ok=True)
        for n in names:
            data = repl[n].read_bytes() if n in repl else subprocess.check_output([str(LLVM_AR), "p", str(old), n])
            (d / n).write_bytes(data)
        ar = d / suffix
        if ar.exists():
            ar.unlink()
        run([LLVM_AR, "--format=darwin", "rcs", ar, *names], label + "-ar", OUT, d)
        lcmd[lcmd.index(args_l[0])] = "-Wl,-force_load," + str(ar)

    def replace_ar_multi(suffix, drop_name, extra_objs, label):
        args_l = [s for s in lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/" + suffix)]
        if len(args_l) != 1:
            raise RuntimeError(f"Expected unique archive {suffix}, got {args_l}")
        old = Path(args_l[0].split(",", 2)[2])
        d = OUT / label
        d.mkdir(exist_ok=True)
        run([LLVM_AR, "x", str(old)], label + "-extract", OUT, d)
        for dn in (drop_name if isinstance(drop_name, (list, tuple)) else [drop_name]):
            if dn:
                (d / dn).unlink(missing_ok=True)
        for o in extra_objs:
            shutil.copy2(o, d / o.name)
        members = sorted(p.name for p in d.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
        ar = d / suffix
        run([LLVM_AR, "--format=darwin", "rcs", ar, *members], label + "-ar", OUT, d)
        lcmd[lcmd.index(args_l[0])] = "-Wl,-force_load," + str(ar)

    replace_ar("libArmDTPlatform.a", {"ArmDTPlatform.o": new_armdt_obj}, "platform")
    replace_ar_multi("libEldenPmicClient.a", "CpuPerfSurvey.o", [new_cpu_obj, new_video_obj], "pmic")
    replace_ar("libShengUfs.a", {"ShengUfs.o": new_ufs}, "ufs")
    old_disp_ar = Path([s for s in lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a")][0].split(",", 2)[2])
    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert sections(new_disp_obj).get("__DATA/__mod_init_func") == sections(old_disp_obj).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay")
    replace_ar("libNativeLegacyDisplay.late.a", {"EldenDisplayGlue.o": new_glue_obj, "NativeLegacyDisplay.late.o": new_disp_obj}, "display")
    replace_ar_multi("libEldenPcie.a", "SmmuNativeBinding.o", smmu_objs, "pcie")
    replace_ar_multi("libEldenAdspRuntime.a", ["AdspProbe.o", "QcomQrtr.o", "ShengQrtr.o"], adsp_objs, "adsp")
    replace_ar_multi("libEldenPmicTransport.a", "QcomGlink.o", [glink_o], "pmic-transport")
    mot_args = [s for s in lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenMotion.a")]
    assert len(mot_args) == 1
    lcmd[lcmd.index(mot_args[0])] = "-Wl,-force_load," + str(motion_ar)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    lcmd += ["-Wl,-force_load," + str(p15r3_gpu_ar)]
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
    assert "_elden_video_v2_start" in nm_out and "_elden_video_v2_stop_for_reboot" in nm_out
    assert "_elden_smmu_w2_sensor_owner_info" in nm_out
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
    assert bt_size == 24 * 4096
    print(f"[OK] native.macho: {sha_file(OUT / 'native.macho')}, _bootstrap_pagetables={bt_size}B, __mod_init_func={mi_new}B")

    # 3. Prelink & Entry transform
    orig_meta = json.loads((STAGE6 / "kernel.json").read_text())
    assert sha_file(ORIG_KC) == orig_meta["original_sha256"]
    plan = json.loads((REPO / "profiles/v91/image-build/plan.json").read_text())["prelink"]
    pre = [sys.executable, PRELINK_TOOL / "emit_prelink.py", "--kernel", OUT / "native.macho", "--prelinked", ORIG_KC, "--slide=" + str(orig_meta["slide"]), "--output", OUT / "kernel.macho"]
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

    # 4. GpuAddon (tu_debug=""), 8 GiB ADT, Trustcache, unixnu.toml with ecp=4 + emo=2
    gpuaddon_bytes, _ = build_gpuaddon_blob_p2_gmem(NGPU_ROOT)
    fd_path = INPUTS / "boot-assets/UEFI.fd"
    loader_path = INPUTS / "boot-assets/EldenPayloadLoader.efi"
    data_path = STAGE6_FILES / "Payloads/data.packed"
    base_adt_path = STAGE6_FILES / "Payloads/kernel.macho.adt"
    base_trust_path = STAGE6_FILES / "Payloads/kernel.macho.trustcache"
    stock_boot = INPUTS / "signing/stock-boot.img"
    stock_vbmeta = INPUTS / "signing/stock-vbmeta.img"
    avbtool = INPUTS / "signing/avbtool.py"
    key_path = INPUTS / "signing/signing-key.pem"

    verify_firmware(fd_path)
    verify_loader(loader_path)
    assert sha_file(data_path) == "7337df9c95c44eec5d75fc9c435683dcc4acd437dc53a85fe25893cf3e81a32d"
    stock = check_image(stock_boot, "boot_a")
    assert stock.sha256 == "8b8e72dad85a65d3bf6fc2c6b2a88064d0487e4696ae578e9fd4c46a33565890"
    vbmeta_checked = check_image(stock_vbmeta, "vbmeta")
    vbmeta_meta = metadata(stock_vbmeta)
    parent_boot_chain_location = vbmeta_meta["chains"]["boot"][0]
    assert parent_boot_chain_location == 3, f"Unexpected parent_boot_chain_location={parent_boot_chain_location}"

    adt_bytes = patch_adt_ram8g_and_gpuaddon(base_adt_path.read_bytes())
    tree = adt_walk(adt_bytes)
    assert tree["keep_packed"] is True and tree["window"] == 0x200000000 and tree["gpuaddon"] is not None
    m2v_cdhashes = load_m2v_new_cdhashes()
    trust_bytes = append_cdhashes(base_trust_path.read_bytes(), m2v_cdhashes)

    pf_dir = WORK / "preflight"
    pf_dir.mkdir()
    (pf_dir / "kernel.macho").write_bytes(entry_kernel.read_bytes())
    (pf_dir / "kernel.macho.adt").write_bytes(adt_bytes)
    (pf_dir / "kernel.macho.trustcache").write_bytes(trust_bytes)
    (pf_dir / "kernel.macho.gpuaddon").write_bytes(gpuaddon_bytes)
    pf_out = run([
        sys.executable, str(WORKTREE / "scripts/darwinboot_preflight.py"),
        "--kernel", str(pf_dir / "kernel.macho"),
        "--adt", str(pf_dir / "kernel.macho.adt"),
    ], "darwinboot-preflight", OUT, WORK)
    assert "darwinboot preflight: OK" in pf_out

    s6_toml = (STAGE6_FILES / "unixnu.toml").read_text(encoding="utf-8")
    s6_sessions = re.findall(r"elden-debug-session=([0-9a-f]{16})", s6_toml)
    assert len(set(s6_sessions)) == 1
    template = s6_toml.replace(s6_sessions[0], "@SESSION@")
    cfg = tomllib.loads(template)
    old_args = cfg["entry"][0]["args"]
    tokens = old_args.split()
    trim_set = set(TRIM_FLAGS) | ({"elden-battery-current"} if is_preview else set())
    kept = [t for t in tokens if t.partition("=")[0] not in trim_set]
    for i, t in enumerate(kept):
        if t == "sheng-vsync=60":
            kept[i] = "sheng-vsync=120"
        elif t in COMPACT_FLAGS:
            kept[i] = COMPACT_FLAGS[t]
    add_flags = ["elden-gpu", f"elden-gpu-hz={TARGET_GPU_HZ}", "sheng-gpu-addon", "ecp=4"] + (["elden-frame-preview"] if is_preview else [])
    new_args = " ".join(kept + add_flags)
    new_len = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert new_len <= 1023, f"boot-args too long: {new_len}"
    assert "ecp=4" in new_args and "emo=2" in new_args and "cpus=8" in new_args
    assert "sheng-vsync=120" in new_args and "sheng-vsync-fixed" in new_args
    assert f"elden-gpu-hz={TARGET_GPU_HZ}" in new_args
    assert ("elden-frame-preview" in new_args) == is_preview
    old_title = cfg["entry"][0]["title"]
    new_title = "Stage7-EldenVideo-V3-H264-8G (Iris VPU3.5 PAS9 + HFI Gen2 + NVRAM + m2v-new + GopPLL + 120Hz + ecp4 + emo2)" + (" - PREVIEW" if is_preview else " - CLEAN")
    template = template.replace(f'args = "{old_args}"', f'args = "{new_args}"', 1).replace(f'title = "{old_title}"', f'title = "{new_title}"', 1)

    identity = entry_kernel.read_bytes() + template.encode() + adt_bytes + hashlib.sha256(trust_bytes).digest() + hashlib.sha256(gpuaddon_bytes).digest()
    for p in (fd_path, loader_path, data_path):
        identity += bytes.fromhex(sha_file(p))
    session = hashlib.sha256(identity).hexdigest()[:16]
    menu = template.replace("@SESSION@", session)

    # 5. Pack 80 MiB FAT16, Android Boot v4, AVB sign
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
    raw = shim + fd_path.read_bytes() + fat_img
    compressed = gzip.compress(raw, mtime=0)
    assert len(compressed) + 4096 + 65536 < 100663296

    spec = json.loads((PROFILE / "android-header.json").read_text())
    header = bytearray(4096)
    header[:8] = b"ANDROID!"
    for off, k in [(12, "ramdisk_size"), (16, "os_version"), (20, "header_size"), (40, "header_version"), (1580, "signature_size")]:
        struct.pack_into("<I", header, off, spec[k])
    struct.pack_into("<I", header, 8, len(compressed))
    header[44:44 + len(spec["cmdline"].encode())] = spec["cmdline"].encode()
    boot = bytes(header) + compressed
    boot += bytes(-len(boot) % 4096)
    signed = WORK / img_name
    signed.write_bytes(boot)
    meta_avb = metadata(stock_boot)
    cmd = [
        sys.executable, str(avbtool), "add_hash_footer",
        "--image", str(signed), "--partition_name", "boot", "--partition_size", "100663296",
        "--algorithm", "SHA256_RSA4096", "--key", str(key_path),
        "--rollback_index", "1738713600", "--salt", meta_avb["hashes"]["boot"][1].hex(),
    ]
    for k, v in meta_avb["props"].items():
        cmd += ["--prop", f"{k}:{v}"]
    subprocess.run(cmd, check=True)

    out_img = OUT_WIN / img_name
    shutil.copyfile(signed, out_img)

    # 6. Independent static audit
    checked = check_image(out_img, "boot_a")
    assert checked.index == 1738713600 and checked.location == 0 and checked.bytes == 100663296
    b = out_img.read_bytes()
    raw2 = gzip.decompress(b[4096:4096 + struct.unpack_from("<I", b, 8)[0]])
    fat2 = Fat(raw2[0x400080:])
    k2 = fat2.read("EFI/UniXNU/Payloads/kernel.macho")
    assert k2 == entry_kernel.read_bytes()
    ngpu_entries = parse_ngpuadd2(fat2.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon"))
    assert ngpu_entries["tu_debug"]["raw"].strip() == b""
    t2 = fat2.read("EFI/UniXNU/unixnu.toml").decode("utf-8")
    args2 = tomllib.loads(t2)["entry"][0]["args"]
    assert len(args2.encode()) <= 1023
    assert all(tok in args2.split() for tok in ("ecp=4", "emo=2", "cpus=8", "sheng-vsync=120", "sheng-vsync-fixed", f"elden-gpu-hz={TARGET_GPU_HZ}", "elden-gpu", "sheng-gpu-addon"))
    assert ("elden-frame-preview" in args2.split()) == is_preview
    assert ngpu_entries["addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal"]["sha256"] == sha_file(M2V_NEW_DIR / "NativeAdrenoMetal.bundle/NativeAdrenoMetal")
    assert ngpu_entries["bin/adrenoprobed"]["sha256"] == sha_file(M2V_NEW_DIR / "adrenoprobed")
    assert ngpu_entries["addons/NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib"]["sha256"] == sha_file(M2V_NEW_DIR / "NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib")

    audit = {
        "accepted_static": True,
        "profile": "stage7-elden-video-v3-h264-8g" if is_preview else "stage7-elden-video-v3-h264-8g-clean",
        "elden_video_v3_obj_sha256": sha_file(new_video_obj),
        "vpu35_fw_bytes": len(vpu_fw_raw),
        "vpu35_fw_sha256": VPU_FW_EXPECTED_SHA256,
        "vpu35_fw_zlib_bytes": len(vpu_fw_zlib),
        "armdt_platform_obj_sha256": sha_file(new_armdt_obj),
        "armdt_exclude_list": "('options')",
        "m2v_new_component": "74941260ac45fdd6977f2d6706ffbedb8b21cffa",
        "m2v_new_cdhashes": m2v_cdhashes,
        "m2v_new_native_metal_sha256": ngpu_entries["addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal"]["sha256"],
        "m2v_new_adrenoprobed_sha256": ngpu_entries["bin/adrenoprobed"]["sha256"],
        "m2v_new_turnip_sha256": ngpu_entries["addons/NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib"]["sha256"],
        "frame_preview_enabled": is_preview,
        "image_path": str(out_img),
        "image_sha256": checked.sha256,
        "image_bytes": checked.bytes,
        "gzip_bytes": len(compressed),
        "session": session,
        "boot_args_bytes": len(args2.encode()),
        "boot_args": args2,
        "ecp_mode": 4,
        "emo_mode": 2,
        "pack_bin_sha256": seal["sha256"],
        "pack_bin_bytes": seal["bytes"],
        "pack_zlib_bytes": len(zbytes),
        "cpu_caps_khz": {"ncc0_silver": 2745600, "ncc1_prime": 3072000},
        "thermal_cutoff_c": 40.0,
        "native_legacy_display_obj_sha256": sha_file(new_disp_obj),
        "gop_vsync_pll_default": True,
        "gop_latch_2stage_default": True,
        "gop_surface_fence_default": True,
        "gop_fence_irq_default": True,
        "cpu_perf_obj_sha256": sha_file(new_cpu_obj),
        "shengufs_obj_sha256": sha_file(new_ufs),
        "motion_ar_sha256": sha_file(motion_ar),
        "native_macho_sha256": sha_file(OUT / "native.macho"),
        "kernel_prelinked_sha256": sha_file(OUT / "kernel.macho"),
        "kernel_entry_sha256": sha_bytes(k2),
        "memory_window_bytes": 0x200000000,
        "sheng_vsync": 120,
        "elden_gpu_hz": TARGET_GPU_HZ,
        "tu_debug": TARGET_TU_DEBUG,
        "original_regions_preserved": cnt,
        "mod_init_func_bytes": mi_new,
        "fp_simd_diffs": 0,
        "rollback_index": checked.index,
        "footer_location": checked.location,
        "parent_boot_chain_location": parent_boot_chain_location,
        "elden_haptics_has_limits": 0,
        "max_gain": [0, 0],
        "zero_audio": True,
    }
    (OUT_WIN / audit_name).write_text(json.dumps(audit, indent=2) + "\n")
    print("STAGE 7 WAVE 16 (8.000 GiB Full-Stack + EldenVideo V3 Iris VPU 3.5 H.264 Decode) BUILD + AUDIT PASS!")
    print("  image_path:", out_img)
    print("  image_sha256:", checked.sha256)
    print("  session:", session)
    print("  boot_args_bytes:", len(args2.encode()))
    print("  avb:", f"{checked.index}/{checked.location}/{parent_boot_chain_location}")


if __name__ == "__main__":
    main()
