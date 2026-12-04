/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 30f (AG-24 Part B):
 *   VFS VNOP_GETATTRLISTBULK In-Place Backfill + protection-epoch Sentinel.
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#include "EldenVfsBulkEpoch.h"

static inline uint32_t
elden_vfs_ino_slot_index(uint64_t ino)
{
    return (uint32_t)((ino ^ (ino >> 10) ^ (ino >> 20)) & (ELDEN_VFS_INO_CACHE_SIZE - 1U));
}

static inline uint32_t
elden_vfs_ino_shard_index(uint32_t idx)
{
    return idx & (ELDEN_VFS_INO_CACHE_SHARDS - 1U);
}

void
elden_vfs_epoch_init(EldenVfsProtEpoch *ep, uint64_t sentinel_ino)
{
    if (ep == NULL) {
        return;
    }
    __atomic_store_n(&ep->relabel_epoch, 1U, __ATOMIC_RELEASE);
    __atomic_store_n(&ep->sentinel_ino, sentinel_ino, __ATOMIC_RELEASE);
}

uint32_t
elden_vfs_epoch_read(const EldenVfsProtEpoch *ep)
{
    if (ep == NULL) {
        return 0U;
    }
    return __atomic_load_n(&ep->relabel_epoch, __ATOMIC_ACQUIRE);
}

uint32_t
elden_vfs_epoch_bump(EldenVfsProtEpoch *ep)
{
    if (ep == NULL) {
        return 0U;
    }
    return __atomic_add_fetch(&ep->relabel_epoch, 1U, __ATOMIC_ACQ_REL);
}

uint8_t
elden_vfs_epoch_unlabelled_class(bool is_dir, uint64_t ino, uint64_t sentinel_ino)
{
    /*
     * Historical unlabelled files predating protection-epoch (or when no sentinel
     * is active yet) preserve Class D compatibility; post-epoch unlabelled files
     * follow iOS default (Class C for regular files, DIR_NONE for directories).
     */
    if (sentinel_ino == 0ULL || ino < sentinel_ino) {
        return ELDEN_VFS_CLASS_D;
    }
    return is_dir ? ELDEN_VFS_CLASS_DIR_NONE : ELDEN_VFS_CLASS_C;
}

void
elden_vfs_ino_cache_init(EldenVfsInoCache *cache)
{
    if (cache == NULL) {
        return;
    }
    uint8_t *p = (uint8_t *)cache;
    for (size_t i = 0U; i < sizeof(*cache); ++i) {
        p[i] = 0U;
    }
}

bool
elden_vfs_ino_cache_get(EldenVfsInoCache *cache, uint64_t ino, uint8_t *class_out)
{
    if (cache == NULL || ino == 0ULL || class_out == NULL) {
        return false;
    }
    const EldenVfsInoSlot *slot = &cache->slots[elden_vfs_ino_slot_index(ino)];
    const uint32_t seq1 = __atomic_load_n(&slot->seq, __ATOMIC_ACQUIRE);
    if ((seq1 & 1U) != 0U) {
        __atomic_fetch_add(&cache->misses, 1ULL, __ATOMIC_RELAXED);
        return false;
    }
    const uint64_t cached_ino = __atomic_load_n(&slot->ino, __ATOMIC_RELAXED);
    const uint8_t dp_class = __atomic_load_n(&slot->dp_class, __ATOMIC_RELAXED);
    __atomic_thread_fence(__ATOMIC_ACQUIRE);
    if (__atomic_load_n(&slot->seq, __ATOMIC_RELAXED) != seq1 ||
        cached_ino != ino || dp_class == 0U || dp_class > 7U) {
        __atomic_fetch_add(&cache->misses, 1ULL, __ATOMIC_RELAXED);
        return false;
    }
    *class_out = dp_class;
    __atomic_fetch_add(&cache->hits, 1ULL, __ATOMIC_RELAXED);
    return true;
}

void
elden_vfs_ino_cache_put(EldenVfsInoCache *cache, uint64_t ino, uint8_t dp_class)
{
    if (cache == NULL || ino == 0ULL || dp_class == 0U || dp_class > 7U) {
        return;
    }
    const uint32_t idx = elden_vfs_ino_slot_index(ino);
    const uint32_t shard = elden_vfs_ino_shard_index(idx);
    while (__atomic_exchange_n(&cache->shard_locks[shard], 1U, __ATOMIC_ACQUIRE) != 0U) {
#if defined(__aarch64__)
        __asm__ volatile("yield");
#endif
    }
    EldenVfsInoSlot *slot = &cache->slots[idx];
    const uint32_t seq = slot->seq;
    __atomic_store_n(&slot->seq, seq + 1U, __ATOMIC_RELAXED);
    __atomic_thread_fence(__ATOMIC_RELEASE);
    __atomic_store_n(&slot->ino, ino, __ATOMIC_RELAXED);
    __atomic_store_n(&slot->dp_class, dp_class, __ATOMIC_RELAXED);
    __atomic_store_n(&slot->seq, seq + 2U, __ATOMIC_RELEASE);
    __atomic_store_n(&cache->shard_locks[shard], 0U, __ATOMIC_RELEASE);
}

