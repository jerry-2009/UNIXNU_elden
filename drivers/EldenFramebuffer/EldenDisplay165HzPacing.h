/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Track AG-14: Y700 Elden (1904x3040 @ up to 165 Hz) Display Pacing, Bounded Phase Drift,
 * 2-Frame Latch-Up Prevention, and Lock-Free relbuf Notification.
 *
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 * Supports dynamic refresh rates: 60, 90, 120, 144, 165 Hz (period = 6,060,606 ns at 165 Hz).
 */
#ifndef ELDEN_DISPLAY_165HZ_PACING_H
#define ELDEN_DISPLAY_165HZ_PACING_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_DISP_MIN_HZ              60U
#define ELDEN_DISP_DEFAULT_LIVE_HZ     120U
#define ELDEN_DISP_MAX_HZ              165U
#define ELDEN_DISP_PERIOD_NS_165HZ     6060606ULL   /* 1e9 / 165 = 6,060,606.06 ns */
#define ELDEN_DISP_PERIOD_NS_144HZ     6944444ULL
#define ELDEN_DISP_PERIOD_NS_120HZ     8333333ULL
#define ELDEN_DISP_PERIOD_NS_90HZ      11111111ULL
#define ELDEN_DISP_PERIOD_NS_60HZ      16666667ULL
#define ELDEN_DISP_MIN_PERIOD_NS       ELDEN_DISP_PERIOD_NS_165HZ
#define ELDEN_DISP_MAX_PERIOD_NS       ELDEN_DISP_PERIOD_NS_60HZ
#define ELDEN_DISP_BUDGET_US_165HZ     6060U        /* floor(1e6 / 165) strict GPU budget */
#define ELDEN_DISP_BUDGET_US_144HZ     6944U
#define ELDEN_DISP_BUDGET_US_120HZ     8333U
#define ELDEN_DISP_BUDGET_US_90HZ      11111U
#define ELDEN_DISP_BUDGET_US_60HZ      16666U
#define ELDEN_DISP_RELBUF_SLOTS        8U

typedef struct {
    uint32_t refresh_hz;
    uint64_t period_ns;
    uint64_t anchor_vsync_ns;
    uint64_t last_present_ns;
    uint32_t max_phase_drift_ns;  /* Bounded to period_ns / 4 (1.515 ms @ 165 Hz) */
    uint32_t consecutive_late;
    uint32_t latchup_resets;
} EldenDisplayPacer;

typedef struct {
    uint64_t buffer_id;
    uint64_t retire_ns;
    uint32_t ready; /* atomic publish flag */
} EldenRelbufEntry;

typedef struct {
    EldenRelbufEntry ring[ELDEN_DISP_RELBUF_SLOTS];
    uint32_t head; /* atomic producer */
    uint32_t tail; /* atomic consumer */
} EldenRelbufQueue;

uint64_t elden_disp_period_ns_for_hz(uint32_t hz);
uint64_t elden_disp_period_ns_clamped(uint32_t hz);
uint32_t elden_disp_frame_budget_us_for_hz(uint32_t hz);
uint32_t elden_disp_phase_budget_ns(uint64_t period_ns);
int elden_disp_pacer_init(EldenDisplayPacer *p, uint32_t refresh_hz, uint64_t initial_vsync_ns);
int elden_disp_pacer_set_refresh(EldenDisplayPacer *p, uint32_t refresh_hz, uint64_t now_ns);
uint64_t elden_disp_pacer_next_deadline(EldenDisplayPacer *p, uint64_t now_ns, uint64_t target_ns);

void elden_relbuf_init(EldenRelbufQueue *q);
bool elden_relbuf_push(EldenRelbufQueue *q, uint64_t buffer_id, uint64_t retire_ns);
bool elden_relbuf_pop(EldenRelbufQueue *q, uint64_t *out_buffer_id, uint64_t *out_retire_ns);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_DISPLAY_165HZ_PACING_H */
