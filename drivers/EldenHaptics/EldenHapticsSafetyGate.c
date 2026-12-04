/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) Dual AW86937 Offline Haptics Safety Gate.
 * Pure scalar ARM64 C11 (-mgeneral-regs-only): 0 FP/SIMD, 0 __mod_init_func.
 */
#include "EldenHapticsSafetyGate.h"

static void elden_haptics_zero_bytes(void *dst, size_t n) {
    uint8_t *p = (uint8_t *)dst;
    for (size_t i = 0U; i < n; ++i) {
        p[i] = 0U;
    }
}

EldenHapticsGatePolicy elden_haptics_default_locked_policy(void) {
    EldenHapticsGatePolicy p;
    elden_haptics_zero_bytes(&p, sizeof(p));
    p.has_limits = (uint8_t)ELDEN_HAPTICS_HAS_LIMITS; /* 0 by default */
    p.max_gain[0] = 0U;
    p.max_gain[1] = 0U;
    p.attended_unlock = false;
    p.enforce_minus30db = true;
    p.motor_mask = 0x3U;
    p.max_sum_gain = 0U;
    p.max_duty_permille = ELDEN_HAPTICS_DEFAULT_DUTY_PERMILLE;
    p.phase_mode = EldenHapticsPhaseInPhase;
    return p;
}

int elden_haptics_gate_init(EldenHapticsGate *gate, const EldenHapticsGatePolicy *policy) {
    if (gate == NULL) {
        return EldenHapticsErrBadArg;
    }
    elden_haptics_zero_bytes(gate, sizeof(*gate));
    if (policy == NULL) {
        gate->policy = elden_haptics_default_locked_policy();
    } else {
        gate->policy = *policy;
    }
    /* Innermost safety rule: Phase 1 bring-up ALWAYS enforces -30 dB hard ceiling. */
    gate->policy.enforce_minus30db = true;
    if (gate->policy.max_gain[0] > ELDEN_HAPTICS_MAX_GAIN_HW) {
        gate->policy.max_gain[0] = ELDEN_HAPTICS_MAX_GAIN_HW;
    }
    if (gate->policy.max_gain[1] > ELDEN_HAPTICS_MAX_GAIN_HW) {
        gate->policy.max_gain[1] = ELDEN_HAPTICS_MAX_GAIN_HW;
    }
    if (gate->policy.max_duty_permille == 0U || gate->policy.max_duty_permille > 1000U) {
        gate->policy.max_duty_permille = ELDEN_HAPTICS_DEFAULT_DUTY_PERMILLE;
    }
    gate->initialized = true;
    return EldenHapticsOk;
}

bool elden_haptics_gate_is_armed(const EldenHapticsGate *gate) {
    if (gate == NULL || !gate->initialized || gate->stats.stopped_on_fault) {
        return false;
    }
    if (gate->policy.has_limits != 1U || !gate->policy.attended_unlock) {
        return false;
    }
    uint8_t active_mask = gate->policy.motor_mask & 0x3U;
    if (active_mask == 0U) {
        return false;
    }
    uint16_t eff_left = ((active_mask & 1U) != 0U) ? (uint16_t)gate->policy.max_gain[0] : 0U;
    uint16_t eff_right = ((active_mask & 2U) != 0U) ? (uint16_t)gate->policy.max_gain[1] : 0U;
    if (eff_left == 0U && eff_right == 0U) {
        return false;
    }
    if (gate->policy.max_sum_gain > 0U && (eff_left + eff_right) > gate->policy.max_sum_gain) {
        return false;
    }
    return true;
}

/*
 * Pure integer IEEE-754 binary32 -> signed Q15 [-32767, +32767] conversion.
 * Format: [31] sign, [30:23] biased exponent (bias=127), [22:0] mantissa.
 * Value = (-1)^sign * (1 + mantissa / 2^23) * 2^(exp - 127).
 * Scaled by 32767 (0x7FFF) with round-to-nearest.
 */
