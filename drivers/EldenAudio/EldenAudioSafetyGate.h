/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) Dual AW88461 (i2c9 0x34 Left / 0x37 Right)
 * Pure-Scalar -30 dB Speaker Audio Safety Gate (Wave 36d-Prep).
 *
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func):
 *   - Default hard-locked: audio_out=0, attended_unlock=false -> all PCM zeroed.
 *   - Unbypassable dual-layer -30 dB physical ceiling:
 *       1. PCM sample layer: pure-scalar right-shift >> 5 (-30.103 dB), symmetric
 *          truncation with INT16_MIN (-32768) clamped to magnitude 32767 -> |out| <= 1023
 *          (1023/32767 = 0.03122 <= 0.0316, -30.11 dB).
 *       2. PA digital volume register layer: gain unconditionally clamped to
 *          <= -3000 mB (-30.0 dB), attenuation >= 60 half-dB steps (>= 30.0 dB).
 *   - DC-offset / sustained-rail detector & full-frame zeroing fault latch.
 *   - Single-frame immediate mute kill-switch.
 *   - Zero blind AW88461 I2C/MI2S register writes (hw_pa_ready=false until live init).
 */
#ifndef ELDEN_AUDIO_SAFETY_GATE_H
#define ELDEN_AUDIO_SAFETY_GATE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Compile-time default lock: default silent baseline MUST keep audio_out=0. */
#ifndef ELDEN_AUDIO_DEFAULT_OUT_ENABLED
#define ELDEN_AUDIO_DEFAULT_OUT_ENABLED 0
#endif

/* Hardware topology constants from sm8750-lenovo-elden.dts (&i2c9). */
#define ELDEN_AUDIO_PA_COUNT                2U
#define ELDEN_AUDIO_AW88461_ADDR_LEFT       0x34U
#define ELDEN_AUDIO_AW88461_ADDR_RIGHT      0x37U

/* Unbypassable -30 dB hard ceilings (PCM + PA digital volume register). */
#define ELDEN_AUDIO_PCM_SHIFT_MINUS30DB     5U      /* >> 5 = 1/32 (-30.103 dB) */
#define ELDEN_AUDIO_PCM_MAX_ABS             1023    /* 32767 >> 5 = 1023 (-30.11 dB, <= 1035) */
#define ELDEN_AUDIO_PA_MAX_GAIN_MB          (-3000) /* -30.0 dB in millibels (0 dB = 0 mB) */
#define ELDEN_AUDIO_PA_MIN_GAIN_MB          (-9600) /* -96.0 dB mute floor */
#define ELDEN_AUDIO_PA_MIN_ATTEN_HALF_DB    60U     /* 60 * 0.5 dB = 30.0 dB attenuation */
#define ELDEN_AUDIO_PA_MAX_ATTEN_HALF_DB    192U    /* 192 * 0.5 dB = 96.0 dB mute */

/* DC protection & burst duration defaults (48 kHz). */
#define ELDEN_AUDIO_DEFAULT_MAX_DC_RUN      128U    /* >= 128 identical non-zero samples -> DC fault */
#define ELDEN_AUDIO_DC_MEAN_MIN_FRAMES      32U     /* Frame length threshold for mean-DC check */
#define ELDEN_AUDIO_DC_MEAN_LIMIT_PCM16     16384   /* |mean(in)| >= 50% FS -> DC fault */
#define ELDEN_AUDIO_DEFAULT_MAX_BURST       48000U  /* 1.0 s at 48 kHz max supervised burst */

enum {
    EldenAudioOk           = 0,
    EldenAudioErrBadArg    = -22, /* EINVAL */
    EldenAudioErrLocked    = -1,  /* EPERM: default silent lock or unattended */
    EldenAudioErrDcFault   = -5,  /* EIO: sustained DC / rail fault -> frame zeroed & latched */
    EldenAudioErrMuted     = -13, /* EACCES: kill-switch latched -> frame zeroed */
    EldenAudioErrOverBurst = -11, /* EAGAIN: supervised burst limit reached -> muted */
};

