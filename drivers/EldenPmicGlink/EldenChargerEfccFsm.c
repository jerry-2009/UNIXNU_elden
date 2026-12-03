/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenChargerEfccFsm.h"
#include <stddef.h>

void elden_chg_fsm_init(EldenChargerEfccFsm *f, bool efcc_enabled, uint8_t stop_pct, uint8_t resume_pct) {
    if (f == NULL) return;
    f->efcc_enabled    = efcc_enabled;
    f->glink_up        = false;
    f->wls_online      = false;
    f->long_usb_online = false;
    f->bypass_active   = false;
    f->sticky_inhibit  = false;
    f->hyst_stopped    = false;
    f->soc_stop_pct    = (stop_pct > 10U && stop_pct <= 100U) ? stop_pct : 60U;
    f->soc_resume_pct  = (resume_pct < f->soc_stop_pct) ? resume_pct : (uint8_t)(f->soc_stop_pct - 5U);
    f->current_fcc_ua  = ELDEN_CHG_RESTORE_MAX_UA;
    f->writes_count    = 0U;
    f->restores_count  = 0U;
    f->refused_count   = 0U;
}

bool elden_chg_fcc_step_valid(uint32_t ua) {
    return ua == ELDEN_CHG_BYPASS_0_UA || ua == ELDEN_CHG_BYPASS_50MA_UA ||
           ua == ELDEN_CHG_BYPASS_100MA_UA || ua == ELDEN_CHG_RESTORE_MAX_UA;
}

EldenChgAction elden_chg_fsm_step(EldenChargerEfccFsm *f, const EldenChargerEvent *ev, uint32_t *out_ua) {
    if (out_ua != NULL) *out_ua = ELDEN_CHG_RESTORE_MAX_UA;
    if (f == NULL || ev == NULL) return EldenChgActionRefused;

    f->glink_up        = ev->glink_up;
    f->wls_online      = ev->wls_online;
    f->long_usb_online = ev->long_usb_online;

    /* Rule 1: efcc=0 is 100% read-only under ALL events (writes_count == 0 forever) */
    if (!f->efcc_enabled) {
        return EldenChgActionNone;
    }

    /* Rule 5: Dual-port anti-spoof redline (reject any 900 mA / i_sdp bypass attempt) */
    if (ev->request_spoof_900ma) {
        f->refused_count++;
        return EldenChgActionRefused;
    }

    /* Rule 3: Fault / disconnect / overtemp / timeout forces 13 A restore + clears sticky inhibit */
    bool fault = !ev->glink_up || !ev->wls_online || ev->cmd_timeout || (ev->temp_mc >= ELDEN_CHG_TEMP_LIMIT_MC);
    if (fault) {
        if (f->bypass_active || f->sticky_inhibit || f->current_fcc_ua != ELDEN_CHG_RESTORE_MAX_UA) {
            f->bypass_active  = false;
            f->sticky_inhibit = false;
            f->hyst_stopped   = false;
            f->current_fcc_ua = ELDEN_CHG_RESTORE_MAX_UA;
            f->writes_count++;
            f->restores_count++;
            if (out_ua != NULL) *out_ua = ELDEN_CHG_RESTORE_MAX_UA;
            return EldenChgActionRestore13A;
        }
        return EldenChgActionNone;
    }

    /* Rule 4: Hysteresis stop/resume charging */
    if (!f->hyst_stopped && ev->soc_pct >= f->soc_stop_pct) {
        f->hyst_stopped = true;
    } else if (f->hyst_stopped && ev->soc_pct <= f->soc_resume_pct) {
        f->hyst_stopped = false;
    }

    uint32_t target_ua = f->hyst_stopped ? ELDEN_CHG_BYPASS_0_UA : ev->requested_fcc_ua;
    if (!elden_chg_fcc_step_valid(target_ua)) {
        f->refused_count++;
        return EldenChgActionRefused;
    }

    if (target_ua == f->current_fcc_ua) {
        return EldenChgActionNone;
    }

    f->current_fcc_ua = target_ua;
    f->bypass_active  = (target_ua != ELDEN_CHG_RESTORE_MAX_UA);
    f->sticky_inhibit = (target_ua == ELDEN_CHG_BYPASS_0_UA);
    f->writes_count++;
    if (out_ua != NULL) *out_ua = target_ua;
    return (target_ua == ELDEN_CHG_RESTORE_MAX_UA) ? EldenChgActionRestore13A : EldenChgActionWriteProp10;
}
