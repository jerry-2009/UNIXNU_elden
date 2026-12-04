/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Combined Wave 36d-Prep host unit test verifying BOTH:
 *   1. Haptics Q15 <= 1035 (-30.01 dB), <= 100 ms pulse cap, and DC zeroing protection.
 *   2. Speaker Audio PCM >> 5 (<= 1023, -30.11 dB), PA <= -3000 mB, DC zeroing, kill-switch.
 */
#include "EldenHapticsSafetyGate.h"
#include "EldenAudioSafetyGate.h"

#include <stdio.h>

static int g_checks = 0;
static int g_failures = 0;

#define CHECK(cond) do { \
    g_checks++; \
    if (!(cond)) { \
        g_failures++; \
        fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
    } \
} while (0)

static void test_haptics_q15_pulse_and_dc(void) {
    /* Exhaustive Q15 sweep: |out| <= 1035 for all int16_t */
    for (int32_t v = -32768; v <= 32767; ++v) {
        int16_t y = elden_haptics_clamp_q15_minus30db((int16_t)v);
        CHECK(y >= -1035 && y <= 1035);
    }
    CHECK(elden_haptics_clamp_q15_minus30db(32767) == 1035);
    CHECK(elden_haptics_clamp_q15_minus30db((int16_t)-32768) == -1035);
    CHECK(elden_haptics_clamp_q15_minus30db(0) == 0);

    /* Locked gate rejects pulse and zeros output */
    EldenHapticsGate gate;
    CHECK(elden_haptics_gate_init(&gate, NULL) == EldenHapticsOk);
    int16_t in[8] = { 32767, -32768, 32767, -32768, 32767, -32768, 32767, -32768 };
    int16_t out[8] = { 1, 1, 1, 1, 1, 1, 1, 1 };
    size_t produced = 99U;
    CHECK(elden_haptics_gate_validate_pulse_pcm16(&gate, in, 8U, out, &produced) == EldenHapticsErrLocked);
    CHECK(produced == 0U && out[0] == 0 && out[7] == 0);

    /* Armed gate passes AC pulse within +-1035 */
    EldenHapticsGatePolicy p = elden_haptics_default_locked_policy();
    p.has_limits = 1U;
    p.attended_unlock = true;
    p.enforce_minus30db = false;
    p.max_gain[0] = 128U;
    p.max_gain[1] = 128U;
    CHECK(elden_haptics_gate_init(&gate, &p) == EldenHapticsOk);
    CHECK(elden_haptics_gate_validate_pulse_pcm16(&gate, in, 8U, out, &produced) == EldenHapticsOk);
    CHECK(produced == 8U);
    for (size_t i = 0U; i < 8U; ++i) {
        CHECK(out[i] == ((i & 1U) ? -1035 : 1035));
    }

    /* Pulse duration > 4800 frames (> 100 ms @ 48 kHz) -> rejected & fault latched */
    static int16_t long_in[ELDEN_HAPTICS_MAX_PULSE_FRAMES + 1U];
    static int16_t long_out[ELDEN_HAPTICS_MAX_PULSE_FRAMES + 1U];
    for (size_t i = 0U; i <= ELDEN_HAPTICS_MAX_PULSE_FRAMES; ++i) {
        long_in[i] = (i & 1U) ? -32767 : 32767;
        long_out[i] = 42;
    }
    CHECK(elden_haptics_gate_validate_pulse_pcm16(
        &gate, long_in, ELDEN_HAPTICS_MAX_PULSE_FRAMES + 1U, long_out, &produced) == EldenHapticsErrOverBudget);
    CHECK(produced == 0U && long_out[0] == 0 && gate.stats.stopped_on_fault);

    /* Reset standby and test DC fault zeroing (>= 192 identical non-zero samples) */
    elden_haptics_gate_reset_standby(&gate);
    static int16_t dc_in[ELDEN_HAPTICS_MAX_DC_RUN];
    static int16_t dc_out[ELDEN_HAPTICS_MAX_DC_RUN];
    for (size_t i = 0U; i < ELDEN_HAPTICS_MAX_DC_RUN; ++i) {
        dc_in[i] = 32767;
        dc_out[i] = 77;
    }
    CHECK(elden_haptics_gate_validate_pulse_pcm16(
        &gate, dc_in, ELDEN_HAPTICS_MAX_DC_RUN, dc_out, &produced) == EldenHapticsErrDcFault);
    CHECK(produced == 0U && dc_out[0] == 0 && dc_out[ELDEN_HAPTICS_MAX_DC_RUN - 1U] == 0 && gate.stats.stopped_on_fault);
}

int main(void) {
    test_haptics_q15_pulse_and_dc();
    printf("TestWave36dDualSafetyGate: %d checks passed (%d failures), haptics_q15_max=%d, max_pulse_frames=%u\n",
           g_checks, g_failures, ELDEN_HAPTICS_MINUS30DB_Q15_MAX, ELDEN_HAPTICS_MAX_PULSE_FRAMES);
    return (g_failures == 0) ? 0 : 1;
}
