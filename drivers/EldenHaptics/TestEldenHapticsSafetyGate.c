/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Host ASan/UBSan unit test suite for Elden Dual AW86937 48 kHz RTP -30 dB Safety Gate.
 */
#include "EldenHapticsSafetyGate.h"
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

static unsigned g_checks = 0U;
#define CHECK(expr) do { ++g_checks; if (!(expr)) { \
    fprintf(stderr, "FAIL at %s:%d: %s\n", __FILE__, __LINE__, #expr); \
    assert(expr); \
} } while (0)

static uint32_t f32_to_bits(float v) {
    uint32_t bits = 0U;
    memcpy(&bits, &v, sizeof(bits));
    return bits;
}

static void test_default_locked_policy(void) {
    EldenHapticsGate gate;
    CHECK(elden_haptics_gate_init(&gate, NULL) == EldenHapticsOk);
    CHECK(gate.policy.has_limits == 0U);
    CHECK(gate.policy.max_gain[0] == 0U && gate.policy.max_gain[1] == 0U);
    CHECK(!gate.policy.attended_unlock);
    CHECK(gate.policy.enforce_minus30db);
    CHECK(!elden_haptics_gate_is_armed(&gate));

    int8_t lr[2] = {99, -99};
    CHECK(elden_haptics_gate_quantize_sample(&gate, f32_to_bits(1.0f), lr) == EldenHapticsErrLocked);
    CHECK(lr[0] == 0 && lr[1] == 0);
    CHECK(gate.stats.locked_dropped == 1U && gate.stats.frames_out == 0U);

    /* Even if attended_unlock=true, has_limits=0 MUST stay locked */
    EldenHapticsGatePolicy p = elden_haptics_default_locked_policy();
    p.attended_unlock = true;
    p.max_gain[0] = 128U;
    p.max_gain[1] = 128U;
    CHECK(elden_haptics_gate_init(&gate, &p) == EldenHapticsOk);
    CHECK(!elden_haptics_gate_is_armed(&gate));
    CHECK(elden_haptics_gate_quantize_sample(&gate, f32_to_bits(1.0f), lr) == EldenHapticsErrLocked);
    CHECK(lr[0] == 0 && lr[1] == 0);

    /* Even if has_limits=1 & max_gain>0, attended_unlock=false MUST stay locked */
    p.has_limits = 1U;
    p.attended_unlock = false;
    CHECK(elden_haptics_gate_init(&gate, &p) == EldenHapticsOk);
    CHECK(!elden_haptics_gate_is_armed(&gate));

    /* Even if has_limits=1 & attended_unlock=true, max_gain=[0,0] MUST stay locked */
    p.attended_unlock = true;
    p.max_gain[0] = 0U;
    p.max_gain[1] = 0U;
    CHECK(elden_haptics_gate_init(&gate, &p) == EldenHapticsOk);
    CHECK(!elden_haptics_gate_is_armed(&gate));

    /* Sum gain over budget MUST refuse arming */
    p.max_gain[0] = 80U;
    p.max_gain[1] = 80U;
    p.max_sum_gain = 128U;
    CHECK(elden_haptics_gate_init(&gate, &p) == EldenHapticsOk);
    CHECK(!elden_haptics_gate_is_armed(&gate));
}

