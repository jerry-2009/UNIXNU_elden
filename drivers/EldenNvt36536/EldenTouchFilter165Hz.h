/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Track AG-17 (Wave 29c-Prep): Y700 Elden (8.8" 1904x3040 @ 165 Hz, 407.6 DPI = 16.05 px/mm)
 * Pure-Scalar Touch Debounce Filter, Ghost-Touch Watchdog & HID Event Verifier.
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

typedef struct {
    bool     active;
    bool     panning;
    int32_t  down_x;
    int32_t  down_y;
    int32_t  filt_x;
    int32_t  filt_y;
    uint64_t last_move_us;
    uint32_t frame_count;
} EldenTouchSlotState;

typedef struct {
    EldenTouchSlotState slots[ELDEN_TOUCH_MAX_SLOTS];
    bool     verified_ok;
    bool     fallback_standard_report;
    uint32_t ghost_purges;
} EldenTouchFilter;

typedef struct {
    int32_t  x;
    int32_t  y;
    uint32_t flags; /* ELDEN_TOUCH_EDGE_FLAG (0x800) when in edge zone */
    bool     touching;
} EldenTouchFilteredOut;

void elden_touch_filter_init(EldenTouchFilter *f);
/* First-event self-check: if coordinates out of bounds, switches to standard report fallback. */
bool elden_touch_filter_verify_event(EldenTouchFilter *f, int32_t raw_x, int32_t raw_y);
/* Process one touch sample at 165 Hz cadence (returns false if slot invalid). */
bool elden_touch_filter_step(EldenTouchFilter *f, uint32_t slot, bool touching,
                             int32_t raw_x, int32_t raw_y, uint64_t now_us,
                             EldenTouchFilteredOut *out);
/* Sweep and release any active slot stuck stationary >= ELDEN_TOUCH_GHOST_TIMEOUT_US. */
uint32_t elden_touch_filter_sweep_ghosts(EldenTouchFilter *f, uint64_t now_us);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_TOUCH_FILTER_165HZ_H */
