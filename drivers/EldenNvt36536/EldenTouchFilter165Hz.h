/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Track AG-17 (Wave 29c-Prep + Wave 31c-Prep): Y700 Elden (8.8" 1904x3040, 407.6 DPI = 16.05 px/mm)
 * Pure-Scalar Touch Debounce Filter, Ghost-Touch Watchdog, 320 Hz (3125 us) Sampling Rate
 * Parameterization & 60-165 Hz Display Phase-Budget Alignment.
 * Reference: brunostjohn/ios-on-switch-lmao SwitchTouchFilter.h (commits 482c9a25e, 3640b183f).
 *
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func):
 *   - Physical DPI conversion for 8.8" 1904x3040: 16 px/mm
 *     -> 300 um hysteresis = 5 px (radius^2 = 25)
 *     -> 1.5 mm Pan Gate   = 24 px (radius^2 = 576)
 *   - Landing anti-drift (stays locked until 24 px Pan Gate crossed),
 *   - Fast flick velocity preservation (no lag when delta >= pan gate),
 *   - Pause-before-lift anti-accidental-flick (clamps residual jitter on lift after >= 40 ms pause),
 *   - Long-duration stationary ghost-touch watchdog (>= 10 s stationary slot auto-purge),
 *   - Edge flag 0x800 tagging + first-event verifyEvent() self-check with standard HID fallback.
 */
#ifndef ELDEN_TOUCH_FILTER_165HZ_H
#define ELDEN_TOUCH_FILTER_165HZ_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_TOUCH_WIDTH_PX            1904
#define ELDEN_TOUCH_HEIGHT_PX           3040
#define ELDEN_TOUCH_PX_PER_MM           16       /* 407.6 DPI / 25.4 = 16.05 px/mm */
#define ELDEN_TOUCH_HYSTERESIS_PX       5        /* ~300 um */
#define ELDEN_TOUCH_PAN_GATE_PX         24       /* ~1.5 mm */
#define ELDEN_TOUCH_EDGE_MARGIN_PX      32       /* ~2.0 mm edge zone */
#define ELDEN_TOUCH_EDGE_FLAG           0x800U
#define ELDEN_TOUCH_PAUSE_LIFT_US       40000ULL /* 40 ms stationary before lift suppresses flick */
#define ELDEN_TOUCH_GHOST_TIMEOUT_US    10000000ULL /* 10 s stationary ghost-touch auto-release */
#define ELDEN_TOUCH_MAX_SLOTS           10U
/* Wave 31c-Prep: 120/240/320 Hz touch sampling & 60-165 Hz display cadence parameterization */
#define ELDEN_TOUCH_MIN_SAMPLE_RATE_HZ     60U
#define ELDEN_TOUCH_SAMPLE_RATE_120HZ      120U
#define ELDEN_TOUCH_SAMPLE_RATE_240HZ      240U
#define ELDEN_TOUCH_SAMPLE_RATE_320HZ      320U
#define ELDEN_TOUCH_MAX_SAMPLE_RATE_HZ     320U
#define ELDEN_TOUCH_PERIOD_US_120HZ        8333ULL
#define ELDEN_TOUCH_PERIOD_US_240HZ        4167ULL
#define ELDEN_TOUCH_PERIOD_US_320HZ        3125ULL  /* 1e6 / 320 = 3125 us exact */
#define ELDEN_TOUCH_DISPLAY_MIN_HZ         60U
#define ELDEN_TOUCH_DISPLAY_RATE_120HZ     120U
#define ELDEN_TOUCH_DISPLAY_RATE_165HZ     165U
#define ELDEN_TOUCH_DISPLAY_PERIOD_US_120HZ 8333ULL
#define ELDEN_TOUCH_DISPLAY_PERIOD_US_165HZ 6061ULL
#define ELDEN_TOUCH_MAX_DT_US              50000ULL /* 50 ms discontinuity bound */

typedef struct {
    bool     active;
    bool     panning;
    int32_t  down_x;
    int32_t  down_y;
    int32_t  filt_x;
    int32_t  filt_y;
    uint64_t last_move_us;
    uint64_t last_sample_us;
    uint64_t last_dt_us;
    uint32_t frame_count;
} EldenTouchSlotState;

typedef struct {
    EldenTouchSlotState slots[ELDEN_TOUCH_MAX_SLOTS];
    uint32_t touch_rate_hz;
    uint64_t touch_period_us;
    uint32_t display_rate_hz;
    uint64_t display_period_us;
    uint64_t min_sample_dt_us; /* half-period Nyquist burst floor (1562 us @ 320 Hz) */
    uint64_t max_sample_dt_us; /* discontinuity bound (50 ms) */
    uint64_t phase_budget_us;  /* display_period_us / 2 (3030 us @ 165 Hz, 4166 us @ 120 Hz) */
    bool     verified_ok;
    bool     fallback_standard_report;
    uint32_t ghost_purges;
    uint32_t dt_underflow_count;
    uint32_t dt_gap_count;
} EldenTouchFilter;

typedef struct {
    int32_t  x;
    int32_t  y;
    uint32_t flags; /* ELDEN_TOUCH_EDGE_FLAG (0x800) when in edge zone */
    bool     touching;
} EldenTouchFilteredOut;

uint64_t elden_touch_sample_period_us_for_hz(uint32_t hz);
void elden_touch_filter_init(EldenTouchFilter *f);
/* Configure touch sampling rate (60..320 Hz) and display cadence (60..165 Hz). Returns 0 or -22. */
int elden_touch_filter_set_rates(EldenTouchFilter *f, uint32_t touch_hz, uint32_t display_hz);
/* Check whether sample_us lands within display phase budget before next_vsync_us. */
bool elden_touch_filter_phase_aligned(const EldenTouchFilter *f, uint64_t sample_us, uint64_t next_vsync_us);
/* First-event self-check: if coordinates out of bounds, switches to standard report fallback. */
bool elden_touch_filter_verify_event(EldenTouchFilter *f, int32_t raw_x, int32_t raw_y);
/* Process one touch sample at configured 60..320 Hz cadence (returns false if slot invalid). */
bool elden_touch_filter_step(EldenTouchFilter *f, uint32_t slot, bool touching,
                             int32_t raw_x, int32_t raw_y, uint64_t now_us,
                             EldenTouchFilteredOut *out);
/* Sweep and release any active slot stuck stationary >= ELDEN_TOUCH_GHOST_TIMEOUT_US. */
uint32_t elden_touch_filter_sweep_ghosts(EldenTouchFilter *f, uint64_t now_us);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_TOUCH_FILTER_165HZ_H */
