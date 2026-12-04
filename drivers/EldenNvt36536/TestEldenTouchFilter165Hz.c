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

    /* Wave 31c-Prep: 320 Hz default sampling (3125 us) + 165 Hz display cadence (6061 us) */
    CHECK(f.touch_rate_hz == 320U && f.touch_period_us == 3125ULL);
    CHECK(f.display_rate_hz == 165U && f.display_period_us == 6061ULL);
    CHECK(f.min_sample_dt_us == 1562ULL && f.phase_budget_us == 3030ULL);
    CHECK(elden_touch_sample_period_us_for_hz(320U) == 3125ULL);
    CHECK(elden_touch_sample_period_us_for_hz(240U) == 4167ULL);
    CHECK(elden_touch_sample_period_us_for_hz(120U) == 8333ULL);
    CHECK(elden_touch_sample_period_us_for_hz(59U) == 0ULL && elden_touch_sample_period_us_for_hz(321U) == 0ULL);
    CHECK(elden_touch_filter_set_rates(&f, 240U, 120U) == 0 && f.touch_period_us == 4167ULL && f.phase_budget_us == 4166ULL);
    CHECK(elden_touch_filter_phase_aligned(&f, 10000ULL, 14166ULL));
    CHECK(!elden_touch_filter_phase_aligned(&f, 10000ULL, 14167ULL));
    CHECK(elden_touch_filter_set_rates(&f, 321U, 165U) == -22);
    CHECK(elden_touch_filter_set_rates(&f, 320U, 166U) == -22);
    CHECK(elden_touch_filter_set_rates(&f, 320U, 165U) == 0 && f.phase_budget_us == 3030ULL);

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

    /* Wave 31c-Prep: 320 Hz (3125 us) stream + dt underflow/gap telemetry + 165 Hz phase budget */
    elden_touch_filter_init(&f);
    uint64_t t = 1000000ULL;
    CHECK(elden_touch_filter_step(&f, 0U, true, 500, 1000, t, &out));
    for (unsigned i = 1U; i <= 16U; ++i) {
        t += ELDEN_TOUCH_PERIOD_US_320HZ;
        CHECK(elden_touch_filter_step(&f, 0U, true, 500 + (int32_t)(i * 6U), 1000, t, &out));
    }
    CHECK(f.dt_underflow_count == 0U && f.dt_gap_count == 0U && f.slots[0].last_dt_us == 3125ULL);
    /* Burst < 1562 us and backwards timestamp trigger dt_underflow_count without uint64 underflow */
    CHECK(elden_touch_filter_step(&f, 0U, true, 610, 1000, t + 500ULL, &out));
    CHECK(elden_touch_filter_step(&f, 0U, true, 620, 1000, t + 100ULL, &out));
    CHECK(f.dt_underflow_count == 2U && f.slots[0].last_dt_us == 0ULL);
    /* Gap > 50 ms triggers dt_gap_count */
    CHECK(elden_touch_filter_step(&f, 0U, true, 630, 1000, t + 60000ULL, &out));
    CHECK(f.dt_gap_count == 1U);
    CHECK(elden_touch_filter_phase_aligned(&f, t, t + 3030ULL));
    CHECK(!elden_touch_filter_phase_aligned(&f, t, t + 3031ULL));

    printf("TestEldenTouchFilter165Hz PASSED (%u checks, 0 failures)\n", g_checks);
    return 0;
}
