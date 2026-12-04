/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Track AG-25B (Wave 31): Kernel Pure-Scalar Display Interrupt-Direct Flip,
 * Coalesced Watchdog (165 Hz = 6,060,606 ns, 2-frame latch-up recovery),
 * and Suspend/Resume Degraded Replay FSM.
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#ifndef ELDEN_DISPLAY_FLIP_FSM_H
#define ELDEN_DISPLAY_FLIP_FSM_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_FLIP_165HZ_NS      6060606ULL
#define ELDEN_FLIP_144HZ_NS      6944444ULL
#define ELDEN_FLIP_120HZ_NS      8333333ULL
#define ELDEN_FLIP_90HZ_NS       11111111ULL
#define ELDEN_FLIP_60HZ_NS       16666667ULL
#define ELDEN_FLIP_MIN_PERIOD_NS ELDEN_FLIP_165HZ_NS
#define ELDEN_FLIP_MAX_PERIOD_NS ELDEN_FLIP_60HZ_NS
#define ELDEN_FLIP_WDOG_FRAMES   2U

typedef enum {
    EldenDispAwake     = 0,
    EldenDispSuspended = 1,
} EldenDispPowerState;

typedef struct {
    EldenDispPowerState power;
    uint64_t period_ns;
    uint64_t pending_buf_id;
    uint64_t active_buf_id;
    uint64_t pending_submit_ns;
    uint64_t wdog_deadline_ns;
    bool     wdog_armed;
    uint32_t flips_committed;
    uint32_t wdog_recoveries;
    uint32_t suspend_flushes;
} EldenDisplayFlipFsm;

void elden_disp_flip_init(EldenDisplayFlipFsm *f, uint64_t period_ns);
bool elden_disp_flip_set_period(EldenDisplayFlipFsm *f, uint64_t period_ns);
bool elden_disp_flip_submit(EldenDisplayFlipFsm *f, uint64_t buf_id, uint64_t now_ns);
uint64_t elden_disp_flip_on_vsync_isr(EldenDisplayFlipFsm *f, uint64_t now_ns);
bool elden_disp_flip_watchdog_tick(EldenDisplayFlipFsm *f, uint64_t now_ns);
uint32_t elden_disp_flip_suspend(EldenDisplayFlipFsm *f);
void elden_disp_flip_resume(EldenDisplayFlipFsm *f);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_DISPLAY_FLIP_FSM_H */
