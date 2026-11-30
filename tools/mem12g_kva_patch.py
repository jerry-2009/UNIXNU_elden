"""Route B deterministic XNU source deriver for 12.000 / 16.000 GiB KVA headroom.

Preserves T1SZ_BOOT=25 (3-level 4 KiB page tables), gVirtBase (0xfffffff00427c000),
DarwinBoot loader contract, and 30/30 Apple prelinked regions while freeing 10+ GiB
of KVA inside the 47.93 GiB window via:
  1. ZONE_MAP_VA_SIZE: 24 GiB -> 16 GiB (saves 8.000 GiB zones + 32 MiB zone_meta)
  2. vm_compressor.c: cap !XNU_TARGET_OS_OSX compressor_pool_max_size to 6 GiB
     (saves 2.000 GiB @ 8 GiB, 6.000 GiB @ 12 GiB, 10.000 GiB @ 16 GiB)
  3. BOOTSTRAP_TABLE_SIZE: 16 -> 36 pages (147,456 B) for 12 GiB identity/linear maps
"""
import hashlib

BOOTSTRAP_PAGES_12G = 36
BOOTSTRAP_BYTES_12G = BOOTSTRAP_PAGES_12G * 4096
ZONE_MAP_VA_GIB = 16
COMPRESSOR_MAX_GIB = 6

HASHES = {
    'pmap.h': '0e08e561df74ee4cf838cda9c95838e588d1d90f16cb5531b57aec08f0be4c7c',
    'assym.s': 'b965fb1086420d08591a2e40cfa099b2018d3046b15137bf8d063c9a2ede401d',
    'arm_vm_init.c': '372d0449a312dc4391aa1e6b5adee35dd2a87b4c7beb0000954a3d84808493e3',
    'zalloc.c': '608651df749dc5a1b8d8cddbb85598a4515829e8a043e86737d264415c361626',
    'vm_compressor.c': '4a4ec03cd0af7989e74b6b93549245693e8707e9f5ba012aee415ee91cc9428a',
}


def derive(name: str, data: bytes, bootstrap_pages: int = BOOTSTRAP_PAGES_12G) -> bytes:
    if hashlib.sha256(data).hexdigest() != HASHES[name]:
        raise ValueError(f'Unexpected input SHA256 for {name}')

    if name == 'pmap.h':
        old = (
            b'/* Native 4 KiB: two roots plus up to seven L2 pages per 6 GiB mapping.\n'
            b' * The physical and virtual bases may each straddle an extra 1 GiB region.\n'
            b' */\n'
            b'#define BOOTSTRAP_TABLE_SIZE (ARM_PGBYTES * 16)'
        )
        new = (
            f'/* Native 4 KiB: 12 GiB identity/linear maps + 1 GiB slide need at most 32 pages.\n'
            f' * Reserve {bootstrap_pages} pages for conservative aperture/slide margin.\n'
            f' */\n'
            f'#define BOOTSTRAP_TABLE_SIZE (ARM_PGBYTES * {bootstrap_pages})'
        ).encode()
        if data.count(old) != 1:
            raise ValueError('pmap.h BOOTSTRAP_TABLE_SIZE anchor mismatch')
        return data.replace(old, new, 1)

    if name == 'assym.s':
        bs_bytes = bootstrap_pages * 4096
        for key in ('BOOTSTRAP_TABLE_BYTES', 'BOOTSTRAP_TABLE_BYTES_NUM'):
            old = f'#define {key} 65536\n'.encode()
            new = f'#define {key} {bs_bytes}\n'.encode()
            if data.count(old) != 1:
                raise ValueError(f'assym.s anchor mismatch: {key}')
            data = data.replace(old, new, 1)
        return data

    if name == 'arm_vm_init.c':
        old = b'\tif (pages_used > BOOTSTRAP_TABLE_SIZE) {'
        new = (
            b'#if !defined(APPLE_ARM64_ARCH_FAMILY) && !__ARM_16K_PG__\n'
            b'\t/* Compare pages with pages; the pool macro is measured in bytes. */\n'
            b'\tif (pages_used > (BOOTSTRAP_TABLE_SIZE / ARM_PGBYTES)) {\n'
            b'#else\n'
            b'\tif (pages_used > BOOTSTRAP_TABLE_SIZE) {\n'
            b'#endif'
        )
        if data.count(old) != 1:
            raise ValueError('arm_vm_init.c anchor mismatch')
        return data.replace(old, new, 1)

    if name == 'zalloc.c':
        old = (
            b'#define ZONE_MAP_MAX            (8ULL << 30)\n'
            b'#define ZONE_MAP_VA_SIZE        (24ULL << 30)\n'
        )
        new = (
            '#define ZONE_MAP_MAX            (8ULL << 30)\n'
            f'#define ZONE_MAP_VA_SIZE        ({ZONE_MAP_VA_GIB}ULL << 30)\n'
        ).encode()
        if data.count(old) != 1:
            raise ValueError('zalloc.c ZONE_MAP_VA_SIZE anchor mismatch')
        return data.replace(old, new, 1)

    if name == 'vm_compressor.c':
        old = (
            b'\tif (compressor_pool_max_size > max_mem) {\n'
            b'\t\tcompressor_pool_max_size = max_mem;\n'
            b'\t}\n'
        )
        new = (
            '\tif (compressor_pool_max_size > max_mem) {\n'
            '\t\tcompressor_pool_max_size = max_mem;\n'
            '\t}\n'
            f'\tif (compressor_pool_max_size > ({COMPRESSOR_MAX_GIB}ULL << 30)) {{\n'
            f'\t\tcompressor_pool_max_size = ({COMPRESSOR_MAX_GIB}ULL << 30);\n'
            '\t}\n'
        ).encode()
        if data.count(old) != 1:
            raise ValueError('vm_compressor.c compressor_pool_max_size anchor mismatch')
        return data.replace(old, new, 1)

    raise KeyError(f'Unknown file: {name}')
