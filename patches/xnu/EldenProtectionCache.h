/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (21H461) VFS MNT_CPROTECT Lock-Free Seqlock Cache (2048 slots / 16 shards),
 * APFSIOC_VOLUME_CLASSKB_OP ('J', 90), and Data-mount FENCRYPTED Open-Mode Strip.
 *
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 * Reference: brunostjohn/ios-on-switch-lmao kernel/switch/vfs/protection.c.
 */
#ifndef ELDEN_PROTECTION_CACHE_H
#define ELDEN_PROTECTION_CACHE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_PROT_CACHE_SIZE        2048U
#define ELDEN_PROT_CACHE_SHARDS      16U

/* Protection class state byte bits */
#define ELDEN_PROT_CLASS_MASK        0x07U
#define ELDEN_PROT_LABEL_KNOWN       0x10U
#define ELDEN_PROT_LABELLED          0x20U
#define ELDEN_PROT_CLASS_KNOWN       0x40U

/* Standard iOS Content Protection classes */
#define ELDEN_PROT_CLASS_DEFAULT     0U
#define ELDEN_PROT_CLASS_A           1U
#define ELDEN_PROT_CLASS_B           2U
#define ELDEN_PROT_CLASS_C           3U
#define ELDEN_PROT_CLASS_D           4U
#define ELDEN_PROT_CLASS_DIR_NONE    0U

/* Darwin _IOW('J', 90, char[40]) = 0x80000000 | (40 << 16) | ('J' << 8) | 90 */
#define ELDEN_APFSIOC_VOLUME_CLASSKB_OP  0x80284A5AU
#define ELDEN_VFS_OPEN_FENCRYPTED        0x20000000U

typedef struct {
    uint32_t  seq;
    uint32_t  vid;
    uintptr_t vp;
    uint8_t   state;
} EldenProtSlot;

typedef struct {
    uint32_t relabel_gen;
    uint32_t relabel_active;
} EldenProtShard;

typedef struct {
    EldenProtSlot  slots[ELDEN_PROT_CACHE_SIZE];
    EldenProtShard shards[ELDEN_PROT_CACHE_SHARDS];
    uint64_t       hits;
    uint64_t       misses;
    uint64_t       stale_fills_dropped;
} EldenProtCache;

void elden_prot_cache_init(EldenProtCache *cache);

/* Lock-free seqlock read. Returns true on valid hit (*state_out filled), false on miss/contention. */
bool elden_prot_cache_get(EldenProtCache *cache, uintptr_t vp, uint32_t vid, uint8_t *state_out);

/* Read current shard relabel generation before doing disk xattr I/O. */
uint32_t elden_prot_cache_begin_read_gen(const EldenProtCache *cache, uintptr_t vp);

/*
 * Fill cache slot (caller holds shard spinlock). Drops fill if shard relabel_gen changed
 * or relabel_active > 0 while disk xattr read was in flight.
 */
bool elden_prot_cache_fill_locked(EldenProtCache *cache, uintptr_t vp, uint32_t vid,
                                  uint32_t captured_gen, uint8_t state);

/* Invalidate a vnode slot and bump shard relabel_gen on setxattr/relabel (caller holds shard spinlock). */
void elden_prot_cache_invalidate_locked(EldenProtCache *cache, uintptr_t vp, uint32_t vid);

/* Helper: check APFSIOC_VOLUME_CLASSKB_OP and Data-mount FENCRYPTED strip. */
bool elden_prot_is_classkb_ioctl(uint32_t cmd, bool is_data_volume);
uint32_t elden_prot_strip_fencrypted(bool is_data_volume, uint32_t fmode);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_PROTECTION_CACHE_H */
