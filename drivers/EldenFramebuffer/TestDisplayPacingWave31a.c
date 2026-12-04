/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenDisplay165HzPacing.h"
#include "EldenPeriodEstimator.h"
#include "EldenDisplayFlipFsm.h"
#include <assert.h>
#include <stdio.h>

int main(void) {
    unsigned checks = 0U;
#define CHK(cond) do { ++checks; assert(cond); } while (0)

    /* 1. AG-14: 165 Hz / 120 Hz / 60 Hz display pacer, bounded phase drift, 2-frame latch-up, lock-free relbuf */
    EldenDisplayPacer p;
    CHK(elden_disp_pacer_init(&p, 165U, 1000000000ULL) == 0);
    CHK(p.period_ns == ELDEN_DISP_PERIOD_NS_165HZ && p.refresh_hz == 165U);
    CHK(p.max_phase_drift_ns == (uint32_t)(ELDEN_DISP_PERIOD_NS_165HZ / 4ULL));

    uint64_t d1 = elden_disp_pacer_next_deadline(&p, 1000000000ULL + 1000000ULL, 1000000000ULL + 2000000ULL);
    CHK(d1 == 1000000000ULL + ELDEN_DISP_PERIOD_NS_165HZ);

    /* 2 consecutive late frames trigger latch-up anchor reset */
    (void)elden_disp_pacer_next_deadline(&p, d1 + 20000000ULL, d1);
    (void)elden_disp_pacer_next_deadline(&p, d1 + 40000000ULL, d1);
    CHK(p.latchup_resets == 1U);

    /* Dynamic refresh switch 165 -> 120 -> 60 -> invalid */
    CHK(elden_disp_pacer_set_refresh(&p, 120U, d1 + 50000000ULL) == 0 && p.period_ns == ELDEN_DISP_PERIOD_NS_120HZ);
    CHK(elden_disp_pacer_set_refresh(&p, 60U, d1 + 60000000ULL) == 0 && p.period_ns == ELDEN_DISP_PERIOD_NS_60HZ);
    CHK(elden_disp_pacer_set_refresh(&p, 99U, d1) == -22);

    /* Wave 31c-Prep: 60-165 Hz clamped period, strict GPU frame budget & phase budget */
    CHK(elden_disp_period_ns_clamped(30U) == ELDEN_DISP_PERIOD_NS_60HZ);
    CHK(elden_disp_period_ns_clamped(240U) == ELDEN_DISP_PERIOD_NS_165HZ);
    CHK(elden_disp_period_ns_clamped(120U) == ELDEN_DISP_PERIOD_NS_120HZ);
    CHK(elden_disp_frame_budget_us_for_hz(165U) == 6060U);
    CHK(elden_disp_frame_budget_us_for_hz(120U) == 8333U);
    CHK(elden_disp_frame_budget_us_for_hz(60U) == 16666U);
    CHK(elden_disp_frame_budget_us_for_hz(59U) == 0U && elden_disp_frame_budget_us_for_hz(166U) == 0U);
    CHK(elden_disp_phase_budget_ns(ELDEN_DISP_PERIOD_NS_165HZ) == (uint32_t)(ELDEN_DISP_PERIOD_NS_165HZ / 4ULL));
    CHK(elden_disp_phase_budget_ns(1000000ULL) == (uint32_t)(ELDEN_DISP_MIN_PERIOD_NS / 4ULL));

    /* Lock-free SPSC relbuf queue */
    EldenRelbufQueue rq;
    elden_relbuf_init(&rq);
    for (uint64_t i = 1ULL; i <= ELDEN_DISP_RELBUF_SLOTS; ++i) {
        CHK(elden_relbuf_push(&rq, i, i * ELDEN_DISP_PERIOD_NS_165HZ));
    }
    CHK(!elden_relbuf_push(&rq, 99ULL, 0ULL));
    for (uint64_t i = 1ULL; i <= ELDEN_DISP_RELBUF_SLOTS; ++i) {
        uint64_t id = 0ULL, ts = 0ULL;
        CHK(elden_relbuf_pop(&rq, &id, &ts) && id == i && ts == i * ELDEN_DISP_PERIOD_NS_165HZ);
    }

    /* 2. AG-18b: 64-frame telescoping PeriodEstimator @ 165 Hz, 120 Hz & 60 Hz with +/-50 us IRQ jitter */
    const uint64_t nominals[3] = { ELDEN_DISP_PERIOD_NS_165HZ, ELDEN_DISP_PERIOD_NS_120HZ, ELDEN_DISP_PERIOD_NS_60HZ };
    for (unsigned m = 0U; m < 3U; ++m) {
        EldenPeriodEstimator est;
        elden_period_est_init(&est, nominals[m]);
        uint64_t got = 0ULL;
        for (uint64_t i = 0ULL; i < 64ULL; ++i) {
            int64_t jitter = ((i & 1ULL) == 0ULL) ? 50000LL : -50000LL;
            uint64_t ts = 1000000000ULL + i * nominals[m] + (uint64_t)jitter;
            got = elden_period_est_push(&est, ts);
        }
        uint64_t err_ns = (got > nominals[m]) ? (got - nominals[m]) : (nominals[m] - got);
        CHK(err_ns < 3000ULL);
        CHK(est.outlier_clamps == 0U);
    }

    /* Wave 31c-Prep: PeriodEstimator outlier clamping (spurious IRQ spike & suspend gap) + dynamic reset */
    {
        EldenPeriodEstimator est;
        elden_period_est_init(&est, ELDEN_DISP_PERIOD_NS_120HZ);
        (void)elden_period_est_push(&est, 1000000000ULL);
        CHK(elden_period_est_push(&est, 1001000000ULL) == ELDEN_PERIOD_MIN_VALID_NS && est.outlier_clamps == 1U);
        elden_period_est_reset_nominal(&est, ELDEN_DISP_PERIOD_NS_165HZ);
        CHK(est.count == 0U && est.outlier_clamps == 0U && est.nominal_period_ns == ELDEN_DISP_PERIOD_NS_165HZ);
        (void)elden_period_est_push(&est, 2000000000ULL);
        CHK(elden_period_est_push(&est, 2050000000ULL) == ELDEN_PERIOD_MAX_VALID_NS && est.outlier_clamps == 1U);
    }

    /* 3. AG-25B: Interrupt-direct Flip + Coalesced 2-frame Watchdog + Suspend/Resume FSM */
    EldenDisplayFlipFsm disp;
    elden_disp_flip_init(&disp, ELDEN_FLIP_165HZ_NS);
    CHK(elden_disp_flip_submit(&disp, 101ULL, 1000000ULL));
    CHK(disp.wdog_armed && disp.wdog_deadline_ns == 1000000ULL + 2ULL * ELDEN_FLIP_165HZ_NS);
    CHK(elden_disp_flip_on_vsync_isr(&disp, 7060606ULL) == 101ULL && !disp.wdog_armed);

    /* Stall > 2 frames -> watchdog recovers */
    CHK(elden_disp_flip_submit(&disp, 102ULL, 10000000ULL));
    CHK(!elden_disp_flip_watchdog_tick(&disp, 15000000ULL));
    CHK(elden_disp_flip_watchdog_tick(&disp, 10000000ULL + 2ULL * ELDEN_FLIP_165HZ_NS + 1ULL));
    CHK(disp.wdog_recoveries == 1U && disp.pending_buf_id == 0ULL);

    /* Wave 31c-Prep: Dynamic period switch 165 -> 120 -> 60 Hz recalculates armed watchdog deadline */
    CHK(elden_disp_flip_submit(&disp, 106ULL, 20000000ULL));
    CHK(elden_disp_flip_set_period(&disp, ELDEN_FLIP_120HZ_NS) && disp.period_ns == ELDEN_FLIP_120HZ_NS);
    CHK(disp.wdog_deadline_ns == 20000000ULL + 2ULL * ELDEN_FLIP_120HZ_NS);
    CHK(elden_disp_flip_set_period(&disp, ELDEN_FLIP_60HZ_NS) && disp.period_ns == ELDEN_FLIP_60HZ_NS);
    CHK(disp.wdog_deadline_ns == 20000000ULL + 2ULL * ELDEN_FLIP_60HZ_NS);
    CHK(elden_disp_flip_on_vsync_isr(&disp, 36666667ULL) == 106ULL && !disp.wdog_armed);

    /* Suspend flushes pending; submit refused while suspended; resume restores clean state */
    CHK(elden_disp_flip_submit(&disp, 103ULL, 30000000ULL));
    CHK(elden_disp_flip_suspend(&disp) == 1U && disp.suspend_flushes == 1U);
    CHK(!elden_disp_flip_submit(&disp, 104ULL, 31000000ULL));
    elden_disp_flip_resume(&disp);
    CHK(elden_disp_flip_submit(&disp, 105ULL, 40000000ULL));

    printf("PASS: Wave 31a Display Pacing (AG-14 + AG-18b + AG-25B) host tests: %u checks passed (0 failures)\n", checks);
    return 0;
}
