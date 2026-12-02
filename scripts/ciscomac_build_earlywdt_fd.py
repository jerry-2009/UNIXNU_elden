#!/usr/bin/env python3
"""Isolated EDK2 CLANGPDB builder for UEFI-mem16g-outside-earlywdt.fd on ciscomac.

Runs strictly inside /private/tmp/elden-darwinboot-wdt-build.
Read-only references /Users/ciscohe/Desktop/UniXNU_elden/third_party/mu_wide_platforms
and /Users/ciscohe/toolchains/llvm-20. NEVER modifies any existing directory or .fd.
"""
import hashlib
import os
import re
import struct
import subprocess
import sys
import uuid
from pathlib import Path

BUILD_ROOT = Path("/private/tmp/elden-darwinboot-wdt-build")
MU_ROOT = Path("/Users/ciscohe/Desktop/UniXNU_elden/third_party/mu_wide_platforms")
BASETOOLS = MU_ROOT / "MU_BASECORE/BaseTools"
BASETOOLS_BIN = BASETOOLS / "Source/C/bin"
LLVM_BIN = Path("/Users/ciscohe/toolchains/llvm-20/bin")
PY312_BIN = Path("/Users/ciscohe/toolchains/py312/bin")


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run(cmd, cwd=None, env=None, log_path=None):
    print(f"[RUN] {' '.join(str(x) for x in cmd)}", flush=True)
    if log_path is not None:
        with open(log_path, "wb") as f:
            res = subprocess.run(cmd, cwd=cwd, env=env, stdout=f, stderr=subprocess.STDOUT)
        if res.returncode != 0:
            tail = Path(log_path).read_text(errors="replace").splitlines()[-80:]
            print("\n".join(tail), file=sys.stderr)
            raise RuntimeError(f"Command failed rc={res.returncode}: {cmd}")
    else:
        subprocess.run(cmd, cwd=cwd, env=env, check=True)


def ffs_header_checksum(hdr24: bytearray) -> int:
    # Sum bytes 0..23 excluding byte 16 (Header checksum), byte 17 (File checksum), byte 23 (State)
    s = 0
    for i in range(23):
        if i in (16, 17):
            continue
        s = (s + hdr24[i]) & 0xFF
    return (-s) & 0xFF


def fv_header_checksum(fv: bytearray) -> int:
    hdr_len = struct.unpack_from("<H", fv, 48)[0]
    s = 0
    for off in range(0, hdr_len, 2):
        if off == 50:
            continue
        s = (s + struct.unpack_from("<H", fv, off)[0]) & 0xFFFF
    return (-s) & 0xFFFF


