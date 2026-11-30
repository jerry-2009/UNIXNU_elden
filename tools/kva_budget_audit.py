#!/usr/bin/env python3
"""Static KVA budget & submap ledger calculator for XNU 23.6.0 DEVELOPMENT_ARM64_BCM2837.

Calibrated byte-for-byte against 8.000 GiB live boot log 20261130-113437.bin
(SHA256 c3696a829352c5d33b15e734491f79d678bea035fa46666c4ddfbe96f138317d).
"""
import json
import sys

KIB = 1024
MIB = 1024 ** 2
GIB = 1024 ** 3
PAGE_SIZE = 4096

VM_MIN_KERNEL_ADDRESS = 0xFFFFFFE000000000
LOW_GLOBAL_BASE_ADDRESS = 0xFFFFFFF000000000
G_VIRT_BASE_8G_OBS = 0xFFFFFFF00427C000
VREGION1_START_OBS = 0xFFFFFFFBFFDFC000
VM_MAX_KERNEL_ADDRESS = 0xFFFFFFFBFFFFFFFF

KERNEL_STATIC_OVERHEAD = 0x44000000  # 1,088 MiB above LOW_GLOBAL_BASE_ADDRESS

FIXED_SUBMAPS = [
    ('gIOKitPageableFixed2', 96 * MIB),
    ('mb', 128 * MIB),
    ('gIOKitPageableFixed3', 96 * MIB),
    ('io_submap', 8 * MIB),
    ('gIOKitPageableFixed0', 96 * MIB),
    ('ipc_kernel_map', 32 * MIB),
    ('ipc_kernel_copy_map', 8 * MIB),
    ('bsd_pageable', 0x10C2000),
    ('bufferhdr', 0x784000),
    ('gIOKitPageableFixed1', 96 * MIB),
    ('kmem_ptr_range_meta', 0x44000),
]

FREEZER_SWAP_RESERVE = 5 * 128 * MIB
C_SEG_BUFSIZE = 64 * KIB
C_SEG_ALLOCSIZE = C_SEG_BUFSIZE + PAGE_SIZE
ZONE_MAP_MAX = 8 * GIB
KALLOC_MINSIZE = 16


def round_page(x: int) -> int:
    return (x + PAGE_SIZE - 1) & ~(PAGE_SIZE - 1)


def compute_compressor_va(mem_bytes: int, compressor_cap_bytes: int | None) -> int:
    pool = mem_bytes if compressor_cap_bytes is None else min(mem_bytes, compressor_cap_bytes)
    incore_segs = pool // C_SEG_ALLOCSIZE
    swap_segs = FREEZER_SWAP_RESERVE // C_SEG_ALLOCSIZE
    total_segs = incore_segs + swap_segs
    arr_size = round_page(total_segs * 16)
    buf_size = round_page(total_segs * C_SEG_ALLOCSIZE)
    return arr_size + buf_size + C_SEG_BUFSIZE + (C_SEG_ALLOCSIZE + 2 * PAGE_SIZE)


def compute_zone_meta_va(mem_bytes: int, zone_va_bytes: int) -> tuple[int, int, int]:
    meta = round_page((zone_va_bytes // PAGE_SIZE) * 16) + 2 * (16 * KIB)
    wired_max = min(mem_bytes // 2, ZONE_MAP_MAX)
    bits = round_page(wired_max // (8 * KALLOC_MINSIZE))
    return meta, bits, meta + bits


def simulate(mem_gib: int, zone_va_gib: int, compressor_cap_gib: int | None) -> dict:
    mem_bytes = mem_gib * GIB
    zone_va_bytes = zone_va_gib * GIB
    cap_bytes = None if compressor_cap_gib is None else compressor_cap_gib * GIB

    virt_space_start = LOW_GLOBAL_BASE_ADDRESS + KERNEL_STATIC_OVERHEAD + mem_bytes
    avail_kva = VREGION1_START_OBS - virt_space_start

    fixed_total = sum(sz for _, sz in FIXED_SUBMAPS)
    z_meta, z_bits, zone_meta_total = compute_zone_meta_va(mem_bytes, zone_va_bytes)
    compressor_va = compute_compressor_va(mem_bytes, cap_bytes)

    total_claims = fixed_total + zone_meta_total + zone_va_bytes + compressor_va
    headroom = avail_kva - total_claims

    return {
        'mem_gib': mem_gib,
        'zone_va_gib': zone_va_gib,
        'compressor_cap_gib': compressor_cap_gib,
        'virtual_space_start': hex(virt_space_start),
        'vregion1_start': hex(VREGION1_START_OBS),
        'usable_kva_gib': round(avail_kva / GIB, 3),
        'fixed_submaps_mib': round(fixed_total / MIB, 2),
        'zone_meta_mib': round(zone_meta_total / MIB, 2),
        'zones_va_gib': round(zone_va_bytes / GIB, 3),
        'compressor_va_gib': round(compressor_va / GIB, 3),
        'total_claims_gib': round(total_claims / GIB, 3),
        'kmem_headroom_gib': round(headroom / GIB, 3),
        'kmem_data_gib': round(max(headroom, 0) * 0.50 / GIB, 3),
        'kmem_sprayqtn_gib': round(max(headroom, 0) * 0.25 / GIB, 3),
        'kmem_ptr_gib': round(max(headroom, 0) * 0.25 / GIB, 3),
        'underflow': headroom < 0,
    }


def main() -> int:
    report = {
        'baseline_unmodified': [simulate(m, 24, None) for m in (8, 12, 16)],
        'route_b_tuned': [simulate(m, 16, 6) for m in (8, 12, 16)],
    }
    print(json.dumps(report, indent=2))
    r12 = report['route_b_tuned'][1]
    r16 = report['route_b_tuned'][2]
    assert not r12['underflow'] and r12['kmem_headroom_gib'] >= 4.0
    assert not r16['underflow'] and r16['kmem_headroom_gib'] >= 4.0
    return 0


if __name__ == '__main__':
    sys.exit(main())
