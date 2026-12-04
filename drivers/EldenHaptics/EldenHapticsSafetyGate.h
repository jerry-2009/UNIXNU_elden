/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Y700 Elden (TB322FC / SM8750) Dual AW86937 (0x5a / 0x5b) Offline Haptics
 * 48 kHz IEEE-754 Float32 -> int8_t RTP Quantizer & Innermost -30 dB Safety Gate.
 *
 * Pure scalar ARM64 C99/C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func):
 *   - Decodes IEEE-754 binary32 bit patterns (uint32_t) using integer arithmetic only.
 *   - Default hard-locked: ELDEN_HAPTICS_HAS_LIMITS=0, max_gain=[0,0] -> 0 actuation.
 *   - Innermost -30 dB physical ceiling: 10^(-30/20) = 0.0316227766 -> Q15 gain 1036/32768
 *     and hard int8_t clamp [-4, +4] (4/127 = -30.03 dB, never exceeds -30 dB).
 *   - Zero speaker / AW88461 interaction.
 */
#ifndef ELDEN_HAPTICS_SAFETY_GATE_H
#define ELDEN_HAPTICS_SAFETY_GATE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Compile-time default lock (iron law: must remain 0 unless explicitly qualified). */
#ifndef ELDEN_HAPTICS_HAS_LIMITS
#define ELDEN_HAPTICS_HAS_LIMITS 0
#endif

/* AW86937 native 48 kHz RTP constants (EldenHaptics/AwRtp.h:18, 25). */
#define ELDEN_HAPTICS_RTP_RATE_HZ           48000U
#define ELDEN_HAPTICS_AW86937_REG46_48K     0x20U  /* reg46 & 0x60 == 0x20 -> 48 kHz */
#define ELDEN_HAPTICS_RTP_MAX_CHUNK         64U    /* <= 64 samples per elden_aw_rtp_feed() */
#define ELDEN_HAPTICS_MOTOR_COUNT           2U     /* 0: Left 0x5a, 1: Right 0x5b */
#define ELDEN_HAPTICS_ADDR_LEFT             0x5AU
#define ELDEN_HAPTICS_ADDR_RIGHT            0x5BU

/* Innermost -30 dB physical attenuation & hard clamp. */
#define ELDEN_HAPTICS_MINUS30DB_Q15         1036U  /* floor(32768 * 10^(-30/20)) = 1036 (-30.002 dB) */
#define ELDEN_HAPTICS_MINUS30DB_Q15_MAX     1035   /* 1035/32767 = 0.031586 <= 0.0316 (-30.010 dB) */
#define ELDEN_HAPTICS_MINUS30DB_MAX_ABS     4      /* floor(127 * 10^(-30/20)) = 4 (-30.035 dB) */
#define ELDEN_HAPTICS_MAX_GAIN_HW           128U   /* AW86937 hardware gain scale (0x80 = 1.0x) */
#define ELDEN_HAPTICS_DEFAULT_DUTY_PERMILLE 250U   /* <= 25% active duty cap inside window */
#define ELDEN_HAPTICS_MAX_PULSE_FRAMES      4800U  /* <= 100 ms single-pulse cap at 48 kHz */
#define ELDEN_HAPTICS_MAX_DC_RUN            192U   /* <= 4 ms consecutive constant DC guard at 48 kHz */

enum {
    EldenHapticsOk            = 0,
    EldenHapticsErrBadArg     = -22, /* EINVAL */
    EldenHapticsErrLocked     = -1,  /* EPERM: HAS_LIMITS=0, max_gain=[0,0], or unattended */
    EldenHapticsErrUnderrun   = -11, /* EAGAIN: ring underrun -> immediate STOP + standby */
    EldenHapticsErrOverBudget = -13, /* EACCES: duty or dual-motor power budget exceeded */
    EldenHapticsErrDcFault    = -5,  /* EIO: sustained DC or pulse duration violation -> zeroed */
};

typedef enum {
    EldenHapticsPhaseInPhase   = 0, /* Left & Right identical phase */
    EldenHapticsPhaseAntiPhase = 1, /* Right inverted to cancel chassis resonance if calibrated */
} EldenHapticsPhaseMode;

typedef struct {
    uint8_t  has_limits;            /* Must be 1 (runtime mirror of ELDEN_HAPTICS_HAS_LIMITS) */
    uint8_t  max_gain[2];           /* Default {0, 0}; 0 disables that motor */
    bool     attended_unlock;       /* Must be true (explicit user-present unlock) */
    bool     enforce_minus30db;     /* Innermost -30 dB gate; forced true in Phase 1 bring-up */
    uint8_t  motor_mask;            /* Bit 0: Left (0x5a), Bit 1: Right (0x5b) */
    uint16_t max_sum_gain;          /* Dual-motor combined gain ceiling (power budget) */
    uint16_t max_duty_permille;     /* Max active non-zero samples per 1000 frames */
    EldenHapticsPhaseMode phase_mode;
} EldenHapticsGatePolicy;