static void test_f32_scalar_decoder(void) {
    bool san = false, clip = false;
    CHECK(elden_haptics_f32bits_to_q15(f32_to_bits(0.0f), &san, &clip) == 0 && !san && !clip);
    CHECK(elden_haptics_f32bits_to_q15(f32_to_bits(-0.0f), &san, &clip) == 0 && !san && !clip);
    CHECK(elden_haptics_f32bits_to_q15(f32_to_bits(1.0f), &san, &clip) == 32767 && !san && !clip);
    CHECK(elden_haptics_f32bits_to_q15(f32_to_bits(-1.0f), &san, &clip) == -32767 && !san && !clip);
    CHECK(elden_haptics_f32bits_to_q15(f32_to_bits(0.5f), &san, &clip) == 16384 && !san && !clip);
    CHECK(elden_haptics_f32bits_to_q15(f32_to_bits(-0.5f), &san, &clip) == -16384 && !san && !clip);
    CHECK(elden_haptics_f32bits_to_q15(f32_to_bits(0.25f), &san, &clip) == 8192 && !san && !clip);

    /* Over-unity clamped */
    CHECK(elden_haptics_f32bits_to_q15(f32_to_bits(2.5f), &san, &clip) == 32767 && !san && clip);
    CHECK(elden_haptics_f32bits_to_q15(f32_to_bits(-100.0f), &san, &clip) == -32767 && !san && clip);

    /* NaN / +Inf / -Inf sanitized to 0 */
    CHECK(elden_haptics_f32bits_to_q15(0x7FC00000U /* qNaN */, &san, &clip) == 0 && san && !clip);
    CHECK(elden_haptics_f32bits_to_q15(0x7F800000U /* +Inf */, &san, &clip) == 0 && san && !clip);
    CHECK(elden_haptics_f32bits_to_q15(0xFF800000U /* -Inf */, &san, &clip) == 0 && san && !clip);

    /* Subnormal -> 0 */
    CHECK(elden_haptics_f32bits_to_q15(0x00000001U, &san, &clip) == 0 && !san && !clip);
}

static void test_minus30db_hard_ceiling_and_phase(void) {
    EldenHapticsGatePolicy p = elden_haptics_default_locked_policy();
    p.has_limits = 1U;
    p.attended_unlock = true;
    p.enforce_minus30db = false; /* Attempting to disable -30 dB MUST be overridden to true! */
    p.max_gain[0] = 128U;
    p.max_gain[1] = 128U;
    p.max_sum_gain = 256U;
    p.max_duty_permille = 1000U;

    EldenHapticsGate gate;
    CHECK(elden_haptics_gate_init(&gate, &p) == EldenHapticsOk);
    CHECK(gate.policy.enforce_minus30db);
    CHECK(elden_haptics_gate_is_armed(&gate));

    /* Sweep full scale -10.0f .. +10.0f: output MUST NEVER exceed +-4 (-30 dB)! */
    int8_t lr[2] = {0, 0};
    for (int i = -200; i <= 200; ++i) {
        float x = (float)i * 0.05f;
        CHECK(elden_haptics_gate_quantize_sample(&gate, f32_to_bits(x), lr) == EldenHapticsOk);
        CHECK(lr[0] >= -ELDEN_HAPTICS_MINUS30DB_MAX_ABS && lr[0] <= ELDEN_HAPTICS_MINUS30DB_MAX_ABS);
        CHECK(lr[1] >= -ELDEN_HAPTICS_MINUS30DB_MAX_ABS && lr[1] <= ELDEN_HAPTICS_MINUS30DB_MAX_ABS);
        CHECK(lr[0] == lr[1]); /* In-phase */
    }
    CHECK(gate.stats.peak_out_abs[0] == ELDEN_HAPTICS_MINUS30DB_MAX_ABS);
    CHECK(gate.stats.peak_out_abs[1] == ELDEN_HAPTICS_MINUS30DB_MAX_ABS);

    /* Anti-phase mode */
    p.phase_mode = EldenHapticsPhaseAntiPhase;
    CHECK(elden_haptics_gate_init(&gate, &p) == EldenHapticsOk);
    CHECK(elden_haptics_gate_quantize_sample(&gate, f32_to_bits(1.0f), lr) == EldenHapticsOk);
    CHECK(lr[0] == 4 && lr[1] == -4);

    /* Single-motor mask (left only) */
    p.phase_mode = EldenHapticsPhaseInPhase;
    p.motor_mask = 0x1U;
    CHECK(elden_haptics_gate_init(&gate, &p) == EldenHapticsOk);
    CHECK(elden_haptics_gate_quantize_sample(&gate, f32_to_bits(1.0f), lr) == EldenHapticsOk);
    CHECK(lr[0] == 4 && lr[1] == 0);
}

