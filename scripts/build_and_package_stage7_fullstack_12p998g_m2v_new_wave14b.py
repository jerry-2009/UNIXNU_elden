#!/usr/bin/env python3
"""Offline build, package, and strict static audit for Wave 14b:
iPadOS 17.7.11 (xnu-10063.141.1) 3 low-risk P0/P1 upgrades on proven Wave 13 12.998 GiB chassis:
  1. P0 Wallpaper/Widget/Media full sandbox grant:
     - PaganiGpu.cpp NativeSandboxGrantProcess="*"
     - IOUserClient.cpp list->isEqualTo("*") + native_adreno_connect_granted(AGXDeviceUserClient)
       + verified zzwb-native-sandbox-grant-set-properties
     - iokit_rpc.c native_kobj_map_grant(2863/2864)
     - ipc_kobject.c native xnu-10063 (idx != KOBJ_IDX_NOT_SET && !bitstr_test(...)) + !native_kobj_map_grant
     - kern_newsysctl.c read-only CTL_HW/HW_PAGESIZE allow
  2. P1 Control Center brightness slider sync publish(goal) in BacklightRuntime.cpp::setProperties()
     (preserving proven SharedI2c10 ebl=6 settled-trial mode)
  3. P0 App-launch stutter flag (m2v-lazy-staging=0) while strictly preserving elden-gop-console
     within boot-args <= 1023 B on proven 12.998 GiB UEFI-mem16g-outside.fd layout (no static outside-RAM).

Strictly offline: NEVER flashes any device and NEVER commits firmware/binaries.
"""
from pathlib import Path
import gzip, hashlib, importlib.util, json, os, re, shutil, struct, subprocess, sys, zlib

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
import RuntimeSource as gpu_rt_src

STAGE6 = Path("/root/elden-r86-work/stage6-r2/kernel")
STAGE6_FILES = Path("/root/elden-r86-work/stage6-r2/pkg2/package-w4-resume/files/EFI/UniXNU")
P15R3 = Path("/root/elden-r86-work/stage7-gpu-p15-r3")
P1R7_KERNEL = Path("/root/elden-r86-work/stage7-gpu-p1-r7/kernel")
S35_OBJS = Path("/root/elden-r86-work/s35-chain/objs2")
S35_FL = Path("/root/elden-r86-work/s35-chain/kernel7/link.filelist")
BASE_XNU = Path("/root/elden-r86-work/UniXNU_elden/lab/clean-build-20261114/isolated/unified/xnu")
BASE_NATIVE = Path("/root/elden-r86-work/UniXNU_elden/lab/clean-build-20261114/isolated/unified/native")
PRELINK_TOOL = Path("/root/elden-r86-work/bt-r2-chain/kernel/prelink-tool")
ORIG_KC = Path("/root/elden-r86-inputs/kernelcache.decompressed")
INPUTS = Path("/root/elden-r86-inputs")
UEFI_16G_FD = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-m2v-new-gop-pll-ram13p8g-outside-20261201/UEFI-mem16g-outside.fd")
EXPECTED_UEFI_16G_SHA = "e351b02c3135b7816351acc5e806495fdbc5e5da412e2da0c63756e2c632c446"
NGPU_ROOT = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-gpu-p1-20261130/extracted/elden-a830-offline/rootfs/private/var/ngpu")
M2V_NEW_DIR = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/m2v-new-7494126-wave13-20261202")
OPT2_WORK = Path("/root/elden-r86-work/stage7-fullstack-12p998g-opt2-gpu-present")
WAVE13_WORK = Path("/root/elden-r86-work/stage7-fullstack-12p998g-m2v-new-wave13")
WAVE4_GPU_AR = Path("/root/elden-r86-work/stage7-gpu-wave4/libEldenGpu.a")
STAGE5_BL_AR = Path("/root/elden-r86-work/stage5-w3-chain/r4c/kernel/backlight/libEldenBacklight.a")
WORK = Path("/root/elden-r86-work/stage7-fullstack-12p998g-m2v-new-wave14b")
OUT_WIN = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-12p998g-m2v-new-wave14b-20261202")
AUDIT_NAME = "audit-stage7-fullstack-12p998g-m2v-new-wave14b.json"
IMG_NAME = "boot-signed-fullstack-12p998g-m2v-new-wave14b.img"
TITLE = "FullStack-12.998G-M2V-New-7494126-Wave14b (Sandbox*+SyncBL+GOP+M2vNoLazy)"

