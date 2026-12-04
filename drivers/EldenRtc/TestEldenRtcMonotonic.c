/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenRtcMonotonic.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

int main(void) {
    assert(strcmp(ELDEN_SYSCTL_MONOTONIC_OFFSET, "kern.monotoniclock_offset_usecs") == 0);

    EldenRtcMonotonic rtc;
    /* Reject epoch 0 (would cause 16:00 PST bug) */
    assert(elden_rtc_init(&rtc, ELDEN_RTC_CNTVCT_HZ_SM8750, 0ULL, 0ULL) == -22);

    /* Seed with 2026-12-03 UTC */
    const uint64_t t0_sec = 1796300000ULL;
    const uint64_t t0_ticks = 19200000ULL * 10ULL; /* 10 s uptime */
    assert(elden_rtc_init(&rtc, ELDEN_RTC_CNTVCT_HZ_SM8750, t0_sec, t0_ticks) == 0);
    assert(!rtc.write_back_pmic);

    /* Advance 2.5 seconds -> wall clock advances 2.5 s */
    uint64_t sec = 0ULL; uint32_t usec = 0U;
    assert(elden_rtc_get_utc_time(&rtc, t0_ticks + 19200000ULL * 2ULL + 9600000ULL, &sec, &usec) == 0);
    assert(sec == t0_sec + 2ULL && usec == 500000U);

    /* In-memory setUTCTimeOfDay without PMIC write-back */
    assert(elden_rtc_set_utc_time(&rtc, t0_sec + 3600ULL, 123456U, t0_ticks + 19200000ULL * 3ULL) == 0);
    assert(elden_rtc_get_utc_time(&rtc, t0_ticks + 19200000ULL * 4ULL, &sec, &usec) == 0);
    assert(sec == t0_sec + 3601ULL && usec == 123456U && !rtc.write_back_pmic);

    /* Monotonic clock never regresses even if ticks reset after sleep/wake */
    uint64_t m1 = 0ULL, m2 = 0ULL, ts = 0ULL;
    assert(elden_rtc_get_monotonic_us(&rtc, t0_ticks + 19200000ULL * 5ULL, &m1, &ts) == 0);
    assert(m1 == 15000000ULL && ts == t0_ticks + 19200000ULL * 5ULL);
    assert(elden_rtc_get_monotonic_us(&rtc, 100ULL, &m2, &ts) == 0);
    assert(m2 == m1); /* Clamped at high-water mark, never fails! */

    /* Offset sysctl state */
    elden_rtc_set_monotonic_offset_us(&rtc, -50000LL);
    assert(elden_rtc_get_monotonic_offset_us(&rtc) == -50000LL);

    printf("AG-10 RTC/MonotonicClock host tests: 12 checks passed (0 failures)\n");
    return 0;
}