int32_t elden_haptics_f32bits_to_q15(uint32_t bits, bool *sanitized, bool *clipped) {
    if (sanitized != NULL) *sanitized = false;
    if (clipped != NULL) *clipped = false;

    uint32_t sign = (bits >> 31) & 1U;
    uint32_t exp = (bits >> 23) & 0xFFU;
    uint32_t frac = bits & 0x7FFFFFU;

    /* NaN or Infinity -> sanitize to 0 */
    if (exp == 0xFFU) {
        if (sanitized != NULL) *sanitized = true;
        return 0;
    }

    /* Zero or subnormal (|x| < 2^-126, well below Q15 resolution 2^-15) -> 0 */
    if (exp == 0U) {
        return 0;
    }

    int32_t unbiased = (int32_t)exp - 127;
    /* |x| < 2^-16 rounds to 0 in Q15 */
    if (unbiased < -16) {
        return 0;
    }

    /* |x| >= 1.0 -> clamp to +-32767 */
    if (unbiased >= 0) {
        bool strictly_gt_one = (unbiased > 0) || (frac != 0U);
        if (strictly_gt_one && clipped != NULL) {
            *clipped = true;
        }
        return sign ? -32767 : 32767;
    }

    /* -16 <= unbiased <= -1: significand is 24-bit integer in [2^23, 2^24 - 1] */
    uint64_t sig = (1ULL << 23) | (uint64_t)frac;
    uint32_t rshift = (uint32_t)(23 - unbiased); /* in [24, 39] */
    uint64_t num = sig * 32767ULL;
    uint64_t half = 1ULL << (rshift - 1U);
    uint64_t mag = (num + half) >> rshift;
    if (mag > 32767ULL) {
        mag = 32767ULL;
    }
    return sign ? -(int32_t)mag : (int32_t)mag;
}

static int8_t elden_haptics_scale_q15_minus30db(int32_t q15, uint8_t motor_gain, bool *clamped_flag) {
    if (q15 == 0 || motor_gain == 0U) {
        return 0;
    }
    bool neg = q15 < 0;
    uint32_t abs_q15 = neg ? (uint32_t)(-q15) : (uint32_t)q15;

    /*
     * Innermost -30 dB attenuation:
     *   atten_q15 = round(abs_q15 * 1036 / 32768)
     *   gain_scaled = round(atten_q15 * motor_gain / 128)
     *   int8_mag = round(gain_scaled * 127 / 32767)
     * Combine cleanly in uint64_t without overflow:
     *   num = abs_q15 * 1036 * motor_gain * 127
     *   den = 32768 * 128 * 32767
     */
    uint64_t num = (uint64_t)abs_q15 * (uint64_t)ELDEN_HAPTICS_MINUS30DB_Q15
                 * (uint64_t)motor_gain * 127ULL;
    uint64_t den = 32768ULL * 128ULL * 32767ULL;
    uint64_t mag = (num + (den >> 1)) / den;

    if (mag > (uint64_t)ELDEN_HAPTICS_MINUS30DB_MAX_ABS) {
        mag = (uint64_t)ELDEN_HAPTICS_MINUS30DB_MAX_ABS;
        if (clamped_flag != NULL) {
            *clamped_flag = true;
        }
    }

    int32_t signed_val = neg ? -(int32_t)mag : (int32_t)mag;
    return (int8_t)signed_val;
}