LLVM_BIN = Path("/root/llvm-20/bin")
OBJDUMP = LLVM_BIN / "llvm-objdump"
OBJCOPY = LLVM_BIN / "llvm-objcopy"
LLVM_AR = LLVM_BIN / "llvm-ar"
LLVM_NM = LLVM_BIN / "llvm-nm"

PAYLOAD_SECTORS = 163840
EXPECTED_P15R3_BOOTSHIM_SHA = "34a99858ec2073071553af5b338bec6cd0a048d895f38828ddcbf8a4a7d42e99"
EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH = "408e2f320f5822063dca9028a53d37e76025938a"

# Trim redundant/non-essential flags to fit m2v-lazy-staging=0 within 1023 B while strictly preserving elden-gop-console:
# - elden-battery-profile, elden-ucsi-query, elden-pmic-notify (already trimmed in Wave 13)
# - eha (haptics already hard-locked 0/0), elden-usb-required (elden-usb-debug suffices)
TRIM_FLAGS = [
    "elden-battery-profile",
    "elden-ucsi-query",
    "elden-pmic-notify",
    "eha",
    "elden-usb-required",
]
COMPACT_FLAGS = {"ert=1": "ert", "epn=1": "epn", "emo=1": "emo=2", "eca=1": "eca", "etw=1": "etw"}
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


def count_fp_simd_ops(obj: Path) -> list[str]:
    dis = subprocess.check_output([str(OBJDUMP), "--disassemble", "--no-show-raw-insn", str(obj)], text=True)
    ops = re.findall(r"^\s*[0-9a-fA-F]+:\s+(.+)$", dis, re.M)
    assert ops, f"Empty disassembly for {obj}"
    return [s for s in ops if re.search(r"\b[vsdqhb][0-9]+(?:\b|\.)", s)]


def check_zero_fp_simd_diff(old_obj: Path, new_obj: Path, label: str):
    old_fp = count_fp_simd_ops(old_obj)
    new_fp = count_fp_simd_ops(new_obj)
    if len(new_fp) > len(old_fp):
        raise RuntimeError(f"FP/SIMD regression in {label}: old={len(old_fp)} new={len(new_fp)} sample={new_fp[:5]}")


def check_strict_zero_fp_simd(obj: Path, label: str):
    bad = count_fp_simd_ops(obj)
    if bad:
        raise RuntimeError(f"Non-scalar FP/SIMD in {label}: {bad[:5]}")
    if "__DATA/__mod_init_func" in sections(obj):
        raise RuntimeError(f"Forbidden __DATA/__mod_init_func in {label}")


def compile_cxx_cc1(job_suffix: str, src: Path, obj: Path, extra_includes, out: Path, label: str, extra_defines=None):
    cap = json.loads((BASE_NATIVE / "capture.json").read_text())
    res = json.loads((BASE_NATIVE / "build/results.json").read_text())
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
    extra += ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    cmd = cmd[:ins] + extra + cmd[ins:]
    old = job["file"].split("/research/", 1)[0]
    project = BASE_NATIVE / "build/project"
    cwd = Path(re.sub(re.escape(old) + r"/(research/)?", lambda m: str(project) + ("/records/" if m[1] else "/"), job["directory"]))
    if not cwd.exists():
        cwd = out
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    run(cmd, label + "-compile", out, cwd=cwd, env=env)


