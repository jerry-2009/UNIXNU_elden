/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host unit test for Wave 30b AG-12 sched_clutch 8-core DF starvation cap. */
#include "EldenSchedClutchPolicy.h"
#include <assert.h>
#include <stdio.h>

int main(void) {
    /* 8-core SM8750 cap = 16 */
    assert(elden_sched_clutch_capped_load(0u, ELDEN_SM8750_CPU_COUNT) == 0u);
    assert(elden_sched_clutch_capped_load(8u, ELDEN_SM8750_CPU_COUNT) == 8u);
    assert(elden_sched_clutch_capped_load(16u, ELDEN_SM8750_CPU_COUNT) == 16u);
    assert(elden_sched_clutch_capped_load(64u, ELDEN_SM8750_CPU_COUNT) == 16u);
    /* Fallback when cpu_count == 0 -> cap = 2 */
    assert(elden_sched_clutch_capped_load(10u, 0u) == 2u);
    /* Critical interactivity floors */
    assert(elden_sched_clutch_apply_critical_floor(EldenBucketFG, true, 3u) == 12u);
    assert(elden_sched_clutch_apply_critical_floor(EldenBucketIN, true, 3u) == 10u);
    assert(elden_sched_clutch_apply_critical_floor(EldenBucketDF, true, 3u) == 8u);
    assert(elden_sched_clutch_apply_critical_floor(EldenBucketDF, false, 3u) == 3u);
    assert(elden_idle_resume_use_local_tlb_flush(true));
    assert(!elden_idle_resume_use_local_tlb_flush(false));
    printf("ALL WAVE 30B SCHED_CLUTCH POLICY HOST UNIT TESTS PASSED\n");
    return 0;
}
