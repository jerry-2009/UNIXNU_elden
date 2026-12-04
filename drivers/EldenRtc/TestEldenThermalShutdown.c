/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenThermalShutdown.h"
#include <assert.h>
#include <stdio.h>

int main(void) {
    assert(elden_thermal_temp_is_valid_cc(3250));   /* 32.50 C */
    assert(!elden_thermal_temp_is_valid_cc(-4000)); /* Boundary rejected */
    assert(!elden_thermal_temp_is_valid_cc(15000)); /* Boundary rejected */

    bool ok = false;
    assert(elden_thermal_cltm_delta_from_tp0z_cc(5182, &ok) == 0 && ok);
    assert(elden_thermal_cltm_delta_from_tp0z_cc(3250, &ok) == -1932 && ok);
    assert(elden_thermal_cltm_delta_from_tp0z_cc(20000, &ok) == 0 && !ok);

    EldenShutdownTrace st;
    elden_shutdown_trace_init(&st);
    /* Out-of-order UfsIdle before GpuRpcQuiesce MUST be rejected */
    assert(!elden_shutdown_trace_advance(&st, EldenShutUfsIdle) && st.order_violations == 1U);
    assert(elden_shutdown_trace_advance(&st, EldenShutStopDaemons));
    assert(elden_shutdown_trace_advance(&st, EldenShutGpuRpcQuiesce));
    assert(elden_shutdown_trace_advance(&st, EldenShutUfsIdle));
    assert(elden_shutdown_trace_advance(&st, EldenShutUnmountBindfs));
    assert(elden_shutdown_trace_advance(&st, EldenShutRebootFence));
    assert(st.stage == EldenShutRebootFence);

    printf("AG-20 Thermal CLTM & Shutdown Trace host tests: 13 checks passed (0 failures)\n");
    return 0;
}
