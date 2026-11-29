#!/usr/bin/env python3
"""Unit tests for scripts/darwinboot_preflight.py (including DarwinBoot#7 outside-memory checks)."""

from __future__ import annotations

import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import darwinboot_preflight as preflight  # noqa: E402


def build_minimal_kernel(
    base: int = 0xFFFFFFF007004000,
    seg_size: int = 0x4000,
    entry_offset: int = 0x100,
) -> bytes:
    """Build a minimal valid thin 64-bit ARM64 MH_EXECUTE Mach-O binary."""
    lc_seg_size = 72
    lc_thread_size = 288
    sizeofcmds = lc_seg_size + lc_thread_size
    file_offset = 0x1000
    total_size = file_offset + seg_size
    buf = bytearray(total_size)

    # mach_header_64: magic, cputype(ARM64), cpusubtype(0), filetype(MH_EXECUTE=2),
    # ncmds(2), sizeofcmds, flags(0), reserved(0)
    struct.pack_into("<8I", buf, 0, 0xFEEDFACF, 0x100000C, 0, 2, 2, sizeofcmds, 0, 0)

    # LC_SEGMENT_64 (0x19)
    off = 32
    struct.pack_into("<II16sQQQQIIII", buf, off,
                     0x19, lc_seg_size, b"__TEXT".ljust(16, b"\0"),
                     base, seg_size, file_offset, seg_size, 7, 5, 0, 0)

    # LC_UNIXTHREAD (5): flavor=6 (ARM_THREAD_STATE64), count=68, pc at +272
    off += lc_seg_size
    struct.pack_into("<IIII", buf, off, 5, lc_thread_size, 6, 68)
    struct.pack_into("<Q", buf, off + 272, base + entry_offset)
    return bytes(buf)


def _encode_adt_node(
    props: list[tuple[bytes, bytes]],
    children: list[bytes] | None = None,
) -> bytes:
    children = children or []
    out = bytearray()
    out += struct.pack("<II", len(props), len(children))
    for key, value in props:
        if len(key) >= 32:
            raise ValueError("property key too long")
        out += key.ljust(32, b"\0")
        out += struct.pack("<I", len(value))
        out += value
        pad = (-len(value)) & 3
        if pad:
            out += b"\0" * pad
    for child in children:
        out += child
    return bytes(out)


def build_adt(
    *,
    window: int = 0x10000000,
    ramdisk: bool = True,
    trustcache: bool = False,
    gpuaddon: bool = False,
    outside_pairs: list[tuple[int, int]] | None = None,
    raw_outside_bytes: bytes | None = None,
    boot_args: str | None = None,
) -> bytes:
    """Build a minimal flattened Apple Device Tree matching DarwinBoot's AdtNode layout."""
    mmap_props: list[tuple[bytes, bytes]] = [(b"name", b"memory-map\0")]
    if ramdisk:
        mmap_props.append((b"RAMDisk", bytes(16)))
    if trustcache:
        mmap_props.append((b"TrustCache", bytes(16)))
    if gpuaddon:
        mmap_props.append((b"GpuAddon", bytes(16)))
    mmap_node = _encode_adt_node(mmap_props)

    chosen_props: list[tuple[bytes, bytes]] = [(b"name", b"chosen\0")]
    if window:
        chosen_props.append((b"darwinboot-memory-size", struct.pack("<Q", window)))
    if raw_outside_bytes is not None:
        chosen_props.append((b"darwinboot-memory-outside", raw_outside_bytes))
    elif outside_pairs is not None:
        payload = b"".join(struct.pack("<QQ", b, s) for b, s in outside_pairs)
        chosen_props.append((b"darwinboot-memory-outside", payload))
    if boot_args is not None:
        chosen_props.append((b"boot-args", boot_args.encode("utf-8") + b"\0"))
    chosen_node = _encode_adt_node(chosen_props, [mmap_node])

    return _encode_adt_node([(b"name", b"device-tree\0")], [chosen_node])


