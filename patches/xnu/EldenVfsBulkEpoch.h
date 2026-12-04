/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 30f (AG-24 Part B):
 *   VFS VNOP_GETATTRLISTBULK In-Place Backfill + protection-epoch Sentinel
 *   (extends Wave 30c AG-7 EldenProtectionCache in kpi_vfs.o XNU unit 387).
 *
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 * Zero lock nesting: Phase 1 inline scan & Phase 2 backfill run with lock-free
 * atomic epoch/seqlock checks after filesystem directory locks are dropped.
 */
#ifndef ELDEN_VFS_BULK_EPOCH_H
#define ELDEN_VFS_BULK_EPOCH_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_VFS_BULK_MAX_FIXUPS      64U
#define ELDEN_VFS_EF_NO_XATTRS         (1U << 0)
#define ELDEN_ATTR_CMN_DP_FLAGS        0x40000000U

#define ELDEN_VFS_CLASS_DIR_NONE       0U
#define ELDEN_VFS_CLASS_C              3U
#define ELDEN_VFS_CLASS_D              4U

#define ELDEN_VFS_INO_CACHE_SIZE       1024U
#define ELDEN_VFS_INO_CACHE_SHARDS     16U

typedef struct {
    uint64_t ino;
    uint32_t entry_flags;
    uint8_t  cached_class; /* 0 = miss */
    uint8_t  resolved_class;
} EldenVfsBulkEntry;

typedef struct {
    uint32_t fixup_indices[ELDEN_VFS_BULK_MAX_FIXUPS];
    uint32_t fixup_count;
    uint32_t captured_epoch;
    bool     overflowed;
} EldenVfsBulkFixupList;

typedef uint8_t (*EldenVfsVgetClassFn)(void *ctx, uint64_t ino);

typedef struct {
    uint32_t relabel_epoch;
    uint64_t sentinel_ino;
} EldenVfsProtEpoch;

typedef struct {
    uint32_t seq;
    uint8_t  dp_class;
    uint64_t ino;
} EldenVfsInoSlot;

typedef struct {
    EldenVfsInoSlot  slots[ELDEN_VFS_INO_CACHE_SIZE];
    volatile uint32_t shard_locks[ELDEN_VFS_INO_CACHE_SHARDS];
    uint64_t         hits;
    uint64_t         misses;
} EldenVfsInoCache;

typedef struct {
    uint8_t ok;
    uint8_t scan_ok;
    uint8_t backfill_ok;
    uint8_t epoch_rej;
    uint8_t overflow_rej;
    uint8_t legacy_d;
    uint8_t post_c;
    uint8_t ino_cache_ok;
} EldenVfsBulkEpochSelfTestResult;

/* Epoch sentinel helpers (lock-free atomic relabel epoch + legacy fileid threshold). */
void elden_vfs_epoch_init(EldenVfsProtEpoch *ep, uint64_t sentinel_ino);
uint32_t elden_vfs_epoch_read(const EldenVfsProtEpoch *ep);
uint32_t elden_vfs_epoch_bump(EldenVfsProtEpoch *ep);
uint8_t elden_vfs_epoch_unlabelled_class(bool is_dir, uint64_t ino, uint64_t sentinel_ino);

/* Inode-keyed seqlock cache for lock-free bulk inline resolution. */
void elden_vfs_ino_cache_init(EldenVfsInoCache *cache);
bool elden_vfs_ino_cache_get(EldenVfsInoCache *cache, uint64_t ino, uint8_t *class_out);
void elden_vfs_ino_cache_put(EldenVfsInoCache *cache, uint64_t ino, uint8_t dp_class);

/* Phase 1 (under dir lock or batch pass): inline-resolves EF_NO_XATTRS & cache hits; queues misses. */
void elden_vfs_bulk_scan_inline(EldenVfsBulkEntry *entries, uint32_t count,
                                uint32_t current_epoch, uint8_t default_class,
                                EldenVfsBulkFixupList *fixups);

/* Phase 2 (after dir lock dropped): backfills misses via VFS_VGET iff epoch unchanged. */
bool elden_vfs_bulk_backfill(EldenVfsBulkEntry *entries, uint32_t count,
                             const EldenVfsBulkFixupList *fixups,
                             uint32_t live_epoch,
                             EldenVfsVgetClassFn vget_fn, void *ctx);

/* Pure-scalar in-memory self-test for boot telemetry verification. */
bool elden_vfs_bulk_epoch_selftest(EldenVfsBulkEpochSelfTestResult *out);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_VFS_BULK_EPOCH_H */
