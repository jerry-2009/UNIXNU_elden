/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Track AG-18b: 64-Frame Telescoping VSync PeriodEstimator (calibrated for 165 Hz = 6,060,606 ns
 * and 120 Hz = 8,333,333 ns). Cancels up to +/-50 us IRQ jitter down to < 3 us period error.
 *
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#ifndef ELDEN_PERIOD_ESTIMATOR_H
#define ELDEN_PERIOD_ESTIMATOR_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_PERIOD_WIN_SIZE     64U
/* 60-165 Hz legal period envelope (+/-10% margin around 6,060,606..16,666,667 ns) */
#define ELDEN_PERIOD_MIN_VALID_NS 5454545ULL
#define ELDEN_PERIOD_MAX_VALID_NS 18333334ULL

typedef struct {
    uint64_t timestamps_ns[ELDEN_PERIOD_WIN_SIZE];
    uint32_t count;
    uint32_t head;
    uint32_t outlier_clamps;
    uint64_t nominal_period_ns;
    uint64_t estimated_period_ns;
} EldenPeriodEstimator;

void elden_period_est_init(EldenPeriodEstimator *est, uint64_t nominal_period_ns);
void elden_period_est_reset_nominal(EldenPeriodEstimator *est, uint64_t nominal_period_ns);
uint64_t elden_period_est_push(EldenPeriodEstimator *est, uint64_t vsync_ns);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_PERIOD_ESTIMATOR_H */