static void test_duty_budget_and_underrun_stop(void) {
    EldenHapticsGatePolicy p = elden_haptics_default_locked_policy();
    p.has_limits = 1U;
    p.attended_unlock = true;
    p.max_gain[0] = 128U;
    p.max_gain[1] = 128U;
    p.max_duty_permille = 10U; /* Max 10 active frames per 1000-frame window */

    EldenHapticsGate gate;
    CHECK(elden_haptics_gate_init(&gate, &p) == EldenHapticsOk);

    int8_t lr[2] = {0, 0};
    for (unsigned i = 0U; i < 10U; ++i) {
        CHECK(elden_haptics_gate_quantize_sample(&gate, f32_to_bits(1.0f), lr) == EldenHapticsOk);
        CHECK(lr[0] == 4 && lr[1] == 4);
    }
    /* 11th loud frame trips duty budget -> output forced 0 */
    CHECK(elden_haptics_gate_quantize_sample(&gate, f32_to_bits(1.0f), lr) == EldenHapticsErrOverBudget);
    CHECK(lr[0] == 0 && lr[1] == 0);
    CHECK(gate.stats.budget_trips == 1U);

    /* Chunk processing: 64 frames <= ELDEN_HAPTICS_RTP_MAX_CHUNK */
    p.max_duty_permille = 1000U;
    CHECK(elden_haptics_gate_init(&gate, &p) == EldenHapticsOk);
    uint32_t in_buf[ELDEN_HAPTICS_RTP_MAX_CHUNK];
    for (size_t i = 0U; i < ELDEN_HAPTICS_RTP_MAX_CHUNK; ++i) {
        float s = sinf(2.0f * 3.14159265f * 170.0f * (float)i / (float)ELDEN_HAPTICS_RTP_RATE_HZ);
        in_buf[i] = f32_to_bits(s);
    }
    int8_t out_l[ELDEN_HAPTICS_RTP_MAX_CHUNK];
    int8_t out_r[ELDEN_HAPTICS_RTP_MAX_CHUNK];
    size_t produced = 0U;
    CHECK(elden_haptics_gate_process_chunk(&gate, in_buf, ELDEN_HAPTICS_RTP_MAX_CHUNK,
                                           out_l, out_r, &produced) == EldenHapticsOk);
    CHECK(produced == ELDEN_HAPTICS_RTP_MAX_CHUNK);
    for (size_t i = 0U; i < produced; ++i) {
        CHECK(out_l[i] >= -4 && out_l[i] <= 4);
        CHECK(out_r[i] == out_l[i]);
    }

    /* Underrun (count=0) latches stopped_on_fault -> subsequent calls locked until standby reset */
    CHECK(elden_haptics_gate_process_chunk(&gate, in_buf, 0U, out_l, out_r, &produced) == EldenHapticsErrUnderrun);
    CHECK(produced == 0U && gate.stats.stopped_on_fault && gate.stats.underrun_stops == 1U);
    CHECK(!elden_haptics_gate_is_armed(&gate));
    CHECK(elden_haptics_gate_quantize_sample(&gate, f32_to_bits(1.0f), lr) == EldenHapticsErrLocked);
    CHECK(lr[0] == 0 && lr[1] == 0);

    /* Explicit standby reset clears fault latch */
    elden_haptics_gate_reset_standby(&gate);
    CHECK(elden_haptics_gate_is_armed(&gate));
    CHECK(elden_haptics_gate_quantize_sample(&gate, f32_to_bits(1.0f), lr) == EldenHapticsOk);
    CHECK(lr[0] == 4 && lr[1] == 4);

    /* Oversized chunk (> 64) rejected */
    CHECK(elden_haptics_gate_process_chunk(&gate, in_buf, 65U, out_l, out_r, &produced) == EldenHapticsErrBadArg);
}

int main(void) {
    test_default_locked_policy();
    test_f32_scalar_decoder();
    test_minus30db_hard_ceiling_and_phase();
    test_duty_budget_and_underrun_stop();
    printf("AW86937 48kHz RTP -30dB Safety Gate host tests: %u checks passed (0 failures)\n", g_checks);
    return 0;
}