void
elden_vfs_bulk_scan_inline(EldenVfsBulkEntry *entries, uint32_t count,
                           uint32_t current_epoch, uint8_t default_class,
                           EldenVfsBulkFixupList *fixups)
{
    if (fixups == NULL) {
        return;
    }
    fixups->fixup_count = 0U;
    fixups->captured_epoch = current_epoch;
    fixups->overflowed = false;
    if (entries == NULL) {
        return;
    }

    for (uint32_t i = 0U; i < count; ++i) {
        if ((entries[i].entry_flags & ELDEN_VFS_EF_NO_XATTRS) != 0U) {
            entries[i].resolved_class = default_class;
        } else if (entries[i].cached_class != 0U) {
            entries[i].resolved_class = entries[i].cached_class;
        } else {
            if (fixups->fixup_count < ELDEN_VFS_BULK_MAX_FIXUPS) {
                fixups->fixup_indices[fixups->fixup_count++] = i;
            } else {
                fixups->overflowed = true;
            }
        }
    }
}

bool
elden_vfs_bulk_backfill(EldenVfsBulkEntry *entries, uint32_t count,
                        const EldenVfsBulkFixupList *fixups,
                        uint32_t live_epoch,
                        EldenVfsVgetClassFn vget_fn, void *ctx)
{
    if (entries == NULL || fixups == NULL || vget_fn == NULL) {
        return false;
    }
    if (fixups->overflowed || live_epoch != fixups->captured_epoch) {
        return false; /* Epoch changed (setclass/unmount) or overflow -> caller takes slow fallback */
    }
    for (uint32_t k = 0U; k < fixups->fixup_count; ++k) {
        uint32_t idx = fixups->fixup_indices[k];
        if (idx >= count) {
            return false;
        }
        entries[idx].resolved_class = vget_fn(ctx, entries[idx].ino);
    }
    return true;
}

static uint8_t
elden_vfs_selftest_vget(void *ctx, uint64_t ino)
{
    (void)ctx;
    return (ino == 1003ULL) ? 2U : ELDEN_VFS_CLASS_C;
}

bool
elden_vfs_bulk_epoch_selftest(EldenVfsBulkEpochSelfTestResult *out)
{
    EldenVfsBulkEntry entries[4];
    entries[0].ino = 1001ULL; entries[0].entry_flags = ELDEN_VFS_EF_NO_XATTRS; entries[0].cached_class = 0U; entries[0].resolved_class = 0U;
    entries[1].ino = 1002ULL; entries[1].entry_flags = 0U;                     entries[1].cached_class = 3U; entries[1].resolved_class = 0U;
    entries[2].ino = 1003ULL; entries[2].entry_flags = 0U;                     entries[2].cached_class = 0U; entries[2].resolved_class = 0U;
    entries[3].ino = 1004ULL; entries[3].entry_flags = 0U;                     entries[3].cached_class = 0U; entries[3].resolved_class = 0U;

    EldenVfsBulkFixupList fixups;
    elden_vfs_bulk_scan_inline(entries, 4U, 7U, ELDEN_VFS_CLASS_D, &fixups);
    uint8_t scan_ok = (entries[0].resolved_class == ELDEN_VFS_CLASS_D &&
                       entries[1].resolved_class == 3U &&
                       fixups.fixup_count == 2U &&
                       fixups.fixup_indices[0] == 2U &&
                       fixups.fixup_indices[1] == 3U &&
                       !fixups.overflowed) ? 1U : 0U;

    bool bf_ok_b = elden_vfs_bulk_backfill(entries, 4U, &fixups, 7U, elden_vfs_selftest_vget, NULL);
    uint8_t backfill_ok = (bf_ok_b && entries[2].resolved_class == 2U && entries[3].resolved_class == ELDEN_VFS_CLASS_C) ? 1U : 0U;

    bool epoch_rej_b = !elden_vfs_bulk_backfill(entries, 4U, &fixups, 8U, elden_vfs_selftest_vget, NULL);
    uint8_t epoch_rej = epoch_rej_b ? 1U : 0U;

    fixups.overflowed = true;
    uint8_t overflow_rej = (!elden_vfs_bulk_backfill(entries, 4U, &fixups, 7U, elden_vfs_selftest_vget, NULL)) ? 1U : 0U;

    uint8_t legacy_d = (elden_vfs_epoch_unlabelled_class(false, 499ULL, 500ULL) == ELDEN_VFS_CLASS_D &&
                        elden_vfs_epoch_unlabelled_class(false, 999ULL, 0ULL) == ELDEN_VFS_CLASS_D) ? 1U : 0U;
    uint8_t post_c = (elden_vfs_epoch_unlabelled_class(false, 500ULL, 500ULL) == ELDEN_VFS_CLASS_C &&
                      elden_vfs_epoch_unlabelled_class(true, 500ULL, 500ULL) == ELDEN_VFS_CLASS_DIR_NONE) ? 1U : 0U;

    static EldenVfsInoCache tmp_cache;
    elden_vfs_ino_cache_init(&tmp_cache);
    elden_vfs_ino_cache_put(&tmp_cache, 1002ULL, 3U);
    uint8_t got_cls = 0U;
    uint8_t ino_cache_ok = (elden_vfs_ino_cache_get(&tmp_cache, 1002ULL, &got_cls) && got_cls == 3U) ? 1U : 0U;

    uint8_t ok = (scan_ok && backfill_ok && epoch_rej && overflow_rej && legacy_d && post_c && ino_cache_ok) ? 1U : 0U;
    if (out != NULL) {
        out->ok = ok;
        out->scan_ok = scan_ok;
        out->backfill_ok = backfill_ok;
        out->epoch_rej = epoch_rej;
        out->overflow_rej = overflow_rej;
        out->legacy_d = legacy_d;
        out->post_c = post_c;
        out->ino_cache_ok = ino_cache_ok;
    }
    return ok != 0U;
}