typedef struct {
    uint64_t frames_in;
    uint64_t frames_out;
    uint64_t loud_frames;
    uint64_t locked_dropped;
    uint64_t nan_inf_sanitized;
    uint64_t clipped_input;
    uint64_t clamped_minus30db;
    uint64_t underrun_stops;
    uint64_t budget_trips;
    uint32_t peak_in_q15;           /* Max |input| in Q15 (0..32768) */
    uint8_t  peak_out_abs[2];       /* Max |int8_t| emitted per motor (<= 4 under -30 dB) */
    bool     stopped_on_fault;
} EldenHapticsGateStats;

typedef struct {
    EldenHapticsGatePolicy policy;
    EldenHapticsGateStats  stats;
    uint32_t window_total;
    uint32_t window_active;
    bool     initialized;
} EldenHapticsGate;

/* Returns the safe default policy: has_limits=0, max_gain={0,0}, attended_unlock=false, -30dB=true. */
EldenHapticsGatePolicy elden_haptics_default_locked_policy(void);

/* Initialize gate with policy. Always succeeds if gate!=NULL; locked policies stay dormant. */
int elden_haptics_gate_init(EldenHapticsGate *gate, const EldenHapticsGatePolicy *policy);

/* Returns true ONLY when has_limits==1, attended_unlock==true, and at least one motor has gain>0. */
bool elden_haptics_gate_is_armed(const EldenHapticsGate *gate);

/*
 * Pure-scalar IEEE-754 binary32 (uint32_t bits) -> signed Q15 [-32768, +32767] decoder.
 * Zero FP/SIMD instructions. NaN/Inf -> 0 (*sanitized=true); |x|>1.0 -> clamped (*clipped=true).
 */
int32_t elden_haptics_f32bits_to_q15(uint32_t f32_bits, bool *sanitized, bool *clipped);

/*
 * Quantize a single 48 kHz Float32 sample (as uint32_t IEEE-754 bits) through the
 * innermost -30 dB physical safety gate into dual-motor int8_t RTP samples {left, right}.
 *
 * If locked or fault-stopped, writes {0, 0} and returns EldenHapticsErrLocked.
 * Under -30 dB gate, |out_lr[m]| is mathematically guaranteed <= 4 (<= -30.03 dB).
 */
int elden_haptics_gate_quantize_sample(EldenHapticsGate *gate,
                                       uint32_t f32_bits,
                                       int8_t out_lr[2]);

/*
 * Quantize a bounded chunk (1..64 frames) of 48 kHz Float32 bit patterns into
 * AW86937-ready int8_t RTP buffers (<= 64 samples, matching elden_aw_rtp_feed()).
 * On underrun (count == 0 or input == NULL), triggers immediate STOP+standby fault latch
 * and zeros output buffers.
 */
int elden_haptics_gate_process_chunk(EldenHapticsGate *gate,
                                     const uint32_t *f32_bits_in,
                                     size_t count,
                                     int8_t out_left[ELDEN_HAPTICS_RTP_MAX_CHUNK],
                                     int8_t out_right[ELDEN_HAPTICS_RTP_MAX_CHUNK],
                                     size_t *out_count);

/* Explicit underrun notification: latches stopped_on_fault so caller executes STOP + standby. */
void elden_haptics_gate_signal_underrun(EldenHapticsGate *gate);

/* Reset fault latch and duty window (only when hardware is confirmed in standby). */
void elden_haptics_gate_reset_standby(EldenHapticsGate *gate);

/*
 * Pure-scalar Q15/PCM16 -30 dB hard clamp: |return| <= 1035 (<= 0.0316 FS, -30.010 dB).
 * INT16_MIN (-32768) is clamped symmetrically to -1035.
 */
int16_t elden_haptics_clamp_q15_minus30db(int16_t pcm16);

/*
 * Validate & -30 dB-clamp a bounded single haptic pulse (count <= ELDEN_HAPTICS_MAX_PULSE_FRAMES):
 *   - Enforces armed state, single-pulse duration ceiling, and DC-run zeroing protection.
 *   - Guarantees |out_pcm16[i]| <= 1035 for all samples; zeros entire buffer on any fault.
 */
int elden_haptics_gate_validate_pulse_pcm16(EldenHapticsGate *gate,
                                            const int16_t *in_pcm16,
                                            size_t count,
                                            int16_t *out_pcm16,
                                            size_t *out_count);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_HAPTICS_SAFETY_GATE_H */
