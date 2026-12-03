/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host ASan/UBSan unit tests for Track AG-7 VFS MNT_CPROTECT Seqlock Cache. */
#include "EldenProtectionCache.h"
#include <assert.h>
#include <stdio.h>

static unsigned g_checks = 0U;
#define CHECK(expr) do { ++g_checks; if (!(expr)) { \
    fprintf(stderr, "FAIL at %s:%d: %s\n", __FILE__, __LINE__, #expr); \
    assert(expr); \
} } while (0)

int main(void) {
    static EldenProtCache cache;
    elden_prot_cache_init(&cache);

    const uintptr_t vp1 = 0xFFFFFF8000123400ULL;
    const uint32_t vid1 = 42U;
    uint8_t st = 0U;

    /* Initial miss */
    CHECK(!elden_prot_cache_get(&cache, vp1, vid1, &st));
    CHECK(cache.misses == 1ULL && cache.hits == 0ULL);

    /* Fill class C */
    uint32_t gen = elden_prot_cache_begin_read_gen(&cache, vp1);
    uint8_t class_c = (uint8_t)(ELDEN_PROT_LABEL_KNOWN | ELDEN_PROT_LABELLED |
                                ELDEN_PROT_CLASS_KNOWN | ELDEN_PROT_CLASS_C);
    CHECK(elden_prot_cache_fill_locked(&cache, vp1, vid1, gen, class_c));

    /* Hit with exact vp + vid */
    CHECK(elden_prot_cache_get(&cache, vp1, vid1, &st));
    CHECK((st & ELDEN_PROT_CLASS_MASK) == ELDEN_PROT_CLASS_C);
    CHECK(cache.hits == 1ULL);

    /* Recycled vnode with different vid MUST miss */
    CHECK(!elden_prot_cache_get(&cache, vp1, vid1 + 1U, &st));

    /* Invalidate bumps relabel_gen -> stale concurrent fill MUST be dropped */
    uint32_t stale_gen = elden_prot_cache_begin_read_gen(&cache, vp1);
    elden_prot_cache_invalidate_locked(&cache, vp1, vid1);
    CHECK(!elden_prot_cache_get(&cache, vp1, vid1, &st));
    CHECK(!elden_prot_cache_fill_locked(&cache, vp1, vid1, stale_gen, class_c));
    CHECK(cache.stale_fills_dropped == 1ULL);

    /* Odd seqlock (writer in progress) MUST reject read */
    uint32_t fresh_gen = elden_prot_cache_begin_read_gen(&cache, vp1);
    CHECK(elden_prot_cache_fill_locked(&cache, vp1, vid1, fresh_gen, class_c));
    uint32_t idx = (uint32_t)(((vp1 >> 8) ^ (vp1 >> 19)) & (ELDEN_PROT_CACHE_SIZE - 1U));
    cache.slots[idx].seq |= 1U;
    CHECK(!elden_prot_cache_get(&cache, vp1, vid1, &st));
    cache.slots[idx].seq &= ~1U;
    CHECK(elden_prot_cache_get(&cache, vp1, vid1, &st));

    /* APFSIOC_VOLUME_CLASSKB_OP & FENCRYPTED helpers */
    CHECK(elden_prot_is_classkb_ioctl(ELDEN_APFSIOC_VOLUME_CLASSKB_OP, true));
    CHECK(!elden_prot_is_classkb_ioctl(ELDEN_APFSIOC_VOLUME_CLASSKB_OP, false));
    CHECK(!elden_prot_is_classkb_ioctl(0x12345678U, true));
    CHECK(elden_prot_strip_fencrypted(true, ELDEN_VFS_OPEN_FENCRYPTED | 1U) == 1U);
    CHECK(elden_prot_strip_fencrypted(false, ELDEN_VFS_OPEN_FENCRYPTED | 1U) == (ELDEN_VFS_OPEN_FENCRYPTED | 1U));

    printf("VFS MNT_CPROTECT Seqlock Cache host tests: %u checks passed (0 failures)\n", g_checks);
    return 0;
}
