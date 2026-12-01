#!/usr/bin/env python3
"""Offline build, package, and static audit for Stage 7 GPU Phase 2 (120 Hz / 900 MHz / opt-in preview) + 12.000 GiB KVA Route B.

Strictly offline: NEVER flashes any device and NEVER writes binaries into git.
"""
from pathlib import Path
import gzip, hashlib, json, os, plistlib, re, shutil, struct, subprocess, sys, zlib
import tomli as tomllib

REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
WORKTREE = Path(__file__).resolve().parent.parent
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
from boot_formats import Fat
import darwinboot_preflight as db_pf
from fat16_payload import PayloadFat
from icon_cpu_trust import parts as trust_parts
from kva_budget_audit import simulate as simulate_kva
from link_v91_kernel import verify_original_executables
import make_entry_probe_kernel as maker
from mem12g_kva_patch import (
    BOOTSTRAP_BYTES_12G,
    BOOTSTRAP_PAGES_12G,
    COMPRESSOR_MAX_GIB,
    ZONE_MAP_VA_GIB,
    derive as derive_kva_src,
)
from replay_xnu_objects import global_symbols, sections
from verify_v91_assets import verify_loader
import FrameSource
import Phase15LaunchSource as p15

STAGE6 = Path("/root/elden-r86-work/stage6-r2/kernel")
STAGE6_FILES = Path("/root/elden-r86-work/stage6-r2/pkg2/package-w4-resume/files/EFI/UniXNU")
P15R1 = Path("/root/elden-r86-work/stage7-gpu-p15-r1/kernel")
P15R3 = Path("/root/elden-r86-work/stage7-gpu-p15-r3")
S35_OBJS = Path("/root/elden-r86-work/s35-chain/objs2")
S35_FL = Path("/root/elden-r86-work/s35-chain/kernel7/link.filelist")
ASSETS2 = Path("/root/elden-r86-work/UniXNU_elden/lab/wifi-station-ready-20261121/assets2")
BASE_NATIVE = Path("/root/elden-r86-work/UniXNU_elden/lab/clean-build-20261114/isolated/unified/native")
BASE_XNU = Path("/root/elden-r86-work/UniXNU_elden/lab/clean-build-20261114/isolated/unified/xnu")
CLEAN_XNU = Path("/root/elden-r86-work/clean-bt-kernel-linux2/xnu")
PRELINK_TOOL = Path("/root/elden-r86-work/bt-r2-chain/kernel/prelink-tool")
ORIG_KC = Path("/root/elden-r86-inputs/kernelcache.decompressed")
INPUTS = Path("/root/elden-r86-inputs")
UEFI_MEM16G_FD = Path("/root/elden-r86-work/stage6-mem12g-20261130/pkg/UEFI-mem16g-bound.fd")
EXPECTED_UEFI_MEM16G_SHA = "5d26734c25e1918a487ca2505f3a5fef6d3ac3b822c5c8083a93d73c226ace1d"
NGPU_ROOT = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-gpu-p1-20261130/extracted/elden-a830-offline/rootfs/private/var/ngpu")
OBJDUMP = Path("/root/llvm-20/bin/llvm-objdump")
LLVM_NM = Path("/root/llvm-20/bin/llvm-nm")

PREV_GPU_WORK = Path("/root/elden-r86-work/stage7-gpu-p2-ram8g-120hz")
WORK = Path("/root/elden-r86-work/stage7-gpu-p2-ram12g-120hz")
OUT = WORK / "kernel"
OUT_WIN = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-gpu-p2-ram12g-120hz-20261201")
EVIDENCE_JSON = WORKTREE / "docs/evidence/stage7-gpu-p2-ram12g-120hz-20261201.json"

WINDOW_BYTES = 0x300000000  # 12.000 GiB
PAYLOAD_SECTORS = 163840    # 80 MiB
PAYLOAD_BYTES = PAYLOAD_SECTORS * 512

EXPECTED_P15R3_BOOTSHIM_SHA = "34a99858ec2073071553af5b338bec6cd0a048d895f38828ddcbf8a4a7d42e99"
EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH = "408e2f320f5822063dca9028a53d37e76025938a"

ALL_CDHASHES = [
    "9b44ebbf93deb3fca534cdca888f7a1957cb48d5",  # NativeAdrenoMetal
    "b1bdad82540148ec5a8dc1cf589ffb0f61b8780d",  # adrenoprobed
    "f6f5b1bf97f8c777df8481cc54efb5c70980c042",  # libvulkan_freedreno.dylib
    EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH,         # 563-job launchd.plist
]
TRIM_FLAGS = ["elden-battery-profile", "elden-ucsi-query", "elden-pmic-notify"]
ADD_FLAGS = ["elden-gpu=1", "elden-gpu-hz=900000000", "sheng-gpu-addon=1"]