typedef struct {
    uint8_t  audio_out_enabled;     /* Default 0 (silent); must be 1 to arm */
    bool     attended_unlock;       /* Default false; explicit user-present opt-in */
    bool     enforce_minus30db;     /* Forced true unconditionally by init() */
    bool     hw_pa_ready;           /* False until AW88461 I2C/MI2S init is qualified */
    int32_t  requested_pa_gain_mb;  /* Caller-requested gain in mB (clamped <= -3000 mB) */
    int32_t  effective_pa_gain_mb;  /* Actual clamped PA gain in mB (always <= -3000 mB) */
    uint8_t  effective_pa_atten_half_db; /* Hardware 0.5 dB attenuation step (always >= 60) */
    uint32_t max_dc_run_samples;    /* Consecutive identical non-zero sample limit */
    uint32_t max_burst_frames;      /* Max active frames before auto-mute */
} EldenAudioGatePolicy;

typedef struct {
    uint64_t frames_in;
    uint64_t frames_out;
    uint64_t locked_dropped;
    uint64_t min_int16_clamped;
    uint64_t pa_gain_clamped;
    uint64_t dc_fault_trips;
    uint64_t kill_switch_trips;
    uint64_t burst_limit_trips;
    uint16_t peak_in_abs;
    uint16_t peak_out_abs;          /* Mathematically guaranteed <= 1023 (-30.11 dB) */
    bool     dc_fault_latched;
    bool     kill_switch_latched;
} EldenAudioGateStats;

typedef struct {
    EldenAudioGatePolicy policy;
    EldenAudioGateStats  stats;
    int16_t              last_nonzero_sample;
    uint32_t             dc_run_len;
    uint32_t             burst_frames_used;
    bool                 initialized;
} EldenAudioGate;

/* Safe default silent policy: audio_out=0, attended_unlock=false, -30 dB enforced. */
EldenAudioGatePolicy elden_audio_default_locked_policy(void);

/* Initialize gate. Forces enforce_minus30db=true and clamps PA gain <= -3000 mB. */
int elden_audio_gate_init(EldenAudioGate *gate, const EldenAudioGatePolicy *policy);

/* True ONLY when audio_out_enabled==1, attended_unlock==true, and no fault/kill latch. */
bool elden_audio_gate_is_armed(const EldenAudioGate *gate);

/*
 * Unbypassable PA digital volume register clamp:
 *   - Any requested gain > -3000 mB (e.g., 0 dB, +6 dB, INT32_MAX) is clamped to -3000 mB.
 *   - Computes conservative 0.5 dB hardware attenuation register step (>= 60).
 */
int32_t elden_audio_clamp_pa_gain_mb(int32_t requested_mb,
                                     uint8_t *out_atten_half_db,
                                     bool *clamped);

/*
 * Pure-scalar PCM16 -30.1 dB attenuator (>> 5 with symmetric INT16_MIN guard).
 * Mathematically guaranteed: |return| <= 1023 for all int16_t inputs [-32768, +32767].
 */
int16_t elden_audio_attenuate_pcm16_minus30db(int16_t sample, bool *clipped_min);

/*
 * Process a PCM16 frame through the unbypassable -30 dB gate + DC guard + burst cap.
 * If locked, kill-switched, or DC-faulted, zeros entire out_samples buffer.
 */
int elden_audio_gate_process_frame(EldenAudioGate *gate,
                                   const int16_t *in_samples,
                                   size_t count,
                                   int16_t *out_samples,
                                   size_t *out_count);

/* Update PA gain request at runtime (still unconditionally clamped <= -3000 mB). */
int elden_audio_gate_set_pa_gain_mb(EldenAudioGate *gate, int32_t requested_mb);

/* Single-frame immediate mute kill-switch: latches muted and zeros buffer if non-NULL. */
void elden_audio_gate_kill_switch(EldenAudioGate *gate,
                                  int16_t *frame_to_zero,
                                  size_t count);

/* Clear DC/kill-switch/burst latches only when hardware is confirmed muted/standby. */
void elden_audio_gate_reset_faults(EldenAudioGate *gate);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_AUDIO_SAFETY_GATE_H */