int elden_haptics_gate_quantize_sample(EldenHapticsGate *gate,
                                       uint32_t f32_bits,
                                       int8_t out_lr[2]) {
    if (gate == NULL || !gate->initialized || out_lr == NULL) {
        return EldenHapticsErrBadArg;
    }
    out_lr[0] = 0;
    out_lr[1] = 0;
    gate->stats.frames_in++;

    if (!elden_haptics_gate_is_armed(gate)) {
        gate->stats.locked_dropped++;
        return EldenHapticsErrLocked;
    }

    bool sanitized = false;
    bool clipped = false;
    int32_t q15 = elden_haptics_f32bits_to_q15(f32_bits, &sanitized, &clipped);
    if (sanitized) {
        gate->stats.nan_inf_sanitized++;
    }
    if (clipped) {
        gate->stats.clipped_input++;
    }

    uint32_t abs_q15 = (q15 < 0) ? (uint32_t)(-q15) : (uint32_t)q15;
    if (abs_q15 > gate->stats.peak_in_q15) {
        gate->stats.peak_in_q15 = abs_q15;
    }

    /* Rolling 1000-frame duty window check (48 kHz -> ~20.8 ms window). */
    if (gate->window_total >= 1000U) {
        gate->window_total = 0U;
        gate->window_active = 0U;
    }
    gate->window_total++;

    bool clamped30 = false;
    uint8_t mask = gate->policy.motor_mask & 0x3U;
    int8_t left = ((mask & 1U) != 0U)
        ? elden_haptics_scale_q15_minus30db(q15, gate->policy.max_gain[0], &clamped30)
        : 0;
    int8_t right = ((mask & 2U) != 0U)
        ? elden_haptics_scale_q15_minus30db(q15, gate->policy.max_gain[1], &clamped30)
        : 0;

    if (gate->policy.phase_mode == EldenHapticsPhaseAntiPhase && right != 0) {
        right = (int8_t)(-right);
    }

    if (clamped30) {
        gate->stats.clamped_minus30db++;
    }

    if (left != 0 || right != 0) {
        if (gate->window_active >= gate->policy.max_duty_permille) {
            gate->stats.budget_trips++;
            out_lr[0] = 0;
            out_lr[1] = 0;
            return EldenHapticsErrOverBudget;
        }
        gate->window_active++;
        gate->stats.loud_frames++;
    }

    /* Final redundant innermost hard-clamp guarantee: NEVER > +-4 (-30 dB). */
    if (left > ELDEN_HAPTICS_MINUS30DB_MAX_ABS) left = ELDEN_HAPTICS_MINUS30DB_MAX_ABS;
    if (left < -ELDEN_HAPTICS_MINUS30DB_MAX_ABS) left = -ELDEN_HAPTICS_MINUS30DB_MAX_ABS;
    if (right > ELDEN_HAPTICS_MINUS30DB_MAX_ABS) right = ELDEN_HAPTICS_MINUS30DB_MAX_ABS;
    if (right < -ELDEN_HAPTICS_MINUS30DB_MAX_ABS) right = -ELDEN_HAPTICS_MINUS30DB_MAX_ABS;

    out_lr[0] = left;
    out_lr[1] = right;
    gate->stats.frames_out++;

    uint8_t abs_l = (uint8_t)(left < 0 ? -left : left);
    uint8_t abs_r = (uint8_t)(right < 0 ? -right : right);
    if (abs_l > gate->stats.peak_out_abs[0]) gate->stats.peak_out_abs[0] = abs_l;
    if (abs_r > gate->stats.peak_out_abs[1]) gate->stats.peak_out_abs[1] = abs_r;

    return EldenHapticsOk;
}

void elden_haptics_gate_signal_underrun(EldenHapticsGate *gate) {
    if (gate == NULL || !gate->initialized) {
        return;
    }
    gate->stats.underrun_stops++;
    gate->stats.stopped_on_fault = true;
}

void elden_haptics_gate_reset_standby(EldenHapticsGate *gate) {
    if (gate == NULL || !gate->initialized) {
        return;
    }
    gate->stats.stopped_on_fault = false;
    gate->window_total = 0U;
    gate->window_active = 0U;
}

