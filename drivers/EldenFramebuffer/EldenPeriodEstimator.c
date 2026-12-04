/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenPeriodEstimator.h"

static uint64_t elden_period_clamp(uint64_t period_ns, uint32_t *clamped_cnt) {
    if (period_ns < ELDEN_PERIOD_MIN_VALID_NS) {
        if (clamped_cnt != NULL) (*clamped_cnt)++;
        return ELDEN_PERIOD_MIN_VALID_NS;
    }
    if (period_ns > ELDEN_PERIOD_MAX_VALID_NS) {
        if (clamped_cnt != NULL) (*clamped_cnt)++;
        return ELDEN_PERIOD_MAX_VALID_NS;
    }
    return period_ns;
}

void elden_period_est_init(EldenPeriodEstimator *est, uint64_t nominal_period_ns) {
    if (est == NULL) return;
    for (uint32_t i = 0U; i < ELDEN_PERIOD_WIN_SIZE; ++i) est->timestamps_ns[i] = 0ULL;
    est->count = 0U;
    est->head = 0U;
    est->outlier_clamps = 0U;
    est->nominal_period_ns = nominal_period_ns;
    est->estimated_period_ns = nominal_period_ns;
}

void elden_period_est_reset_nominal(EldenPeriodEstimator *est, uint64_t nominal_period_ns) {
    if (est == NULL) return;
    uint64_t clamped = (nominal_period_ns > 0ULL) ? elden_period_clamp(nominal_period_ns, NULL) : 0ULL;
    elden_period_est_init(est, clamped);
}

uint64_t elden_period_est_push(EldenPeriodEstimator *est, uint64_t vsync_ns) {
    if (est == NULL) return 0ULL;
    est->timestamps_ns[est->head] = vsync_ns;
    est->head = (est->head + 1U) & (ELDEN_PERIOD_WIN_SIZE - 1U);
    if (est->count < ELDEN_PERIOD_WIN_SIZE) {
        est->count++;
    }
    if (est->count >= 2U) {
        uint32_t oldest_idx = (est->count == ELDEN_PERIOD_WIN_SIZE) ? est->head : 0U;
        uint32_t newest_idx = (est->head + ELDEN_PERIOD_WIN_SIZE - 1U) & (ELDEN_PERIOD_WIN_SIZE - 1U);
        if (est->timestamps_ns[newest_idx] > est->timestamps_ns[oldest_idx]) {
            uint64_t span = est->timestamps_ns[newest_idx] - est->timestamps_ns[oldest_idx];
            uint64_t intervals = (uint64_t)(est->count - 1U);
            uint64_t raw_est = (span + (intervals >> 1)) / intervals;
            est->estimated_period_ns = elden_period_clamp(raw_est, &est->outlier_clamps);
        }
    }
    return est->estimated_period_ns;
}