class ExistingPreflightRegressionTests(unittest.TestCase):
    def test_baseline_kernel_and_adt_pass(self) -> None:
        kernel = build_minimal_kernel()
        adt = build_adt(window=0x10000000, ramdisk=True)
        parsed = preflight.parse_kernel(kernel)
        tree = preflight.adt_walk(adt)
        self.assertEqual(parsed["segments"], 1)
        self.assertEqual(parsed["base"], 0xFFFFFFF007004000)
        self.assertEqual(tree["window"], 0x10000000)
        self.assertIsNotNone(tree["ramdisk"])
        self.assertEqual(tree["outside_memory_slots"], 0)
        self.assertEqual(tree["outside_memory_ranges"], [])
        self.assertIsNone(tree["payload_disk_outside"])

    def test_cli_baseline_without_outside_args_preserves_output(self) -> None:
        with tempfile.TemporaryDirectory(prefix="preflight-base-") as tmp:
            tmp_path = Path(tmp)
            kpath = tmp_path / "kernel.macho"
            apath = tmp_path / "kernel.macho.adt"
            kpath.write_bytes(build_minimal_kernel())
            apath.write_bytes(build_adt(window=0x200000000, ramdisk=True))
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "darwinboot_preflight.py"),
                 "--kernel", str(kpath), "--adt", str(apath)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("kernel: OK", proc.stdout)
            self.assertIn("adt: OK", proc.stdout)
            self.assertIn("darwinboot preflight: OK", proc.stdout)
            self.assertNotIn("outside-memory:", proc.stdout)

    def test_invalid_window_still_refused(self) -> None:
        adt = build_adt(window=0x1000)
        with self.assertRaisesRegex(ValueError, "not a valid allocation size"):
            preflight.adt_walk(adt)

    def test_missing_sidecar_still_refused(self) -> None:
        with tempfile.TemporaryDirectory(prefix="preflight-sidecar-") as tmp:
            tmp_path = Path(tmp)
            kpath = tmp_path / "kernel.macho"
            apath = tmp_path / "kernel.macho.adt"
            kpath.write_bytes(build_minimal_kernel())
            apath.write_bytes(build_adt(trustcache=True))
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "darwinboot_preflight.py"),
                 "--kernel", str(kpath), "--adt", str(apath)],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("trustcache", proc.stderr)


class FirmwareLayoutAndOutsideMemoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.layout = preflight.load_firmware_memory_layout()

    def test_firmware_dts_contains_expected_dram_and_reserved_regions(self) -> None:
        self.assertEqual(len(self.layout["dram"]), 14)
        names = {name for name, _, _ in self.layout["reserved"]}
        for expected in (
            "qdss@82800000",
            "mpss@8ba00000",
            "adspslpi@9ee00000",
            "hwfence-shbuf@d4e23000",
            "trust-ui-vm@f3800000",
            "oem-vm@f7c00000",
            "splash-region@fc800000",
            "chosen/framebuffer@fc800000",
            "uefi-fd",
            "android-initrd",
        ):
            self.assertIn(expected, names)

    def test_missing_firmware_dts_fails_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "not found"):
            preflight.validate_outside_memory_ranges(
                [(0x880000000, 0x3800000)],
                dts_path=Path("/nonexistent/elden-firmware-memory.dts"),
            )

    def test_safe_high64_hole_a_passes(self) -> None:
        # Full Candidate A: 0x8_8000_0000 .. 0x8_AF90_0000 (761 MiB)
        full_a = preflight.parse_range_spec("0x8_8000_0000..0x8_AF90_0000")
        self.assertEqual(full_a, (0x880000000, 0x2F900000))
        self.assertEqual(
            preflight.validate_outside_memory_ranges([full_a], layout=self.layout),
            [full_a],
        )
        # 56 MiB ELDENRAM payload slice inside Candidate A
        slice_a = preflight.parse_range_spec("0x880000000:0x3800000")
        self.assertEqual(
            preflight.validate_outside_memory_ranges([slice_a], layout=self.layout),
            [slice_a],
        )

    def test_safe_high64_hole_b_passes(self) -> None:
        # Full Candidate B: 0x8_B000_0000 .. 0x8_B750_0000 (117 MiB)
        full_b = preflight.parse_range_spec("0x8_B000_0000..0x8_B750_0000")
        self.assertEqual(full_b, (0x8B0000000, 0x07500000))
        self.assertEqual(
            preflight.validate_outside_memory_ranges([full_b], layout=self.layout),
            [full_b],
        )

    def test_both_high64_holes_in_adt_pass_cli(self) -> None:
        with tempfile.TemporaryDirectory(prefix="preflight-high64-") as tmp:
            tmp_path = Path(tmp)
            kpath = tmp_path / "kernel.macho"
            apath = tmp_path / "kernel.macho.adt"
            kpath.write_bytes(build_minimal_kernel())
            apath.write_bytes(
                build_adt(
                    outside_pairs=[
                        (0x880000000, 0x2F900000),
                        (0x8B0000000, 0x07500000),
                        (0, 0),
                    ]
                )
            )
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "darwinboot_preflight.py"),
                 "--kernel", str(kpath), "--adt", str(apath)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("outside-memory: OK ranges=0x880000000..0x8af900000, 0x8b0000000..0x8b7500000", proc.stdout)
            self.assertIn("darwinboot preflight: OK", proc.stdout)

    def test_low4g_reserved_and_firmware_collisions_fail_closed(self) -> None:
        cases = [
            ("qdss", (0x82800000, 0x2000000), "qdss@82800000"),
            ("mpss", (0x8BA00000, 0x01000000), "mpss@8ba00000"),
            ("adspslpi", (0x9EE00000, 0x01000000), "adspslpi@9ee00000"),
            ("initrd", (0xB7500000, 0x00100000), "android-initrd"),
            ("hwfence-shbuf", (0xD4E23000, 0x00100000), "hwfence-shbuf@d4e23000"),
            ("trust-ui-vm", (0xF3800000, 0x01000000), "trust-ui-vm@f3800000"),
            ("oem-vm", (0xF7C00000, 0x01000000), "oem-vm@f7c00000"),
            ("splash-region/GOP", (0xFC800000, 0x01000000), "fc800000"),
            ("UEFI_BASE", (0xFF300000, 0x00400000), "uefi-fd"),
        ]
        for label, rng, expected_pattern in cases:
            with self.subTest(collision=label):
                with self.assertRaisesRegex(ValueError, expected_pattern):
                    preflight.validate_outside_memory_ranges([rng], layout=self.layout)

    def test_low4g_unreserved_fragment_hits_redline(self) -> None:
        with self.assertRaisesRegex(ValueError, "low-4GiB redline"):
            preflight.validate_outside_memory_ranges([(0xA3000000, 0x01000000)], layout=self.layout)

    def test_high64_unmapped_gap_and_straddle_fail_closed(self) -> None:
        # 7 MiB gap between Candidate A and Candidate B
        with self.assertRaisesRegex(ValueError, "not contained in an available DRAM range"):
            preflight.validate_outside_memory_ranges([(0x8AF900000, 0x00700000)], layout=self.layout)
        # Straddling end of Candidate A into the gap
        with self.assertRaisesRegex(ValueError, "not contained in an available DRAM range"):
            preflight.validate_outside_memory_ranges([(0x8AF800000, 0x00200000)], layout=self.layout)
        # 139 MiB gap between Candidate B and main OS window
        with self.assertRaisesRegex(ValueError, "not contained in an available DRAM range"):
            preflight.validate_outside_memory_ranges([(0x8B7500000, 0x01000000)], layout=self.layout)

    def test_alignment_and_malformed_adt_outside_property_fail_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "4 KiB page-aligned"):
            preflight.validate_outside_memory_ranges([(0x880000001, 0x1000)], layout=self.layout)
        with self.assertRaisesRegex(ValueError, "4 KiB page-aligned"):
            preflight.validate_outside_memory_ranges([(0x880000000, 0x1800)], layout=self.layout)
        with self.assertRaisesRegex(ValueError, "invalid table length"):
            preflight.adt_walk(build_adt(raw_outside_bytes=bytes(12)))
        with self.assertRaisesRegex(ValueError, "malformed"):
            preflight.adt_walk(build_adt(outside_pairs=[(0x880000000, 0)]))

    def test_cli_collision_returns_nonzero_refused(self) -> None:
        with tempfile.TemporaryDirectory(prefix="preflight-collide-") as tmp:
            tmp_path = Path(tmp)
            kpath = tmp_path / "kernel.macho"
            apath = tmp_path / "kernel.macho.adt"
            kpath.write_bytes(build_minimal_kernel())
            apath.write_bytes(build_adt())
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "darwinboot_preflight.py"),
                 "--kernel", str(kpath), "--adt", str(apath),
                 "--outside-range", "0xFF300000:0x400000"],
                capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("darwinboot preflight: REFUSED:", proc.stderr)
            self.assertIn("uefi-fd", proc.stderr)

    def test_payload_disk_outside_zero_fallback_passes_from_adt_and_cli(self) -> None:
        with tempfile.TemporaryDirectory(prefix="preflight-fallback-") as tmp:
            tmp_path = Path(tmp)
            kpath = tmp_path / "kernel.macho"
            apath = tmp_path / "kernel.macho.adt"
            kpath.write_bytes(build_minimal_kernel())

            # Case 1: payload-disk-outside=0 in ADT /chosen/boot-args
            apath.write_bytes(
                build_adt(
                    outside_pairs=[(0, 0), (0, 0)],
                    boot_args="debug=0x8 payload-disk-outside=0 gop-surface-fence=0",
                )
            )
            proc = subprocess.run(
                [sys.executable, str(SCRIPTS / "darwinboot_preflight.py"),
                 "--kernel", str(kpath), "--adt", str(apath)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("outside-memory: FALLBACK (payload-disk-outside=0)", proc.stdout)
            self.assertIn("darwinboot preflight: OK", proc.stdout)

            # Case 2: CLI --boot-args / --payload-disk-outside 0 fallback
            apath.write_bytes(build_adt())
            proc_cli = subprocess.run(
                [sys.executable, str(SCRIPTS / "darwinboot_preflight.py"),
                 "--kernel", str(kpath), "--adt", str(apath),
                 "--boot-args", "payload-disk-outside=0"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc_cli.returncode, 0, proc_cli.stderr)
            self.assertIn("outside-memory: FALLBACK (payload-disk-outside=0)", proc_cli.stdout)

    def test_invalid_payload_disk_outside_value_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "must be 0 or 1"):
            preflight.parse_payload_disk_outside("payload-disk-outside=2")


if __name__ == "__main__":
    unittest.main()
