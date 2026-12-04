/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Track AG-10: Y700 Elden (SM8750 / 21H461) IORTC Wall-Clock & Monotonic Clock Core.
 * Reference: brunostjohn/ios-on-switch-lmao commits d8849d944 & 7e8ccc73d.
 *
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func):
 *   - Fixes boot-time 16:00 PST (epoch 0) by binding ArmDTPlatform::getUTCTimeOfDay()
 *     to published "IORTC" service.
 *   - Strict read-only PMIC policy (write_back = false): setUTCTimeOfDay updates only
 *     in-memory base_ns / base_ticks, NEVER blindly writes Qualcomm PMIC RTC registers
 *     so stock Android time is never corrupted.
 *   - Never-fail-after-success monotonic invariant: once monotonicclock succeeds,
 *     subsequent reads (including across sleep/wake) remain monotonic and never fail
 *     (preventing XNU clock.c panic).
 *   - Exact Apple sysctl names (including single-'c' "kern.monotoniclock_offset_usecs").
 */
#ifndef ELDEN_RTC_MONOTONIC_H
#define ELDEN_RTC_MONOTONIC_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_SYSCTL_MONOTONIC_CLOCK       "kern.monotonicclock"
#define ELDEN_SYSCTL_MONOTONIC_USECS       "kern.monotonicclock_usecs"
#define ELDEN_SYSCTL_MONOTONIC_RATE_USECS  "kern.monotonicclock_rate_usecs"
#define ELDEN_SYSCTL_MONOTONIC_OFFSET      "kern.monotoniclock_offset_usecs" /* Apple exact spelling! */

#define ELDEN_RTC_CNTVCT_HZ_SM8750         19200000ULL /* 19.2 MHz ARM generic timer */
#define ELDEN_RTC_MIN_VALID_EPOCH_SEC      1700000000ULL /* >= 2023-11-14 */

typedef struct {
    uint64_t timer_hz;
    uint64_t base_utc_us;      /* Wall-clock UTC in microseconds at base_ticks */
    uint64_t base_ticks;       /* mach_absolute_time / CNTVCT at anchor */
    uint64_t last_mono_us;     /* High-water mark guaranteeing strict monotonicity */
    int64_t  mono_offset_us;   /* kern.monotoniclock_offset_usecs */
    bool     write_back_pmic;  /* Hard-locked false on Y700 Elden (read-only PMIC) */
    bool     seeded;
} EldenRtcMonotonic;

int elden_rtc_init(EldenRtcMonotonic *rtc, uint64_t timer_hz, uint64_t initial_utc_sec, uint64_t now_ticks);
int elden_rtc_get_utc_time(const EldenRtcMonotonic *rtc, uint64_t now_ticks, uint64_t *out_sec, uint32_t *out_usec);
int elden_rtc_set_utc_time(EldenRtcMonotonic *rtc, uint64_t new_utc_sec, uint32_t new_usec, uint64_t now_ticks);
int elden_rtc_get_monotonic_us(EldenRtcMonotonic *rtc, uint64_t now_ticks, uint64_t *out_mono_us, uint64_t *out_ticks);
void elden_rtc_set_monotonic_offset_us(EldenRtcMonotonic *rtc, int64_t offset_us);
int64_t elden_rtc_get_monotonic_offset_us(const EldenRtcMonotonic *rtc);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_RTC_MONOTONIC_H */
