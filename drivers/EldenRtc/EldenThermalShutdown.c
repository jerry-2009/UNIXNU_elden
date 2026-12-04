/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenThermalShutdown.h"
#include <stddef.h>

bool elden_thermal_temp_is_valid_cc(int32_t temp_cc) {
    return (temp_cc > ELDEN_TEMP_MIN_VALID_CC) && (temp_cc < ELDEN_TEMP_MAX_VALID_CC);
}

int32_t elden_thermal_cltm_delta_from_tp0z_cc(int32_t real_temp_cc, bool *valid) {
    bool ok = elden_thermal_temp_is_valid_cc(real_temp_cc);
    if (valid != NULL) {
        *valid = ok;
    }
    if (!ok) {
        return 0;
    }
    return real_temp_cc - ELDEN_TEMP_TP0Z_REF_CC;
}

void elden_shutdown_trace_init(EldenShutdownTrace *t) {
    if (t == NULL) return;
    t->stage = EldenShutInit;
    t->completed_mask = 0U;
    t->order_violations = 0U;
}

bool elden_shutdown_trace_advance(EldenShutdownTrace *t, EldenShutdownStage next) {
    if (t == NULL) return false;
    if ((uint32_t)next != (uint32_t)t->stage + 1U) {
        t->order_violations++;
        return false;
    }
    t->stage = next;
    t->completed_mask |= (1U << (uint32_t)next);
    return true;
}
