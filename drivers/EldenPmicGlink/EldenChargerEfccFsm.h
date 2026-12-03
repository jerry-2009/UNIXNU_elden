/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Track AG-22 (Wave 28e): Unified LinkSource + PdHighIclSource Charger efcc=1 Gate FSM.
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 *
 * Hard safety invariants:
 *   1. efcc=0 (default): 100% read-only (SET=0 / writes=0 under ALL events).
 *   2. True bypass (0x31 prop=10) allowed ONLY when efcc==1 && wls_online && temp_mc < 42000 && glink_up,
 *      stepping strictly through {0, 50000, 100000, 13000000} uA.
 *   3. Any fault (GLINK down, timeout, temp >= 42000 mC, short-edge unplug) forces immediate
 *      write-back of 13000000 uA + StepChgJeit restore + sticky state clear.
 *   4. Hysteresis stop/resume charging (40-60% and 80% bands) without oscillation.
 *   5. Dual-port concurrent anti-spoof: rejects any attempt to spoof 900 mA or bypass i_sdp=500 mA.
 */
#ifndef ELDEN_CHARGER_EFCC_FSM_H
#define ELDEN_CHARGER_EFCC_FSM_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_CHG_TEMP_LIMIT_MC      42000   /* 42.0 C */
#define ELDEN_CHG_BYPASS_0_UA        0U
#define ELDEN_CHG_BYPASS_50MA_UA     50000U
#define ELDEN_CHG_BYPASS_100MA_UA    100000U
#define ELDEN_CHG_RESTORE_MAX_UA     13000000U /* 13 A: restores StepChgJeit ownership */

typedef enum {
    EldenChgActionNone          = 0,
    EldenChgActionWriteProp10   = 1,
    EldenChgActionRestore13A    = 2,
    EldenChgActionRefused       = 3,
} EldenChgAction;

typedef struct {
    bool     efcc_enabled;
    bool     glink_up;
    bool     wls_online;       /* Short-edge PD online */
    bool     long_usb_online;  /* Long-edge host USB online */
    bool     bypass_active;
    bool     sticky_inhibit;
    bool     hyst_stopped;
    uint8_t  soc_stop_pct;     /* e.g. 60 or 80 */
    uint8_t  soc_resume_pct;   /* e.g. 55 or 75 */
    uint32_t current_fcc_ua;
    uint32_t writes_count;
    uint32_t restores_count;
    uint32_t refused_count;
} EldenChargerEfccFsm;

typedef struct {
    bool     glink_up;
    bool     wls_online;
    bool     long_usb_online;
    bool     cmd_timeout;
    bool     request_spoof_900ma;
    int32_t  temp_mc;
    uint8_t  soc_pct;
    uint32_t requested_fcc_ua; /* 0, 50000, 100000, or 13000000 */
} EldenChargerEvent;

void elden_chg_fsm_init(EldenChargerEfccFsm *f, bool efcc_enabled, uint8_t stop_pct, uint8_t resume_pct);
bool elden_chg_fcc_step_valid(uint32_t ua);
EldenChgAction elden_chg_fsm_step(EldenChargerEfccFsm *f, const EldenChargerEvent *ev, uint32_t *out_ua);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_CHARGER_EFCC_FSM_H */