def once(text: str, old: str, new: str, label: str) -> str:
    if text.count(old) != 1:
        raise RuntimeError(f"Anchor mismatch ({text.count(old)}) for {label}")
    return text.replace(old, new, 1)


def patch_xnu_wave14(name: str, raw: bytes) -> bytes:
    text = raw.decode("utf-8", errors="surrogateescape")
    if name == "IOUserClient.cpp":
        # Verify zzwb-native-sandbox-grant-set-properties is already active
        assert "native_sandbox_grant(OSDynamicCast(IOService, entry))" in text, "Missing zzwb setProperties grant"
        text = once(
            text,
            '\tOSString * list = OSDynamicCast(OSString, service->getProperty("NativeSandboxGrantProcess"));\n'
            '\tchar name[17] = {};\n'
            '\tif (!list) {\n'
            '\t\treturn false;\n'
            '\t}\n',
            '\tOSString * list = OSDynamicCast(OSString, service->getProperty("NativeSandboxGrantProcess"));\n'
            '\tchar name[17] = {};\n'
            '\tif (!list) {\n'
            '\t\treturn false;\n'
            '\t}\n'
            '\tif (list->isEqualTo("*")) {\n'
            '\t\treturn true;\n'
            '\t}\n',
            "IOUserClient wildcard",
        )
        text = once(
            text,
            '\treturn false;\n}\n\nkern_return_t\nis_io_service_open_extended(',
            '\treturn false;\n}\n\n'
            'extern "C" boolean_t native_adreno_connect_granted(io_object_t obj);\n'
            'extern "C" boolean_t\n'
            'native_adreno_connect_granted(io_object_t obj)\n'
            '{\n'
            '\tIOUserClient * client = OSDynamicCast(IOUserClient, (OSObject *) obj);\n'
            '\treturn client && 0 == strcmp(client->getMetaClass()->getClassName(), "AGXDeviceUserClient");\n'
            '}\n\n'
            'kern_return_t\nis_io_service_open_extended(',
            "IOUserClient native_adreno_connect_granted",
        )
    elif name == "iokit_rpc.c":
        text = once(
            text,
            'MIGEXTERN io_object_t\n'
            'iokit_lookup_connect_port(\n'
            '\tipc_port_t      port)\n'
            '{\n'
            '\treturn iokit_lookup_io_object(port, IKOT_IOKIT_CONNECT);\n'
            '}\n',
            'MIGEXTERN io_object_t\n'
            'iokit_lookup_connect_port(\n'
            '\tipc_port_t      port)\n'
            '{\n'
            '\treturn iokit_lookup_io_object(port, IKOT_IOKIT_CONNECT);\n'
            '}\n\n'
            'extern boolean_t native_adreno_connect_granted(io_object_t obj);\n'
            'boolean_t native_kobj_map_grant(ipc_port_t port, mach_msg_id_t msgh_id);\n'
            'boolean_t\n'
            'native_kobj_map_grant(ipc_port_t port, mach_msg_id_t msgh_id)\n'
            '{\n'
            '\tif ((msgh_id != 2863 && msgh_id != 2864) || !IP_VALID(port)) {\n'
            '\t\treturn FALSE;\n'
            '\t}\n'
            '\tio_object_t obj = iokit_lookup_connect_port(port);\n'
            '\tif (!obj) {\n'
            '\t\treturn FALSE;\n'
            '\t}\n'
            '\tboolean_t granted = native_adreno_connect_granted(obj);\n'
            '\tiokit_remove_connect_reference(obj);\n'
            '\treturn granted;\n'
            '}\n',
            "iokit_rpc native_kobj_map_grant",
        )
    elif name == "ipc_kobject.c":
        text = once(
            text,
            '#include <ipc/ipc_port.h>\n',
            '#include <ipc/ipc_port.h>\n\nextern boolean_t native_kobj_map_grant(ipc_port_t port, mach_msg_id_t msgh_id);\n',
            "ipc_kobject extern",
        )
        # CRITICAL: preserve xnu-10063.141.1 native condition (idx != KOBJ_IDX_NOT_SET && !bitstr_test)
        text = once(
            text,
            '\tif (filter_mask != NULL &&\n'
            '\t    idx != KOBJ_IDX_NOT_SET &&\n'
            '\t    !bitstr_test(filter_mask, idx) &&\n'
            '\t    mac_task_kobj_msg_evaluate != NULL) {\n',
            '\tif (filter_mask != NULL &&\n'
            '\t    idx != KOBJ_IDX_NOT_SET &&\n'
            '\t    !bitstr_test(filter_mask, idx) &&\n'
            '\t    mac_task_kobj_msg_evaluate != NULL &&\n'
            '\t    !native_kobj_map_grant(port, request_msgh_id)) {\n',
            "ipc_kobject xnu-10063 filter grant",
        )
    elif name == "kern_newsysctl.c":
        text = once(
            text,
            '#if CONFIG_MACF\n'
            '\tif (!from_kernel) {\n'
            '\t\terror = mac_system_check_sysctlbyname(kauth_cred_get(),\n',
            '#if CONFIG_MACF\n'
            '\tconst bool page_size_read = namelen == 2 && name[0] == CTL_HW && name[1] == HW_PAGESIZE && req->newptr == USER_ADDR_NULL;\n'
            '\tif (!from_kernel && !page_size_read) {\n'
            '\t\terror = mac_system_check_sysctlbyname(kauth_cred_get(),\n',
            "kern_newsysctl hw.pagesize",
        )
    else:
        raise ValueError(name)
    return text.encode("utf-8", errors="surrogateescape")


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

    # ------------------------------------------------------------------
    # 1. Isolated XNU-10063.141.1 rebuild (4 units: 934, 216, 77, 602)
    # ------------------------------------------------------------------
    xnu_dir = WORK / "xnu_wave14"
    xnu_src = xnu_dir / "source"
    xnu_src.mkdir(parents=True)
    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    xcap = json.loads((BASE_XNU / "capture.json").read_text())
    clean_xnu = Path("/root/elden-r86-work/clean-bt-kernel-linux2/xnu")
    base_ov_path = Path(xres["934"]["command"][xres["934"]["command"].index("-ivfsoverlay") + 1])
    base_ov = json.loads(base_ov_path.read_text())
    suffixes = {
        "IOUserClient.cpp": "/iokit/Kernel/IOUserClient.cpp",
        "iokit_rpc.c": "/osfmk/device/iokit_rpc.c",
        "ipc_kobject.c": "/osfmk/kern/ipc_kobject.c",
        "kern_newsysctl.c": "/bsd/kern/kern_newsysctl.c",
    }
    derived = {}
    for name, suffix in suffixes.items():
        paths = sorted({x["external-contents"] for x in base_ov["roots"] if x["name"].endswith(suffix)})
        assert len(paths) >= 1, f"Missing {name} in VFS overlay"
        orig = Path(paths[0])
        patched = patch_xnu_wave14(name, orig.read_bytes())
        dst = xnu_src / name
        dst.write_bytes(patched)
        for p in paths:
            derived[p] = str(dst)
    new_ov = json.loads(json.dumps(base_ov))
    for entry in new_ov["roots"]:
        if entry["external-contents"] in derived:
            entry["external-contents"] = derived[entry["external-contents"]]
    ov_path = xnu_dir / "wave14-sandbox-overlay.json"
    ov_path.write_text(json.dumps(new_ov, indent=2) + "\n")

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    xnu_wave14_targets = (
        (934, "IOUserClient", "934-attempt1.cpo"),
        (216, "iokit_rpc", "216-attempt1.o"),
        (77, "ipc_kobject", "77-attempt1.o"),
        (602, "kern_newsysctl", "602-attempt1.o"),
    )
    xnu_wave14_objs = {}
    for idx, name, old_name in xnu_wave14_targets:
        old_obj = BASE_XNU / "build/objects" / old_name
        out_obj = xnu_dir / f"{name}.o"
        cmd = list(xres[str(idx)]["command"])
        cmd[cmd.index("-ivfsoverlay") + 1] = str(ov_path)
        cmd[cmd.index("-o") + 1] = str(out_obj)
        ins_x = cmd.index("-o")
        cmd = cmd[:ins_x] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + cmd[ins_x:]
        for flag in ("-dependency-file", "-serialize-diagnostic-file"):
            if flag in cmd:
                cmd[cmd.index(flag) + 1] = str(xnu_dir / f"{name}{flag}.out")
        cwd = clean_xnu / "build/project/records" / xcap["jobs"][idx]["directory"].split("/research/", 1)[1]
        run(cmd, f"xnu-{name}", xnu_dir, cwd=cwd, env=env)
        assert sections(out_obj).get("__DATA/__mod_init_func") == sections(old_obj).get("__DATA/__mod_init_func")
        check_zero_fp_simd_diff(old_obj, out_obj, name)
        xnu_wave14_objs[idx] = (old_obj, out_obj)
        print(f"[OK] XNU {name}.o ({idx}): {sha_file(out_obj)}")

    # ------------------------------------------------------------------
    # 2. Incremental scalar rebuild of EldenGpuRuntime.o (NativeSandboxGrantProcess="*")
    # ------------------------------------------------------------------
    gpu_dir = WORK / "gpu"
    gpu_dir.mkdir(parents=True)
    gpu_cpp_bytes = gpu_rt_src.board()
    assert b'service->setProperty("NativeSandboxGrantProcess","*");' in gpu_cpp_bytes
    gpu_cpp = gpu_dir / "EldenGpuRuntime.cpp"
    gpu_cpp.write_bytes(gpu_cpp_bytes)
    gpu_rt_o = gpu_dir / "EldenGpuRuntime.o"
    gpu_incs = [
        P1R7_KERNEL / "pinned_inc",
        P1R7_KERNEL,
        WORKTREE / "drivers/EldenGpu",
        WORKTREE / "drivers/EldenGpu/upstream",
        WORKTREE / "soc/sm8750/include",
    ]
    compile_cxx_cc1("/NativeLegacyDisplay.cpp", gpu_cpp, gpu_rt_o, gpu_incs, gpu_dir, "EldenGpuRuntime")
    check_strict_zero_fp_simd(gpu_rt_o, "EldenGpuRuntime.o")
    assert b"NativeSandboxGrantProcess" in gpu_rt_o.read_bytes()
    assert b"WidgetRenderer_Default" not in gpu_rt_o.read_bytes()
    gpu_ar_dir = gpu_dir / "ar"
    gpu_ar_dir.mkdir()
    run([LLVM_AR, "x", str(WAVE4_GPU_AR)], "gpu-extract", gpu_dir, cwd=gpu_ar_dir)
    shutil.copy2(gpu_rt_o, gpu_ar_dir / "EldenGpuRuntime.o")
    gpu_members = sorted(p.name for p in gpu_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_gpu_ar = gpu_dir / "libEldenGpu.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_gpu_ar, *gpu_members], "gpu-ar", gpu_dir, cwd=gpu_ar_dir)
    print(f"[OK] libEldenGpu.a rebuilt (NativeSandboxGrantProcess='*', 0 FP/SIMD): {sha_file(new_gpu_ar)}")

    # ------------------------------------------------------------------
    # 3. Incremental scalar rebuild of BacklightRuntime.late.o (sync publish(goal))
    # ------------------------------------------------------------------
    bl_dir = WORK / "backlight"
    bl_gen = bl_dir / "gen"
    bl_gen.mkdir(parents=True)
    spec = importlib.util.spec_from_file_location("cam_shared_bus", WORKTREE / "drivers/EldenCamera/SharedBusSource.py")
    sbus_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sbus_mod)
    sbus_data, _ = sbus_mod.derive("pd-power")
    assert "publish((uint32_t)(packed&0xffffu));" in sbus_data["BacklightRuntime.cpp"]
    for fname, content in sbus_data.items():
        (bl_gen / fname).write_text(content, encoding="utf-8")
    bl_incs = [
        bl_gen,
        WORKTREE / "drivers/EldenBacklight",
        WORKTREE / "profiles/v91/sources/backlight",
        WORKTREE / "profiles/v91/sources/backlight-generated",
        WORKTREE / "drivers/EldenPmicGlink",
        WORKTREE / "drivers/EldenCamera",
        WORKTREE / "package",
        WORKTREE / "soc/sm8750/include",
    ]
    bl_raw_o = bl_dir / "BacklightRuntime.raw.o"
    bl_late_o = bl_dir / "BacklightRuntime.late.o"
    compile_cxx_cc1("/NativeHidInput.cpp", bl_gen / "BacklightRuntime.cpp", bl_raw_o, bl_incs, bl_dir, "BacklightRuntime")
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_BacklightRuntime.cpp",
        bl_raw_o,
        bl_late_o,
    ], "bl-objcopy", bl_dir, cwd=bl_dir)
    check_strict_zero_fp_simd(bl_late_o, "BacklightRuntime.late.o")
    bl_ar_dir = bl_dir / "ar"
    bl_ar_dir.mkdir()
    run([LLVM_AR, "x", str(STAGE5_BL_AR)], "bl-extract", bl_dir, cwd=bl_ar_dir)
    shutil.copy2(bl_late_o, bl_ar_dir / "BacklightRuntime.late.o")
    bl_members = sorted(p.name for p in bl_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_bl_ar = bl_dir / "libEldenBacklight.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_bl_ar, *bl_members], "bl-ar", bl_dir, cwd=bl_ar_dir)
    print(f"[OK] libEldenBacklight.a rebuilt (sync publish(goal), 0 FP/SIMD): {sha_file(new_bl_ar)}")

    # ------------------------------------------------------------------
    # 4. Link native.macho (reuse Wave 13 kern_exec.o + OPT2 xnu_outside + Wave 14 objs)
    # ------------------------------------------------------------------
    w13_ke_obj = WAVE13_WORK / "kernel/kern_exec.o"
    assert w13_ke_obj.is_file(), f"Missing Wave 13 kern_exec.o: {w13_ke_obj}"
    old_ke_obj = S35_OBJS / "kern_exec.o"
    fl_repl = {str(old_ke_obj): str(w13_ke_obj)}
    xnu_outside_dir = OPT2_WORK / "xnu_outside"
    for idx, name in ((135, "zalloc"), (189, "vm_compressor"), (266, "pmap"), (268, "pmap_data"), (293, "arm_vm_init"), (303, "sleh"), (304, "start"), (309, "machine_routines")):
        fl_repl[str(BASE_XNU / "build/objects" / f"{idx}-attempt1.o")] = str(xnu_outside_dir / f"{name}.o")
    for idx, (old_obj, out_obj) in xnu_wave14_objs.items():
        fl_repl[str(old_obj)] = str(out_obj)

    fl_lines = S35_FL.read_text().splitlines()
    new_fl_lines = [fl_repl.get(l, l) for l in fl_lines]
    for idx, (_, out_obj) in xnu_wave14_objs.items():
        assert str(out_obj) in new_fl_lines, f"Wave 14 unit {idx} not substituted in link.filelist"
    new_fl = OUT / "link.filelist"
    new_fl.write_text("\n".join(new_fl_lines) + "\n")

    lcmd = json.loads((OPT2_WORK / "kernel/link-command.json").read_text())
    old_gpu_arg = "-Wl,-force_load,/root/elden-r86-work/stage7-gpu-p15-r3/kernel/libEldenGpu.a"
    old_bl_arg = "-Wl,-force_load,/root/elden-r86-work/stage5-w3-chain/r4c/kernel/backlight/libEldenBacklight.a"
    assert old_gpu_arg in lcmd and old_bl_arg in lcmd
    lcmd[lcmd.index(old_gpu_arg)] = "-Wl,-force_load," + str(new_gpu_ar)
    lcmd[lcmd.index(old_bl_arg)] = "-Wl,-force_load," + str(new_bl_ar)
    lcmd[lcmd.index(str(OPT2_WORK / "kernel/link.filelist"))] = str(new_fl)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    nm_out = subprocess.check_output([str(LLVM_NM), "-n", str(OUT / "native.macho")], text=True)
    for sym in ("_native_adreno_connect_granted", "_native_kobj_map_grant", "_pmap_adopt_outside_page", "_arm_vm_outside_range"):
        assert sym in nm_out, f"Missing symbol {sym} in native.macho"
    print(f"[OK] native.macho linked: {sha_file(OUT / 'native.macho')}")

    # ------------------------------------------------------------------
    # 5. Prelink (30/30 regions) & Entry transform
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

    # ------------------------------------------------------------------
    # 6. Package with proven Wave 13 UEFI-mem16g-outside.fd (12.998 GiB) + m2v-new 7494126
    # ------------------------------------------------------------------
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    assert UEFI_16G_FD.is_file() and sha_file(UEFI_16G_FD) == EXPECTED_UEFI_16G_SHA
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
    new_args = " ".join(kept + [
        "elden-gpu",
        f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon",
        "ecp=4",
        "m2v-lazy-staging=0",
    ])
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 1023, f"boot-args too long: {boot_args_bytes} B"
    assert "elden-gop-console" in new_args.split(), "elden-gop-console MUST be preserved!"
    assert "ebl=6" in new_args.split()
    assert "m2v-lazy-staging=0" in new_args.split()
    assert "m2v-trim-reserves=0" not in new_args.split()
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
        "wave": "wave14b",
        "m2v_payload": "m2v-new-7494126-wave13-20261202",
        "memory_layout": "12.998 GiB (Wave 13 proven, no static outside-RAM)",
        "uefi_fd": "UEFI-mem16g-outside.fd",
        "uefi_fd_sha256": EXPECTED_UEFI_16G_SHA,
        "elden_gop_console_preserved": True,
        "image_path": f"D:\\Desktop\\Git\\Patch\\Y700-Elden\\edl_work\\stage7-fullstack-12p998g-m2v-new-wave14b-20261202\\{IMG_NAME}",
        "image_sha256": checked.sha256,
        "session": session,
        "boot_args": new_args.replace("@SESSION@", session),
        "boot_args_bytes": boot_args_bytes,
        "rollback_index": checked.index,
        "footer_location": checked.location,
        "parent_boot_chain_location": parent_boot_chain_location,
        "original_regions_preserved": cnt,
        "zero_fp_simd_verified": True,
        "xnu_wave14_objs": {name: sha_file(xnu_wave14_objs[idx][1]) for idx, name, _ in xnu_wave14_targets},
        "gpu_archive_sha256": sha_file(new_gpu_ar),
        "backlight_archive_sha256": sha_file(new_bl_ar),
        "m2v_new_cdhashes": M2V_NEW_CDHASHES,
        "gpuaddon_files": sorted(gpu_manifest.keys()),
        "elden_haptics_has_limits": 0,
        "max_gain": [0, 0],
        "zero_audio": True,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] {IMG_NAME}: sha256={checked.sha256} session={session} boot_args={boot_args_bytes}B")


if __name__ == "__main__":
    main()
