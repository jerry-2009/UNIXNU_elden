/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host ASan/UBSan unit tests for Wave 30f (AG-24 Part B) VFS Bulk Backfill + protection-epoch. */
#include "EldenVfsBulkEpoch.h"
#include <assert.h>
#include <stdio.h>

static unsigned g_checks = 0U;
#define CHECK(expr) do { ++g_checks; if (!(expr)) { \
    fprintf(stderr, "FAIL at %s:%d: %s\n", __FILE__, __LINE__, #expr); \
    assert(expr); \
} } while (0)

static uint8_t mock_vget(void *ctx, uint64_t ino) {
    unsigned *calls = (unsigned *)ctx;
    (*calls)++;
    return (uint8_t)((ino % 4ULL) + 1ULL);
}

int main(void) {
    /* 1. Built-in kernel self-test */
    EldenVfsBulkEpochSelfTestResult st;
    CHECK(elden_vfs_bulk_epoch_selftest(&st));
    CHECK(st.ok == 1U && st.scan_ok == 1U && st.backfill_ok == 1U &&
          st.epoch_rej == 1U && st.overflow_rej == 1U &&
          st.legacy_d == 1U && st.post_c == 1U && st.ino_cache_ok == 1U);

    /* 2. Epoch atomic lifecycle */
    EldenVfsProtEpoch ep;
    elden_vfs_epoch_init(&ep, 10000ULL);
    CHECK(elden_vfs_epoch_read(&ep) == 1U);
    CHECK(elden_vfs_epoch_bump(&ep) == 2U);
    CHECK(elden_vfs_epoch_read(&ep) == 2U);

    /* 3. protection-epoch historical unlabelled file sentinel */
    CHECK(elden_vfs_epoch_unlabelled_class(false, 9999ULL, 10000ULL) == ELDEN_VFS_CLASS_D);
    CHECK(elden_vfs_epoch_unlabelled_class(true,  9999ULL, 10000ULL) == ELDEN_VFS_CLASS_D);
    CHECK(elden_vfs_epoch_unlabelled_class(false, 10000ULL, 10000ULL) == ELDEN_VFS_CLASS_C);
    CHECK(elden_vfs_epoch_unlabelled_class(true,  10000ULL, 10000ULL) == ELDEN_VFS_CLASS_DIR_NONE);
    CHECK(elden_vfs_epoch_unlabelled_class(false, 50000ULL, 0ULL) == ELDEN_VFS_CLASS_D);

    /* 4. Phase 1 inline scan + Phase 2 backfill (same epoch) */
    EldenVfsBulkEntry batch[5] = {
        { .ino = 10ULL, .entry_flags = ELDEN_VFS_EF_NO_XATTRS, .cached_class = 0U, .resolved_class = 0U },
        { .ino = 11ULL, .entry_flags = 0U,                     .cached_class = 3U, .resolved_class = 0U },
        { .ino = 12ULL, .entry_flags = 0U,                     .cached_class = 0U, .resolved_class = 0U },
        { .ino = 13ULL, .entry_flags = 0U,                     .cached_class = 0U, .resolved_class = 0U },
        { .ino = 14ULL, .entry_flags = ELDEN_VFS_EF_NO_XATTRS, .cached_class = 2U, .resolved_class = 0U },
    };
    EldenVfsBulkFixupList fixups;
    uint32_t cap_ep = elden_vfs_epoch_read(&ep);
    elden_vfs_bulk_scan_inline(batch, 5U, cap_ep, ELDEN_VFS_CLASS_D, &fixups);
    CHECK(batch[0].resolved_class == ELDEN_VFS_CLASS_D);
    CHECK(batch[1].resolved_class == 3U);
    CHECK(batch[4].resolved_class == ELDEN_VFS_CLASS_D);
    CHECK(fixups.fixup_count == 2U && !fixups.overflowed);
    CHECK(fixups.fixup_indices[0] == 2U && fixups.fixup_indices[1] == 3U);

    unsigned vget_calls = 0U;
    CHECK(elden_vfs_bulk_backfill(batch, 5U, &fixups, elden_vfs_epoch_read(&ep), mock_vget, &vget_calls));
    CHECK(vget_calls == 2U);
    CHECK(batch[2].resolved_class == 1U); /* 12 % 4 + 1 */
    CHECK(batch[3].resolved_class == 2U); /* 13 % 4 + 1 */

    /* 5. Concurrent epoch bump forces safe slow fallback (0 vget calls) */
    (void)elden_vfs_epoch_bump(&ep);
    unsigned vget_calls2 = 0U;
    CHECK(!elden_vfs_bulk_backfill(batch, 5U, &fixups, elden_vfs_epoch_read(&ep), mock_vget, &vget_calls2));
    CHECK(vget_calls2 == 0U);

    /* 6. Overflow (> 64 misses) sets overflowed and forces safe fallback */
    EldenVfsBulkEntry big[70];
    for (uint32_t i = 0U; i < 70U; ++i) {
        big[i].ino = 200ULL + i;
        big[i].entry_flags = 0U;
        big[i].cached_class = 0U;
        big[i].resolved_class = 0U;
    }
    elden_vfs_bulk_scan_inline(big, 70U, elden_vfs_epoch_read(&ep), ELDEN_VFS_CLASS_D, &fixups);
    CHECK(fixups.fixup_count == ELDEN_VFS_BULK_MAX_FIXUPS);
    CHECK(fixups.overflowed);
    unsigned vget_calls3 = 0U;
    CHECK(!elden_vfs_bulk_backfill(big, 70U, &fixups, elden_vfs_epoch_read(&ep), mock_vget, &vget_calls3));
    CHECK(vget_calls3 == 0U);

    /* 7. Inode seqlock cache hit, miss, odd-seq rejection */
    static EldenVfsInoCache icache;
    elden_vfs_ino_cache_init(&icache);
    uint8_t cls = 0U;
    CHECK(!elden_vfs_ino_cache_get(&icache, 777ULL, &cls));
    elden_vfs_ino_cache_put(&icache, 777ULL, 3U);
    CHECK(elden_vfs_ino_cache_get(&icache, 777ULL, &cls) && cls == 3U);
    uint32_t idx = (uint32_t)((777ULL ^ (777ULL >> 10) ^ (777ULL >> 20)) & (ELDEN_VFS_INO_CACHE_SIZE - 1U));
    icache.slots[idx].seq |= 1U;
    CHECK(!elden_vfs_ino_cache_get(&icache, 777ULL, &cls));
    icache.slots[idx].seq &= ~1U;
    CHECK(elden_vfs_ino_cache_get(&icache, 777ULL, &cls) && cls == 3U);
    CHECK(icache.hits == 2ULL && icache.misses == 2ULL);

    printf("Wave 30f VFS Bulk Backfill + protection-epoch host tests: %u checks passed (0 failures)\n", g_checks);
    return 0;
}
