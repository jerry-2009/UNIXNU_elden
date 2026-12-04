#!/usr/bin/env python3
"""Wave 33a (AG-18a Dual-Slot Adler-32 NVRAM + AG-15/16/28 Wi-Fi SPSC RX/TX & BTCOEX WBM=0):
Pure-scalar ARM64 incremental kernel update on top of Wave 31a (681c11f) champion:
  - Preserves 100% of Wave 31a (681c11f):
      * TouchSource.py::route()-derived EldenNvtDmaRoute.o (hard-verified in archive!)
      * Wave 31a AG-14/18b/25B Display 165Hz pacing + PeriodEstimator + FlipFSM
      * Wave 30d AG-10 monotonicclock + AG-13 bindfs identity + AG-8 icon_cache
      * Wave 30c AG-7 VFS Seqlock kpi_vfs.o (ELDEN_VFS_PROTCACHE)
      * Wave 30b AG-12 sched_clutch 8-core DF cap
      * Wave 28e-1 AG-22 efcc=0 charger gate (SET=0 / writes=0) & 5x IOProbeScore=10000
      * Untouched UEFI-mem16g-outside-earlywdt.fd (22f6d1dd...), 13.822 GiB RAM,
        Wave 27 PR #84 GPU, Wave 26b INTF_1 anti-tearing (ELDEN_TEAR_WAIT mode=1),
        507 B boot-args including erto=1793707239
  - Pure-scalar ARM64 incremental rebuild of ONLY:
      1. Native.o inside libEldenRtc.a:
         - AG-18a: Dual-slot CRC32 + Apple CHRP Adler-32 NVRAM store with automatic
           power-loss/corrupt-slot fallback, strictly zero physical PMIC writes
           (ELDEN_NVRAM_DUAL_SLOT telemetry)
         - Preserves AG-10 monotonicclock and IODTNVRAM unshadowing intact
      2. EldenWifiNet17.late.o inside libEldenPcie.a:
         - AG-15: Lock-free direct ifnet_start wakeup coalescing & off-gNetGate TX passthrough
         - AG-16: 128-entry SPSC RX ring (kRxFlushBatch=96 < 128), TX hold_and_purge, BT SCO duty
         - AG-28: BLE concurrent scan WBM=0 TX freeze arbiter + EAPOL/DHCP priority lane
         - Preserves PortableScan BSS scanning, BT UART wiring, and all SMMU/PCIe objects intact
  - Host unit tests + AG-26 full drivers/ scan (0 findings) + 0 FP/SIMD + 0 new
    __DATA,__mod_init_func + Prelink 30/30 + AVB sign + read-back verification.
"""
from pathlib import Path
import gzip, hashlib, importlib.util, json, os, re, shutil, struct, subprocess, sys

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
EDL_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work")
AG_WORK = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/antigravity_work")
CLEAN_BT_BASE = Path("/root/elden-r86-work/clean-bt-kernel-linux2")
LLVM_BIN = Path("/root/llvm-20/bin")
CLANG = LLVM_BIN / "clang"
OBJCOPY = LLVM_BIN / "llvm-objcopy"
OBJDUMP = LLVM_BIN / "llvm-objdump"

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
    STAGE6, STAGE6_FILES, P15R3, BASE_NATIVE,
    PRELINK_TOOL, ORIG_KC, INPUTS,
    LLVM_AR, LLVM_NM,
    EXPECTED_P15R3_BOOTSHIM_SHA,
    COMPACT_FLAGS, TARGET_GPU_HZ,
    sha_bytes, sha_file, run, check_zero_fp_simd_diff,
    build_fat16_80m,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave21_p2_rotate import (
    compile_cxx_cc1,
)
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave15_early_wdt import (
    TRIM_FLAGS, verify_earlywdt_uefi_fd,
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
    BUILTIN_BOOT_ARGS_STR,
    BUILTIN_BOOT_ARG_KEYS,
    MANDATORY_CMDLINE_TOKENS,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave28b_rtc import (
    RTC_OFFSET_SEC,
)
from build_and_package_stage7_fullstack_13p822g_m2v_pr84_wave31a_display_pacing import (
    WORK as WAVE31A_WORK,
    OUT_WIN as WAVE31A_OUT_WIN,
    IMG_NAME as WAVE31A_IMG_NAME,
)

WORK = Path("/root/elden-r86-work/stage7-fullstack-13p822g-m2v-pr84-wave33a-wifi-spsc-nvram")
OUT_WIN = EDL_WORK / "stage7-fullstack-13p822g-m2v-pr84-wave33a-wifi-spsc-nvram-20261204"
IMG_NAME = "boot-signed-fullstack-13p822g-m2v-pr84-wave33a-wifi-spsc-nvram.img"
AUDIT_NAME = "audit-stage7-fullstack-13p822g-m2v-pr84-wave33a-wifi-spsc-nvram.json"
TITLE = "FullStack-13.822G-M2V-PR84-Wave33a (NvramDualSlot+WifiSpscBtcoex)"


def build_wifi_net17_late(out_dir: Path) -> Path:
    net_dir = WORKTREE / "drivers/EldenWifi/net"
    spec = importlib.util.spec_from_file_location("net17_source_w33a", net_dir / "Net17Source.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    generated = out_dir / "EldenWifiNet17.cpp"
    generated.write_bytes(mod.source())

    row = json.loads((CLEAN_BT_BASE / "units/result.json").read_text())["units"]["WcnPowerNative"]
    command = list(row["command"])
    overlay = json.loads(Path(command[command.index("-ivfsoverlay") + 1]).read_text())
    assert overlay["fallthrough"] is False

    names = {item["name"] for item in overlay["roots"]}
    virtual = json.loads((REPO / "profiles/v91/native-build/plan.json").read_text())["virtual_root"].rstrip("/")
    exported_roots = [
        item["name"][:-len("IOKit/IOLib.h")]
        for item in overlay["roots"]
        if item["name"].endswith("/IOKit/IOLib.h")
    ]
    header_roots = set(exported_roots)
    for i, value in enumerate(command[:-1]):
        if value == "-I" and "/EXPORT_HDRS/" in command[i + 1]:
            header_roots.add(command[i + 1].rstrip("/") + "/")
    for subtree in ("bsd", "osfmk", "libkern", "iokit", "pexpert", "libsa", "EXTERNAL_HEADERS"):
        tree = CLEAN_BT_BASE / "source/xnu" / subtree
        for path in tree.rglob("*.h"):
            relative = path.relative_to(tree).as_posix()
            aliases = [f"{virtual}/research/cpu-full-20261111/tree/.cache/xnu-work/{subtree}/{relative}"]
            export_relative = relative
            if relative.startswith("skywalk/") and "/" in relative[len("skywalk/"):]:
                export_relative = "skywalk/" + path.name
            aliases += [hr + export_relative for hr in header_roots]
            for alias in aliases:
                if alias not in names:
                    overlay["roots"].append({"type": "file", "name": alias, "external-contents": str(path)})
                    names.add(alias)

    directories = set()
    for item in overlay["roots"]:
        if item["name"].endswith("/WcnPowerNative.cpp"):
            directories.add(str(Path(item["name"]).parent))
            item["external-contents"] = str(generated)
    assert directories
    for directory in directories:
        for name, path in [
            ("nw_abi.h", net_dir / "upstream17/nw_abi.h"),
            ("EldenNet17.h", net_dir / "EldenNet17.h"),
            ("EldenWifiDatapathWave33a.h", net_dir / "EldenWifiDatapathWave33a.h"),
            ("EldenWifiDatapathWave33a.c", net_dir / "EldenWifiDatapathWave33a.c"),
        ]:
            alias = str(Path(directory) / name)
            if any(item["name"] == alias for item in overlay["roots"]):
                raise ValueError(f"Network header alias collision: {alias}")
            overlay["roots"].append({"type": "file", "name": alias, "external-contents": str(path)})

    vfs = out_dir / "net17.overlay.json"
    vfs.write_text(json.dumps(overlay, indent=2) + "\n")
    command[command.index("-ivfsoverlay") + 1] = str(vfs)
    command[command.index("-main-file-name") + 1] = "EldenWifiNet17.cpp"
    raw = out_dir / "EldenWifiNet17.o"
    command[command.index("-o") + 1] = str(raw)
    ins = command.index("-cc1") + 1
    command = command[:ins] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + command[ins:]

    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)
    run(command, "wifi-net17-compile", out_dir, cwd=CLEAN_BT_BASE / "units/working/WcnPowerNative", env=env)

    listed = subprocess.check_output([str(LLVM_NM), str(raw)], text=True)
    initializers = re.findall(r"\b[ts] (__GLOBAL__sub_I_[^\s]+)$", listed, re.M)
    assert len(initializers) == 1, f"Expected 1 initializer, got {initializers}"
    init = initializers[0]
    obj = out_dir / "EldenWifiNet17.late.o"
    run([
        OBJCOPY,
        "--remove-section=__DATA,__mod_init_func",
        "--globalize-symbol=" + init,
        "--redefine-sym=" + init + "=_elden_wifi_net_static_init",
        str(raw), str(obj),
    ], "wifi-net17-late", out_dir)
    assert not any(k.endswith("/__mod_init_func") for k in sections(obj))
    asm = subprocess.check_output([str(OBJDUMP), "-dr", str(obj)], text=True)
    assert not re.search(r"^\s*[0-9a-f]+:\s+[0-9a-f]{8}\s+.*\b[qvdshb]\d+(?:\b|\.)", asm, re.M), \
        "FP/SIMD instruction detected in EldenWifiNet17.late.o!"
    return obj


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

    # 2. Run Wave 33a host unit tests & AG-26 full drivers/ guardrails scan
    rtc_dir = WORKTREE / "drivers/EldenRtc"
    net_dir = WORKTREE / "drivers/EldenWifi/net"

    t_nvram = OUT / "test_elden_nvram_dual_slot"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(rtc_dir),
        str(rtc_dir / "EldenNvramDualSlot.c"),
        str(rtc_dir / "TestEldenNvramDualSlot.c"),
        "-o", str(t_nvram),
    ], "host-nvram-compile", OUT)
    nvram_out = run([str(t_nvram)], "host-nvram-run", OUT)
    assert "PASS" in nvram_out.upper()
    print(f"[OK] {nvram_out.strip()}")

    t_mono = OUT / "test_elden_rtc_monotonic"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(rtc_dir),
        str(rtc_dir / "EldenRtcMonotonic.c"),
        str(rtc_dir / "TestEldenRtcMonotonic.c"),
        "-o", str(t_mono),
    ], "host-rtc-mono-compile", OUT)
    mono_out = run([str(t_mono)], "host-rtc-mono-run", OUT)
    assert "PASS" in mono_out.upper()
    print(f"[OK] {mono_out.strip()}")

    t_wifi = OUT / "test_wifi_datapath_wave33a"
    run([
        "cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I", str(net_dir),
        str(net_dir / "EldenWifiDatapathWave33a.c"),
        str(net_dir / "TestWifiDatapathWave33a.c"),
        "-o", str(t_wifi),
    ], "host-wifi-datapath-compile", OUT)
    wifi_out = run([str(t_wifi)], "host-wifi-datapath-run", OUT)
    assert "PASS" in wifi_out.upper()
    print(f"[OK] {wifi_out.strip()}")

    guardrails_out = OUT_WIN / "guardrails-drivers-full.json"
    run([
        sys.executable,
        str(AG_WORK / "repo-guardrails-tooling-offline/elden_guardrails_scan.py"),
        "--scan", str(WORKTREE / "drivers"), str(guardrails_out),
    ], "host-ag26-guardrails-scan", OUT)
    gr_data = json.loads(guardrails_out.read_text(encoding="utf-8"))
    assert gr_data["finding_count"] == 0, f"Expected 0 guardrails findings, got {gr_data['finding_count']}"
    print(f"[OK] AG-26 guardrails PASSED ({gr_data['files_scanned']} driver files, 0 findings)")

    # 3. Verify Wave 31a's TouchSource.py::route()-derived EldenNvtDmaRoute.o is intact
    w31a_lcmd = json.loads((WAVE31A_WORK / "kernel/link-command.json").read_text())
    disp_arg = next(s for s in w31a_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libNativeLegacyDisplay.late.a"))
    disp_ar = Path(disp_arg.split(",", 2)[2])
    dma_check_dir = OUT / "dma_check"
    dma_check_dir.mkdir()
    run([LLVM_AR, "x", str(disp_ar), "EldenNvtDmaRoute.o"], "dma-verify-extract", OUT, cwd=dma_check_dir)
    dma_nm = subprocess.check_output([str(LLVM_NM), str(dma_check_dir / "EldenNvtDmaRoute.o")], text=True)
    for sym in ("_elden_touch_route_attach", "_elden_touch_route_detach", "_elden_touch_route_expected", "_elden_smmu_boot_route_expected"):
        assert sym in dma_nm, f"ANTI-REGRESSION: missing derived touch symbol {sym}!"
    print("[OK] Verified TouchSource.py::route()-derived EldenNvtDmaRoute.o preserved intact")

    # 4. Pure-scalar ARM64 incremental rebuild of libEldenRtc.a (Native.o with AG-18a + AG-10)
    rtc_arg = next(s for s in w31a_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenRtc.a"))
    old_rtc_ar = Path(rtc_arg.split(",", 2)[2])
    rtc_ar_dir = OUT / "rtc_ar"
    rtc_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_rtc_ar)], "rtc-extract", OUT, cwd=rtc_ar_dir)
    old_rtc_obj = OUT / "EldenRtc_Native.old.o"
    shutil.copy2(rtc_ar_dir / "Native.o", old_rtc_obj)

    new_rtc_obj = rtc_ar_dir / "Native.o"
    compile_cxx_cc1(
        BASE_NATIVE,
        "/NativeHidInput.cpp",
        rtc_dir / "Native.cpp",
        new_rtc_obj,
        [rtc_dir],
        OUT,
        "rtc-native-nvram",
    )
    assert sections(new_rtc_obj).get("__DATA/__mod_init_func") == sections(old_rtc_obj).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_rtc_obj, new_rtc_obj, "EldenRtc/Native.o")
    rtc_raw = new_rtc_obj.read_bytes()
    for m in (b"ELDEN_NVRAM_DUAL_SLOT ok=%u", b"ELDEN_RTC monotonic-sysctl ok=1", b"ELDEN_RTC wall-clock"):
        assert m in rtc_raw, f"Missing marker {m!r} in EldenRtc/Native.o"
    old_rtc_sha, new_rtc_sha = sha_file(old_rtc_obj), sha_file(new_rtc_obj)
    assert new_rtc_sha != old_rtc_sha
    rtc_members = sorted(p.name for p in rtc_ar_dir.iterdir() if p.is_file() and p.suffix == ".o")
    assert rtc_members == ["Core.o", "Native.o", "Owner.o", "Spmi.o"]
    new_rtc_ar = rtc_ar_dir / "libEldenRtc.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_rtc_ar, *rtc_members], "rtc-ar", OUT, cwd=rtc_ar_dir)
    print(f"[OK] libEldenRtc.a rebuilt (AG-18a + AG-10, 0 FP/SIMD, 0 new mod_init): {new_rtc_sha[:16]}...")

    # 5. Pure-scalar ARM64 incremental rebuild of libEldenPcie.a (EldenWifiNet17.late.o with AG-15/16/28)
    pcie_arg = next(s for s in w31a_lcmd if s.startswith("-Wl,-force_load,") and s.endswith("/libEldenPcie.a"))
    old_pcie_ar = Path(pcie_arg.split(",", 2)[2])
    pcie_ar_dir = OUT / "pcie_ar"
    pcie_ar_dir.mkdir()
    run([LLVM_AR, "x", str(old_pcie_ar)], "pcie-extract", OUT, cwd=pcie_ar_dir)
    old_net17_obj = OUT / "EldenWifiNet17.late.old.o"
    shutil.copy2(pcie_ar_dir / "EldenWifiNet17.late.o", old_net17_obj)

    net17_work = OUT / "net17_build"
    net17_work.mkdir()
    new_net17_obj = build_wifi_net17_late(net17_work)
    check_zero_fp_simd_diff(old_net17_obj, new_net17_obj, "EldenWifiNet17.late.o")
    net17_raw = new_net17_obj.read_bytes()
    for m in (b"ELDEN_WIFI_BTCOEX_SPSC ok=%u", b"ELDEN_WIFI_BTCOEX_SPSC stop purged=%u"):
        assert m in net17_raw, f"Missing marker {m!r} in EldenWifiNet17.late.o"
    old_net17_sha, new_net17_sha = sha_file(old_net17_obj), sha_file(new_net17_obj)
    assert new_net17_sha != old_net17_sha
    shutil.copy2(new_net17_obj, pcie_ar_dir / "EldenWifiNet17.late.o")
    pcie_members = sorted(p.name for p in pcie_ar_dir.iterdir() if p.is_file() and p.suffix == ".o")
    new_pcie_ar = pcie_ar_dir / "libEldenPcie.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_pcie_ar, *pcie_members], "pcie-ar", OUT, cwd=pcie_ar_dir)
    print(f"[OK] libEldenPcie.a rebuilt (EldenWifiNet17.late.o AG-15/16/28, 0 FP/SIMD, 0 mod_init): {new_net17_sha[:16]}...")

    # 6. Link native.macho (inheriting 100% of Wave 31a except libEldenRtc.a & libEldenPcie.a)
    lcmd = []
    for x in w31a_lcmd:
        if x == rtc_arg:
            lcmd.append(f"-Wl,-force_load,{new_rtc_ar}")
        elif x == pcie_arg:
            lcmd.append(f"-Wl,-force_load,{new_pcie_ar}")
        else:
            lcmd.append(x)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    native_bytes = (OUT / "native.macho").read_bytes()
    for marker in (
        NEW_CONSUMER_DESC,
        b"ELDEN_NVRAM_DUAL_SLOT ok=%u",
        b"ELDEN_WIFI_BTCOEX_SPSC ok=%u",
        b"ELDEN_WIFI_BTCOEX_SPSC stop purged=%u",
        b"ELDEN_DISPLAY_PACING init hz=%u",
        b"ELDEN_TEAR_WAIT probe intf=%u phys=0x%llx",
        b"ELDEN_VFS_PROTCACHE hits=%llu misses=%llu stores=%llu stale=%llu",
        b"ELDEN_RTC monotonic-sysctl ok=1",
        b"ELDEN_BINDFS_IDENTITY path=%s",
        b"ELDEN_ICON_CACHE stamp=",
        b"ELDEN_TOUCH_PERSONALITY",
        b"ELDEN_CHARGER_EFCC_GATE",
        b"ELDEN_BATTERY published cycle=",
        BUILTIN_BOOT_ARGS_STR.encode("ascii"),
        LOG_MARKER.encode("ascii"),
        b"ELDEN_RTC wall-clock",
        bytes.fromhex(PR84_ARTIFACTS["adrenoprobed"]["cdhash"]),
    ):
        assert marker in native_bytes, f"Missing marker {marker!r} in native.macho"
    w33a_native_sha = sha_file(OUT / "native.macho")
    print(f"[OK] native.macho linked & verified: {w33a_native_sha}")

    # 7. Prelink 30/30 + entry transform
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
    for m in (b"ELDEN_NVRAM_DUAL_SLOT ok=%u", b"ELDEN_WIFI_BTCOEX_SPSC ok=%u", b"ELDEN_DISPLAY_PACING init hz=%u"):
        assert m in ek_bytes
    w33a_entry_sha = sha_file(entry_kernel)
    print(f"[OK] Prelink 30/30 regions & entry transform complete: {w33a_entry_sha}")

    # 8. Reuse Wave 31a's UNMODIFIED ADT, TrustCache, and PR #84 GPUAddon
    w31a_img = WAVE31A_OUT_WIN / WAVE31A_IMG_NAME
    w31a_img_sha = sha_file(w31a_img)
    w31a_raw = w31a_img.read_bytes()
    w31a_ksz = struct.unpack_from("<I", w31a_raw, 8)[0]
    w31a_decomp = gzip.decompress(w31a_raw[4096:4096 + w31a_ksz])
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    uefi_bytes = UEFI_EARLYWDT_FD.read_bytes()
    w31a_fat = Fat(w31a_decomp[len(shim) + len(uefi_bytes):])
    adt_bytes = w31a_fat.read("EFI/UniXNU/Payloads/kernel.macho.adt")
    trust_bytes = w31a_fat.read("EFI/UniXNU/Payloads/kernel.macho.trustcache")
    gpuaddon_bytes = w31a_fat.read("EFI/UniXNU/Payloads/kernel.macho.gpuaddon")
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

    # 9. Boot-args (identical 507 B champion default)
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
        "wave": "wave33a-wifi-spsc-nvram",
        "baseline_commit": "681c11f",
        "baseline_wave31a_sha256": w31a_img_sha,
        "integrated_tracks": {
            "AG-18a_nvram_dual_slot": {
                "checksums": ["CRC32", "Apple CHRP Adler-32"],
                "write_back_pmic": 0,
                "auto_fallback_on_corrupt_slot": True,
                "runtime_probe": "ELDEN_NVRAM_DUAL_SLOT",
            },
            "AG-15_wlan_ifnet_fastpath": {
                "lock_free_ifnet_start_coalescing": True,
                "off_gnetgate_tx_passthrough": True,
                "runtime_probe": "ELDEN_WIFI_BTCOEX_SPSC",
            },
            "AG-16_wifi_spsc_rx_tx": {
                "rx_ring_size": 128,
                "rx_flush_batch": 96,
                "tx_hold_and_purge": True,
                "bt_sco_duty_pct": 30,
                "runtime_probe": "ELDEN_WIFI_BTCOEX_SPSC",
            },
            "AG-28_wifi_btcoex_wbm_arbiter": {
                "wbm_stall_timeout_us": 50000,
                "eapol_dhcp_ble_throttle_pct": 10,
                "runtime_probe": "ELDEN_WIFI_BTCOEX_SPSC",
            },
            "AG-26_guardrails": {
                "files_scanned": gr_data["files_scanned"],
                "finding_count": gr_data["finding_count"],
            },
        },
        "rebuilt_scalar_objects": {
            "EldenRtc/Native.o": new_rtc_sha,
            "EldenRtc/Native.old.o": old_rtc_sha,
            "EldenWifiNet17.late.o": new_net17_sha,
            "EldenWifiNet17.late.old.o": old_net17_sha,
            "native.macho": w33a_native_sha,
            "entry_kernel.macho": w33a_entry_sha,
            "derived_touch_dma_route_preserved": True,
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
        f"boot_args={boot_args_bytes}B guardrails_findings=0"
    )


if __name__ == "__main__":
    main()
