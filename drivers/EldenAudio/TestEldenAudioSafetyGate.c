/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Host unit tests for Wave 36d-Prep EldenAudioSafetyGate (-30 dB dual-layer ceiling).
 * Proves INT16_MAX (32767), INT16_MIN (-32768), full-scale DC, illegal 0 dB / +6 dB
 * PA gain requests, and kill-switch can NEVER exceed -30 dB.
 */
#include "EldenAudioSafetyGate.h"

#include <stdio.h>
#include <stdlib.h>

static int g_checks = 0;
static int g_failures = 0;

#define CHECK(cond) do { \
    g_checks++; \
    if (!(cond)) { \
        g_failures++; \
        fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
    } \
} while (0)

static void test_default_locked_silent(void) {
    EldenAudioGate gate;
    CHECK(elden_audio_gate_init(&gate, NULL) == EldenAudioOk);
    CHECK(gate.policy.audio_out_enabled == 0U);
    CHECK(!gate.policy.attended_unlock);
    CHECK(gate.policy.enforce_minus30db);
    CHECK(!gate.policy.hw_pa_ready);
    CHECK(gate.policy.effective_pa_gain_mb == -3000);
    CHECK(gate.policy.effective_pa_atten_half_db == 60U);
    CHECK(!elden_audio_gate_is_armed(&gate));

    int16_t in[4] = { 32767, -32768, 16000, -16000 };
    int16_t out[4] = { 99, 99, 99, 99 };
    size_t produced = 99U;
    CHECK(elden_audio_gate_process_frame(&gate, in, 4U, out, &produced) == EldenAudioErrLocked);
    CHECK(produced == 0U);
    for (size_t i = 0U; i < 4U; ++i) {
        CHECK(out[i] == 0);
    }
    CHECK(gate.stats.locked_dropped == 4ULL);
    CHECK(gate.stats.frames_out == 0ULL);
}

static void test_exhaustive_pcm16_sweep(void) {
    int16_t max_pos = 0;
    int16_t min_neg = 0;
    bool saw_min_clip = false;
    for (int32_t v = -32768; v <= 32767; ++v) {
        bool cm = false;
        int16_t y = elden_audio_attenuate_pcm16_minus30db((int16_t)v, &cm);
        if (v == -32768) {
            CHECK(cm == true);
            CHECK(y == -1023);
            saw_min_clip = true;
        } else {
            CHECK(cm == false);
        }
        if (v == 32767) {
            CHECK(y == 1023);
        }
        CHECK(y >= -1023 && y <= 1023);
        if (y > max_pos) max_pos = y;
        if (y < min_neg) min_neg = y;
    }
    CHECK(saw_min_clip);
    CHECK(max_pos == 1023);
    CHECK(min_neg == -1023);
}

static void test_pa_gain_unbypassable_clamp(void) {
    EldenAudioGatePolicy p = elden_audio_default_locked_policy();
    p.audio_out_enabled = 1U;
    p.attended_unlock = true;
    p.enforce_minus30db = false;      /* Attempt bypass -> MUST be forced true */
    p.requested_pa_gain_mb = 600;     /* +6.0 dB illegal request */

    EldenAudioGate gate;
    CHECK(elden_audio_gate_init(&gate, &p) == EldenAudioOk);
    CHECK(gate.policy.enforce_minus30db == true);
    CHECK(gate.policy.effective_pa_gain_mb == -3000);
    CHECK(gate.policy.effective_pa_atten_half_db == 60U);
    CHECK(gate.stats.pa_gain_clamped == 1ULL);

    /* Runtime illegal requests: 0 dB, +6 dB, INT32_MAX */
    CHECK(elden_audio_gate_set_pa_gain_mb(&gate, 0) == EldenAudioOk);
    CHECK(gate.policy.effective_pa_gain_mb == -3000);
    CHECK(gate.policy.effective_pa_atten_half_db == 60U);

    CHECK(elden_audio_gate_set_pa_gain_mb(&gate, 600) == EldenAudioOk);
    CHECK(gate.policy.effective_pa_gain_mb == -3000);
    CHECK(gate.policy.effective_pa_atten_half_db == 60U);

    CHECK(elden_audio_gate_set_pa_gain_mb(&gate, 2147483647) == EldenAudioOk);
    CHECK(gate.policy.effective_pa_gain_mb == -3000);
    CHECK(gate.policy.effective_pa_atten_half_db == 60U);

    /* Valid quieter request: -42.0 dB (-4200 mB) -> 84 half-dB steps */
    CHECK(elden_audio_gate_set_pa_gain_mb(&gate, -4200) == EldenAudioOk);
    CHECK(gate.policy.effective_pa_gain_mb == -4200);
    CHECK(gate.policy.effective_pa_atten_half_db == 84U);

    /* Below floor: -120.0 dB -> clamped to -96.0 dB (192 half-dB steps) */
    CHECK(elden_audio_gate_set_pa_gain_mb(&gate, -12000) == EldenAudioOk);
    CHECK(gate.policy.effective_pa_gain_mb == -9600);
    CHECK(gate.policy.effective_pa_atten_half_db == 192U);
}

