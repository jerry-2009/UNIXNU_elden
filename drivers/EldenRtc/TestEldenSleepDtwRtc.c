/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenSleepDtwRtc.h"
#include <assert.h>
#include <stdio.h>

static unsigned g_checks = 0U;
#define CHECK(x) do { ++g_checks; assert(x); } while (0)

int main(void) {
    /* A. PM DAG: 0=Display, 1=GPU, 2=SMMU (Display->GPU->SMMU) + cycle detection + 30 cycles */
    EldenPmDepGraph g;
    elden_pm_dag_init(&g, 3U);
    CHECK(elden_pm_dag_add_dep(&g, 0U, 1U));
    CHECK(elden_pm_dag_add_dep(&g, 1U, 2U));
    uint32_t order[ELDEN_PM_MAX_NODES];
    CHECK(elden_pm_dag_plan_suspend(&g, order) && order[0] == 0U && order[1] == 1U && order[2] == 2U);

    for (unsigned c = 0U; c < 30U; ++c) {
        CHECK(elden_pm_dag_suspend_all(&g, true) && g.charger_bypass_exited);
        CHECK(elden_pm_dag_resume_all(&g, -1));
    }
    CHECK(g.suspend_cycles == 30U && g.resume_cycles == 30U);

    /* Resume failure rolls back already-resumed parent */
    CHECK(elden_pm_dag_suspend_all(&g, false));
    CHECK(!elden_pm_dag_resume_all(&g, 1) && g.suspended[2] && g.suspended[1] && g.suspended[0]);

    /* Cycle detection */
    CHECK(elden_pm_dag_add_dep(&g, 2U, 0U));
    CHECK(!elden_pm_dag_plan_suspend(&g, order));

    /* B. NT36536 DTW spatio-temporal filter */
    EldenDtwFilter dtw;
    elden_dtw_init(&dtw, true);
    CHECK(!elden_dtw_feed_tap(&dtw, 500, 1000, 100ULL, false));
    CHECK(elden_dtw_feed_tap(&dtw, 550, 1050, 250ULL, false) && dtw.wakes == 1U); /* 150 ms, 70 px -> WAKE */
    /* Too fast (< 40 ms) rejected */
    CHECK(!elden_dtw_feed_tap(&dtw, 500, 1000, 500ULL, false));
    CHECK(!elden_dtw_feed_tap(&dtw, 500, 1000, 520ULL, false));
    /* Too far (> 192 px) rejected */
    CHECK(!elden_dtw_feed_tap(&dtw, 500, 1000, 1000ULL, false));
    CHECK(!elden_dtw_feed_tap(&dtw, 800, 1000, 1200ULL, false));
    /* Edge guard (< 48 px) rejected */
    CHECK(!elden_dtw_feed_tap(&dtw, 20, 1000, 1500ULL, false));
    CHECK(!elden_dtw_feed_tap(&dtw, 20, 1000, 1650ULL, false));
    /* Pocket proximity rejected */
    CHECK(!elden_dtw_feed_tap(&dtw, 500, 1000, 2000ULL, true));
    /* Disabled state rejected */
    elden_dtw_init(&dtw, false);
    CHECK(!elden_dtw_feed_tap(&dtw, 500, 1000, 3000ULL, false));
    CHECK(!elden_dtw_feed_tap(&dtw, 500, 1000, 3150ULL, false));
    /* Wave 31c-Prep: 320 Hz microsecond timestamp wrapper */
    elden_dtw_init(&dtw, true);
    CHECK(!elden_dtw_feed_tap_us(&dtw, 500, 1000, 100000ULL, false));
    CHECK(!elden_dtw_feed_tap_us(&dtw, 500, 1000, 100000ULL + 10ULL * ELDEN_DTW_TOUCH_PERIOD_320HZ_US, false)); /* 31.25 ms < 40 ms */
    CHECK(elden_dtw_feed_tap_us(&dtw, 520, 1020, 100000ULL + 60ULL * ELDEN_DTW_TOUCH_PERIOD_320HZ_US, false) && dtw.wakes == 1U); /* 187.5 ms */

    /* C. RTC Offset Dual-Slot NVRAM (0 PMIC writes + torn slot fallback) */
    EldenRtcNvramPersist nv;
    elden_rtc_nvram_init(&nv);
    CHECK(!nv.write_back_pmic);
    CHECK(elden_rtc_nvram_save(&nv, -28800000000LL, 1796350000ULL) == 0);
    CHECK(elden_rtc_nvram_save(&nv, +28800000000LL, 1796360000ULL) == 1);
    /* Corrupt newer slot 1 -> falls back cleanly to slot 0 */
    nv.slots[1].rtc_offset_us ^= 0x55AAULL;
    int64_t off = 0LL; uint64_t alm = 0ULL;
    CHECK(elden_rtc_nvram_load(&nv, &off, &alm) == 0 && off == -28800000000LL && alm == 1796350000ULL);
    CHECK(!nv.write_back_pmic);

    printf("AG-29 (PM DAG + NT36536 DTW + RTC NVRAM) tests: %u checks passed (0 failures)\n", g_checks);
    return 0;
}
