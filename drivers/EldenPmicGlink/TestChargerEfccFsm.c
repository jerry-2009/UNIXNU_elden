/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host unit test for Wave 28e-1 EldenChargerEfccFsm (AG-22). */
#include "EldenChargerEfccFsm.h"
#include <assert.h>
#include <stdio.h>

static uint32_t xorshift32(uint32_t *state) {
    uint32_t x = *state;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    *state = x;
    return x;
}

int main(void) {
    EldenChargerEfccFsm f;
    uint32_t out_ua = 0;

    /* 1. efcc=0 default read-only invariant: 10,000 randomized events -> 0 writes */
    elden_chg_fsm_init(&f, false, 60, 55);
    uint32_t rng = 0x28E1C0DEu;
    const uint32_t steps[4] = {
        ELDEN_CHG_BYPASS_0_UA,
        ELDEN_CHG_BYPASS_50MA_UA,
        ELDEN_CHG_BYPASS_100MA_UA,
        ELDEN_CHG_RESTORE_MAX_UA,
    };
    for (int i = 0; i < 10000; ++i) {
        uint32_t r = xorshift32(&rng);
        EldenChargerEvent ev = {
            .glink_up            = (r & 1u) != 0,
            .wls_online          = (r & 2u) != 0,
            .long_usb_online     = (r & 4u) != 0,
            .cmd_timeout         = (r & 8u) != 0,
            .request_spoof_900ma = (r & 16u) != 0,
            .temp_mc             = 20000 + (int32_t)((r >> 8) % 30000u),
            .soc_pct             = (uint8_t)((r >> 16) % 101u),
            .requested_fcc_ua    = steps[(r >> 24) & 3u],
        };
        EldenChgAction act = elden_chg_fsm_step(&f, &ev, &out_ua);
        assert(act == EldenChgActionNone);
        assert(f.writes_count == 0u);
        assert(f.restores_count == 0u);
        assert(!f.bypass_active);
        assert(!f.sticky_inhibit);
    }

    /* 2. efcc=1 valid bypass stepping + anti-spoof + fault restore + hysteresis */
    elden_chg_fsm_init(&f, true, 60, 55);
    EldenChargerEvent ev = {
        .glink_up = true,
        .wls_online = true,
        .long_usb_online = true,
        .cmd_timeout = false,
        .request_spoof_900ma = true,
        .temp_mc = 31000,
        .soc_pct = 50,
        .requested_fcc_ua = ELDEN_CHG_BYPASS_0_UA,
    };
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionRefused);
    assert(f.refused_count == 1u && f.writes_count == 0u);

    ev.request_spoof_900ma = false;
    ev.requested_fcc_ua = 12345u; /* invalid step */
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionRefused);
    assert(f.refused_count == 2u && f.writes_count == 0u);

    /* Step 0 -> 50 mA -> 100 mA */
    ev.requested_fcc_ua = ELDEN_CHG_BYPASS_0_UA;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionWriteProp10);
    assert(out_ua == 0u && f.bypass_active && f.sticky_inhibit);

    ev.requested_fcc_ua = ELDEN_CHG_BYPASS_50MA_UA;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionWriteProp10);
    assert(out_ua == 50000u && f.bypass_active && !f.sticky_inhibit);

    ev.requested_fcc_ua = ELDEN_CHG_BYPASS_100MA_UA;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionWriteProp10);
    assert(out_ua == 100000u && f.bypass_active);

    /* Fault (GLINK down) forces immediate 13 A restore */
    ev.glink_up = false;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionRestore13A);
    assert(out_ua == ELDEN_CHG_RESTORE_MAX_UA && !f.bypass_active && !f.sticky_inhibit);
    assert(f.restores_count == 1u);

    /* Overtemp >= 42.0 C while in bypass forces immediate 13 A restore */
    ev.glink_up = true;
    ev.requested_fcc_ua = ELDEN_CHG_BYPASS_0_UA;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionWriteProp10);
    ev.temp_mc = ELDEN_CHG_TEMP_LIMIT_MC;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionRestore13A);
    assert(out_ua == ELDEN_CHG_RESTORE_MAX_UA && f.restores_count == 2u);

    /* Hysteresis stop at 60%, hold at 58%, resume at 55% */
    ev.temp_mc = 32000;
    ev.requested_fcc_ua = ELDEN_CHG_RESTORE_MAX_UA;
    ev.soc_pct = 60;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionWriteProp10);
    assert(out_ua == 0u && f.hyst_stopped);
    ev.soc_pct = 58;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionNone);
    assert(f.hyst_stopped && f.current_fcc_ua == 0u);
    ev.soc_pct = 55;
    assert(elden_chg_fsm_step(&f, &ev, &out_ua) == EldenChgActionRestore13A);
    assert(out_ua == ELDEN_CHG_RESTORE_MAX_UA && !f.hyst_stopped);

    printf("ALL WAVE 28E-1 CHARGER EFCC FSM HOST UNIT TESTS PASSED\n");
    return 0;
}
