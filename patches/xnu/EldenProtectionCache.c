/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (21H461) VFS MNT_CPROTECT Lock-Free Seqlock Cache Implementation.
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#include "EldenProtectionCache.h"

static uint32_t slot_index(uintptr_t vp) {
    return (uint32_t)(((vp >> 8) ^ (vp >> 19)) & (ELDEN_PROT_CACHE_SIZE - 1U));
}

static uint32_t shard_index(uint32_t idx) {
    return idx & (ELDEN_PROT_CACHE_SHARDS - 1U);
}

void elden_prot_cache_init(EldenProtCache *cache) {
    if (cache == NULL) {
        return;
    }
    uint8_t *p = (uint8_t *)cache;
    for (size_t i = 0U; i < sizeof(*cache); ++i) {
        p[i] = 0U;
    }
}

bool elden_prot_cache_get(EldenProtCache *cache, uintptr_t vp, uint32_t vid, uint8_t *state_out) {
    if (cache == NULL || vp == 0U || state_out == NULL) {
        return false;
    }
    const EldenProtSlot *slot = &cache->slots[slot_index(vp)];
    const uint32_t seq1 = __atomic_load_n(&slot->seq, __ATOMIC_ACQUIRE);
    if ((seq1 & 1U) != 0U) {
        __atomic_fetch_add(&cache->misses, 1ULL, __ATOMIC_RELAXED);
        return false;
    }
    const uintptr_t cached_vp = __atomic_load_n(&slot->vp, __ATOMIC_RELAXED);
    const uint32_t cached_vid = __atomic_load_n(&slot->vid, __ATOMIC_RELAXED);
    const uint8_t state = __atomic_load_n(&slot->state, __ATOMIC_RELAXED);
    __atomic_thread_fence(__ATOMIC_ACQUIRE);
    if (__atomic_load_n(&slot->seq, __ATOMIC_RELAXED) != seq1 ||
        cached_vp != vp || cached_vid != vid ||
        (state & ELDEN_PROT_LABEL_KNOWN) == 0U) {
        __atomic_fetch_add(&cache->misses, 1ULL, __ATOMIC_RELAXED);
        return false;
    }
    *state_out = state;
    __atomic_fetch_add(&cache->hits, 1ULL, __ATOMIC_RELAXED);
    return true;
}

uint32_t elden_prot_cache_begin_read_gen(const EldenProtCache *cache, uintptr_t vp) {
    if (cache == NULL || vp == 0U) {
        return 0U;
    }
    const EldenProtShard *shard = &cache->shards[shard_index(slot_index(vp))];
    return __atomic_load_n(&shard->relabel_gen, __ATOMIC_ACQUIRE);
}

static void slot_write_locked(EldenProtSlot *slot, uintptr_t vp, uint32_t vid, uint8_t state) {
    const uint32_t seq = slot->seq;
    __atomic_store_n(&slot->seq, seq + 1U, __ATOMIC_RELAXED);
    __atomic_thread_fence(__ATOMIC_RELEASE);
    __atomic_store_n(&slot->vp, vp, __ATOMIC_RELAXED);
    __atomic_store_n(&slot->vid, vid, __ATOMIC_RELAXED);
    __atomic_store_n(&slot->state, state, __ATOMIC_RELAXED);
    __atomic_store_n(&slot->seq, seq + 2U, __ATOMIC_RELEASE);
}

bool elden_prot_cache_fill_locked(EldenProtCache *cache, uintptr_t vp, uint32_t vid,
                                  uint32_t captured_gen, uint8_t state) {
    if (cache == NULL || vp == 0U) {
        return false;
    }
    uint32_t idx = slot_index(vp);
    EldenProtShard *shard = &cache->shards[shard_index(idx)];
    if (shard->relabel_active != 0U || shard->relabel_gen != captured_gen) {
        cache->stale_fills_dropped++;
        return false;
    }
    slot_write_locked(&cache->slots[idx], vp, vid, state);
    return true;
}

void elden_prot_cache_invalidate_locked(EldenProtCache *cache, uintptr_t vp, uint32_t vid) {
    if (cache == NULL || vp == 0U) {
        return;
    }
    uint32_t idx = slot_index(vp);
    EldenProtShard *shard = &cache->shards[shard_index(idx)];
    __atomic_fetch_add(&shard->relabel_gen, 1U, __ATOMIC_RELEASE);
    EldenProtSlot *slot = &cache->slots[idx];
    if (slot->vp == vp && (vid == 0U || slot->vid == vid)) {
        slot_write_locked(slot, 0U, 0U, 0U);
    }
}

bool elden_prot_is_classkb_ioctl(uint32_t cmd, bool is_data_volume) {
    return is_data_volume && (cmd == ELDEN_APFSIOC_VOLUME_CLASSKB_OP);
}

uint32_t elden_prot_strip_fencrypted(bool is_data_volume, uint32_t fmode) {
    if (is_data_volume && ((fmode & ELDEN_VFS_OPEN_FENCRYPTED) != 0U)) {
        return fmode & ~ELDEN_VFS_OPEN_FENCRYPTED;
    }
    return fmode;
}
