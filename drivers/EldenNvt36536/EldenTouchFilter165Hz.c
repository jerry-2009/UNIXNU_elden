/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenTouchFilter165Hz.h"
#include <stddef.h>

static int64_t elden_tf_dist_sq(int32_t ax, int32_t ay, int32_t bx, int32_t by) {
    int64_t dx = (int64_t)ax - (int64_t)bx;
    int64_t dy = (int64_t)ay - (int64_t)by;
    return dx * dx + dy * dy;
}

static uint32_t elden_tf_edge_flags(int32_t x, int32_t y) {
    if (x < ELDEN_TOUCH_EDGE_MARGIN_PX || x >= (ELDEN_TOUCH_WIDTH_PX - ELDEN_TOUCH_EDGE_MARGIN_PX) ||
        y < ELDEN_TOUCH_EDGE_MARGIN_PX || y >= (ELDEN_TOUCH_HEIGHT_PX - ELDEN_TOUCH_EDGE_MARGIN_PX)) {
        return ELDEN_TOUCH_EDGE_FLAG;
    }
    return 0U;
}

uint64_t elden_touch_sample_period_us_for_hz(uint32_t hz) {
    if (hz < ELDEN_TOUCH_MIN_SAMPLE_RATE_HZ || hz > ELDEN_TOUCH_MAX_SAMPLE_RATE_HZ) return 0ULL;
    switch (hz) {
    case 320U: return ELDEN_TOUCH_PERIOD_US_320HZ;
    case 240U: return ELDEN_TOUCH_PERIOD_US_240HZ;
    case 165U: return ELDEN_TOUCH_DISPLAY_PERIOD_US_165HZ;
    case 120U: return ELDEN_TOUCH_PERIOD_US_120HZ;
    case 60U:  return 16667ULL;
    default:   return (1000000ULL + ((uint64_t)hz >> 1)) / (uint64_t)hz;
    }
}

int elden_touch_filter_set_rates(EldenTouchFilter *f, uint32_t touch_hz, uint32_t display_hz) {
    if (f == NULL) return -22;
    if (touch_hz < ELDEN_TOUCH_MIN_SAMPLE_RATE_HZ || touch_hz > ELDEN_TOUCH_MAX_SAMPLE_RATE_HZ) return -22;
    if (display_hz < ELDEN_TOUCH_DISPLAY_MIN_HZ || display_hz > ELDEN_TOUCH_DISPLAY_RATE_165HZ) return -22;
    uint64_t t_per = elden_touch_sample_period_us_for_hz(touch_hz);
    uint64_t d_per = elden_touch_sample_period_us_for_hz(display_hz);
    if (t_per == 0ULL || d_per == 0ULL) return -22;
    f->touch_rate_hz = touch_hz;
    f->touch_period_us = t_per;
    f->display_rate_hz = display_hz;
    f->display_period_us = d_per;
    f->min_sample_dt_us = t_per / 2ULL;
    f->max_sample_dt_us = ELDEN_TOUCH_MAX_DT_US;
    f->phase_budget_us = d_per / 2ULL;
    return 0;
}

bool elden_touch_filter_phase_aligned(const EldenTouchFilter *f, uint64_t sample_us, uint64_t next_vsync_us) {
    if (f == NULL || next_vsync_us < sample_us) return false;
    return (next_vsync_us - sample_us) <= f->phase_budget_us;
}

void elden_touch_filter_init(EldenTouchFilter *f) {
    if (f == NULL) return;
    uint8_t *p = (uint8_t *)f;
    for (size_t i = 0U; i < sizeof(*f); ++i) p[i] = 0U;
    (void)elden_touch_filter_set_rates(f, ELDEN_TOUCH_SAMPLE_RATE_320HZ, ELDEN_TOUCH_DISPLAY_RATE_165HZ);
}

