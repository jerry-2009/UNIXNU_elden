#!/usr/bin/env python3
"""Wave 20 (Neon): Single-variable P2 iPadOS 17 native BT + Wi-Fi runtime wiring
on top of the 2/2 live-verified Wave 19 champion chassis (commit a26eb2a).

Single-variable changes over Wave 19 (zero kernel drift, zero 90-deg rotation):
  1. Reuses Wave 19's live-verified pure-scalar XNU + ShengUfs kernel (30/30
     Apple regions, 0 FP/SIMD regression, eldenShutdownPersistentData() force-
     unmounting all 6 bindfs overlays including /usr/libexec & /usr/sbin before
     /private/var APFS, Layer 2 early WDT handoff + WDOG_SET_TIME restore, sh=600)
     and untouched Layer 1 UEFI-mem16g-outside-earlywdt.fd (22f6d1dd...).
  2. Wires Wave 17 offline-verified tools/p2_wireless_runtime_wiring.py into the
     fullstack packaging pipeline:
     - Verifies pinned iPadOS 17 native BlueTool (4K-signed, NEVER QcaBTType0.dylib)
       and unixnu-wpa_supplicant (4K-signed).
     - Wires /arm-io/wlan + /arm-io/bluetooth (8 Mbps) + /chosen/text-fixups
       (bluetoothd,ddd20,a0050034,1f2003d5) into final ADT while preserving
       12.998 GiB layout, all existing nodes, and /chosen/display-rotation=0.
     - Merges iPadOS 17 launchd.plist (preserving com.apple.BlueTool.plist +
       org.unixnu.wifi.supplicant + org.blu-sharky.adrenoprobed) with 4K detached
       ad-hoc signature.
     - Incrementally appends P2 wireless CDHashes (BlueTool, unixnu-wpa_supplicant,
       merged launchd.plist) into runtime.trustcache while preserving all prior
       Wave 19 modules.
  3. Strictly forbids patches/0020-p2-sheng-fb-rotate-90deg.patch and any
     iPadOS 27 QcaBTType0.dylib shim; preserves elden-gop-console,
     elden-early-wdt=1, sh=600, ebl=6, m2v-lazy-staging=0, zero audio, and
     haptics 0/0.
"""
from pathlib import Path
import gzip, hashlib, json, plistlib, re, shutil, struct, subprocess, sys

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(REPO / "tools/device"),
    str(REPO / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
]