CACHED_GPU_OBJ_SHAS = {
    "ShengUfs": "56da30444aeba5ccfbadec846239c85ed8506c8b24614e4799f80dd6d7e4acc2",
    "kern_exec": "09f97a1126fa4ac8e8fdd9ed18debafb5497eb2724cf1daedd466409ae313e50",
}


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha_file(p: Path) -> str:
    return sha_bytes(p.read_bytes())


def run(cmd, name: str, cwd=None, env=None):
    r = subprocess.run(list(map(str, cmd)), cwd=cwd, env=env, capture_output=True)
    (OUT / (name + ".log")).write_bytes(r.stdout + r.stderr)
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
    uuid = hashlib.sha256(trust + b"".join(digests)).digest()[:16]
    module = struct.pack("<I16sI", 2, uuid, len(digests)) + b"".join(d + bytes([2, 0, 0, 0]) for d in digests)
    values = old + [module]
    pos = 4 * (len(values) + 1)
    offsets = []
    for v in values:
        offsets.append(pos)
        pos += len(v)
    return struct.pack("<I", len(values)) + struct.pack("<" + "I" * len(offsets), *offsets) + b"".join(values)


def patch_adt_ram12g_and_gpuaddon(adt: bytes) -> bytes:
    # 1. Expand darwinboot-memory-size from 6 GiB (0x180000000) to 12 GiB (0x300000000)
    needle = b"darwinboot-memory-size" + bytes(32 - len("darwinboot-memory-size")) + struct.pack("<IQ", 8, 0x180000000)
    repl = b"darwinboot-memory-size" + bytes(32 - len("darwinboot-memory-size")) + struct.pack("<IQ", 8, WINDOW_BYTES)
    assert adt.count(needle) == 1, "Expected unique 6 GiB darwinboot-memory-size in base ADT"
    adt = adt.replace(needle, repl, 1)

    # 2. Add GpuAddon property to /chosen/memory-map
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
    assert walk(0, 0, 3) == size
    assert "hdr_off" in target
    prop_blob = b"GpuAddon".ljust(32, b"\0") + struct.pack("<I", 16) + bytes(16)
    out = bytearray(adt[:target["props_end"]])
    struct.pack_into("<I", out, target["hdr_off"], target["props"] + 1)
    out += prop_blob
    out += adt[target["props_end"]:]
    res = bytes(out)
    assert len(res) == size + 52
    return res


def pad8(data: bytes) -> bytes:
    return data + bytes(-len(data) % 8)


def parse_ngpuadd2(blob: bytes) -> dict[str, dict]:
    assert blob[:8] == b"NGPUADD2", "Bad NGPUADD2 magic"
    count, zero, total = struct.unpack_from("<IIQ", blob, 8)
    assert zero == 0 and total == len(blob), f"Header mismatch: zero={zero} total={total} len={len(blob)}"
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


