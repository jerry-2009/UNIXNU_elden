/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) Dual AW88461 Pure-Scalar -30 dB Speaker Safety Gate.
 * Compiled with -mgeneral-regs-only: 0 FP/SIMD, 0 __DATA,__mod_init_func.
 */
#include "EldenAudioSafetyGate.h"

static void elden_audio_zero_bytes(void *dst, size_t n) {
    uint8_t *p = (uint8_t *)dst;
    for (size_t i = 0U; i < n; ++i) {
        p[i] = 0U;
    }
}

static void elden_audio_zero_pcm16(int16_t *dst, size_t count) {
    if (dst == NULL) {
        return;
    }
    for (size_t i = 0U; i < count; ++i) {
        dst[i] = 0;
    }
}

int32_t elden_audio_clamp_pa_gain_mb(int32_t requested_mb,
                                     uint8_t *out_atten_half_db,
                                     bool *clamped) {
    bool did_clamp = false;
    int32_t eff = requested_mb;
    if (eff > ELDEN_AUDIO_PA_MAX_GAIN_MB) {
        eff = ELDEN_AUDIO_PA_MAX_GAIN_MB;
        did_clamp = true;
    }
    if (eff < ELDEN_AUDIO_PA_MIN_GAIN_MB) {
        eff = ELDEN_AUDIO_PA_MIN_GAIN_MB;
        did_clamp = true;
    }
    if (clamped != NULL) {
        *clamped = did_clamp;
    }
    if (out_atten_half_db != NULL) {
        /* eff is in [-9600, -3000] mB -> positive attenuation mag in [3000, 9600] mB.
         * Round UP to conservative 0.5 dB (50 mB) hardware attenuation steps. */
        uint32_t atten_mb = (uint32_t)(-eff);
        uint32_t half_db = (atten_mb + 49U) / 50U;
        if (half_db < ELDEN_AUDIO_PA_MIN_ATTEN_HALF_DB) {
            half_db = ELDEN_AUDIO_PA_MIN_ATTEN_HALF_DB;
        }
        if (half_db > ELDEN_AUDIO_PA_MAX_ATTEN_HALF_DB) {
            half_db = ELDEN_AUDIO_PA_MAX_ATTEN_HALF_DB;
        }
        *out_atten_half_db = (uint8_t)half_db;
    }
    return eff;
}

int16_t elden_audio_attenuate_pcm16_minus30db(int16_t sample, bool *clipped_min) {
    if (clipped_min != NULL) {
        *clipped_min = false;
    }
    if (sample == 0) {
        return 0;
    }
    bool neg = (sample < 0);
    uint32_t mag;
    if (sample == (int16_t)-32768) {
        mag = 32767U;
        if (clipped_min != NULL) {
            *clipped_min = true;
        }
    } else if (neg) {
        mag = (uint32_t)(-(int32_t)sample);
    } else {
        mag = (uint32_t)sample;
    }

    uint32_t atten = mag >> ELDEN_AUDIO_PCM_SHIFT_MINUS30DB;
    if (atten > (uint32_t)ELDEN_AUDIO_PCM_MAX_ABS) {
        atten = (uint32_t)ELDEN_AUDIO_PCM_MAX_ABS;
    }
    return neg ? (int16_t)(-(int32_t)atten) : (int16_t)atten;
}

EldenAudioGatePolicy elden_audio_default_locked_policy(void) {
    EldenAudioGatePolicy p;
    elden_audio_zero_bytes(&p, sizeof(p));
    p.audio_out_enabled = (uint8_t)ELDEN_AUDIO_DEFAULT_OUT_ENABLED; /* 0 */
    p.attended_unlock = false;
    p.enforce_minus30db = true;
    p.hw_pa_ready = false;
    p.requested_pa_gain_mb = ELDEN_AUDIO_PA_MAX_GAIN_MB;
    p.effective_pa_gain_mb = ELDEN_AUDIO_PA_MAX_GAIN_MB;
    p.effective_pa_atten_half_db = (uint8_t)ELDEN_AUDIO_PA_MIN_ATTEN_HALF_DB;
    p.max_dc_run_samples = ELDEN_AUDIO_DEFAULT_MAX_DC_RUN;
    p.max_burst_frames = ELDEN_AUDIO_DEFAULT_MAX_BURST;
    return p;
}

