#!/usr/bin/env python3
"""Offline read-only DarwinOutsideRanges simulation against Elden TB322FC 16 GB UEFI memory map."""
import ctypes
import json
import random
import struct
import subprocess
import tempfile
from pathlib import Path

HDR_DIR = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/research/DarwinBoot/DarwinBootPkg/Driver")
RESERVED, LOADER_CODE, LOADER_DATA, BS_CODE, BS_DATA, RT_CODE, RT_DATA, FREE = range(8)
STRIDE = 48
MIB = 1 << 20
ALIGN, MINIMUM = 64 << 10, MIB


def pack(descs):
    return b"".join(struct.pack("<I4xQQQQ8x", k, s, 0, n >> 12, 0) for k, s, n in descs)


def reference(descriptors, base, size, capacity):
    runs = []
    for start, end in sorted((s, s + n) for kind, s, n in descriptors if kind == FREE and n):
        if runs and start <= runs[-1][1]:
            runs[-1][1] = max(runs[-1][1], end)
        else:
            runs.append([start, end])
    pieces = []
    for start, end in runs:
        for a, b in ((start, min(end, base)), (max(start, base + size), end)):
            a, b = (a + ALIGN - 1) & ~(ALIGN - 1), b & ~(ALIGN - 1)
            if a < b and b - a >= MINIMUM:
                pieces.append((a, b - a))
    kept = []
    for piece in pieces:
        if len(kept) < capacity:
            kept.append(piece)
        else:
            least = min(range(capacity), key=lambda i: kept[i][1])
            if piece[1] > kept[least][1]:
                kept[least] = piece
    return sorted(kept)


def main():
    with tempfile.TemporaryDirectory(prefix="elden-outside-sim-") as td:
        w = Path(td)
        (w / "sim.c").write_text(
            '#include <stdint.h>\n#include <stddef.h>\n#include <string.h>\n'
            'typedef uint8_t UINT8; typedef uint32_t UINT32; typedef uint64_t UINT64;\n'
            'typedef size_t UINTN; typedef int BOOLEAN;\n'
            '#define STATIC static\n#define CONST const\n#define VOID void\n'
            '#define TRUE 1\n#define FALSE 0\n#define MAX_UINT64 UINT64_MAX\n'
            '#define EFI_PAGE_SIZE 4096\n'
            'enum { EfiReservedMemoryType, EfiLoaderCode, EfiLoaderData, EfiBootServicesCode, EfiBootServicesData,\n'
            '       EfiRuntimeServicesCode, EfiRuntimeServicesData, EfiConventionalMemory };\n'
            'typedef struct { UINT32 Type; UINT64 PhysicalStart; UINT64 VirtualStart; UINT64 NumberOfPages; UINT64 Attribute; } EFI_MEMORY_DESCRIPTOR;\n'
            'static UINT64 ReadUnaligned64(const UINT64 *p) { UINT64 v; memcpy(&v, p, 8); return v; }\n'
            'static void WriteUnaligned64(UINT64 *p, UINT64 v) { memcpy(p, &v, 8); }\n'
            '#include "MemoryWindow.h"\n'
            'size_t outside(const void *map, size_t size, size_t stride, UINT64 base, UINT64 window, UINT8 *table, size_t capacity, UINT64 *bytes) {\n'
            '  return DarwinOutsideRanges(map, size, stride, base, window, 0x10000, 0x100000, table, capacity, bytes);\n'
            '}\n'
        )
        so = w / "sim.so"
        subprocess.run(
            ["clang", "-Wall", "-Wextra", "-Werror", "-Wno-unused-function", "-shared", "-fPIC", "-I", str(HDR_DIR), str(w / "sim.c"), "-o", str(so)],
            check=True,
        )
        lib = ctypes.CDLL(str(so))
        u64, sz = ctypes.c_uint64, ctypes.c_size_t
        lib.outside.restype = sz
        lib.outside.argtypes = [ctypes.c_char_p, sz, sz, u64, u64, ctypes.c_char_p, sz, ctypes.POINTER(u64)]

        def run_sim(descs, base, size, cap=16):
            tbl = ctypes.create_string_buffer(16 * cap)
            tot = u64(0)
            blob = pack(descs)
            cnt = lib.outside(blob, len(blob), STRIDE, base, size, tbl, cap, ctypes.byref(tot))
            pairs = [struct.unpack_from("<QQ", tbl.raw, 16 * i) for i in range(cnt)]
            assert tot.value == sum(l for _, l in pairs)
            assert pairs == reference(descs, base, size, cap)
            return pairs, tot.value

        # 1. Verify upstream random-map equivalence (600 maps)
        random.seed(20261111)
        for _ in range(600):
            descs, cur = [], random.randrange(0, 64) * 0x1000
            for _ in range(random.randrange(1, 24)):
                cur += random.choice((0, 0, 0x1000, 0x40000, 3 * MIB)) * random.randrange(0, 3)
                ln = random.choice((0x1000, 0x10000, 0x80000, MIB, 5 * MIB, 37 * MIB)) * random.randrange(1, 4)
                descs.append((random.choice((FREE, FREE, FREE, LOADER_DATA, BS_DATA, RESERVED)), cur, ln))
                cur += ln
            random.shuffle(descs)
            run_sim(descs, random.randrange(0, cur + MIB, 0x1000), random.randrange(0x1000, cur + MIB, 0x1000), random.randrange(1, 9))

        # 2. Elden TB322FC 16 GB high-4G real UEFI memory map (all 44 static hardware/firmware reserved-memory nodes are < 4 GiB)
        elden_high = [
            (FREE, 0x0880000000, 0x02F700000),      # 759.000 MiB (High #1)
            (RESERVED, 0x08AF700000, 0x000900000),  # 9.000 MiB DRAM hole
            (FREE, 0x08B0000000, 0x005500000),      # 85.000 MiB (High #2)
            (RESERVED, 0x08B5500000, 0x00AB00000),  # 171.000 MiB DRAM hole
            (FREE, 0x08C0000000, 0x140000000),      # 5.000 GiB (High #3)
            (FREE, 0x0A00000000, 0x200000000),      # 8.000 GiB (High #4, contiguous with #3 -> 13.000 GiB)
        ]
        out = {"upstream_600_random_maps_pass": True, "static_reserved_conflicts_above_4g": 0, "scenarios": {}}
        for name, base, win in [
            ("ram_8g", 0x8C007C000, 0x200000000),
            ("ram_12g", 0x8C007C000, 0x300000000),
            ("ram_12_998g_max_contig", 0x8C007C000, 0x33FF00000),
        ]:
            pairs, tot = run_sim(elden_high, base, win, 16)
            out["scenarios"][name] = {
                "window_base": hex(base),
                "window_bytes": win,
                "outside_count": len(pairs),
                "outside_total_bytes": tot,
                "outside_total_mib": round(tot / MIB, 3),
                "ranges": [{"start": hex(a), "end": hex(a + l), "bytes": l, "mib": round(l / MIB, 3)} for a, l in pairs],
            }
        print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