static void test_armed_ac_signal_and_dc_guard_and_kill_switch(void) {
    EldenAudioGatePolicy p = elden_audio_default_locked_policy();
    p.audio_out_enabled = 1U;
    p.attended_unlock = true;
    p.enforce_minus30db = false;
    p.requested_pa_gain_mb = 0; /* 0 dB attempt -> clamped to -30 dB */
    p.max_dc_run_samples = 16U;

    EldenAudioGate gate;
    CHECK(elden_audio_gate_init(&gate, &p) == EldenAudioOk);
    CHECK(elden_audio_gate_is_armed(&gate));

    /* Full-scale alternating AC wave (INT16_MAX / INT16_MIN) -> strictly +-1023 */
    int16_t ac_in[64];
    int16_t ac_out[64];
    for (size_t i = 0U; i < 64U; ++i) {
        ac_in[i] = (i & 1U) ? (int16_t)-32768 : (int16_t)32767;
    }
    size_t produced = 0U;
    CHECK(elden_audio_gate_process_frame(&gate, ac_in, 64U, ac_out, &produced) == EldenAudioOk);
    CHECK(produced == 64U);
    for (size_t i = 0U; i < 64U; ++i) {
        CHECK(ac_out[i] == ((i & 1U) ? -1023 : 1023));
    }
    CHECK(gate.stats.peak_out_abs == 1023U);
    CHECK(gate.stats.min_int16_clamped == 32ULL);

    /* Full-scale DC attack (all +32767) -> MUST trip DC fault & zero entire frame */
    int16_t dc_in[32];
    int16_t dc_out[32];
    for (size_t i = 0U; i < 32U; ++i) {
        dc_in[i] = 32767;
        dc_out[i] = 555;
    }
    CHECK(elden_audio_gate_process_frame(&gate, dc_in, 32U, dc_out, &produced) == EldenAudioErrDcFault);
    CHECK(produced == 0U);
    CHECK(gate.stats.dc_fault_latched == true);
    CHECK(!elden_audio_gate_is_armed(&gate));
    for (size_t i = 0U; i < 32U; ++i) {
        CHECK(dc_out[i] == 0);
    }

    /* Reset after standby, then test single-frame kill-switch */
    elden_audio_gate_reset_faults(&gate);
    CHECK(elden_audio_gate_is_armed(&gate));
    elden_audio_gate_kill_switch(&gate, ac_out, 64U);
    CHECK(gate.stats.kill_switch_latched == true);
    CHECK(!elden_audio_gate_is_armed(&gate));
    for (size_t i = 0U; i < 64U; ++i) {
        CHECK(ac_out[i] == 0);
    }
    CHECK(elden_audio_gate_process_frame(&gate, ac_in, 64U, ac_out, &produced) == EldenAudioErrMuted);
    CHECK(produced == 0U);
}

int main(void) {
    test_default_locked_silent();
    test_exhaustive_pcm16_sweep();
    test_pa_gain_unbypassable_clamp();
    test_armed_ac_signal_and_dc_guard_and_kill_switch();
    printf("TestEldenAudioSafetyGate: %d checks passed (%d failures), pcm_max_abs=%d, pa_max_gain_mb=%d\n",
           g_checks, g_failures, ELDEN_AUDIO_PCM_MAX_ABS, ELDEN_AUDIO_PA_MAX_GAIN_MB);
    return (g_failures == 0) ? 0 : 1;
}