int elden_audio_gate_init(EldenAudioGate *gate, const EldenAudioGatePolicy *policy) {
    if (gate == NULL) {
        return EldenAudioErrBadArg;
    }
    elden_audio_zero_bytes(gate, sizeof(*gate));
    if (policy == NULL) {
        gate->policy = elden_audio_default_locked_policy();
    } else {
        gate->policy = *policy;
    }
    /* Innermost iron law: -30 dB hard ceiling is UNBYPASSABLE. */
    gate->policy.enforce_minus30db = true;
    bool clamped = false;
    gate->policy.effective_pa_gain_mb = elden_audio_clamp_pa_gain_mb(
        gate->policy.requested_pa_gain_mb,
        &gate->policy.effective_pa_atten_half_db,
        &clamped
    );
    if (clamped) {
        gate->stats.pa_gain_clamped++;
    }
    if (gate->policy.max_dc_run_samples == 0U) {
        gate->policy.max_dc_run_samples = ELDEN_AUDIO_DEFAULT_MAX_DC_RUN;
    }
    if (gate->policy.max_burst_frames == 0U) {
        gate->policy.max_burst_frames = ELDEN_AUDIO_DEFAULT_MAX_BURST;
    }
    gate->initialized = true;
    return EldenAudioOk;
}

bool elden_audio_gate_is_armed(const EldenAudioGate *gate) {
    if (gate == NULL || !gate->initialized) {
        return false;
    }
    if (gate->stats.dc_fault_latched || gate->stats.kill_switch_latched) {
        return false;
    }
    if (gate->policy.audio_out_enabled != 1U || !gate->policy.attended_unlock) {
        return false;
    }
    return true;
}

int elden_audio_gate_set_pa_gain_mb(EldenAudioGate *gate, int32_t requested_mb) {
    if (gate == NULL || !gate->initialized) {
        return EldenAudioErrBadArg;
    }
    gate->policy.requested_pa_gain_mb = requested_mb;
    bool clamped = false;
    gate->policy.effective_pa_gain_mb = elden_audio_clamp_pa_gain_mb(
        requested_mb,
        &gate->policy.effective_pa_atten_half_db,
        &clamped
    );
    if (clamped) {
        gate->stats.pa_gain_clamped++;
    }
    return EldenAudioOk;
}

void elden_audio_gate_kill_switch(EldenAudioGate *gate,
                                  int16_t *frame_to_zero,
                                  size_t count) {
    elden_audio_zero_pcm16(frame_to_zero, count);
    if (gate == NULL || !gate->initialized) {
        return;
    }
    gate->stats.kill_switch_latched = true;
    gate->stats.kill_switch_trips++;
    gate->dc_run_len = 0U;
    gate->last_nonzero_sample = 0;
}

void elden_audio_gate_reset_faults(EldenAudioGate *gate) {
    if (gate == NULL || !gate->initialized) {
        return;
    }
    gate->stats.dc_fault_latched = false;
    gate->stats.kill_switch_latched = false;
    gate->dc_run_len = 0U;
    gate->last_nonzero_sample = 0;
    gate->burst_frames_used = 0U;
}

