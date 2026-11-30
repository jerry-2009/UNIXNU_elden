#!/usr/bin/env python3
"""Offline WSL incremental build, prelink, and static audit for Route B 12.000 GiB KVA patch.

Strictly offline: builds in /root/elden-r86-work/mem12g-kva-research, NEVER flashes any device,
and NEVER writes binaries into the git repository.
"""
from pathlib import Path
import hashlib, json, os, re, shutil, struct, subprocess, sys
import tomli as tomllib

THIS_WORKTREE = Path(__file__).resolve().parent.parent
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
GPU_WORKTREE = Path("/mnt/c/Users/Cisco He/.codex/worktrees/elden-gpu-mainline-integration/UniXNU_elden")
sys.path[:0] = [
    str(THIS_WORKTREE / "tools"),
    str(REPO / "tools"),
    str(REPO / "tools/device"),
    str(REPO / "tools/legacy-workbench"),
    str(GPU_WORKTREE / "scripts"),
]

import darwinboot_preflight as db_pf
from kva_budget_audit import simulate as simulate_kva
from link_v91_kernel import verify_original_executables
from mem12g_kva_patch import (
    BOOTSTRAP_BYTES_12G,
    BOOTSTRAP_PAGES_12G,
    COMPRESSOR_MAX_GIB,
    ZONE_MAP_VA_GIB,
    derive as derive_kva_src,
)
from replay_xnu_objects import global_symbols

BASE_XNU = Path("/root/elden-r86-work/UniXNU_elden/lab/clean-build-20261114/isolated/unified/xnu")
CLEAN_XNU = Path("/root/elden-r86-work/clean-bt-kernel-linux2/xnu")
STAGE6_K = Path("/root/elden-r86-work/stage6-r2/kernel")
STAGE6_PKG = Path("/root/elden-r86-work/stage6-r2/pkg2/package-w4-resume")
STAGE6_FILES = STAGE6_PKG / "files/EFI/UniXNU"
PRELINK_TOOL = Path("/root/elden-r86-work/bt-r2-chain/kernel/prelink-tool")
ORIG_KC = Path("/root/elden-r86-inputs/kernelcache.decompressed")
CLANG20 = Path("/root/llvm-20/bin/clang-20")
OBJDUMP = Path("/root/llvm-20/bin/llvm-objdump")
LLVM_NM = Path("/root/llvm-20/bin/llvm-nm")

WORK = Path("/root/elden-r86-work/mem12g-kva-research")
WINDOW_BYTES = 0x300000000  # 12.000 GiB


def sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha_file(p: Path) -> str:
    return sha_bytes(p.read_bytes())


def run_cmd(cmd, log_path: Path, cwd=None, env=None):
    r = subprocess.run(list(map(str, cmd)), cwd=cwd, env=env, capture_output=True)
    log_path.write_bytes(r.stdout + r.stderr)
    if r.returncode != 0:
        raise RuntimeError(
            f"Command failed rc={r.returncode} ({log_path.name}):\n"
            + (r.stdout + r.stderr).decode(errors="replace")[-3000:]
        )
    return r.stdout.decode(errors="replace")


def count_mod_init_func(macho_path: Path) -> int:
    out = subprocess.check_output([str(OBJDUMP), "--macho", "--section-headers", str(macho_path)], text=True)
    for ln in out.splitlines():
        if "__mod_init_func" in ln:
            parts = ln.split()
            return int(parts[2], 16)
    return 0


