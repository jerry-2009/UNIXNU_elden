#!/usr/bin/env python3
"""Replay DarwinBoot's input checks against a real kernel and ADT on the host.

The loader in ``third_party/UniXNU/drivers/DarwinBoot`` parses the payload
before it touches the firmware exit path.  A rejected input prints a short
``DARWINBOOT: ...`` line on the device and returns to the menu, so the same
checks can be replayed here from the exact bytes that will be embedded in the
boot image:

* ``ParseKernel`` accepts the Mach-O header, its load commands, the segment
  layout, the ``LC_UNIXTHREAD`` entry point and the 256 MiB window bound;
* ``AdtNode`` accepts the flattened ADT, finds the optional ramdisk,
  trust-cache and GPU-addon placeholders and reads ``darwinboot-memory-size``;
* ``darwinboot-memory-outside`` (outside-window physical ranges) and
  ``payload-disk-outside=0`` (safe fallback switch) are validated fail-closed
  against ``dts/elden-firmware-memory.dts``, UEFI FD, GOP and initrd carveouts;
* the optional ``.trustcache``/``.gpuaddon`` sidecars match those placeholders
  the same way ``Boot`` requires them to.

``DarwinBoot.c`` rejects a request whose kernels the loader would refuse; this
script only reports those refusals, it does not change the payload.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import struct
import sys
from pathlib import Path


WINDOW_SIZE = 0x10000000
WINDOW_MAX = 0x200000000
BLOCK_SIZE = 0x200000
MAX_SEGMENTS = 64
MAX_UINT64 = (1 << 64) - 1
PAGE_SIZE = 0x1000
LOW_4G_LIMIT = 0x100000000
MAX_OUTSIDE_SLOTS = 64
UEFI_FD_BASE = 0xFF300000
UEFI_FD_SIZE = 0x00400000
ANDROID_INITRD_BASE = 0xB74AC000
ANDROID_INITRD_END = 0xB7FFEE30
ANDROID_INITRD_SIZE = ANDROID_INITRD_END - ANDROID_INITRD_BASE
DEFAULT_FIRMWARE_DTS = (
    Path(__file__).resolve().parents[1] / "dts" / "elden-firmware-memory.dts"
)
FIXED_FIRMWARE_CARVEOUTS: tuple[tuple[str, int, int], ...] = (
    ("uefi-fd", UEFI_FD_BASE, UEFI_FD_SIZE),
    ("android-initrd", ANDROID_INITRD_BASE, ANDROID_INITRD_SIZE),
)


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def _u64(data: bytes, offset: int) -> int:
    return struct.unpack_from("<Q", data, offset)[0]


def parse_kernel(data: bytes) -> dict:
    """Mirror ``ParseKernel`` from DarwinBoot.c."""
    size = len(data)
    if size < 32:
        raise ValueError("kernel is shorter than a Mach-O header")
    if (_u32(data, 0) != 0xFEEDFACF or _u32(data, 4) != 0x100000C
            or _u32(data, 8) != 0 or _u32(data, 12) != 2):
        raise ValueError("kernel is not a thin 64-bit ARM64 MH_EXECUTE Mach-O")
    if _u32(data, 20) > size - 32:
        raise ValueError("sizeofcmds runs past the end of the kernel")
    count = _u32(data, 16)
    end = 32 + _u32(data, 20)
    offset = 32
    segments: list[dict] = []
    entry = None
    for _ in range(count):
        if end - offset < 8:
            raise ValueError("load command header runs past sizeofcmds")
        command = _u32(data, offset)
        length = _u32(data, offset + 4)
        if length < 8 or length & 7 or length > end - offset:
            raise ValueError(f"load command at {offset:#x} has a bad length")
        if command == 0x19:
            if length < 72 or _u32(data, offset + 64) > (length - 72) // 80:
                raise ValueError(f"LC_SEGMENT_64 at {offset:#x} is malformed")
            if len(segments) == MAX_SEGMENTS:
                raise ValueError(f"kernel has more than {MAX_SEGMENTS} segments")
            if _u64(data, offset + 32) != 0:
                segment = {
                    "address": _u64(data, offset + 24),
                    "size": _u64(data, offset + 32),
                    "file_offset": _u64(data, offset + 40),
                    "file_size": _u64(data, offset + 48),
                    "protection": _u32(data, offset + 60),
                }
                if (segment["size"] > WINDOW_SIZE
                        or segment["address"] > MAX_UINT64 - segment["size"]
                        or segment["file_size"] > segment["size"]
                        or segment["file_offset"] > size
                        or segment["file_size"] > size - segment["file_offset"]):
                    raise ValueError(f"segment at {offset:#x} is outside the file or window")
                segments.append(segment)
        elif command == 5:
            if entry is not None or length != 288 or _u32(data, offset + 8) != 6 or _u32(data, offset + 12) != 68:
                raise ValueError(f"LC_UNIXTHREAD at {offset:#x} is malformed")
            entry = _u64(data, offset + 272)
        offset += length
    if offset != end:
        raise ValueError("load commands do not fill sizeofcmds")
    if entry is None or not segments:
        raise ValueError("kernel has no LC_UNIXTHREAD entry or no loaded segment")
    base = min(segment["address"] for segment in segments)
    kernel_end = max(segment["address"] + segment["size"] for segment in segments)
    executable = any(
        segment["address"] <= entry < segment["address"] + segment["file_size"]
        and segment["protection"] & 4
        for segment in segments
    )
    if not executable:
        raise ValueError("entry point is not inside an executable file-backed segment")
    for index, segment in enumerate(segments):
        for other in segments[:index]:
            if (segment["address"] < other["address"] + other["size"]
                    and other["address"] < segment["address"] + segment["size"]):
                raise ValueError("kernel segments overlap")
    if entry & 3:
        raise ValueError("entry point is not 4-byte aligned")
    if base & 0xFFF:
        raise ValueError("kernel base is not 4 KiB aligned")
    if base > MAX_UINT64 - WINDOW_SIZE:
        raise ValueError("kernel base leaves no 256 MiB window")
    if kernel_end - base > WINDOW_SIZE - BLOCK_SIZE:
        raise ValueError("kernel span exceeds the window minus the allocation block")
    return {
        "segments": len(segments),
        "base": base,
        "end": kernel_end,
        "entry": entry,
        "span": kernel_end - base,
        "entry_file_offset": next(
            segment["file_offset"] + entry - segment["address"]
            for segment in segments
            if segment["address"] <= entry < segment["address"] + segment["file_size"]
        ),
    }


def window_size_valid(size: int) -> bool:
    return WINDOW_SIZE <= size <= WINDOW_MAX and not size & (BLOCK_SIZE - 1)


def _strip_dts_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    text = re.sub(r"//[^\n]*", "", text)
    return text


def _iter_dts_child_blocks(body: str) -> list[tuple[str, str]]:
    """Return immediate ``(node_name, block_body)`` pairs inside a DTS node body."""
    children: list[tuple[str, str]] = []
    length = len(body)
    index = 0
    while index < length:
        brace = body.find("{", index)
        if brace < 0:
            break
        header = body[index:brace]
        # Take the text after the last statement terminator before '{'.
        stmt_start = max(header.rfind(";"), header.rfind("}")) + 1
        node_name = header[stmt_start:].strip()
        depth = 1
        cursor = brace + 1
        while cursor < length and depth > 0:
            ch = body[cursor]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            cursor += 1
        if depth != 0:
            raise ValueError(f"unbalanced braces in DTS node {node_name!r}")
        children.append((node_name, body[brace + 1:cursor - 1]))
        index = cursor
    return children


def _parse_reg_tuples(block: str) -> list[tuple[int, int]]:
    """Parse 2-address-cell, 2-size-cell ``reg = <...>;`` tuples from a DTS block."""
    match = re.search(r"\breg\s*=\s*(.*?);", block, flags=re.DOTALL)
    if not match:
        return []
    cells = [int(tok, 0) for tok in re.findall(r"0x[0-9a-fA-F]+|\b\d+\b", match.group(1))]
    if not cells or len(cells) % 4 != 0:
        raise ValueError("DTS reg property does not contain 4-cell (addr64, size64) tuples")
    tuples: list[tuple[int, int]] = []
    for offset in range(0, len(cells), 4):
        base = (cells[offset] << 32) | cells[offset + 1]
        size = (cells[offset + 2] << 32) | cells[offset + 3]
        tuples.append((base, size))
    return tuples


def load_firmware_memory_layout(dts_path: Path = DEFAULT_FIRMWARE_DTS) -> dict:
    """Parse available DRAM and reserved/firmware carveout ranges from firmware DTS."""
    if not dts_path.is_file():
        raise ValueError(f"firmware memory DTS not found: {dts_path}")
    clean = _strip_dts_comments(dts_path.read_text(encoding="utf-8"))
    root_blocks = _iter_dts_child_blocks(clean)
    root_body = next((body for name, body in root_blocks if name == "/"), None)
    if root_body is None:
        raise ValueError(f"firmware memory DTS {dts_path} has no root '/' node")

    dram_ranges: list[tuple[int, int]] = []
    reserved_ranges: list[tuple[str, int, int]] = []

    for node_name, node_body in _iter_dts_child_blocks(root_body):
        if node_name == "memory" or node_name.startswith("memory@"):
            for base, size in _parse_reg_tuples(node_body):
                if size > 0:
                    dram_ranges.append((base, size))
        elif node_name == "reserved-memory":
            for child_name, child_body in _iter_dts_child_blocks(node_body):
                for base, size in _parse_reg_tuples(child_body):
                    if size > 0:
                        reserved_ranges.append((child_name, base, size))
        elif node_name == "chosen":
            for child_name, child_body in _iter_dts_child_blocks(node_body):
                if child_name.startswith("framebuffer"):
                    for base, size in _parse_reg_tuples(child_body):
                        if size > 0:
                            reserved_ranges.append((f"chosen/{child_name}", base, size))

    for name, base, size in FIXED_FIRMWARE_CARVEOUTS:
        reserved_ranges.append((name, base, size))

    if not dram_ranges or not reserved_ranges:
        raise ValueError(f"firmware memory DTS {dts_path} is missing memory or reserved-memory ranges")
    return {"dram": dram_ranges, "reserved": reserved_ranges}


def _parse_int_token(token: str) -> int:
    cleaned = token.strip().replace("_", "")
    if not cleaned:
        raise ValueError("empty integer in outside-memory range")
    try:
        return int(cleaned, 0)
    except ValueError as error:
        raise ValueError(f"invalid integer {token!r} in outside-memory range") from error


def parse_range_spec(spec: str) -> tuple[int, int]:
    """Parse an outside-memory range in ``BASE:SIZE`` or ``BASE..END`` form."""
    text = spec.strip()
    if ".." in text:
        start_s, sep, end_s = text.partition("..")
        if not sep or ".." in end_s:
            raise ValueError(f"malformed outside-memory range {spec!r}")
        base = _parse_int_token(start_s)
        end = _parse_int_token(end_s)
        if end <= base:
            raise ValueError(f"outside-memory range {spec!r} has end <= base")
        return base, end - base
    if ":" in text:
        base_s, sep, size_s = text.partition(":")
        if not sep or ":" in size_s:
            raise ValueError(f"malformed outside-memory range {spec!r}")
        return _parse_int_token(base_s), _parse_int_token(size_s)
    raise ValueError(f"outside-memory range {spec!r} must use BASE:SIZE or BASE..END")


def parse_payload_disk_outside(boot_args: str | None) -> int | None:
    """Extract ``payload-disk-outside={0,1}`` from a boot-args string."""
    if not boot_args:
        return None
    value: int | None = None
    for token in boot_args.split():
        if token.startswith("payload-disk-outside="):
            raw = token.split("=", 1)[1]
            if raw not in ("0", "1"):
                raise ValueError(
                    f"payload-disk-outside must be 0 or 1, got {raw!r}"
                )
            value = int(raw)
    return value


def validate_outside_memory_ranges(
    ranges: list[tuple[int, int]],
    layout: dict | None = None,
    dts_path: Path = DEFAULT_FIRMWARE_DTS,
) -> list[tuple[int, int]]:
    """Fail-closed collision, redline, alignment and DRAM-containment checks."""
    if layout is None:
        layout = load_firmware_memory_layout(dts_path)
    validated: list[tuple[int, int]] = []
    for base, size in ranges:
        if base < 0 or size <= 0:
            raise ValueError(
                f"outside-memory range ({base:#x}, {size:#x}) must have non-negative base and positive size"
            )
        if base > MAX_UINT64 - size:
            raise ValueError(f"outside-memory range ({base:#x}, {size:#x}) overflows uint64")
        if (base & (PAGE_SIZE - 1)) or (size & (PAGE_SIZE - 1)):
            raise ValueError(
                f"outside-memory range [{base:#x}, {base + size:#x}) is not 4 KiB page-aligned"
            )
        end = base + size
        for name, r_base, r_size in layout["reserved"]:
            r_end = r_base + r_size
            if base < r_end and r_base < end:
                raise ValueError(
                    f"outside-memory range [{base:#x}, {end:#x}) overlaps reserved region "
                    f"{name} [{r_base:#x}, {r_end:#x})"
                )
        if base < LOW_4G_LIMIT:
            raise ValueError(
                f"outside-memory range [{base:#x}, {end:#x}) violates low-4GiB redline (< {LOW_4G_LIMIT:#x})"
            )
        in_dram = any(
            d_base <= base and end <= d_base + d_size
            for d_base, d_size in layout["dram"]
        )
        if not in_dram:
            raise ValueError(
                f"outside-memory range [{base:#x}, {end:#x}) is not contained in an available DRAM range"
            )
        for prev_base, prev_size in validated:
            prev_end = prev_base + prev_size
            if base < prev_end and prev_base < end:
                raise ValueError(
                    f"outside-memory range [{base:#x}, {end:#x}) overlaps another outside range "
                    f"[{prev_base:#x}, {prev_end:#x})"
                )
        validated.append((base, size))
    return validated


def adt_walk(data: bytes) -> dict:
    """Mirror ``AdtNode`` from DarwinBoot.c."""
    size = len(data)
    result = {
        "ramdisk": None,
        "trustcache": None,
        "gpuaddon": None,
        "window": 0,
        "keep_packed": False,
        "outside_memory_slots": 0,
        "outside_memory_ranges": [],
        "boot_args": None,
        "payload_disk_outside": None,
    }

    def walk(offset: int, depth: int, parent_path: int) -> int:
        if depth > 64 or size - offset < 8:
            raise ValueError("ADT node header is truncated")
        properties = _u32(data, offset)
        children = _u32(data, offset + 4)
        offset += 8
        if properties > (size - offset) // 36:
            raise ValueError(f"ADT node at depth {depth} claims too many properties")
        name = None
        candidate = trust_candidate = addon_candidate = memory_candidate = None
        outside_candidate = boot_args_candidate = None
        for _ in range(properties):
            if size - offset < 36:
                raise ValueError("ADT property header is truncated")
            if data[offset:offset + 32].find(0) < 0:
                raise ValueError("ADT property name is not NUL padded")
            length = _u32(data, offset + 32)
            offset += 36
            if length > size - offset:
                raise ValueError("ADT property value runs past the tree")
            key = data[offset - 36:offset - 4].split(b"\0", 1)[0]
            value_offset = offset
            if key == b"name":
                if name is not None:
                    raise ValueError("ADT node has two name properties")
                name = data[value_offset:value_offset + length]
            if key in (b"RAMDisk", b"PackedRAMDisk"):
                if key == b"PackedRAMDisk":
                    if result["keep_packed"]:
                        raise ValueError("ADT has two packed ramdisk markers")
                    result["keep_packed"] = True
                if candidate is not None or length != 16:
                    raise ValueError("ADT RAMDisk placeholder is duplicated or not 16 bytes")
                candidate = value_offset
            if key == b"TrustCache":
                if trust_candidate is not None or length != 16:
                    raise ValueError("ADT TrustCache placeholder is duplicated or not 16 bytes")
                trust_candidate = value_offset
            if key == b"GpuAddon":
                if addon_candidate is not None or length != 16:
                    raise ValueError("ADT GpuAddon placeholder is duplicated or not 16 bytes")
                addon_candidate = value_offset
            if key == b"darwinboot-memory-size":
                if memory_candidate is not None or length != 8:
                    raise ValueError("ADT darwinboot-memory-size is duplicated or not 8 bytes")
                memory_candidate = value_offset
            if key == b"darwinboot-memory-outside":
                if (outside_candidate is not None or length == 0
                        or length % 16 != 0 or length > MAX_OUTSIDE_SLOTS * 16):
                    raise ValueError(
                        "ADT darwinboot-memory-outside is duplicated or has invalid table length"
                    )
                outside_candidate = (value_offset, length)
            if key == b"boot-args":
                if boot_args_candidate is not None:
                    raise ValueError("ADT boot-args is duplicated")
                boot_args_candidate = (value_offset, length)
            offset += length
            if ((offset + 3) & ~3) > size:
                raise ValueError("ADT property padding runs past the tree")
            offset = (offset + 3) & ~3
        path = 3
        if depth == 0:
            path = 0
        if depth == 1 and parent_path == 0 and name == b"chosen\0":
            path = 1
        if depth == 2 and parent_path == 1 and name == b"memory-map\0":
            path = 2
        if path == 2 and candidate is not None:
            if result["ramdisk"] is not None:
                raise ValueError("ADT has more than one RAMDisk placeholder")
            result["ramdisk"] = candidate
        if path == 2 and trust_candidate is not None:
            if result["trustcache"] is not None:
                raise ValueError("ADT has more than one TrustCache placeholder")
            result["trustcache"] = trust_candidate
        if path == 2 and addon_candidate is not None:
            if result["gpuaddon"] is not None:
                raise ValueError("ADT has more than one GpuAddon placeholder")
            result["gpuaddon"] = addon_candidate
        if memory_candidate is not None:
            if path != 1 or result["window"] != 0:
                raise ValueError("ADT darwinboot-memory-size is not a single /chosen property")
            result["window"] = _u64(data, memory_candidate)
            if not window_size_valid(result["window"]):
                raise ValueError(f"ADT window {result['window']:#x} is not a valid allocation size")
        if outside_candidate is not None:
            if path != 1 or result["outside_memory_slots"] != 0:
                raise ValueError("ADT darwinboot-memory-outside is not a single /chosen property")
            out_offset, out_length = outside_candidate
            slots = out_length // 16
            result["outside_memory_slots"] = slots
            for slot in range(slots):
                pair_base = _u64(data, out_offset + slot * 16)
                pair_size = _u64(data, out_offset + slot * 16 + 8)
                if pair_base == 0 and pair_size == 0:
                    continue
                if pair_base == 0 or pair_size == 0:
                    raise ValueError(
                        f"ADT darwinboot-memory-outside slot {slot} has malformed (base={pair_base:#x}, size={pair_size:#x})"
                    )
                result["outside_memory_ranges"].append((pair_base, pair_size))
        if boot_args_candidate is not None and path == 1:
            ba_offset, ba_length = boot_args_candidate
            raw_args = data[ba_offset:ba_offset + ba_length]
            decoded = raw_args.split(b"\0", 1)[0].decode("utf-8", errors="strict")
            result["boot_args"] = decoded
            result["payload_disk_outside"] = parse_payload_disk_outside(decoded)
        if children > (size - offset) // 8:
            raise ValueError(f"ADT node at depth {depth} claims too many children")
        for _ in range(children):
            offset = walk(offset, depth + 1, path)
        return offset

    if walk(0, 0, 3) != size:
        raise ValueError("ADT walk did not consume the whole tree")
    return result


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel", type=Path, required=True)
    parser.add_argument("--adt", type=Path, required=True)
    parser.add_argument("--expect-kernel-bytes", type=int)
    parser.add_argument("--expect-kernel-sha256")
    parser.add_argument(
        "--outside-range",
        action="append",
        default=[],
        metavar="BASE:SIZE|BASE..END",
        help="outside-window physical range (e.g. DARWIN_INPUT_PAYLOAD_DISK) to validate fail-closed",
    )
    parser.add_argument(
        "--boot-args",
        help="optional boot-args string to inspect for payload-disk-outside={0,1}",
    )
    parser.add_argument(
        "--payload-disk-outside",
        type=int,
        choices=(0, 1),
        help="explicit override for payload-disk-outside switch (0 = safe fallback mode)",
    )
    parser.add_argument(
        "--firmware-dts",
        type=Path,
        default=DEFAULT_FIRMWARE_DTS,
        help="firmware memory DTS used for reserved-memory and DRAM collision checks",
    )
    args = parser.parse_args()

    kernel = args.kernel.read_bytes()
    adt = args.adt.read_bytes()
    if args.expect_kernel_bytes is not None and len(kernel) != args.expect_kernel_bytes:
        raise SystemExit(f"kernel is {len(kernel)} bytes, want {args.expect_kernel_bytes}")
    if args.expect_kernel_sha256 and sha256(kernel) != args.expect_kernel_sha256:
        raise SystemExit("kernel SHA-256 differs from the expected value")
    parsed = parse_kernel(kernel)
    tree = adt_walk(adt)
    here = args.kernel.parent
    sidecars = {
        "trustcache": Path(str(args.kernel) + ".trustcache"),
        "gpuaddon": Path(str(args.kernel) + ".gpuaddon"),
    }
    present = {name: path.is_file() for name, path in sidecars.items()}
    for name, present_here in present.items():
        placeholder = tree[name]
        if present_here and placeholder is None:
            raise SystemExit(f"{name} sidecar is present but the ADT has no matching placeholder")
        if not present_here and placeholder is not None:
            raise SystemExit(f"ADT has a {name} placeholder but the sidecar is missing")

    outside_switch = tree["payload_disk_outside"]
    cli_boot_args_switch = parse_payload_disk_outside(args.boot_args)
    if cli_boot_args_switch is not None:
        outside_switch = cli_boot_args_switch
    if args.payload_disk_outside is not None:
        outside_switch = args.payload_disk_outside

    outside_ranges = list(tree["outside_memory_ranges"])
    outside_ranges.extend(parse_range_spec(spec) for spec in args.outside_range)
    outside_status = None
    if outside_switch == 0:
        outside_status = "FALLBACK (payload-disk-outside=0)"
    elif outside_ranges:
        validated = validate_outside_memory_ranges(outside_ranges, dts_path=args.firmware_dts)
        formatted = ", ".join(f"{base:#x}..{base + size:#x}" for base, size in validated)
        outside_status = f"OK ranges={formatted}"
    elif tree["outside_memory_slots"] > 0:
        outside_status = f"PLACEHOLDER slots={tree['outside_memory_slots']}"

    print(
        f"kernel: OK segments={parsed['segments']} base={parsed['base']:#x} "
        f"end={parsed['end']:#x} entry={parsed['entry']:#x} span={parsed['span']:#x} "
        f"entry-file-offset={parsed['entry_file_offset']:#x}"
    )
    print(
        "adt: OK "
        f"tree={len(adt)} bytes window={tree['window']:#x} "
        f"ramdisk={'present' if tree['ramdisk'] is not None else 'absent'} "
        f"trustcache={'present' if tree['trustcache'] is not None else 'absent'} "
        f"gpuaddon={'present' if tree['gpuaddon'] is not None else 'absent'}"
    )
    if outside_status is not None:
        print(f"outside-memory: {outside_status}")
    if present["trustcache"] or present["gpuaddon"]:
        print("sidecars: " + ", ".join(name for name, here in present.items() if here))
    print("darwinboot preflight: OK")


if __name__ == "__main__":
    try:
        main()
    except ValueError as error:
        raise SystemExit(f"darwinboot preflight: REFUSED: {error}") from error