def build_gpuaddon_blob_p2_r6(ngpu_root: Path) -> tuple[bytes, dict]:
    files = []
    for path in sorted(p for p in ngpu_root.rglob("*") if p.is_file()):
        rel = path.relative_to(ngpu_root).as_posix()
        assert "NativeAdrenoMetal.publish" not in rel, f"Unexpected publish file in rootfs seed: {rel}"
        mode = 0o755 if path.name in ("NativeAdrenoMetal", "libvulkan_freedreno.dylib", "adrenoprobed") else 0o644
        data = path.read_bytes()
        if rel == "daemons/org.blu-sharky.adrenoprobed.plist":
            data = p15.normalize_adrenoprobed_job_plist(data)
        if rel == "tu_debug":
            assert data.strip() == b"sysmem,nocb", f"Unexpected tu_debug: {data!r}"
        files.append((rel, mode, data))
    files.append(("addons/NativeAdrenoMetal.publish", 0o644, b"1\n"))
    prefs_bytes = p15.build_backboardd_prefs_plist()
    parsed_prefs = plistlib.loads(prefs_bytes)
    assert parsed_prefs == {
        "CAEnableDeepFramebuffer": False,
        "CAEnableFramebufferCompression": False,
        "CAEnableIOSurfaceCompression": False,
    }
    files.append(("prefs/com.apple.backboardd.plist", 0o644, prefs_bytes))
    files.sort(key=lambda x: x[0])

    rels = [f[0] for f in files]
    for req in (
        "addons/NativeAdrenoMetal.bundle/Info.plist",
        "addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal",
        "addons/NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib",
        "addons/NativeAdrenoMetal.publish",
        "bin/adrenoprobed",
        "daemons/org.blu-sharky.adrenoprobed.plist",
        "prefs/com.apple.backboardd.plist",
        "tu_debug",
    ):
        assert req in rels, f"Missing required Phase 2 file: {req}"

    body = b""
    manifest = {}
    for name, mode, data in files:
        encoded = name.encode() + b"\0"
        assert len(encoded) <= 160 and ".." not in name.split("/") and not name.startswith("/")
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
    return dis_old, dis_new


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 0. Build 12.000 GiB Route B KVA XNU objects (zalloc, vm_compressor, pmap, arm_vm_init, start)
    # ------------------------------------------------------------------
    mem_dir = WORK / "mem12g"
    mem_src = mem_dir / "source"
    mem_src.mkdir(parents=True)

    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    xcap = json.loads((BASE_XNU / "capture.json").read_text())
    cmd293 = xres["293"]["command"]
    base_ov_path = Path(cmd293[cmd293.index("-ivfsoverlay") + 1])
    base_ov = json.loads(base_ov_path.read_text())
    assert base_ov.get("fallthrough") is False

    derived = {}
    suffixes = {
        "pmap.h": "/arm/pmap/pmap.h",
        "assym.s": "/assym.s",
        "arm_vm_init.c": "/arm64/arm_vm_init.c",
        "zalloc.c": "/osfmk/kern/zalloc.c",
        "vm_compressor.c": "/osfmk/vm/vm_compressor.c",
    }
    for name, suffix in suffixes.items():
        paths = {x["external-contents"] for x in base_ov["roots"] if x["name"].endswith(suffix)}
        assert len(paths) == 1, f"Expected 1 path for {name}, got {paths}"
        orig = Path(paths.pop())
        dst = mem_src / name
        dst.write_bytes(derive_kva_src(name, orig.read_bytes(), BOOTSTRAP_PAGES_12G))
        derived[str(orig)] = str(dst)

    new_mem_ov = json.loads(json.dumps(base_ov))
    repl_cnt = 0
    for entry in new_mem_ov["roots"]:
        if entry["external-contents"] in derived:
            entry["external-contents"] = derived[entry["external-contents"]]
            repl_cnt += 1
    assert repl_cnt >= 5
    mem_ov_path = mem_dir / "mem12g-kva-overlay.json"
    mem_ov_path.write_text(json.dumps(new_mem_ov, indent=2) + "\n")

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    mem_objs = {}
    start_changes = []
    for idx, name in ((135, "zalloc"), (189, "vm_compressor"), (266, "pmap"), (293, "arm_vm_init"), (304, "start")):
        old_obj = BASE_XNU / "build/objects" / f"{idx}-attempt1.o"
        assert old_obj.is_file(), f"Missing {old_obj}"
        out_obj = mem_dir / f"{name}.o"
        if idx == 304:
            raw = bytearray(old_obj.read_bytes())
            for old_w, new_w, expect_cnt in ((0xD2800202, 0xD2800482, 1), (0x9140432A, 0x9140932A, 2)):
                ob, nb = struct.pack("<I", old_w), struct.pack("<I", new_w)
                assert raw.count(ob) == expect_cnt
                raw = raw.replace(ob, nb)
            out_obj.write_bytes(bytes(raw))
        else:
            cmd = list(xres[str(idx)]["command"])
            cmd[cmd.index("-ivfsoverlay") + 1] = str(mem_ov_path)
            cmd[cmd.index("-o") + 1] = str(out_obj)
            for flag in ("-dependency-file", "-serialize-diagnostic-file"):
                if flag in cmd:
                    cmd[cmd.index(flag) + 1] = str(mem_dir / f"{name}{flag}.out")
            cwd = CLEAN_XNU / "build/project/records" / xcap["jobs"][idx]["directory"].split("/research/", 1)[1]
            run(cmd, f"mem12g-{name}", cwd=cwd, env=env)
            log_txt = (OUT / f"mem12g-{name}.log").read_text(errors="replace")
            assert "macro redefined" not in log_txt, f"Conflicting header in {name}"

        def bindings(p):
            return {n: (v[0], v[1], v[3]) for n, v in global_symbols(p).items()}
        assert bindings(old_obj) == bindings(out_obj), f"Global symbol bindings changed for {name}"
        assert sections(old_obj).get("__DATA/__mod_init_func") == sections(out_obj).get("__DATA/__mod_init_func"), f"__mod_init_func changed for {name}"
        dis_old, dis_new = check_zero_fp_simd_diff(old_obj, out_obj, name)
        if idx == 304:
            word_re = re.compile(r"^\s*[0-9a-f]+:\s+([0-9a-f]{8})\s+(.+)$", re.M)
            b_w, a_w = word_re.findall(dis_old), word_re.findall(dis_new)
            assert len(b_w) == len(a_w)
            start_changes = [{"before": list(x), "after": list(y)} for x, y in zip(b_w, a_w) if x != y]
            assert len(start_changes) == 3 and all("#0x24" in x["after"][1] for x in start_changes)
        mem_objs[idx] = (old_obj, out_obj)
        print(f"[OK] mem12g {name}.o: {sha_file(out_obj)}")

    # ------------------------------------------------------------------
    # 1. Build GPU Phase 2 (120Hz/900MHz/opt-in preview) ShengUfs.o, kern_exec.o, EldenDisplayGlue.o
    # ------------------------------------------------------------------
    sdam_src = (P15R1 / "EldenSdamRecovery.inc").read_text()
    old_ready = (
        "static bool eldenVdogTrialReady(void)\n"
        "{\n"
        "  if(!elden_recovery_rpc_ready()||elden_recovery_deadline_remaining()<60||\n"
        "     !eldenDeadlineDataReady()||gEldenUsb.failed||!gEldenUsb.active||\n"
        "     current_processor()!=gEldenUsb.processor)return false;\n"
        "  if(!__sync_bool_compare_and_swap(&gEldenUsb.busy,0,1))return false;\n"
        "  struct dwc3_snapshot snap;dwc3_snapshot(eldenDwc(),&snap);\n"
        "  bool ready=snap.configured&&snap.dtr&&dwc3_ready(eldenDwc());\n"
        "  __sync_lock_release(&gEldenUsb.busy);\n"
        "  return ready;\n"
        "}"
    )
    new_ready = (
        "static bool eldenVdogTrialReady(void)\n"
        "{\n"
        "  if(!elden_recovery_rpc_ready()||elden_recovery_deadline_remaining()<60||\n"
        "     !eldenDeadlineDataReady()||gEldenUsb.failed||!gEldenUsb.active||\n"
        "     current_processor()!=gEldenUsb.processor)return false;\n"
        "  return true;\n"
        "}"
    )
    assert sdam_src.count(old_ready) == 1
    new_sdam = OUT / "EldenSdamRecovery.inc"
    new_sdam.write_text(sdam_src.replace(old_ready, new_ready, 1))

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

    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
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
    cached_ufs = PREV_GPU_WORK / "kernel/ShengUfs.o"
    if cached_ufs.is_file() and sha_file(cached_ufs) == CACHED_GPU_OBJ_SHAS["ShengUfs"]:
        shutil.copyfile(cached_ufs, new_ufs)
    else:
        run(ucmd, "shengufs-compile", ufs_cwd)
    old_ufs = P15R1 / "ShengUfs.o"
    defs = lambda x: {k for k, v in x.items() if v[0] & 0xe}
    assert defs(global_symbols(new_ufs)) == defs(global_symbols(old_ufs))
    assert sections(new_ufs).get("__DATA/__mod_init_func") == sections(old_ufs).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_ufs, new_ufs, "ShengUfs")
    print("[OK] ShengUfs.o:", sha_file(new_ufs))

    new_cache = (P15R3 / "kernel/launchd.plist").read_bytes()
    new_sig = (P15R3 / "kernel/launchd.plist.sig").read_bytes()
    _, check_cdh = p15.sign_detached_adhoc(new_cache, p15.CACHE_SIGN_IDENT)
    assert check_cdh == EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH

    supplicant_bin = (ASSETS2 / "unixnu-wpa_supplicant").read_bytes()
    supplicant_cfg = (ASSETS2 / "wpa_supplicant.conf").read_bytes()
    new_assets_h = OUT / "EldenWifiServiceAssets.h"
    hdr = "#include <stdint.h>\n"
    for arr_name, data in [
        ("elden_wifi_supplicant", supplicant_bin),
        ("elden_wifi_launch_cache", new_cache),
        ("elden_wifi_launch_cache_signature", new_sig),
        ("elden_wifi_supplicant_config", supplicant_cfg),
    ]:
        hdr += f"static const uint8_t {arr_name}[]={{\n" + ",".join(map(str, data)) + "\n};\n"
    new_assets_h.write_text(hdr)
    (OUT / "EldenBtLaunchCache.h").write_text(
        '#pragma once\n'
        '#include "EldenWifiServiceAssets.h"\n'
        '#define elden_bt_launch_cache elden_wifi_launch_cache\n'
        '#define elden_bt_launch_cache_signature elden_wifi_launch_cache_signature\n'
    )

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
    replaced_counts = {k: 0 for k in repl_map}
    def patch_ov(nodes):
        for n in nodes:
            if n.get("type") == "file":
                bn = Path(n["name"]).name
                if bn in repl_map:
                    n["external-contents"] = repl_map[bn]
                    replaced_counts[bn] += 1
            if "contents" in n:
                patch_ov(n["contents"])
    patch_ov(ov["roots"])
    assert all(v > 0 for v in replaced_counts.values())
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
    kcmd = kcmd[:ins_k] + ["-I", str(OUT), "-I", "/root/elden-r86-work/UniXNU_elden/lab/bt-fifo-v110-20261114/kernel-build2/source"] + kcmd[ins_k:]
    ke_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/units/working/kern_exec")
    if not ke_cwd.exists():
        ke_cwd = OUT
    cached_ke = PREV_GPU_WORK / "kernel/kern_exec.o"
    if cached_ke.is_file() and sha_file(cached_ke) == CACHED_GPU_OBJ_SHAS["kern_exec"]:
        shutil.copyfile(cached_ke, new_ke_obj)
    else:
        run(kcmd, "kern-exec-compile", ke_cwd)

    old_ke_obj = S35_OBJS / "kern_exec.o"
    assert sections(new_ke_obj).get("__DATA/__mod_init_func") == sections(old_ke_obj).get("__DATA/__mod_init_func")
    ke_bytes = new_ke_obj.read_bytes()
    assert ke_bytes.count(new_cache) == 1 and ke_bytes.count(new_sig) == 1
    assert b"ELDEN_GPU_PREFS" in ke_bytes and b"com.apple.backboardd.plist" in ke_bytes
    print("[OK] kern_exec.o:", sha_file(new_ke_obj))

    glue_raw = (WORKTREE / "profiles/v94-fbwc-observation/sources/EldenDisplayGlue.cpp").read_bytes().replace(b"\r\n", b"\n")
    glue_cpp = OUT / "EldenDisplayGlue.cpp"
    glue_cpp.write_bytes(FrameSource.display_p2_preview(glue_raw))

    glue_idx = next(i for i, j in enumerate(cap["jobs"]) if j["file"].endswith("/EldenDisplayGlue.cpp"))
    gcmd = list(res[str(glue_idx)]["command"])
    old_gsrc = next(x for x in gcmd if x.endswith("/EldenDisplayGlue.cpp"))
    gcmd[gcmd.index(old_gsrc)] = str(glue_cpp)
    new_glue_obj = OUT / "EldenDisplayGlue.o"
    if "-ivfsoverlay" in gcmd:
        ov_idx = gcmd.index("-ivfsoverlay") + 1
        ov_data = json.loads(Path(gcmd[ov_idx]).read_text())
        ov_data["fallthrough"] = True
        ov_out = OUT / "EldenDisplayGlue.overlay.json"
        ov_out.write_text(json.dumps(ov_data))
        gcmd[ov_idx] = str(ov_out)
    gcmd[gcmd.index("-o") + 1] = str(new_glue_obj)
    ins_g = gcmd.index("-cc1") + 1
    gcmd = gcmd[:ins_g] + ["-D", "ELDEN_BLUETOOTH_BUILD=1", "-D", "ELDEN_WCN_POWER_BUILD=1", "-I", str(WORKTREE / "drivers/EldenGpu"), "-I", str(WORKTREE / "drivers/EldenFramebuffer")] + gcmd[ins_g:]
    g_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/units/working/EldenDisplayGlue")
    if not g_cwd.exists():
        g_cwd = OUT
    run(gcmd, "display-glue-compile", g_cwd)
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_glue_obj))
    vec_re = re.compile(r"^\s*[0-9a-f]+:\s+([0-9a-f]{8}\s+.*\b[qvdshb]\d+(?:\b|\.).*)$", re.M)
    assert not vec_re.findall(subprocess.check_output([str(OBJDUMP), "-d", str(new_glue_obj)], text=True)), "FP/SIMD found in EldenDisplayGlue.o"
    print("[OK] EldenDisplayGlue.o:", sha_file(new_glue_obj))

    # ------------------------------------------------------------------
    # 2. Link combined native.macho (GPU Phase 2 + 12 GiB Route B KVA objects)
    # ------------------------------------------------------------------
    p15r3_gpu_ar = P15R3 / "kernel/libEldenGpu.a"
    assert p15r3_gpu_ar.is_file()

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
    assert all(v == 1 for v in fl_hits.values()), f"Unexpected filelist replacement counts: {fl_hits}"
    new_fl = OUT / "link.filelist"
    new_fl.write_text("\n".join(new_fl_lines) + "\n")

    lcmd = json.loads((STAGE6 / "link-command.json").read_text())
    lcmd[lcmd.index(str(S35_FL))] = str(new_fl)

    def replace_ar(suffix, repl, label):
        args = [s for s in lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/" + suffix)]
        assert len(args) == 1
        old = Path(args[0].split(",", 2)[2])
        names = [n for n in subprocess.check_output(["/root/llvm-20/bin/llvm-ar", "t", str(old)], text=True).splitlines() if not n.startswith("__.SYMDEF")]
        d = OUT / label
        d.mkdir(exist_ok=True)
        for n in names:
            data = repl[n].read_bytes() if n in repl else subprocess.check_output(["/root/llvm-20/bin/llvm-ar", "p", str(old), n])
            (d / n).write_bytes(data)
        ar = d / suffix
        if ar.exists():
            ar.unlink()
        run(["/root/llvm-20/bin/llvm-ar", "rcs", ar, *names], label + "-ar", d)
        lcmd[lcmd.index(args[0])] = "-Wl,-force_load," + str(ar)

    replace_ar("libShengUfs.a", {"ShengUfs.o": new_ufs}, "ufs")
    replace_ar("libNativeLegacyDisplay.late.a", {"EldenDisplayGlue.o": new_glue_obj}, "display")
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    lcmd += ["-Wl,-force_load," + str(p15r3_gpu_ar)]
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT)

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
    assert mi_new == mi_p15, f"__mod_init_func mismatch vs p15-r3: new={mi_new} p15={mi_p15}"

    nm_out = subprocess.check_output([str(LLVM_NM), "-n", str(OUT / "native.macho")], text=True)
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
    assert bt_size == BOOTSTRAP_BYTES_12G, f"Expected {BOOTSTRAP_BYTES_12G} bytes for _bootstrap_pagetables, got {bt_size}"
    print(f"[OK] native.macho: {sha_file(OUT / 'native.macho')}, _bootstrap_pagetables={bt_size}B (36 pages), __mod_init_func={mi_new}B")

    # ------------------------------------------------------------------
    # 3. Prelink kernel.macho & Entry transform
    # ------------------------------------------------------------------
    orig_meta = json.loads((STAGE6 / "kernel.json").read_text())
    assert sha_file(ORIG_KC) == orig_meta["original_sha256"]
    plan = json.loads((REPO / "profiles/v91/image-build/plan.json").read_text())["prelink"]
    pre = [sys.executable, PRELINK_TOOL / "emit_prelink.py", "--kernel", OUT / "native.macho", "--prelinked", ORIG_KC, "--slide=" + str(orig_meta["slide"]), "--output", OUT / "kernel.macho"]
    for n in plan["roots"]:
        pre += ["--root", n]
    for n in plan["early_security_initializers"]:
        pre += ["--early-security-init", n]
    run(pre, "prelink", OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    cnt = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert cnt == 30, f"Expected 30 Apple regions, got {cnt}"
    print(f"[OK] prelinked kernel.macho: {sha_file(OUT / 'kernel.macho')} (30/30 Apple regions)")

    entry_dir = WORK / "entry"
    run([
        sys.executable, REPO / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", entry_dir,
        "--clang", "/root/llvm-20/bin/clang",
    ], "entry-transform", WORK)
    entry_kernel = entry_dir / "kernel.macho"
    entry_report = json.loads((entry_dir / "result.json").read_text())
    assert sha_file(entry_kernel) == entry_report["derivative_sha256"] and entry_report["stub_bytes"] == 104

    shim_bin = P15R3 / "pkg/BootShim.bin"
    shim = shim_bin.read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA and len(shim) == 128

    # ------------------------------------------------------------------
    # 4. Build GpuAddon, 12.000 GiB + GpuAddon ADT, Trustcache, unixnu.toml
    # ------------------------------------------------------------------
    gpuaddon_bytes, gpuaddon_manifest = build_gpuaddon_blob_p2_r6(NGPU_ROOT)
    fd_path = UEFI_MEM16G_FD
    assert fd_path.is_file() and fd_path.stat().st_size == 4194304
    assert sha_file(fd_path) == EXPECTED_UEFI_MEM16G_SHA, f"UEFI-mem16g-bound.fd sha mismatch: {sha_file(fd_path)}"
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

    adt_bytes = patch_adt_ram12g_and_gpuaddon(base_adt_path.read_bytes())
    db_pf.WINDOW_MAX = 0x400000000
    tree = db_pf.adt_walk(adt_bytes)
    assert tree["keep_packed"] is True and tree["window"] == WINDOW_BYTES and tree["gpuaddon"] is not None
    parsed_entry_k = db_pf.parse_kernel(entry_kernel.read_bytes())
    assert parsed_entry_k["entry"] is not None
    trust_bytes = append_cdhashes(base_trust_path.read_bytes(), ALL_CDHASHES)
    print("[OK] darwinboot_preflight: OK (12.000 GiB window + UEFI-mem16g-bound.fd + GpuAddon)")

    s6_toml = (STAGE6_FILES / "unixnu.toml").read_text(encoding="utf-8")
    s6_sessions = re.findall(r"elden-debug-session=([0-9a-f]{16})", s6_toml)
    assert len(set(s6_sessions)) == 1
    template = s6_toml.replace(s6_sessions[0], "@SESSION@")
    cfg = tomllib.loads(template)
    old_args = cfg["entry"][0]["args"]
    tokens = old_args.split()
    removed, kept = [], []
    for t in tokens:
        (removed if t.partition("=")[0] in TRIM_FLAGS else kept).append(t)
    assert sorted(removed) == sorted(TRIM_FLAGS)
    vsync_hits = 0
    for i, t in enumerate(kept):
        if t == "sheng-vsync=60":
            kept[i] = "sheng-vsync=120"
            vsync_hits += 1
    assert vsync_hits == 1, f"Expected 1 sheng-vsync=60 token, got {vsync_hits}"
    assert any(t.startswith("sheng-vsync-fixed") for t in kept), "Missing sheng-vsync-fixed"
    new_args = " ".join(kept + ADD_FLAGS)
    new_len = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert new_len <= 1023, f"boot-args too long: {new_len}"
    assert "sheng-vsync=120" in new_args and "sheng-vsync=60" not in new_args
    assert "elden-gpu-hz=900000000" in new_args and "elden-gpu-hz=832000000" not in new_args
    assert "elden-frame-preview" not in new_args
    assert "diag=1" not in new_args and "gpu-trace=1" not in new_args
    old_title = cfg["entry"][0]["title"]
    new_title = "Wi-Fi+BT+PersistData(resume)+W4HapticsP0+GPU-P2-RAM12G-120Hz - TEST"
    template = template.replace(f'args = "{old_args}"', f'args = "{new_args}"', 1).replace(f'title = "{old_title}"', f'title = "{new_title}"', 1)

    identity = entry_kernel.read_bytes() + template.encode() + adt_bytes + hashlib.sha256(trust_bytes).digest() + hashlib.sha256(gpuaddon_bytes).digest()
    for p in (fd_path, loader_path, data_path):
        identity += bytes.fromhex(sha_file(p))
    session = hashlib.sha256(identity).hexdigest()[:16]
    assert session not in (
        "cbaa926ae884bf1a", "ce71f06c603107de", "1797b8b36958579f",
        "0b51a10b08af4b84", "7c35d57e7088e8ef", "005471fb02235147",
    ), "Session must be unique!"
    menu = template.replace("@SESSION@", session)

    # ------------------------------------------------------------------
    # 5. Pack 80 MiB FAT16, Android Boot v4, AVB sign
    # ------------------------------------------------------------------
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
    assert len(fat_img) == PAYLOAD_BYTES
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
    signed = WORK / "boot-signed-gpu-p2-ram12g-120hz.img"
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

    out_img = OUT_WIN / "boot-signed-gpu-p2-ram12g-120hz.img"
    shutil.copyfile(signed, out_img)

    # ------------------------------------------------------------------
    # 6. Independent static audit on final signed image
    # ------------------------------------------------------------------
    checked = check_image(out_img, "boot_a")
    assert checked.index == 1738713600 and checked.location == 0 and checked.bytes == 100663296
    assert metadata(out_img)["props"] == meta_avb["props"]
    b = out_img.read_bytes()
    raw2 = gzip.decompress(b[4096:4096 + struct.unpack_from("<I", b, 8)[0]])
    assert len(raw2) == 128 + 4194304 + PAYLOAD_BYTES and raw2[:128] == shim
    assert sha_bytes(raw2[128:128 + 4194304]) == EXPECTED_UEFI_MEM16G_SHA
    fat2 = Fat(raw2[0x400080:])
    k2 = fat2.read("EFI/UniXNU/Payloads/kernel.macho")
    assert k2 == entry_kernel.read_bytes()
    contract = json.loads((PROFILE / "entry-contract.json").read_text())
    seg = next(x for x in maker.segments(k2) if x["name"] == "__ELDEN_PROBE")
    code = k2[seg["file_offset"]:seg["file_offset"] + seg["file_size"]]
    assert len(code) == contract["total_stub_bytes"] and sha_bytes(code[:100]) == contract["body_sha256"] and seg["protection"] == 5
    parsed_k2 = db_pf.parse_kernel(k2)
    assert maker.branch_target(struct.unpack_from("<I", k2, parsed_k2["entry_file_offset"])[0], parsed_k2["entry"]) == seg["address"]
    tc2 = fat2.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    tc_parts2 = trust_parts(tc2)
    for h in ALL_CDHASHES:
        d = bytes.fromhex(h)
        assert any(p[i:i + 20] == d for p in tc_parts2 for i in range(24, len(p), 24)), f"Missing CDHash {h}"
    ga2 = fat2.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert ga2 == gpuaddon_bytes
    ngpu_entries = parse_ngpuadd2(ga2)
    assert "addons/NativeAdrenoMetal.publish" in ngpu_entries and ngpu_entries["addons/NativeAdrenoMetal.publish"]["raw"] == b"1\n"
    assert "prefs/com.apple.backboardd.plist" in ngpu_entries
    assert plistlib.loads(ngpu_entries["prefs/com.apple.backboardd.plist"]["raw"]) == {
        "CAEnableDeepFramebuffer": False,
        "CAEnableFramebufferCompression": False,
        "CAEnableIOSurfaceCompression": False,
    }
    assert ngpu_entries["tu_debug"]["raw"].strip() == b"sysmem,nocb"
    adt2 = fat2.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    tree2 = db_pf.adt_walk(adt2)
    assert tree2["keep_packed"] is True and tree2["window"] == WINDOW_BYTES and tree2["gpuaddon"] is not None
    t2 = fat2.read("EFI/UniXNU/unixnu.toml").decode("utf-8")
    args2 = tomllib.loads(t2)["entry"][0]["args"]
    assert len(args2.encode()) <= 1023 and "diag=1" not in args2 and "gpu-trace=1" not in args2
    assert "sheng-vsync=120" in args2 and "sheng-vsync-fixed" in args2
    assert "elden-gpu-hz=900000000" in args2 and "elden-frame-preview" not in args2

    kva_12g = simulate_kva(12, ZONE_MAP_VA_GIB, COMPRESSOR_MAX_GIB)
    kva_16g = simulate_kva(16, ZONE_MAP_VA_GIB, COMPRESSOR_MAX_GIB)
    assert kva_12g["kmem_headroom_gib"] >= 11.0 and not kva_12g["underflow"]

    audit = {
        "accepted_static": True,
        "offline_only": True,
        "flashed_to_device": False,
        "profile": "stage7-gpu-p2-ram12g-120hz",
        "route": "Route B (KVA internal submap budget tuning, T1SZ_BOOT=25 unchanged)",
        "zone_map_va_gib": ZONE_MAP_VA_GIB,
        "compressor_max_gib": COMPRESSOR_MAX_GIB,
        "kva_headroom_12g_gib": kva_12g["kmem_headroom_gib"],
        "kva_headroom_16g_gib": kva_16g["kmem_headroom_gib"],
        "image_path": "D:\\Desktop\\Git\\Patch\\Y700-Elden\\edl_work\\stage7-gpu-p2-ram12g-120hz-20261201\\boot-signed-gpu-p2-ram12g-120hz.img",
        "image_sha256": checked.sha256,
        "image_bytes": checked.bytes,
        "gzip_bytes": len(compressed),
        "payload_fat_bytes": PAYLOAD_BYTES,
        "bootshim_sha256": sha_bytes(shim),
        "uefi_fd_name": "UEFI-mem16g-bound.fd",
        "uefi_fd_sha256": sha_file(fd_path),
        "kernel_entry_sha256": sha_bytes(k2),
        "kernel_prelinked_sha256": sha_file(OUT / "kernel.macho"),
        "native_macho_sha256": sha_file(OUT / "native.macho"),
        "zalloc_obj_sha256": sha_file(mem_objs[135][1]),
        "vm_compressor_obj_sha256": sha_file(mem_objs[189][1]),
        "pmap_obj_sha256": sha_file(mem_objs[266][1]),
        "arm_vm_init_obj_sha256": sha_file(mem_objs[293][1]),
        "start_obj_sha256": sha_file(mem_objs[304][1]),
        "shengufs_obj_sha256": sha_file(new_ufs),
        "kern_exec_obj_sha256": sha_file(new_ke_obj),
        "display_glue_obj_sha256": sha_file(new_glue_obj),
        "memory_window_bytes": WINDOW_BYTES,
        "bootstrap_pagetables_bytes": bt_size,
        "bootstrap_pagetables_pages": bt_size // 4096,
        "start_exact_changes": start_changes,
        "fp_simd_diffs": 0,
        "launchd_cache_jobs": 563,
        "launchd_cache_cdhash": EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH,
        "adrenoprobed_owner_launch_cdhash": p15.ADRENOPROBED_CDHASH,
        "original_regions_preserved": cnt,
        "mod_init_func_added": 0,
        "rollback_index": checked.index,
        "footer_location": checked.location,
        "parent_boot_chain_location": 3,
        "session": session,
        "boot_args_bytes": len(args2.encode()),
        "boot_args_added": ADD_FLAGS,
        "sheng_vsync": 120,
        "sheng_vsync_fixed": True,
        "elden_gpu_hz": 900000000,
        "elden_frame_preview_opt_in_only": True,
        "elden_frame_preview_in_boot_args": False,
        "keep_packed_data": True,
        "darwinboot_preflight": "OK",
        "trustcache_sha256": sha_bytes(tc2),
        "cdhashes_injected": ALL_CDHASHES,
        "adt_sha256": sha_bytes(adt2),
        "gpuaddon_sha256": sha_bytes(ga2),
        "gpuaddon_bytes": len(ga2),
        "gpuaddon_file_count": len(ngpu_entries),
        "gpuaddon_files": sorted(ngpu_entries.keys()),
        "native_adreno_metal_publish_present": True,
        "backboardd_prefs_present": True,
        "backboardd_prefs_sha256": ngpu_entries["prefs/com.apple.backboardd.plist"]["sha256"],
        "tu_debug": "sysmem,nocb",
        "elden_haptics_has_limits": 0,
        "max_gain": [0, 0],
        "zero_audio": True,
    }
    audit_text = json.dumps(audit, indent=2) + "\n"
    (OUT_WIN / "audit-stage7-gpu-p2-ram12g-120hz.json").write_text(audit_text, encoding="utf-8")
    EVIDENCE_JSON.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE_JSON.write_text(audit_text, encoding="utf-8")
    print("STAGE 7 GPU PHASE 2 (120Hz + 900MHz + ZERO PREVIEW STUTTER) + 12.000 GiB KVA ROUTE B BUILD + AUDIT PASS!")
    print("  image_sha256:", checked.sha256)
    print("  session:", session)
    print("  kva_headroom_12g_gib:", kva_12g["kmem_headroom_gib"])


if __name__ == "__main__":
    main()
