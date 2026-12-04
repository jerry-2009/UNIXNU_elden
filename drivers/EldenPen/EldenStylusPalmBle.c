/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenStylusPalmBle.h"
#include <stddef.h>

void elden_palm_init(EldenPalmState *st) {
    if (st == NULL) return;
    st->pen_in_range = false;
    st->pen_tip_down = false;
    st->pen_x = 0; st->pen_y = 0;
    st->tilt_x = 0; st->tilt_y = 0;
    st->last_pen_active_us = 0ULL;
}

void elden_palm_update_pen(EldenPalmState *st, bool in_range, bool tip_down,
                           int32_t x, int32_t y, int8_t tilt_x, int8_t tilt_y, uint64_t now_us) {
    if (st == NULL) return;
    st->pen_in_range = in_range;
    st->pen_tip_down = tip_down;
    st->pen_x = x; st->pen_y = y;
    st->tilt_x = tilt_x; st->tilt_y = tilt_y;
    if (in_range || tip_down) {
        st->last_pen_active_us = now_us;
    }
}

bool elden_palm_should_suppress_touch(const EldenPalmState *st, int32_t touch_x, int32_t touch_y,
                                      uint32_t major_px, uint64_t now_us) {
    if (st == NULL) return false;
    bool pen_recent = st->pen_in_range || st->pen_tip_down ||
                      (st->last_pen_active_us > 0ULL &&
                       now_us < st->last_pen_active_us + ELDEN_PALM_TAIL_WINDOW_US);
    if (!pen_recent) {
        return false; /* Tail window expired: normal multi-touch restored */
    }
    /* Large palm contact during active/recent pen use is always suppressed */
    if (major_px >= ELDEN_PALM_MAJOR_THRESH_PX) {
        return true;
    }
    /* Project palm resting center along tilt vector (8 px per degree) */
    int32_t palm_cx = st->pen_x + (int32_t)st->tilt_x * 8;
    int32_t palm_cy = st->pen_y + (int32_t)st->tilt_y * 8;
    int64_t dx = (int64_t)touch_x - (int64_t)palm_cx;
    int64_t dy = (int64_t)touch_y - (int64_t)palm_cy;
    int64_t r2 = (int64_t)ELDEN_PALM_CONE_RADIUS_PX * ELDEN_PALM_CONE_RADIUS_PX;
    return (dx * dx + dy * dy) <= r2;
}

void elden_ble_btn_init(EldenBleBtnDedup *b) {
    if (b == NULL) return;
    b->pressed = false;
    b->last_seq = 0U;
    b->last_event_us = 0ULL;
    b->debounce_us = ELDEN_BLE_BTN_DEBOUNCE_US;
    b->dedup_dropped = 0U;
    b->forced_releases = 0U;
}

int elden_ble_btn_set_debounce_us(EldenBleBtnDedup *b, uint64_t debounce_us) {
    if (b == NULL || debounce_us < ELDEN_BLE_BTN_DEBOUNCE_MIN_US || debounce_us > ELDEN_BLE_BTN_DEBOUNCE_MAX_US) {
        return -22;
    }
    b->debounce_us = debounce_us;
    return 0;
}

bool elden_ble_btn_feed(EldenBleBtnDedup *b, uint32_t seq, bool pressed, uint64_t now_us) {
    if (b == NULL) return false;
    const uint64_t deb = (b->debounce_us > 0ULL) ? b->debounce_us : ELDEN_BLE_BTN_DEBOUNCE_US;
    /* Reject replayed sequence or rapid duplicate same-state packet within debounce window */
    if (seq != 0U && seq == b->last_seq) {
        b->dedup_dropped++;
        return false;
    }
    if (pressed == b->pressed && (now_us < b->last_event_us + deb)) {
        b->dedup_dropped++;
        return false;
    }
    if (pressed == b->pressed) {
        b->dedup_dropped++;
        return false;
    }
    b->pressed = pressed;
    b->last_seq = seq;
    b->last_event_us = now_us;
    return true;
}

bool elden_ble_btn_on_disconnect(EldenBleBtnDedup *b) {
    if (b == NULL || !b->pressed) return false;
    b->pressed = false;
    b->forced_releases++;
    return true;
}

void elden_pen_batt_init(EldenPenBatteryFusion *f) {
    if (f == NULL) return;
    f->battery_pct = ELDEN_PEN_BATT_UNKNOWN;
    f->ble_connected = false;
    f->updates = 0U;
}

uint8_t elden_pen_batt_update(EldenPenBatteryFusion *f, bool ble_connected, uint8_t raw_pct) {
    if (f == NULL) return ELDEN_PEN_BATT_UNKNOWN;
    f->ble_connected = ble_connected;
    if (!ble_connected || raw_pct == ELDEN_PEN_BATT_UNKNOWN || raw_pct > 100U) {
        return f->battery_pct; /* Hold last known valid reading across transient drops */
    }
    f->battery_pct = raw_pct;
    f->updates++;
    return f->battery_pct;
}
