/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Track AG-23 (Wave 29c-Prep): AP501U (17EF:617F) Stylus Palm Rejection, BLE Side-Button
 * Deduplicator & Battery Fusion Core (1904x3040 @ 16 px/mm).
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#ifndef ELDEN_STYLUS_PALM_BLE_H
#define ELDEN_STYLUS_PALM_BLE_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_PALM_TAIL_WINDOW_US      200000ULL /* 200 ms tail guard after pen leaves */
#define ELDEN_PALM_MAJOR_THRESH_PX     96U       /* >= 6 mm major axis = palm candidate */
#define ELDEN_PALM_CONE_RADIUS_PX      480       /* 30 mm around tilt-projected palm center */
#define ELDEN_BLE_BTN_DEBOUNCE_US      8000ULL   /* 8 ms GATT/HID duplicate suppression */
#define ELDEN_BLE_BTN_DEBOUNCE_MIN_US  3125ULL   /* 1x 320 Hz touch period floor */
#define ELDEN_BLE_BTN_DEBOUNCE_MAX_US  50000ULL  /* 50 ms upper debounce bound */
#define ELDEN_PEN_BATT_UNKNOWN         0xFFU

typedef struct {
    bool     pen_in_range;
    bool     pen_tip_down;
    int32_t  pen_x;
    int32_t  pen_y;
    int8_t   tilt_x; /* signed degrees, points toward palm */
    int8_t   tilt_y;
    uint64_t last_pen_active_us;
} EldenPalmState;

typedef struct {
    bool     pressed;
    uint32_t last_seq;
    uint64_t last_event_us;
    uint64_t debounce_us;
    uint32_t dedup_dropped;
    uint32_t forced_releases;
} EldenBleBtnDedup;

typedef struct {
    uint8_t  battery_pct; /* 0..100 or 0xFF unknown */
    bool     ble_connected;
    uint32_t updates;
} EldenPenBatteryFusion;

void elden_palm_init(EldenPalmState *st);
void elden_palm_update_pen(EldenPalmState *st, bool in_range, bool tip_down,
                           int32_t x, int32_t y, int8_t tilt_x, int8_t tilt_y, uint64_t now_us);
/* Returns true if finger touch should be SUPPRESSED as palm; false = allow (e.g. pinch zoom). */
bool elden_palm_should_suppress_touch(const EldenPalmState *st, int32_t touch_x, int32_t touch_y,
                                      uint32_t major_px, uint64_t now_us);

void elden_ble_btn_init(EldenBleBtnDedup *b);
/* Parameterize BLE button debounce window [3125..50000 us] (320 Hz aligned). Returns 0 or -22. */
int elden_ble_btn_set_debounce_us(EldenBleBtnDedup *b, uint64_t debounce_us);
/* Returns true if event is a new genuine state transition; false if duplicate/retransmit. */
bool elden_ble_btn_feed(EldenBleBtnDedup *b, uint32_t seq, bool pressed, uint64_t now_us);
/* Forces key-up on BLE disconnect to prevent stuck barrel button. Returns true if released. */
bool elden_ble_btn_on_disconnect(EldenBleBtnDedup *b);

void elden_pen_batt_init(EldenPenBatteryFusion *f);
/* Smoothly fuses BLE & SPI battery (ignores 0xFF unknown and transient disconnects). */
uint8_t elden_pen_batt_update(EldenPenBatteryFusion *f, bool ble_connected, uint8_t raw_pct);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_STYLUS_PALM_BLE_H */
