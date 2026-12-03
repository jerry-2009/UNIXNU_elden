#!/usr/bin/env python3
"""Wave 26b (Neon): SM8750 DPU 12.0 verified INTF_0..INTF_3 read-only whitelist
probe + TLMM GPIO 86 hardware TE fallback waiter on top of Wave 26 (ad82376).

Strictly read-only (0 MMIO writes), pure-scalar ARM64 (-target-feature -neon
-fp-armv8, 0 FP/SIMD regression, 0 new __DATA,__mod_init_func).
"""
from pathlib import Path
import gzip, hashlib, json, os, re, shutil, struct, subprocess, sys

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
OBJCOPY = LLVM_BIN / "llvm-objcopy"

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
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave24c_kbd_bt import (
    NEW_CONSUMER_DESC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_new_wave26_tearwait import (
    WORK as WAVE26_WORK,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-new-wave26b-tearwait-active")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-new-wave26b-tearwait-active-20261203"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-new-wave26b-tearwait-active.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-new-wave26b-tearwait-active.json"
TITLE = "FullStack-13.822G-M2V-New-7494126-Wave26b (MdpLineWaiter-Active)"


def main():
    OUT = WORK / "kernel"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    waiter_h = WORKTREE / "profiles/v104-display-cache/sources/EldenMdpLineWaiter.h"
    disp_src = WORKTREE / "profiles/v104-display-cache/sources/NativeLegacyDisplay.cpp"
    assert waiter_h.is_file() and disp_src.is_file()
    wh_text = waiter_h.read_text(encoding="utf-8")
    for req in ("0x0AE35000ull", "0x0AE36000ull", "0x0AE37000ull", "0x0AE38000ull", "0x0F156000ull", "ELDEN_TEAR_WAIT probe intf="):
        assert req in wh_text, f"Missing {req!r} in EldenMdpLineWaiter.h"

    dts_meta = verify_dts_wireless_nodes()
    shutdown_meta = verify_wave19_shutdown_bindfs()

    assert LAYER1_PATCH.is_file() and UEFI_EARLYWDT_FD.is_file()
    uefi_fd_sha = sha_file(UEFI_EARLYWDT_FD)
    assert uefi_fd_sha == EXPECTED_UEFI_EARLYWDT_SHA
    uefi_fd_verify = verify_earlywdt_uefi_fd(UEFI_EARLYWDT_FD)
    print(f"[OK] Verified untouched Layer 1 UEFI FD: {UEFI_EARLYWDT_FD.name} ({uefi_fd_sha[:16]}...)")

    w26_lcmd = json.loads((WAVE26_WORK / "kernel/link-command.json").read_text())
    disp_args = [s for s in w26_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a")]
    assert len(disp_args) == 1
    old_disp_ar = Path(disp_args[0].split(",", 2)[2])
    assert old_disp_ar.is_file()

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
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    run(dcmd, "display-native-compile", OUT, cwd=disp_cwd, env=env)
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=__GLOBAL__sub_I_NativeLegacyDisplay.cpp",
        raw_disp_obj, new_disp_obj,
    ], "display-native-late", OUT)

    old_disp_obj = OUT / "NativeLegacyDisplay.late.old.o"
    old_disp_obj.write_bytes(subprocess.check_output([str(LLVM_AR), "p", str(old_disp_ar), "NativeLegacyDisplay.late.o"]))
    assert not any(k.endswith("/__mod_init_func") for k in sections(new_disp_obj))
    old_disp_sha = sha_file(old_disp_obj)
    new_disp_sha = sha_file(new_disp_obj)
    assert new_disp_sha != old_disp_sha
    check_zero_fp_simd_diff(old_disp_obj, new_disp_obj, "NativeLegacyDisplay.late.o")
    print(f"[OK] NativeLegacyDisplay.late.o rebuilt (0 FP/SIMD, 0 mod_init): {new_disp_sha} (old={old_disp_sha[:16]}...)")

    disp_ar_dir = OUT / "display_ar"
    disp_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_disp_ar)], "disp-extract", OUT, cwd=disp_ar_dir)
    shutil.copy2(new_disp_obj, disp_ar_dir / "NativeLegacyDisplay.late.o")
    disp_members = sorted(p.name for p in disp_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_disp_ar = disp_ar_dir / "libNativeLegacyDisplay.late.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_disp_ar, *disp_members], "disp-ar", OUT, cwd=disp_ar_dir)

    lcmd = list(w26_lcmd)
    lcmd[lcmd.index(disp_args[0])] = "-Wl,-force_load," + str(new_disp_ar)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    assert NEW_CONSUMER_DESC in native_bytes
    for needle in (
        b"ELDEN_TEAR_WAIT clk gcc_ahb=0x%x disp_ahb=0x%x",
        b"ELDEN_TEAR_WAIT probe intf=%u phys=0x%llx te_en=0x%x lc_en=0x%x lc=%u tear_en=0x%x tear_cnt=0x%x",
        b"ELDEN_TEAR_WAIT te_gpio=86 phys=0x%llx rises=%u period_ticks=%llu hz=%u",
        b"ELDEN_TEAR_WAIT init mode=3 te_gpio=86 hz=%u phys=0x%llx",
        b"(nehelper; locationd=disabled)",
    ):
        assert needle in native_bytes, f"Missing string {needle!r} in native.macho"
    w26b_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & binary-verified: {w26b_native_sha}")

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
    assert b"ELDEN_TEAR_WAIT probe intf=%u phys=0x%llx" in ek_bytes
    assert b"ELDEN_TEAR_WAIT init mode=3 te_gpio=86" in ek_bytes
    w26b_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w26b_entry_sha}")

    w25c1_img = EDL_WORK / "stage7-fullstack-13p822g-m2v-new-wave25c1-motion-20261202/boot-signed-fullstack-13p822g-m2v-new-wave25c1-motion.img"
    assert sha_file(w25c1_img) == "d63a8c32603a7c213a5a3a475747ff3b2479021ba2d7b943d8145c8bc8524a44"
    w25c1_raw_boot = w25c1_img.read_bytes()
    w25c1_ksize = struct.unpack_from("<I", w25c1_raw_boot, 8)[0]
    w25c1_decomp = gzip.decompress(w25c1_raw_boot[4096:4096 + w25c1_ksize])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w25c1_fat = Fat(w25c1_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w25c1_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w25c1_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w25c1_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    w25c1_audit = json.loads((w25c1_img.parent / "audit-stage7-fullstack-13p822g-m2v-new-wave25c1-motion.json").read_text())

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
    trim_w26 = set(TRIM_FLAGS) | {"elden-battery-current"}
    kept = [t for t in old_args.split() if t.partition("=")[0] not in trim_w26]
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
        "wave": "wave26b-tearwait-active",
        "baseline_commit": "ad82376",
        "image_path": f"{out_win_display}\\{IMG_NAME}",
        "image_sha256": checked.sha256,
        "session": session,
        "boot_args_bytes": boot_args_bytes,
        "rebuilt_scalar_objects": {
            "NativeLegacyDisplay.late.o": new_disp_sha,
            "NativeLegacyDisplay.late.old.o": old_disp_sha,
            "libNativeLegacyDisplay.late.a": sha_file(new_disp_ar),
            "native.macho": w26b_native_sha,
            "entry_kernel.macho": w26b_entry_sha,
            "zero_fp_simd_regression": True,
            "zero_new_mod_init_func": True,
            "original_regions_preserved": cnt,
        },
        "uefi_fd_sha256": uefi_fd_sha,
        "uefi_fd_untouched": True,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] {IMG_NAME}: sha256={checked.sha256} session={session} boot_args={boot_args_bytes}B")


if __name__ == "__main__":
    main()