int elden_audio_gate_process_frame(EldenAudioGate *gate,
                                   const int16_t *in_samples,
                                   size_t count,
                                   int16_t *out_samples,
                                   size_t *out_count) {
    if (gate == NULL || !gate->initialized || in_samples == NULL ||
        out_samples == NULL || out_count == NULL || count == 0U) {
        if (out_samples != NULL && count > 0U) {
            elden_audio_zero_pcm16(out_samples, count);
        }
        if (out_count != NULL) {
            *out_count = 0U;
        }
        return EldenAudioErrBadArg;
    }

    *out_count = 0U;
    elden_audio_zero_pcm16(out_samples, count);
    gate->stats.frames_in += (uint64_t)count;

    if (gate->stats.kill_switch_latched) {
        gate->stats.locked_dropped += (uint64_t)count;
        return EldenAudioErrMuted;
    }
    if (gate->stats.dc_fault_latched) {
        gate->stats.locked_dropped += (uint64_t)count;
        return EldenAudioErrDcFault;
    }
    if (!elden_audio_gate_is_armed(gate)) {
        gate->stats.locked_dropped += (uint64_t)count;
        return EldenAudioErrLocked;
    }

    int64_t sum = 0;
    for (size_t i = 0U; i < count; ++i) {
        int16_t s = in_samples[i];
        sum += (int64_t)s;

        uint16_t abs_in = (s == (int16_t)-32768) ? 32768U
                        : (uint16_t)(s < 0 ? -(int32_t)s : (int32_t)s);
        if (abs_in > gate->stats.peak_in_abs) {
            gate->stats.peak_in_abs = abs_in;
        }

        /* Consecutive identical non-zero DC run detector */
        if (s != 0 && s == gate->last_nonzero_sample) {
            gate->dc_run_len++;
        } else if (s != 0) {
            gate->last_nonzero_sample = s;
            gate->dc_run_len = 1U;
        } else {
            gate->last_nonzero_sample = 0;
            gate->dc_run_len = 0U;
        }

        if (gate->dc_run_len >= gate->policy.max_dc_run_samples) {
            gate->stats.dc_fault_latched = true;
            gate->stats.dc_fault_trips++;
            elden_audio_zero_pcm16(out_samples, count);
            *out_count = 0U;
            return EldenAudioErrDcFault;
        }

        /* Supervised burst frame limit */
        if (s != 0) {
            if (gate->burst_frames_used >= gate->policy.max_burst_frames) {
                gate->stats.burst_limit_trips++;
                elden_audio_zero_pcm16(out_samples, count);
                *out_count = 0U;
                return EldenAudioErrOverBurst;
            }
            gate->burst_frames_used++;
        }

        bool clipped_min = false;
        int16_t y = elden_audio_attenuate_pcm16_minus30db(s, &clipped_min);
        if (clipped_min) {
            gate->stats.min_int16_clamped++;
        }

        /* Redundant innermost hard clamp: NEVER > +-1023 (-30.11 dB). */
        if (y > ELDEN_AUDIO_PCM_MAX_ABS) y = ELDEN_AUDIO_PCM_MAX_ABS;
        if (y < -ELDEN_AUDIO_PCM_MAX_ABS) y = -ELDEN_AUDIO_PCM_MAX_ABS;
        out_samples[i] = y;
    }

    /* Frame mean-DC offset protection for blocks >= 32 samples */
    if (count >= ELDEN_AUDIO_DC_MEAN_MIN_FRAMES) {
        int64_t abs_sum = (sum < 0) ? -sum : sum;
        int64_t mean_abs = abs_sum / (int64_t)count;
        if (mean_abs >= (int64_t)ELDEN_AUDIO_DC_MEAN_LIMIT_PCM16) {
            gate->stats.dc_fault_latched = true;
            gate->stats.dc_fault_trips++;
            elden_audio_zero_pcm16(out_samples, count);
            *out_count = 0U;
            return EldenAudioErrDcFault;
        }
    }

    for (size_t i = 0U; i < count; ++i) {
        int16_t y = out_samples[i];
        uint16_t abs_y = (uint16_t)(y < 0 ? -(int32_t)y : (int32_t)y);
        if (abs_y > gate->stats.peak_out_abs) {
            gate->stats.peak_out_abs = abs_y;
        }
    }

    gate->stats.frames_out += (uint64_t)count;
    *out_count = count;
    return EldenAudioOk;
}