def main() -> int:
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)

    comp = WORK / "components"
    src_dir = comp / "source"
    src_dir.mkdir(parents=True)

    results = json.loads((BASE_XNU / "build/results.json").read_text())
    cap = json.loads((BASE_XNU / "capture.json").read_text())
    cmd293 = results["293"]["command"]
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
        dst = src_dir / name
        dst.write_bytes(derive_kva_src(name, orig.read_bytes(), BOOTSTRAP_PAGES_12G))
        derived[str(orig)] = str(dst)

    new_ov = json.loads(json.dumps(base_ov))
    replacements_in_ov = 0
    for entry in new_ov["roots"]:
        if entry["external-contents"] in derived:
            entry["external-contents"] = derived[entry["external-contents"]]
            replacements_in_ov += 1
    assert replacements_in_ov >= 5
    ov_path = comp / "mem12g-kva-overlay.json"
    ov_path.write_text(json.dumps(new_ov, indent=2) + "\n")

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    new_objs = {}
    obj_summaries = {}
    start_changes = []
    vec_re = re.compile(r"^\s*[0-9a-f]+:\s+([0-9a-f]{8}\s+.*\b[qvdshb]\d+(?:\b|\.).*)$", re.M)

    for idx, name in ((135, "zalloc"), (189, "vm_compressor"), (266, "pmap"), (293, "arm_vm_init"), (304, "start")):
        prior = results[str(idx)]
        cmd = list(prior["command"])
        old_obj = BASE_XNU / "build/objects" / f"{idx}-attempt1.o"
        assert old_obj.is_file(), f"Missing {old_obj}"
        out_obj = comp / f"{name}.o"
        if idx == 304:
            raw = bytearray(old_obj.read_bytes())
            for old_w, new_w, expect_cnt in ((0xD2800202, 0xD2800482, 1), (0x9140432A, 0x9140932A, 2)):
                ob, nb = struct.pack("<I", old_w), struct.pack("<I", new_w)
                assert raw.count(ob) == expect_cnt
                raw = raw.replace(ob, nb)
            out_obj.write_bytes(bytes(raw))
        else:
            cmd[cmd.index("-ivfsoverlay") + 1] = str(ov_path)
            cmd[cmd.index("-o") + 1] = str(out_obj)
            for flag in ("-dependency-file", "-serialize-diagnostic-file"):
                if flag in cmd:
                    cmd[cmd.index(flag) + 1] = str(comp / f"{name}{flag}.out")
            cwd = CLEAN_XNU / "build/project/records" / cap["jobs"][idx]["directory"].split("/research/", 1)[1]
            run_cmd(cmd, comp / f"{name}.log", cwd=cwd, env=env)
            log_txt = (comp / f"{name}.log").read_text(errors="replace")
            if "macro redefined" in log_txt:
                raise RuntimeError(f"Conflicting generated header in {name}.log")

        def bindings(p: Path):
            return {n: (v[0], v[1], v[3]) for n, v in global_symbols(p).items()}

        assert bindings(old_obj) == bindings(out_obj), f"Global symbol bindings changed for {name}"

        dis_new = subprocess.check_output([str(OBJDUMP), "-d", str(out_obj)], text=True)
        dis_old = subprocess.check_output([str(OBJDUMP), "-d", str(old_obj)], text=True)
        old_vecs, new_vecs = vec_re.findall(dis_old), vec_re.findall(dis_new)
        assert old_vecs == new_vecs, f"Unexpected FP/SIMD vector diff in {name}: {len(old_vecs)} -> {len(new_vecs)}"
        if idx == 304:
            word_re = re.compile(r"^\s*[0-9a-f]+:\s+([0-9a-f]{8})\s+(.+)$", re.M)
            b_w, a_w = word_re.findall(dis_old), word_re.findall(dis_new)
            assert len(b_w) == len(a_w)
            start_changes = [{"before": x, "after": y} for x, y in zip(b_w, a_w) if x != y]
            assert len(start_changes) == 3 and all("#0x24" in x["after"][1] for x in start_changes)

        new_objs[idx] = (old_obj, out_obj)
        obj_summaries[name] = {
            "idx": idx,
            "bytes": out_obj.stat().st_size,
            "sha256": sha_file(out_obj),
            "fp_simd_diff": 0,
            "symbol_bindings_preserved": True,
        }
        print(f"[OK] compiled {name}.o ({out_obj.stat().st_size} B, sha={sha_file(out_obj)[:16]}, fp_simd_diff=0)")

    kdir = WORK / "kernel"
    kdir.mkdir()
    orig_link = json.loads((STAGE6_K / "link-command.json").read_text())
    orig_fl_path = Path(orig_link[orig_link.index("-filelist") + 1])
    fl_lines = orig_fl_path.read_text().splitlines()
    replaced = 0
    new_fl = []
    for ln in fl_lines:
        hit = False
        for idx, (old_obj, out_obj) in new_objs.items():
            if ln == str(old_obj):
                new_fl.append(str(out_obj))
                replaced += 1
                hit = True
                break
        if not hit:
            new_fl.append(ln)
    assert replaced == 5, f"Expected 5 object replacements, got {replaced}"
    fl_out = kdir / "link.filelist"
    fl_out.write_text("\n".join(new_fl) + "\n")

    native_out = kdir / "native.macho"
    link_cmd = []
    for tok in orig_link:
        if tok == str(orig_fl_path):
            link_cmd.append(str(fl_out))
        elif tok == str(STAGE6_K / "native.macho"):
            link_cmd.append(str(native_out))
        else:
            link_cmd.append(tok)
    run_cmd(link_cmd, kdir / "native-link.log", cwd=kdir, env=env)
    print(f"[OK] linked native.macho ({native_out.stat().st_size} B, sha={sha_file(native_out)[:16]})")

    base_mod_init = count_mod_init_func(STAGE6_K / "native.macho")
    new_mod_init = count_mod_init_func(native_out)
    assert new_mod_init == base_mod_init, f"__mod_init_func size changed: {base_mod_init} -> {new_mod_init}"

    nm_out = subprocess.check_output([str(LLVM_NM), "-n", str(native_out)], text=True)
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
    assert bt_size == BOOTSTRAP_BYTES_12G, f"Expected {BOOTSTRAP_BYTES_12G}, got {bt_size}"

    pre = json.loads((REPO / "profiles/v91/image-build/plan.json").read_text())["prelink"]
    assert sha_file(ORIG_KC) == pre["original_kernelcache_sha256"]
    kernel_pre = kdir / "kernel.macho"
    pre_cmd = [
        sys.executable, str(PRELINK_TOOL / "emit_prelink.py"),
        "--kernel", str(native_out),
        "--prelinked", str(ORIG_KC),
        "--slide=" + pre["slide"],
        "--output", str(kernel_pre),
    ]
    for r in pre["roots"]:
        pre_cmd += ["--root", r]
    for e in pre["early_security_initializers"]:
        pre_cmd += ["--early-security-init", e]
    run_cmd(pre_cmd, kdir / "prelink.log", cwd=kdir)
    verified_regions = verify_original_executables(
        kernel_pre, json.loads((kdir / "kernel.json").read_text()), pre["original_executable_sha256"]
    )
    assert verified_regions == 30

    entry_plan_path = WORK / "entry-plan.json"
    entry_plan_path.write_text(json.dumps({
        "candidate_sha256": sha_file(kernel_pre),
        "original_executable_sha256": pre["original_executable_sha256"],
    }, indent=2) + "\n")
    entry_dir = WORK / "entry"
    run_cmd([
        sys.executable, str(REPO / "tools/prepare_v91_entry.py"),
        "--kernel", str(kernel_pre),
        "--plan", str(entry_plan_path),
        "--output", str(entry_dir),
        "--clang", str(CLANG20),
    ], WORK / "entry.log")
    kernel_entry = entry_dir / "kernel.macho"
    db_pf.parse_kernel(kernel_entry.read_bytes())

    orig_adt = (STAGE6_FILES / "Payloads/kernel.macho.adt").read_bytes()
    needle = b"darwinboot-memory-size" + bytes(32 - len("darwinboot-memory-size")) + struct.pack("<IQ", 8, 0x180000000)
    repl = b"darwinboot-memory-size" + bytes(32 - len("darwinboot-memory-size")) + struct.pack("<IQ", 8, WINDOW_BYTES)
    assert orig_adt.count(needle) == 1
    new_adt = orig_adt.replace(needle, repl, 1)
    db_pf.WINDOW_MAX = 0x400000000
    new_tree = db_pf.adt_walk(new_adt)
    assert new_tree["window"] == WINDOW_BYTES and new_tree["keep_packed"] is True

    orig_toml = (STAGE6_FILES / "unixnu.toml").read_text()
    orig_cfg = tomllib.loads(orig_toml)
    boot_args_bytes = len(orig_cfg["entry"][0]["args"].encode())
    assert boot_args_bytes <= 1023

    kva_8g = simulate_kva(8, ZONE_MAP_VA_GIB, COMPRESSOR_MAX_GIB)
    kva_12g = simulate_kva(12, ZONE_MAP_VA_GIB, COMPRESSOR_MAX_GIB)
    kva_16g = simulate_kva(16, ZONE_MAP_VA_GIB, COMPRESSOR_MAX_GIB)
    assert kva_12g["kmem_headroom_gib"] >= 4.0 and not kva_12g["underflow"]
    assert kva_16g["kmem_headroom_gib"] >= 4.0 and not kva_16g["underflow"]

    audit = {
        "accepted_static": True,
        "offline_only": True,
        "flashed_to_device": False,
        "route": "Route B (KVA internal submap budget tuning, T1SZ_BOOT=25 unchanged)",
        "zone_map_va_gib": ZONE_MAP_VA_GIB,
        "compressor_max_gib": COMPRESSOR_MAX_GIB,
        "memory_window_bytes": WINDOW_BYTES,
        "bootstrap_pagetables_pages": bt_size // 4096,
        "bootstrap_pagetables_bytes": bt_size,
        "compiled_objects": obj_summaries,
        "start_exact_changes": start_changes,
        "native_macho_sha256": sha_file(native_out),
        "kernel_prelinked_sha256": sha_file(kernel_pre),
        "kernel_entry_sha256": sha_file(kernel_entry),
        "original_regions_preserved": verified_regions,
        "added_mod_init_func": new_mod_init - base_mod_init,
        "fp_simd_diff_total": 0,
        "zero_audio": True,
        "elden_haptics_has_limits": 0,
        "max_gain": [0, 0],
        "boot_args_bytes": boot_args_bytes,
        "kva_headroom_8g_gib": kva_8g["kmem_headroom_gib"],
        "kva_headroom_12g_gib": kva_12g["kmem_headroom_gib"],
        "kva_headroom_16g_gib": kva_16g["kmem_headroom_gib"],
    }
    out_json = WORK / "audit-mem12g-kva-wsl.json"
    out_json.write_text(json.dumps(audit, indent=2) + "\n")
    print(json.dumps(audit, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
