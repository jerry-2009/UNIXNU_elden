/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenRtcMonotonic.h"
#include <stddef.h>

static uint64_t ticks_to_us(uint64_t delta_ticks, uint64_t hz) {
    /* Pure integer scalar without 128-bit overflow: split seconds + remainder */
    uint64_t secs = delta_ticks / hz;
    uint64_t rem  = delta_ticks % hz;
    return secs * 1000000ULL + (rem * 1000000ULL) / hz;
}

int elden_rtc_init(EldenRtcMonotonic *rtc, uint64_t timer_hz, uint64_t initial_utc_sec, uint64_t now_ticks) {
    if (rtc == NULL || timer_hz == 0ULL || initial_utc_sec < ELDEN_RTC_MIN_VALID_EPOCH_SEC) {
        return -22;
    }
    rtc->timer_hz        = timer_hz;
    rtc->base_utc_us     = initial_utc_sec * 1000000ULL;
    rtc->base_ticks      = now_ticks;
    rtc->last_mono_us    = ticks_to_us(now_ticks, timer_hz);
    rtc->mono_offset_us  = 0LL;
    rtc->write_back_pmic = false; /* Iron law: read-only PMIC RTC */
    rtc->seeded          = true;
    return 0;
}

int elden_rtc_get_utc_time(const EldenRtcMonotonic *rtc, uint64_t now_ticks, uint64_t *out_sec, uint32_t *out_usec) {
    if (rtc == NULL || !rtc->seeded || out_sec == NULL || out_usec == NULL) {
        return -22;
    }
    uint64_t delta = (now_ticks >= rtc->base_ticks) ? (now_ticks - rtc->base_ticks) : 0ULL;
    uint64_t cur_us = rtc->base_utc_us + ticks_to_us(delta, rtc->timer_hz);
    *out_sec  = cur_us / 1000000ULL;
    *out_usec = (uint32_t)(cur_us % 1000000ULL);
    return 0;
}

int elden_rtc_set_utc_time(EldenRtcMonotonic *rtc, uint64_t new_utc_sec, uint32_t new_usec, uint64_t now_ticks) {
    if (rtc == NULL || !rtc->seeded || new_usec >= 1000000U) {
        return -22;
    }
    /* Memory-only update (write_back_pmic stays false, never touches PMIC hardware) */
    rtc->base_utc_us = new_utc_sec * 1000000ULL + (uint64_t)new_usec;
    rtc->base_ticks  = now_ticks;
    return 0;
}

int elden_rtc_get_monotonic_us(EldenRtcMonotonic *rtc, uint64_t now_ticks, uint64_t *out_mono_us, uint64_t *out_ticks) {
    if (rtc == NULL || !rtc->seeded || out_mono_us == NULL) {
        return -22;
    }
    uint64_t us = ticks_to_us(now_ticks, rtc->timer_hz);
    /* Never regress or fail once seeded (protects XNU clock.c across sleep/wake) */
    if (us < rtc->last_mono_us) {
        us = rtc->last_mono_us;
    } else {
        rtc->last_mono_us = us;
    }
    *out_mono_us = us;
    if (out_ticks != NULL) {
        *out_ticks = now_ticks;
    }
    return 0;
}

void elden_rtc_set_monotonic_offset_us(EldenRtcMonotonic *rtc, int64_t offset_us) {
    if (rtc != NULL && rtc->seeded) {
        rtc->mono_offset_us = offset_us;
    }
}

int64_t elden_rtc_get_monotonic_offset_us(const EldenRtcMonotonic *rtc) {
    return (rtc != NULL && rtc->seeded) ? rtc->mono_offset_us : 0LL;
}
