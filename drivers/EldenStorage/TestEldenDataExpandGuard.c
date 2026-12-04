/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenDataExpandGuard.h"
#include <assert.h>
#include <stdio.h>

static unsigned g_checks = 0U;
#define CHECK(x) do { ++g_checks; assert(x); } while (0)

int main(void) {
    EldenLun0Layout lay = {
        6ULL,         /* primary_gpt_end_lba */
        1000ULL,      /* android_userdata_start */
        50000000ULL,  /* android_userdata_end */
        50000000ULL,  /* ipados_part_start */
        60000000ULL,  /* ipados_part_end */
        60000000ULL   /* backup_gpt_start_lba */
    };

    /* Valid non-destructive expand inside ipados partition */
    CHECK(elden_lun0_expand_bounds_valid(&lay, 50000000ULL, 58000000ULL, 0ULL, true, false));
    CHECK(elden_lun0_expand_bounds_valid(&lay, 50000000ULL, 60000000ULL, 4096ULL, false, true));
    /* NULL layout & inverted/empty ranges MUST fail */
    CHECK(!elden_lun0_expand_bounds_valid(NULL, 50000000ULL, 58000000ULL, 0ULL, false, false));
    CHECK(!elden_lun0_expand_bounds_valid(&lay, 58000000ULL, 58000000ULL, 0ULL, false, false));
    CHECK(!elden_lun0_expand_bounds_valid(&lay, 58000001ULL, 58000000ULL, 0ULL, false, false));
    /* 1-sector overlap into Android userdata MUST fail */
    CHECK(!elden_lun0_expand_bounds_valid(&lay, 49999999ULL, 58000000ULL, 0ULL, false, false));
    /* Overlap with primary GPT MUST fail */
    CHECK(!elden_lun0_expand_bounds_valid(&lay, 5ULL, 58000000ULL, 0ULL, false, false));
    /* 1-sector overflow past ipados_part_end / backup GPT MUST fail */
    CHECK(!elden_lun0_expand_bounds_valid(&lay, 50000000ULL, 60000001ULL, 0ULL, false, false));
    /* Non-4KiB alignment MUST fail */
    CHECK(!elden_lun0_expand_bounds_valid(&lay, 50000000ULL, 58000000ULL, 512ULL, false, false));
    CHECK(!elden_lun0_expand_bounds_valid(&lay, 50000000ULL, 58000000ULL, 4095ULL, false, false));
    /* Formatting over existing APFS NXSB superblock MUST fail */
    CHECK(!elden_lun0_expand_bounds_valid(&lay, 50000000ULL, 58000000ULL, 0ULL, true, true));

    /* Power-loss REBOOT_FENCE FSM */
    EldenPowerlossFence pf;
    elden_fence_init(&pf);
    CHECK(pf.state == EldenFenceCleanClosed && pf.epoch == 0U && pf.cache_flushed && !pf.half_written_tx && pf.dirty_recoveries == 0U);
    /* Clean cold boot stays clean without dirty recovery */
    CHECK(elden_fence_cold_boot_recover(&pf, true) && pf.dirty_recoveries == 0U);
    /* Begin write epoch -> DirtyOpen */
    elden_fence_begin_write_epoch(&pf);
    CHECK(pf.state == EldenFenceDirtyOpen && pf.epoch == 1U && !pf.cache_flushed && pf.half_written_tx);
    /* Failed cache flush MUST NOT close fence */
    CHECK(!elden_fence_commit_and_close(&pf, false) && pf.state == EldenFenceDirtyOpen);
    /* Sudden power-loss -> journal replay fails -> degrades safely to ReadOnly */
    CHECK(!elden_fence_cold_boot_recover(&pf, false) && pf.state == EldenFenceReadOnlyDegr && pf.dirty_recoveries == 1U);
    /* Journal replay succeeds -> recovers clean */
    elden_fence_begin_write_epoch(&pf);
    CHECK(elden_fence_cold_boot_recover(&pf, true) && pf.state == EldenFenceCleanClosed && !pf.half_written_tx && pf.dirty_recoveries == 2U);
    /* Normal commit & close */
    elden_fence_begin_write_epoch(&pf);
    CHECK(elden_fence_commit_and_close(&pf, true) && pf.cache_flushed && !pf.half_written_tx && pf.state == EldenFenceCleanClosed && pf.epoch == 3U);
    /* NULL pointer safety */
    CHECK(!elden_fence_commit_and_close(NULL, true));
    CHECK(!elden_fence_cold_boot_recover(NULL, true));

    printf("TestEldenDataExpandGuard PASSED (%u checks, 0 failures)\n", g_checks);
    return 0;
}
