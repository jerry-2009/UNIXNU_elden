/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenPeriodEstimator.h"

void elden_period_est_init(EldenPeriodEstimator *est, uint64_t nominal_period_ns) {
    if (est == NULL) return;
    for (uint32_t i = 0U; i < ELDEN_PERIOD_WIN_SIZE; ++i) est->timestamps_ns[i] = 0ULL;
    est->count = 0U;
    est->head = 0U;
    est->nominal_period_ns = nominal_period_ns;
    est->estimated_period_ns = nominal_period_ns;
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
            est->estimated_period_ns = (span + (intervals >> 1)) / intervals;
        }
    }
    return est->estimated_period_ns;
}
