#!/usr/bin/env python3
"""Wave 30b (AG-12 sched_clutch 8-Core SM8750 DF Starvation Cap): Single-variable
update on top of Wave 30a (7799a21) champion base:
  - Preserves 100% of Wave 30a (7799a21): AG-24 cross-SKU SMMU CR0 mask,
    AG-26 guardrails tooling, AG-22 efcc=1 charger gate (default efcc=0 SET=0),
    zero AppleUserHIDEventDriver, 5x IOProbeScore=10000 HID personalities,
    PMK8550 RTC wall-clock seed, PE_builtin_boot_args (507 B), Wave 27 PR #84
    GPU + Wave 26b INTF_1 anti-tearing + 13.822 GiB RAM + untouched UEFI FD.
  - Pure-scalar ARM64 incremental rebuild of ONLY sched_clutch.o (XNU unit 106):
      * Caps pending ageout bucket_load via AG-12 elden_sched_clutch_capped_load()
        to 2 * ELDEN_SM8750_CPU_COUNT (16) on both CONFIG_SCHED_EDGE and non-EDGE
        paths, preventing boot concurrency storms from starving Default (DF) tasks.
"""
from pathlib import Path
import gzip, hashlib, json, os, re, shutil, struct, subprocess, sys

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
    libexec_overlay_contract,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6, STAGE6_FILES, P15R3,
    PRELINK_TOOL, ORIG_KC, INPUTS,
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
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave27 import (
    PR84_ARTIFACTS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave25c4b_autorotate import (
    EXPECTED_NEW_LC_CDHASH as STRIPPED_LC_CDHASH,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave25c4i_autorotate import (
    EXPECTED_ORIG_LC_CDHASH,
    LOG_MARKER,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28_battery import (
    BASE_XNU,
    ORIG_BOOTARGS_OV,
    BUILTIN_BOOT_ARGS_STR,
    BUILTIN_BOOT_ARG_KEYS,
    MANDATORY_CMDLINE_TOKENS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave30a_smmu_cr0 import (
    WORK as WAVE30A_WORK,
    OUT_WIN as WAVE30A_OUT_WIN,
    IMG_NAME as WAVE30A_IMG_NAME,
)

ORIG_SCHED_CLUTCH_C = Path(
    "/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records/"
    "cpu-guard-20261111/tree/.cache/xnu-work/osfmk/kern/sched_clutch.c"
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave30b-sched-clutch")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave30b-sched-clutch-20261203"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave30b-sched-clutch.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave30b-sched-clutch.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave30b (SchedClutch-DFCap)"


def patch_sched_clutch_c(src_text: str) -> str:
    inc_anchor = "#include <sys/kdebug.h>"
    assert src_text.count(inc_anchor) == 1, "Unexpected sys/kdebug.h include count"
    out = src_text.replace(
        inc_anchor,
        inc_anchor + '\n#include "EldenSchedClutchPolicy.h"',
        1,
    )
    old_load = "\tint bucket_load = sched_clutch_global_bucket_load_get(clutch_bucket_group->scbg_bucket);"
    new_load = (
        "\tint bucket_load = sched_clutch_global_bucket_load_get(clutch_bucket_group->scbg_bucket);\n"
        "\tif (bucket_load > 0) {\n"
        "\t\tbucket_load = (int)elden_sched_clutch_capped_load((uint32_t)bucket_load, ELDEN_SM8750_CPU_COUNT);\n"
        "\t}"
    )
    assert out.count(old_load) == 2, f"Expected 2 bucket_load anchors, found {out.count(old_load)}"
    out = out.replace(old_load, new_load)
    return out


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

    # 2. Run AG-12 host unit test
    xnu_patch_dir = WORKTREE / "patches/xnu"
    host_test = OUT / "test_sched_clutch_policy"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(xnu_patch_dir),
        str(xnu_patch_dir / "TestSchedClutchPolicy.c"),
        "-o", str(host_test),
    ], "host-sched-test-compile", OUT)
    t_out = run([str(host_test)], "host-sched-test-run", OUT)
    assert "ALL WAVE 30B SCHED_CLUTCH POLICY HOST UNIT TESTS PASSED" in t_out
    print("[OK] TestSchedClutchPolicy host unit test PASSED")

    # 3. Pure-scalar ARM64 rebuild of sched_clutch.o (unit 106)
    assert ORIG_SCHED_CLUTCH_C.is_file()
    patched_sc_c = OUT / "sched_clutch.c"
    patched_sc_c.write_text(
        patch_sched_clutch_c(ORIG_SCHED_CLUTCH_C.read_text(encoding="utf-8")),
        encoding="utf-8",
    )

    sc_ov = json.loads(ORIG_BOOTARGS_OV.read_text())
    swapped = 0
    def patch_ov(nodes):
        nonlocal swapped
        for n in nodes:
            if n.get("type") == "file" and Path(n["name"]).name == "sched_clutch.c":
                n["external-contents"] = str(patched_sc_c)
                swapped += 1
            if "contents" in n:
                patch_ov(n["contents"])
    patch_ov(sc_ov["roots"])
    assert swapped >= 1, "Failed to swap sched_clutch.c in source-overlay.json"
    sc_ov["fallthrough"] = True
    sc_ov_path = OUT / "sched_clutch.overlay.json"
    sc_ov_path.write_text(json.dumps(sc_ov, indent=2) + "\n")

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    new_sc_obj = OUT / "sched_clutch.o"
    sc_cmd = list(xres["106"]["command"])
    sc_cmd[sc_cmd.index("-ivfsoverlay") + 1] = str(sc_ov_path)
    sc_cmd[sc_cmd.index("-o") + 1] = str(new_sc_obj)
    osfmk_dev_dir = Path(
        "/root/elden-r86-work/clean-bt-kernel-linux2/xnu/build/project/records/"
        "cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT"
    )
    ins = sc_cmd.index("-cc1") + 1
    sc_cmd = (
        sc_cmd[:ins]
        + ["-I", str(xnu_patch_dir), "-I", str(osfmk_dev_dir)]
        + sc_cmd[ins:]
        + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"]
    )
    run(sc_cmd, "sched-clutch-compile", OUT, cwd=osfmk_dev_dir if osfmk_dev_dir.is_dir() else OUT, env=env)

    assert not any(k.endswith("/__mod_init_func") for k in sections(new_sc_obj))
    orig_sc_obj = BASE_XNU / "build/objects/106-attempt1.o"
    assert orig_sc_obj.is_file()
    check_zero_fp_simd_diff(orig_sc_obj, new_sc_obj, "sched_clutch.o")
    new_sc_sha = sha_file(new_sc_obj)
    old_sc_sha = sha_file(orig_sc_obj)
    assert new_sc_sha != old_sc_sha, "sched_clutch.o SHA256 did not change!"
    print(f"[OK] sched_clutch.o rebuilt (0 FP/SIMD, 0 mod_init): {new_sc_sha[:16]}... (old={old_sc_sha[:16]}...)")

    # 4. Update link.filelist (swap ONLY 106-attempt1.o -> sched_clutch.o) & relink
    w30a_lcmd = json.loads((WAVE30A_WORK / "kernel/link-command.json").read_text())
    fl_idx = next(i for i, x in enumerate(w30a_lcmd) if x.endswith("link.filelist"))
    old_fl = Path(w30a_lcmd[fl_idx])
    fl_lines = old_fl.read_text(encoding="utf-8").splitlines()
    new_fl_lines = [str(new_sc_obj) if l.endswith("/106-attempt1.o") else l for l in fl_lines]
    assert str(new_sc_obj) in new_fl_lines
    new_fl = OUT / "link.filelist"
    new_fl.write_text("\n".join(new_fl_lines) + "\n", encoding="utf-8")

    lcmd = list(w30a_lcmd)
    lcmd[fl_idx] = str(new_fl)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        NEW_CONSUMER_DESC,
        b"ELDEN_TOUCH_PERSONALITY",
        b"ELDEN_CHARGER_EFCC_GATE",
        b"ELDEN_BATTERY published cycle=",
        BUILTIN_BOOT_ARGS_STR.encode("ascii"),
        LOG_MARKER.encode("ascii"),
        b"ELDEN_RTC wall-clock",
        bytes.fromhex(PR84_ARTIFACTS["adrenoprobed"]["cdhash"]),
    ):
        assert marker in native_bytes
    w30b_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified: {w30b_native_sha}")

    # Prelink + entry transform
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
    w30b_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w30b_entry_sha}")

    # 5. Reuse Wave 30a's UNMODIFIED ADT, TrustCache, and PR #84 GPUAddon
    w30a_img = WAVE30A_OUT_WIN / WAVE30A_IMG_NAME
    w30a_img_sha = sha_file(w30a_img)
    w30a_raw = w30a_img.read_bytes()
    w30a_ksz = struct.unpack_from("<I", w30a_raw, 8)[0]
    w30a_decomp = gzip.decompress(w30a_raw[4096:4096 + w30a_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w30a_fat = Fat(w30a_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w30a_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w30a_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w30a_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
    assert bytes.fromhex(EXPECTED_ORIG_LC_CDHASH) in trust_bytes
    assert bytes.fromhex(STRIPPED_LC_CDHASH) not in trust_bytes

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

    # 6. Boot-args (identical 507 B champion default)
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

    template = (
        base_template
        .replace(f'args = "{old_args}"', f'args = "{new_args}"', 1)
        .replace(f'title = "{old_title}"', f'title = "{TITLE}"', 1)
    )
    identity = (
        entry_kernel.read_bytes() + template.encode() + adt_bytes
        + hashlib.sha256(trust_bytes).digest() + hashlib.sha256(gpuaddon_bytes).digest()
    )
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

    rb_raw = out_img.read_bytes()
    rb_ksz = struct.unpack_from("<I", rb_raw, 8)[0]
    rb_decomp = gzip.decompress(rb_raw[4096:4096 + rb_ksz])
    assert rb_decomp[:len(shim)] == shim
    assert rb_decomp[len(shim):len(shim) + len(uefi_bytes)] == uefi_bytes
    rb_fat = Fat(rb_decomp[len(shim) + len(uefi_bytes):])
    assert rb_fat.read("EFI/UniXNU/Payloads/kernel.macho") == ek_bytes

    out_win_display = str(OUT_WIN).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "flashed_to_device": False,
        "wave": "wave30b-sched-clutch",
        "baseline_commit": "7799a21",
        "baseline_wave30a_sha256": w30a_img_sha,
        "sched_clutch_df_cap": {
            "sm8750_cpu_count": 8,
            "bucket_load_cap": 16,
            "host_unit_test_passed": True,
        },
        "rebuilt_scalar_objects": {
            "sched_clutch.o": new_sc_sha,
            "106-attempt1.o": old_sc_sha,
            "native.macho": w30b_native_sha,
            "entry_kernel.macho": w30b_entry_sha,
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
        "elden_haptics_has_limits": 0,
        "max_gain": [0, 0],
        "zero_audio": True,
    }
    (OUT_WIN / AUDIT_NAME).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(
        f"[PASS] {IMG_NAME}: sha256={checked.sha256} session={session} "
        f"boot_args={boot_args_bytes}B sched_clutch_cap=16(8c)"
    )


if __name__ == "__main__":
    main()