int elden_haptics_gate_process_chunk(EldenHapticsGate *gate,
                                     const uint32_t *f32_bits_in,
                                     size_t count,
                                     int8_t out_left[ELDEN_HAPTICS_RTP_MAX_CHUNK],
                                     int8_t out_right[ELDEN_HAPTICS_RTP_MAX_CHUNK],
                                     size_t *out_count) {
    if (gate == NULL || !gate->initialized || out_left == NULL || out_right == NULL || out_count == NULL) {
        return EldenHapticsErrBadArg;
    }
    *out_count = 0U;
    elden_haptics_zero_bytes(out_left, ELDEN_HAPTICS_RTP_MAX_CHUNK);
    elden_haptics_zero_bytes(out_right, ELDEN_HAPTICS_RTP_MAX_CHUNK);

    /* Underrun (empty pull) immediately latches STOP + standby safety fault. */
    if (f32_bits_in == NULL || count == 0U) {
        elden_haptics_gate_signal_underrun(gate);
        return EldenHapticsErrUnderrun;
    }
    if (count > ELDEN_HAPTICS_RTP_MAX_CHUNK) {
        return EldenHapticsErrBadArg;
    }

    for (size_t i = 0U; i < count; ++i) {
        int8_t lr[2] = {0, 0};
        int rc = elden_haptics_gate_quantize_sample(gate, f32_bits_in[i], lr);
        if (rc != EldenHapticsOk) {
            /* Zero remaining tail and report exact safety code. */
            *out_count = i;
            return rc;
        }
        out_left[i] = lr[0];
        out_right[i] = lr[1];
    }

    *out_count = count;
    return EldenHapticsOk;
}

int16_t elden_haptics_clamp_q15_minus30db(int16_t pcm16) {
    if (pcm16 == 0) {
        return 0;
    }
    bool neg = (pcm16 < 0);
    uint32_t mag = (pcm16 == (int16_t)-32768)
        ? 32767U
        : (uint32_t)(neg ? -(int32_t)pcm16 : (int32_t)pcm16);
    uint64_t scaled = ((uint64_t)mag * (uint64_t)ELDEN_HAPTICS_MINUS30DB_Q15_MAX) / 32767ULL;
    if (scaled > (uint64_t)ELDEN_HAPTICS_MINUS30DB_Q15_MAX) {
        scaled = (uint64_t)ELDEN_HAPTICS_MINUS30DB_Q15_MAX;
    }
    return neg ? (int16_t)(-(int32_t)scaled) : (int16_t)scaled;
}

int elden_haptics_gate_validate_pulse_pcm16(EldenHapticsGate *gate,
                                            const int16_t *in_pcm16,
                                            size_t count,
                                            int16_t *out_pcm16,
                                            size_t *out_count) {
    if (gate == NULL || !gate->initialized || in_pcm16 == NULL ||
        out_pcm16 == NULL || out_count == NULL || count == 0U) {
        if (out_pcm16 != NULL && count > 0U) {
            elden_haptics_zero_bytes(out_pcm16, count * sizeof(int16_t));
        }
        if (out_count != NULL) {
            *out_count = 0U;
        }
        return EldenHapticsErrBadArg;
    }
    *out_count = 0U;
    elden_haptics_zero_bytes(out_pcm16, count * sizeof(int16_t));

    if (!elden_haptics_gate_is_armed(gate)) {
        gate->stats.locked_dropped += (uint64_t)count;
        return EldenHapticsErrLocked;
    }
    if (count > ELDEN_HAPTICS_MAX_PULSE_FRAMES) {
        gate->stats.budget_trips++;
        gate->stats.stopped_on_fault = true;
        return EldenHapticsErrOverBudget;
    }

    int16_t prev_nz = 0;
    uint32_t dc_run = 0U;
    for (size_t i = 0U; i < count; ++i) {
        int16_t s = in_pcm16[i];
        if (s != 0 && s == prev_nz) {
            dc_run++;
        } else if (s != 0) {
            prev_nz = s;
            dc_run = 1U;
        } else {
            prev_nz = 0;
            dc_run = 0U;
        }
        if (dc_run >= ELDEN_HAPTICS_MAX_DC_RUN) {
            gate->stats.stopped_on_fault = true;
            elden_haptics_zero_bytes(out_pcm16, count * sizeof(int16_t));
            *out_count = 0U;
            return EldenHapticsErrDcFault;
        }
        int16_t y = elden_haptics_clamp_q15_minus30db(s);
        if (y > ELDEN_HAPTICS_MINUS30DB_Q15_MAX) y = ELDEN_HAPTICS_MINUS30DB_Q15_MAX;
        if (y < -ELDEN_HAPTICS_MINUS30DB_Q15_MAX) y = -ELDEN_HAPTICS_MINUS30DB_Q15_MAX;
        out_pcm16[i] = y;
    }

    *out_count = count;
    return EldenHapticsOk;
}