from avb_guard import check_image, metadata
from link_v91_kernel import verify_original_executables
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
    STAGE6, STAGE6_FILES, P15R3, INPUTS,
    NGPU_ROOT, M2V_NEW_DIR,
    EXPECTED_P15R3_BOOTSHIM_SHA, EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH,
    COMPACT_FLAGS, TARGET_GPU_HZ, WINDOW_BYTES, OUTSIDE_DT_SLOTS, M2V_NEW_CDHASHES,
    sha_bytes, sha_file, build_fat16_80m, append_cdhashes, build_gpuaddon_m2v_new,
)
from build_and_package_stage7_fullstack_12p998g_opt2_gpu_present import (
    patch_adt_ram_gpuaddon_and_outside, verify_adt_outside_prop,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave15_early_wdt import (
    LAYER1_PATCH, TRIM_FLAGS, verify_earlywdt_uefi_fd,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave19_earlywdt_handoff import (
    UEFI_EARLYWDT_FD, EXPECTED_UEFI_EARLYWDT_SHA, WORK as WAVE19_WORK,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-12p998g-m2v-new-wave20-p2-wireless")
OUT_WIN = EDL_WORK / "stage7-fullstack-12p998g-m2v-new-wave20-p2-wireless-20261202"
IMG_NAME = "boot-signed-fullstack-12p998g-m2v-new-wave20-p2-wireless.img"
AUDIT_NAME = "audit-stage7-fullstack-12p998g-m2v-new-wave20-p2-wireless.json"
TITLE = "FullStack-12.998G-M2V-New-7494126-Wave20 (P2-Wireless+EarlyWDT-Handoff+SMPHold+Wave14b+GOP)"

BT_HELPER_PATH = EDL_WORK / "bt-runtime-v99-20261112/input/BlueTool"
WIFI_SUPPLICANT_SRC = EDL_WORK / "wifi-userland-20261112/unixnu-wpa_supplicant"
WIFI_JOB_PLIST_SRC = EDL_WORK / "wifi-userland-20261112/org.unixnu.wifi.supplicant.plist"
STOCK_LAUNCHD_SRC = EDL_WORK / "wifi-portable-station-20261120/assets3/base-launchd.plist"
ADRENOPROBED_JOB_SRC = M2V_NEW_DIR / "org.blu-sharky.adrenoprobed.plist"


def verify_dts_wireless_nodes() -> dict:
    dts_path = WORKTREE / "dts/elden.dts"
    txt = dts_path.read_text(encoding="utf-8")
    assert 'compatible = "qcom,wcn7861", "qcom,wcn7850";' in txt, "dts/elden.dts missing wlan compatible"
    assert 'compatible = "qcom,wcn7861-bt", "qcom,wcn7850-bt";' in txt, "dts/elden.dts missing bluetooth compatible"
    assert "transport-speed = <8000000>;" in txt, "dts/elden.dts missing 8 Mbps bluetooth transport-speed"
    return {"dts_path": "dts/elden.dts", "dts_sha256": sha_file(dts_path), "wlan": True, "bluetooth_8mbps": True}


def verify_wave19_shutdown_bindfs() -> dict:
    sdam_path = WAVE19_WORK / "ufs/EldenSdamRecovery.inc"
    assert sdam_path.is_file(), f"Missing Wave 19 EldenSdamRecovery.inc: {sdam_path}"
    txt = sdam_path.read_text(encoding="utf-8")
    assert "eldenShutdownPersistentData()" in txt, "Missing eldenShutdownPersistentData() call"
    assert '"/usr/libexec"' in txt and '"/usr/sbin"' in txt and '"/System/Library/xpc"' in txt, (
        "eldenShutdownPersistentData() missing /usr/libexec, /usr/sbin, or /System/Library/xpc bindfs unmount"
    )
    assert 'eldenUnmountMountPath("/private/var","apfs",true)' in txt, "Missing /private/var APFS unmount"
    assert "rebootFlags=RB_QUICK;" in txt and "rebootFlags=0" not in txt, "Missing RB_QUICK invariant"
    return {
        "sdam_source_verified": True,
        "sdam_sha256": sha_file(sdam_path),
        "bindfs_overlays_unmounted_before_apfs": [
            "/System/Library/xpc",
            "/usr/libexec",
            "/usr/sbin",
            "/System/Library/CoreServices",
            "/System/Library/Extensions",
            "/System/Library/LaunchDaemons",
        ],
    }


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    OUT_WIN.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # 1. Verify Wave 19 untouched Layer 1 UEFI FD, kernel, & shutdown chain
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

    wave19_kernel_macho = WAVE19_WORK / "kernel/kernel.macho"
    wave19_kernel_json = WAVE19_WORK / "kernel/kernel.json"
    entry_kernel = WAVE19_WORK / "entry/kernel.macho"
    assert wave19_kernel_macho.is_file() and wave19_kernel_json.is_file() and entry_kernel.is_file()
    orig_meta = json.loads((STAGE6 / "kernel.json").read_text())
    w19_meta = json.loads(wave19_kernel_json.read_text())
    cnt = verify_original_executables(wave19_kernel_macho, w19_meta, orig_meta["original_executable_sha256"])
    assert cnt == 30, f"Expected 30 original executable regions, got {cnt}"
    print(f"[OK] Verified Wave 19 kernel (30/30 regions, 0 drift) & untouched UEFI FD {uefi_fd_sha[:16]}...")

    # ------------------------------------------------------------------
    # 2. Verify P2 iPadOS 17 native BlueTool, unixnu-wpa_supplicant, launchd.plist
    # ------------------------------------------------------------------
    bt_meta = verify_bt_helper(BT_HELPER_PATH.read_bytes())
    wifi_meta = verify_wifi_supplicant(WIFI_SUPPLICANT_SRC.read_bytes())
    assert STOCK_LAUNCHD_SRC.is_file(), f"Missing stock iPadOS 17 launchd.plist: {STOCK_LAUNCHD_SRC}"
    assert WIFI_JOB_PLIST_SRC.is_file(), f"Missing Wi-Fi supplicant plist: {WIFI_JOB_PLIST_SRC}"
    assert ADRENOPROBED_JOB_SRC.is_file(), f"Missing adrenoprobed plist: {ADRENOPROBED_JOB_SRC}"
    launchd_bytes, launchd_sig, launchd_cdhash, launchd_meta = wire_p2_launchd_cache(
        STOCK_LAUNCHD_SRC.read_bytes(),
        wifi_job_plist=WIFI_JOB_PLIST_SRC.read_bytes(),
        adrenoprobed_job_plist=ADRENOPROBED_JOB_SRC.read_bytes(),
    )
    assert_no_ipados27_bt_shim(launchd_bytes, "merged launchd.plist")
    print(f"[OK] Verified P2 wireless assets: BlueTool={bt_meta['cdhash'][:12]} supplicant={wifi_meta['cdhash'][:12]} launchd={launchd_cdhash[:12]}")

    # ------------------------------------------------------------------
    # 3. Wire ADT (/arm-io/wlan + /arm-io/bluetooth + /chosen/text-fixups, display-rotation=0)
    # ------------------------------------------------------------------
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

    adt_12p998 = patch_adt_ram_gpuaddon_and_outside(base_adt_path.read_bytes(), WINDOW_BYTES, OUTSIDE_DT_SLOTS)
    adt_bytes, adt_p2_meta = wire_p2_bt_wifi_adt(adt_12p998)
    assert verify_adt_outside_prop(adt_bytes, OUTSIDE_DT_SLOTS * 16), "Outside DT prop lost after P2 ADT wiring"
    adt_tree = adt_decode(adt_bytes)
    chosen_node = _find_child(adt_tree, "chosen")
    arm_io_node = _find_child(adt_tree, "arm-io")
    rot_prop = _get_prop(chosen_node, "display-rotation")
    assert rot_prop is None or rot_prop == struct.pack("<I", 0), "display-rotation MUST remain 0"
    assert BT_TEXT_FIXUP in _get_prop(chosen_node, "text-fixups"), "Missing bluetoothd text-fixup"
    assert _find_child(arm_io_node, "wlan") is not None, "Missing /arm-io/wlan in final ADT"
    assert _find_child(arm_io_node, "bluetooth") is not None, "Missing /arm-io/bluetooth in final ADT"
    assert_no_ipados27_bt_shim(adt_bytes, "final ADT")
    print(f"[OK] Wired final ADT ({len(adt_bytes)} B): wlan_added={adt_p2_meta['wlan_node_added']} bt_present=True display_rotation=0")

    # ------------------------------------------------------------------
    # 4. Wire runtime.trustcache (Wave 19 CDHashes + P2 wireless CDHashes)
    # ------------------------------------------------------------------
    w19_trust = append_cdhashes(base_trust_path.read_bytes(), M2V_NEW_CDHASHES + [EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH])
    trust_bytes, tc_p2_meta = wire_p2_bt_wifi_trustcache(
        w19_trust,
        [EXPECTED_BLUETOOL_CDHASH, EXPECTED_SUPPLICANT_CDHASH, launchd_cdhash],
    )
    gpuaddon_bytes, gpu_manifest = build_gpuaddon_m2v_new(NGPU_ROOT, M2V_NEW_DIR)
    print(f"[OK] Wired trustcache: modules {tc_p2_meta['old_modules']} -> {tc_p2_meta['new_modules']}, added={len(tc_p2_meta['added_cdhashes'])}")

    # ------------------------------------------------------------------
    # 5. Boot-args & FAT16 + AVB signing (strictly preserving Wave 19 flags)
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
    ])
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 1023, f"boot-args too long: {boot_args_bytes} B"
    toks = new_args.split()
    for req_tok in ("elden-gop-console", "elden-early-wdt=1", "sh=600", "ebl=6", "m2v-lazy-staging=0"):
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
        "wave": "wave20-p2-wireless-single-variable",
        "baseline_commit": "a26eb2a",
        "memory_layout": "12.998 GiB (Wave 13/14b/19 proven, no static outside-RAM)",
        "display_rotation": 0,
        "rotation_patch_applied": False,
        "ipados27_qcabttype0_forbidden": True,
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
            "uefi_fd_untouched_from_wave18_19": True,
            "uefi_fd_static_verify": uefi_fd_verify,
        },
        "layer2_xnu": {
            "reused_wave19_entry_kernel_sha256": sha_file(entry_kernel),
            "zero_fp_simd_regression": True,
            "original_regions_preserved": cnt,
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
