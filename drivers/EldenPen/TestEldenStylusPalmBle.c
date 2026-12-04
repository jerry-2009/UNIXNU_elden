/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenStylusPalmBle.h"
#include <assert.h>
#include <stdio.h>

static unsigned g_checks = 0U;
#define CHECK(x) do { ++g_checks; assert(x); } while (0)

int main(void) {
    EldenPalmState ps;
    elden_palm_init(&ps);

    /* Right-handed tilt (+30, +30) -> palm center (740, 1240) */
    elden_palm_update_pen(&ps, true, true, 500, 1000, 30, 30, 100000ULL);
    CHECK(elden_palm_should_suppress_touch(&ps, 740, 1240, 40U, 106000ULL));
    CHECK(elden_palm_should_suppress_touch(&ps, 100, 100, 120U, 106000ULL));
    CHECK(!elden_palm_should_suppress_touch(&ps, 100, 100, 30U, 106000ULL));

    /* Left-handed tilt (-30, +30) -> palm center (260, 1240) */
    elden_palm_update_pen(&ps, true, false, 500, 1000, -30, 30, 110000ULL);
    CHECK(elden_palm_should_suppress_touch(&ps, 260, 1240, 40U, 116000ULL));

    /* 200 ms tail window */
    elden_palm_update_pen(&ps, false, false, 500, 1000, -30, 30, 120000ULL);
    CHECK(elden_palm_should_suppress_touch(&ps, 260, 1240, 40U, 250000ULL));
    CHECK(!elden_palm_should_suppress_touch(&ps, 260, 1240, 40U, 350000ULL));

    /* BLE 17EF:617F side-button dedup + disconnect forced release */
    EldenBleBtnDedup btn;
    elden_ble_btn_init(&btn);
    CHECK(btn.debounce_us == ELDEN_BLE_BTN_DEBOUNCE_US);
    CHECK(elden_ble_btn_set_debounce_us(&btn, 3124ULL) == -22);
    CHECK(elden_ble_btn_set_debounce_us(&btn, 50001ULL) == -22);
    CHECK(elden_ble_btn_set_debounce_us(&btn, ELDEN_BLE_BTN_DEBOUNCE_MIN_US) == 0 && btn.debounce_us == 3125ULL);
    CHECK(elden_ble_btn_feed(&btn, 1U, true, 1000ULL));
    CHECK(!elden_ble_btn_feed(&btn, 1U, true, 3000ULL) && btn.dedup_dropped == 1U);
    CHECK(!elden_ble_btn_feed(&btn, 2U, true, 5000ULL) && btn.dedup_dropped == 2U);
    CHECK(elden_ble_btn_on_disconnect(&btn) && !btn.pressed && btn.forced_releases == 1U);
    CHECK(!elden_ble_btn_on_disconnect(&btn) && btn.forced_releases == 1U);
    CHECK(elden_ble_btn_set_debounce_us(&btn, ELDEN_BLE_BTN_DEBOUNCE_US) == 0);

    /* Battery fusion */
    EldenPenBatteryFusion batt;
    elden_pen_batt_init(&batt);
    CHECK(elden_pen_batt_update(&batt, true, 85U) == 85U);
    CHECK(elden_pen_batt_update(&batt, true, ELDEN_PEN_BATT_UNKNOWN) == 85U);
    CHECK(elden_pen_batt_update(&batt, false, 0U) == 85U);
    CHECK(elden_pen_batt_update(&batt, true, 84U) == 84U && batt.updates == 2U);

    printf("TestEldenStylusPalmBle PASSED (%u checks, 0 failures)\n", g_checks);
    return 0;
}