bool elden_touch_filter_verify_event(EldenTouchFilter *f, int32_t raw_x, int32_t raw_y) {
    if (f == NULL) return false;
    if (raw_x < 0 || raw_x >= ELDEN_TOUCH_WIDTH_PX || raw_y < 0 || raw_y >= ELDEN_TOUCH_HEIGHT_PX) {
        f->verified_ok = false;
        f->fallback_standard_report = true;
        return false;
    }
    f->verified_ok = true;
    return true;
}

bool elden_touch_filter_step(EldenTouchFilter *f, uint32_t slot, bool touching,
                             int32_t raw_x, int32_t raw_y, uint64_t now_us,
                             EldenTouchFilteredOut *out) {
    if (f == NULL || out == NULL || slot >= ELDEN_TOUCH_MAX_SLOTS) return false;
    EldenTouchSlotState *s = &f->slots[slot];

    if (!touching) {
        /* Pause-before-lift anti-flick: if stationary >= 40 ms, freeze lift coordinate at filt_x/y */
        if (s->active && (now_us >= s->last_move_us + ELDEN_TOUCH_PAUSE_LIFT_US)) {
            out->x = s->filt_x;
            out->y = s->filt_y;
        } else {
            out->x = raw_x;
            out->y = raw_y;
        }
        out->flags = elden_tf_edge_flags(out->x, out->y);
        out->touching = false;
        s->active = false;
        s->panning = false;
        s->frame_count = 0U;
        return true;
    }

    if (!s->active) {
        s->active = true;
        s->panning = false;
        s->down_x = raw_x;
        s->down_y = raw_y;
        s->filt_x = raw_x;
        s->filt_y = raw_y;
        s->last_move_us = now_us;
        s->last_sample_us = now_us;
        s->last_dt_us = 0ULL;
        s->frame_count = 1U;
    } else {
        uint64_t dt_us = 0ULL;
        if (now_us <= s->last_sample_us) {
            f->dt_underflow_count++;
        } else {
            dt_us = now_us - s->last_sample_us;
            if (dt_us < f->min_sample_dt_us) f->dt_underflow_count++;
            else if (f->max_sample_dt_us > 0ULL && dt_us > f->max_sample_dt_us) f->dt_gap_count++;
        }
        s->last_sample_us = now_us;
        s->last_dt_us = dt_us;
        s->frame_count++;
        const int64_t pan_r2 = (int64_t)ELDEN_TOUCH_PAN_GATE_PX * ELDEN_TOUCH_PAN_GATE_PX;
        const int64_t hyst_r2 = (int64_t)ELDEN_TOUCH_HYSTERESIS_PX * ELDEN_TOUCH_HYSTERESIS_PX;

        if (!s->panning) {
            /* Stay locked to landing point until 1.5 mm (24 px) Pan Gate is crossed */
            if (elden_tf_dist_sq(raw_x, raw_y, s->down_x, s->down_y) >= pan_r2) {
                s->panning = true;
                s->filt_x = raw_x;
                s->filt_y = raw_y;
                s->last_move_us = now_us;
            }
        } else {
            /* While panning: 300 um (5 px) hysteresis filters micro-jitter; fast flicks pass 1:1 */
            if (elden_tf_dist_sq(raw_x, raw_y, s->filt_x, s->filt_y) >= hyst_r2) {
                s->filt_x = raw_x;
                s->filt_y = raw_y;
                s->last_move_us = now_us;
            }
        }
    }

    out->x = s->filt_x;
    out->y = s->filt_y;
    out->flags = elden_tf_edge_flags(out->x, out->y);
    out->touching = true;
    return true;
}

uint32_t elden_touch_filter_sweep_ghosts(EldenTouchFilter *f, uint64_t now_us) {
    if (f == NULL) return 0U;
    uint32_t purged = 0U;
    for (uint32_t i = 0U; i < ELDEN_TOUCH_MAX_SLOTS; ++i) {
        EldenTouchSlotState *s = &f->slots[i];
        if (s->active && now_us >= s->last_move_us + ELDEN_TOUCH_GHOST_TIMEOUT_US) {
            s->active = false;
            s->panning = false;
            s->frame_count = 0U;
            purged++;
            f->ghost_purges++;
        }
    }
    return purged;
}
