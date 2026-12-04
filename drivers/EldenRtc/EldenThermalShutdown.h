/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Track AG-20: Y700 Elden Thermal CLTM Contract Validator & Ordered Shutdown Watchdog Trace.
 * Reference: brunostjohn/ios-on-switch-lmao drivers/SwitchPower/CONTRACT.md & shutdown.c.
 *
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 * Safety redline: NEVER bypasses or fabricates Qualcomm thermal protection. TP0Z (51.82 C)
 * is solely a virtual zero-calibration reference; real SoC/battery readings are reported
 * truthfully within (-40.00 C, +150.00 C).
 */
#ifndef ELDEN_THERMAL_SHUTDOWN_H
#define ELDEN_THERMAL_SHUTDOWN_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Temperatures in centi-Celsius (0.01 C units, pure integer scalar) */
#define ELDEN_TEMP_MIN_VALID_CC   (-4000)  /* -40.00 C */
#define ELDEN_TEMP_MAX_VALID_CC   (15000)  /* +150.00 C */
#define ELDEN_TEMP_TP0Z_REF_CC    (5182)   /* +51.82 C Apple virtual CLTM baseline */

typedef enum {
    EldenShutInit           = 0,
    EldenShutStopDaemons    = 1,
    EldenShutGpuRpcQuiesce  = 2,
    EldenShutUfsIdle        = 3,
    EldenShutUnmountBindfs  = 4,
    EldenShutRebootFence    = 5,
} EldenShutdownStage;

typedef struct {
    EldenShutdownStage stage;
    uint32_t           completed_mask;
    uint32_t           order_violations;
} EldenShutdownTrace;

bool elden_thermal_temp_is_valid_cc(int32_t temp_cc);
int32_t elden_thermal_cltm_delta_from_tp0z_cc(int32_t real_temp_cc, bool *valid);

void elden_shutdown_trace_init(EldenShutdownTrace *t);
/* Enforces strict monotonic shutdown sequence (GpuRpcQuiesce < UfsIdle < RebootFence). */
bool elden_shutdown_trace_advance(EldenShutdownTrace *t, EldenShutdownStage next);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_THERMAL_SHUTDOWN_H */
