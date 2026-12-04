/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenTouchFilter165Hz.h"
#include <assert.h>
#include <stdio.h>

static unsigned g_checks = 0U;
#define CHECK(x) do { ++g_checks; assert(x); } while (0)

int main(void) {
    EldenTouchFilter f;
    EldenTouchFilteredOut out;

    elden_touch_filter_init(&f);
    CHECK(!f.verified_ok && !f.fallback_standard_report && f.ghost_purges == 0U);

    /* verifyEvent bounds + fallback */
    CHECK(elden_touch_filter_verify_event(&f, 952, 1520) && f.verified_ok && !f.fallback_standard_report);
    CHECK(!elden_touch_filter_verify_event(&f, -1, 100) && !f.verified_ok && f.fallback_standard_report);
    CHECK(!elden_touch_filter_verify_event(&f, 1904, 100) && f.fallback_standard_report);
    CHECK(!elden_touch_filter_verify_event(&f, 100, 3040) && f.fallback_standard_report);

    /* Re-init and test 24px Pan Gate + 5px Hysteresis + 40ms Pause-before-lift */
    elden_touch_filter_init(&f);
    CHECK(!elden_touch_filter_step(&f, ELDEN_TOUCH_MAX_SLOTS, true, 100, 100, 1000ULL, &out));
    CHECK(elden_touch_filter_step(&f, 0U, true, 500, 1000, 1000ULL, &out));
    CHECK(out.touching && out.x == 500 && out.y == 1000 && out.flags == 0U);

    /* Sub-pan-gate drift (dx=10, dy=10 -> r^2=200 < 576) stays locked to landing point */
    CHECK(elden_touch_filter_step(&f, 0U, true, 510, 1010, 7060ULL, &out));
    CHECK(out.x == 500 && out.y == 1000 && !f.slots[0].panning);

    /* Crossing 24px Pan Gate (dx=30 -> r^2=900 >= 576) unlocks panning 1:1 */
    CHECK(elden_touch_filter_step(&f, 0U, true, 530, 1000, 13120ULL, &out));
    CHECK(out.x == 530 && out.y == 1000 && f.slots[0].panning);

    /* 5px hysteresis while panning: micro-jitter (dx=2, dy=2 -> r^2=8 < 25) suppressed */
    CHECK(elden_touch_filter_step(&f, 0U, true, 532, 1002, 19180ULL, &out));
    CHECK(out.x == 530 && out.y == 1000);

    /* Real move >= 5px (dx=10 -> r^2=100 >= 25) passes 1:1 */
    CHECK(elden_touch_filter_step(&f, 0U, true, 540, 1000, 25240ULL, &out));
    CHECK(out.x == 540 && out.y == 1000);

    /* Pause >= 40 ms then lift with residual flick -> clamped to (540, 1000) */
    CHECK(elden_touch_filter_step(&f, 0U, false, 580, 1040, 25240ULL + 50000ULL, &out));
    CHECK(!out.touching && out.x == 540 && out.y == 1000 && !f.slots[0].active);

    /* Fast flick lift (< 40 ms since last move) preserves velocity coordinate */
    CHECK(elden_touch_filter_step(&f, 1U, true, 600, 1200, 100000ULL, &out));
    CHECK(elden_touch_filter_step(&f, 1U, true, 650, 1200, 106060ULL, &out));
    CHECK(elden_touch_filter_step(&f, 1U, false, 700, 1200, 112120ULL, &out));
    CHECK(!out.touching && out.x == 700 && out.y == 1200);

    /* Edge zone 0x800 tagging */
    CHECK(elden_touch_filter_step(&f, 2U, true, 10, 500, 200000ULL, &out));
    CHECK(out.flags == ELDEN_TOUCH_EDGE_FLAG);
    CHECK(elden_touch_filter_step(&f, 3U, true, 1890, 3020, 200000ULL, &out));
    CHECK(out.flags == ELDEN_TOUCH_EDGE_FLAG);

    /* Long-duration ghost touch watchdog (>= 10 s stationary) */
    CHECK(elden_touch_filter_sweep_ghosts(&f, 200000ULL + 5000000ULL) == 0U);
    CHECK(elden_touch_filter_sweep_ghosts(&f, 200000ULL + ELDEN_TOUCH_GHOST_TIMEOUT_US) == 2U);
    CHECK(!f.slots[2].active && !f.slots[3].active && f.ghost_purges == 2U);

    printf("TestEldenTouchFilter165Hz PASSED (%u checks, 0 failures)\n", g_checks);
    return 0;
}
