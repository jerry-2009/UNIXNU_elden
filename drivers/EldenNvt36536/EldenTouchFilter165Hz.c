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

void elden_touch_filter_init(EldenTouchFilter *f) {
    if (f == NULL) return;
    uint8_t *p = (uint8_t *)f;
    for (size_t i = 0U; i < sizeof(*f); ++i) p[i] = 0U;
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
        s->frame_count = 1U;
    } else {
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