def main():
    assert BUILD_ROOT.is_dir(), f"Missing {BUILD_ROOT}"
    darwin_dir = BUILD_ROOT / "DarwinBoot"
    darwin_c = darwin_dir / "DarwinBootPkg/Driver/DarwinBoot.c"
    darwin_inf = darwin_dir / "DarwinBootPkg/Driver/DarwinBoot.inf"
    patch_in = BUILD_ROOT / "0019-darwinboot-early-gunyah-wdt.patch"
    assert darwin_c.is_file() and darwin_inf.is_file() and patch_in.is_file()

    # 1. Normalize line endings & apply 0019-darwinboot-early-gunyah-wdt.patch cleanly
    c_bytes = darwin_c.read_bytes()
    if b"DarwinArmEarlyGunyahWdt" not in c_bytes:
        patch_bytes = patch_in.read_bytes().replace(b"\r\n", b"\n")
        if b"\r\n" in c_bytes:
            patch_bytes = patch_bytes.replace(b"\n", b"\r\n")
        patch_norm = BUILD_ROOT / "0019.norm.patch"
        patch_norm.write_bytes(patch_bytes)
        run(["patch", "-d", str(darwin_dir), "-p1", "--dry-run", "-i", str(patch_norm)])
        run(["patch", "-d", str(darwin_dir), "-p1", "-i", str(patch_norm)])
        print("[OK] Patch 0019 applied cleanly to isolated DarwinBoot copy", flush=True)
    else:
        print("[OK] Patch 0019 already present in isolated DarwinBoot copy", flush=True)

    patched_txt = darwin_c.read_text(encoding="utf-8", errors="replace")
    for sym in ("DarwinArmEarlyGunyahWdt", "DarwinSpmiWriteSdamFastboot", "DarwinVerifyDloadZero", "ELDEN_VDOG_SET_TIME"):
        assert sym in patched_txt, f"Missing {sym} in patched DarwinBoot.c"

    # Extract FILE_GUID from DarwinBoot.inf
    m_guid = re.search(r"FILE_GUID\s*=\s*([0-9a-fA-F-]+)", darwin_inf.read_text())
    assert m_guid, "FILE_GUID not found in DarwinBoot.inf"
    guid_str = m_guid.group(1)
    guid_le = uuid.UUID(guid_str).bytes_le
    print(f"[INFO] DarwinBoot FILE_GUID = {guid_str} (le={guid_le.hex()})", flush=True)

    # 2. EDK2 CLANGPDB build of DarwinBoot.inf [AARCH64]
    ws = BUILD_ROOT / "workspace"
    conf_dir = BUILD_ROOT / "conf"
    pkgs = [
        str(darwin_dir),
        "/Users/ciscohe/Desktop/UniXNU_elden/third_party/UniXNU/package",
        str(MU_ROOT / "Binaries"),
        str(MU_ROOT / "Platforms"),
        str(MU_ROOT / "MU_BASECORE"),
        str(MU_ROOT / "Common/MU"),
        str(MU_ROOT / "Common/MU_TIANO"),
        str(MU_ROOT / "Common/MU_OEM_SAMPLE"),
        str(MU_ROOT / "Silicon/Arm/MU_TIANO"),
        str(MU_ROOT / "Features/DFCI"),
        str(MU_ROOT / "Features/CONFIG"),
        str(MU_ROOT / "Silicon/QC/Sm8750"),
        str(MU_ROOT),
    ]
    env = dict(os.environ)
    env["WORKSPACE"] = str(ws)
    env["CONF_PATH"] = str(conf_dir)
    env["EDK_TOOLS_PATH"] = str(BASETOOLS)
    env["PACKAGES_PATH"] = ":".join(pkgs)
    env["CLANG_BIN"] = str(LLVM_BIN) + "/"
    env["CLANGPDB_BIN"] = str(LLVM_BIN) + "/"
    env["PYTHON_COMMAND"] = str(PY312_BIN / "python3") if (PY312_BIN / "python3").is_file() else sys.executable
    env["PATH"] = ":".join([
        str(LLVM_BIN),
        str(PY312_BIN),
        str(BASETOOLS / "BinWrappers/PosixLike"),
        str(BASETOOLS_BIN),
        env.get("PATH", ""),
    ])

    build_log = BUILD_ROOT / "darwinboot_wdt_build.log"
    build_cmd = [
        str(BASETOOLS / "BinWrappers/PosixLike/build"),
        "-a", "AARCH64",
        "-b", "DEBUG",
        "-t", "CLANGPDB",
        "-p", "PakalaPkg/PakalaNoSb.dsc",
        "-m", "DarwinBootPkg/Driver/DarwinBoot.inf",
        "-D", "TARGET_DEVICE=lenovo-y700g4",
        "-D", "FDT=y700g4.dtb",
        "-D", "SHARED_CRYPTO_PATH=basecrypto_ro",
        "-D", "ELDEN_PHASE2=1",
        "-D", "ARCH=AARCH64",
        "-n", "8",
    ]
    run(build_cmd, cwd=ws, env=env, log_path=build_log)

    efi_path = ws / "Build/PakalaPkg/DEBUG_CLANGPDB/AARCH64/DarwinBoot.efi"
    assert efi_path.is_file(), f"Missing built {efi_path}"
    print(f"[OK] Built DarwinBoot.efi: {efi_path.stat().st_size} bytes, sha256={sha256_file(efi_path)}", flush=True)

    # 3. Verify DarwinBoot.efi binary features (strings + SMC/WDT constants)
    efi_bytes = efi_path.read_bytes()
    for needle_label, needle in [
        ("darwinboot-memory-outside", b"darwinboot-memory-outside"),
        ("elden-early-wdt=1", b"elden-early-wdt=1"),
        ("elden-early-wdt=0", b"elden-early-wdt=0"),
        ("qcom,dload-mode", b"qcom,dload-mode"),
        ("qcom,scm", b"qcom,scm"),
        ("UTF-16 early-wdt log", "DARWINBOOT: early-wdt requested; dload-mode pa=0x%lx".encode("utf-16le")),
    ]:
        assert needle in efi_bytes, f"Missing {needle_label} in DarwinBoot.efi!"

    objdump = LLVM_BIN / "llvm-objdump"
    dll_path = ws / "Build/PakalaPkg/DEBUG_CLANGPDB/AARCH64/DarwinBootPkg/Driver/DarwinBoot/DEBUG/DarwinBoot.dll"
    dis_target = dll_path if dll_path.is_file() else efi_path
    dis = subprocess.check_output([str(objdump), "-d", str(dis_target)], text=True)
    smc_count = dis.count("smc\t#0") + dis.count("smc #0")
    assert smc_count >= 1, "No `smc #0` instruction found in DarwinBoot binary!"
    print(f"[OK] Verified DarwinBoot.efi strings & {smc_count} `smc #0` instruction(s)", flush=True)

    # 4. Package DarwinBoot.efi -> DarwinBoot.pe32 + DarwinBoot.ui -> DarwinBoot.ffs
    pe32_path = BUILD_ROOT / "DarwinBoot.pe32"
    ui_path = BUILD_ROOT / "DarwinBoot.ui"
    ffs_path = BUILD_ROOT / "DarwinBoot.ffs"
    run([str(BASETOOLS_BIN / "GenSec"), "-s", "EFI_SECTION_PE32", "-o", str(pe32_path), str(efi_path)], cwd=BUILD_ROOT, env=env)
    run([str(BASETOOLS_BIN / "GenSec"), "-s", "EFI_SECTION_USER_INTERFACE", "-n", "DarwinBoot", "-o", str(ui_path)], cwd=BUILD_ROOT, env=env)
    run([
        str(BASETOOLS_BIN / "GenFfs"),
        "-t", "EFI_FV_FILETYPE_DRIVER",
        "-g", guid_str,
        "-i", str(pe32_path),
        "-i", str(ui_path),
        "-o", str(ffs_path),
    ], cwd=BUILD_ROOT, env=env)
    ffs_bytes = bytearray(ffs_path.read_bytes())
    assert ffs_bytes[:16] == guid_le
    print(f"[OK] Built DarwinBoot.ffs: {len(ffs_bytes)} bytes", flush=True)

    # 5. Extract orig_fvmain.lzma from UEFI-mem16g-bound.fd, replace DarwinBoot.ffs, repack FD
    bound_fd_path = BUILD_ROOT / "UEFI-mem16g-bound.fd"
    bound_fd = bytearray(bound_fd_path.read_bytes())
    assert len(bound_fd) == 4194304, f"Unexpected bound FD size {len(bound_fd)}"

    FFS_HDR_OFF = 70200  # 0x11238: 24-byte outer FFS header
    SEC_HDR_OFF = 70224  # 0x11250: 24-byte Guided LZMA section header
    LZMA_OFF = 70248     # 0x11268: LZMA stream start

    orig_ffs_size = bound_fd[FFS_HDR_OFF + 20] | (bound_fd[FFS_HDR_OFF + 21] << 8) | (bound_fd[FFS_HDR_OFF + 22] << 16)
    orig_sec_size = bound_fd[SEC_HDR_OFF + 0] | (bound_fd[SEC_HDR_OFF + 1] << 8) | (bound_fd[SEC_HDR_OFF + 2] << 16)
    assert orig_ffs_size == orig_sec_size + 24, f"Outer FFS/SEC size mismatch: {orig_ffs_size} vs {orig_sec_size}"
    orig_lzma_len = orig_sec_size - 24

    orig_lzma_path = BUILD_ROOT / "orig_fvmain.lzma"
    orig_sec_path = BUILD_ROOT / "orig_fvmain_sec.bin"
    orig_lzma_path.write_bytes(bound_fd[LZMA_OFF:LZMA_OFF + orig_lzma_len])
    run([str(BASETOOLS_BIN / "LzmaCompress"), "-d", "-o", str(orig_sec_path), str(orig_lzma_path)], cwd=BUILD_ROOT, env=env)

    orig_sec = orig_sec_path.read_bytes()
    assert orig_sec[:4] == b"\x04\x00\x00\x19" and orig_sec[7] == 0x17, f"Unexpected FV section header {orig_sec[:8].hex()}"
    fv = bytearray(orig_sec[8:])
    assert fv[40:44] == b"_FVH", "Invalid FV signature"

    # Locate old DarwinBoot.ffs in FV and convert to EFI_FV_FILETYPE_FFS_PAD (0xF0)
    old_pos = fv.find(guid_le)
    assert old_pos > 0, "Old DarwinBoot.ffs GUID not found in orig_fvmain.fv"
    old_hdr = bytearray(fv[old_pos:old_pos + 24])
    old_hdr[0:16] = b"\x00" * 16
    old_hdr[18] = 0xF0  # EFI_FV_FILETYPE_FFS_PAD
    old_hdr[16] = ffs_header_checksum(old_hdr)
    fv[old_pos:old_pos + 24] = old_hdr
    print(f"[OK] Neutralized old DarwinBoot.ffs at FV offset {old_pos} -> PAD (0xF0)", flush=True)

    # Find end of existing FFS files in FV (walk FFS chain from HeaderLength)
    hdr_len = struct.unpack_from("<H", fv, 48)[0]
    cur = hdr_len
    while cur + 24 <= len(fv):
        if all(b == 0xFF for b in fv[cur:cur + 24]):
            break
        fsize = fv[cur + 20] | (fv[cur + 21] << 8) | (fv[cur + 22] << 16)
        assert fsize >= 24, f"Invalid FFS size {fsize} at {cur}"
        cur = (cur + fsize + 7) & ~7
    print(f"[INFO] FV free space starts at offset {cur} (orig FV len={len(fv)})", flush=True)

    # Append new DarwinBoot.ffs with State = 0xF8 (FF-erased polarity)
    ffs_bytes[23] = 0xF8
    need_end = cur + len(ffs_bytes)
    block_size = struct.unpack_from("<I", fv, 60)[0]
    assert block_size == 0x1000, f"Unexpected FV block size {block_size}"
    if need_end > len(fv):
        new_len = (need_end + block_size - 1) & ~(block_size - 1)
        fv.extend(b"\xFF" * (new_len - len(fv)))
    fv[cur:cur + len(ffs_bytes)] = ffs_bytes

    # Update FV header length, BlockMap NumBlocks, and 16-bit header checksum
    struct.pack_into("<Q", fv, 32, len(fv))
    struct.pack_into("<I", fv, 56, len(fv) // block_size)
    struct.pack_into("<H", fv, 50, fv_header_checksum(fv))

    new_fv_path = BUILD_ROOT / "new_fvmain.fv"
    new_sec_path = BUILD_ROOT / "new_fvmain_sec.bin"
    new_lzma_path = BUILD_ROOT / "new_fvmain.lzma"
    new_fv_path.write_bytes(fv)

    sec_total = len(fv) + 4
    new_sec_hdr = b"\x04\x00\x00\x19" + struct.pack("<I", (sec_total & 0xFFFFFF) | (0x17 << 24))
    new_sec_path.write_bytes(new_sec_hdr + bytes(fv))
    run([str(BASETOOLS_BIN / "LzmaCompress"), "-e", "-o", str(new_lzma_path), str(new_sec_path)], cwd=BUILD_ROOT, env=env)
    new_lzma = new_lzma_path.read_bytes()
    print(f"[OK] Compressed new_fvmain.lzma: {len(new_lzma)} bytes (orig {orig_lzma_len} bytes)", flush=True)

    # Patch into FD copy
    out_fd = bytearray(bound_fd)
    assert LZMA_OFF + len(new_lzma) <= len(out_fd), "Compressed FV exceeds 4 MiB FD!"
    out_fd[LZMA_OFF:LZMA_OFF + len(new_lzma)] = new_lzma
    if len(new_lzma) < orig_lzma_len:
        out_fd[LZMA_OFF + len(new_lzma):LZMA_OFF + orig_lzma_len] = b"\xFF" * (orig_lzma_len - len(new_lzma))

    new_sec_size = 24 + len(new_lzma)
    new_ffs_size = 24 + new_sec_size
    out_fd[SEC_HDR_OFF + 0] = new_sec_size & 0xFF
    out_fd[SEC_HDR_OFF + 1] = (new_sec_size >> 8) & 0xFF
    out_fd[SEC_HDR_OFF + 2] = (new_sec_size >> 16) & 0xFF
    out_fd[FFS_HDR_OFF + 20] = new_ffs_size & 0xFF
    out_fd[FFS_HDR_OFF + 21] = (new_ffs_size >> 8) & 0xFF
    out_fd[FFS_HDR_OFF + 22] = (new_ffs_size >> 16) & 0xFF
    outer_hdr = bytearray(out_fd[FFS_HDR_OFF:FFS_HDR_OFF + 24])
    outer_hdr[16] = ffs_header_checksum(outer_hdr)
    out_fd[FFS_HDR_OFF:FFS_HDR_OFF + 24] = outer_hdr

    out_fd_path = BUILD_ROOT / "UEFI-mem16g-outside-earlywdt.fd"
    out_fd_path.write_bytes(out_fd)
    assert out_fd_path.stat().st_size == 4194304

    # 6. Round-trip verification: decompress directly from final FD and verify symbols/strings
    verify_lzma = BUILD_ROOT / "verify_roundtrip.lzma"
    verify_sec = BUILD_ROOT / "verify_roundtrip.bin"
    rt_sec_sz = out_fd[SEC_HDR_OFF] | (out_fd[SEC_HDR_OFF + 1] << 8) | (out_fd[SEC_HDR_OFF + 2] << 16)
    verify_lzma.write_bytes(out_fd[LZMA_OFF:LZMA_OFF + rt_sec_sz - 24])
    run([str(BASETOOLS_BIN / "LzmaCompress"), "-d", "-o", str(verify_sec), str(verify_lzma)], cwd=BUILD_ROOT, env=env)
    rt_data = verify_sec.read_bytes()
    assert rt_data == new_sec_hdr + bytes(fv), "Round-trip LZMA verification mismatch!"
    assert rt_data.count(guid_le) == 1, f"Expected exactly 1 active DarwinBoot GUID in FV, got {rt_data.count(guid_le)}"
    assert b"darwinboot-memory-outside" in rt_data
    assert b"elden-early-wdt=1" in rt_data
    assert b"qcom,dload-mode" in rt_data
    assert "DARWINBOOT: early-wdt requested; dload-mode pa=0x%lx".encode("utf-16le") in rt_data

    print(f"[PASS] UEFI-mem16g-outside-earlywdt.fd size={out_fd_path.stat().st_size} sha256={sha256_file(out_fd_path)}", flush=True)


if __name__ == "__main__":
    main()
