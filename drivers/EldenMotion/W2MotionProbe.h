/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#ifndef ELDEN_MOTION_W2_PROBE_H
#define ELDEN_MOTION_W2_PROBE_H
#ifdef __cplusplus
extern "C" {
#endif
/* Stage 5 Window 2 opt-in motion runtime probe (default-off, requires emo=1).
 * Call elden_motion_w2_prepare() before sheng_adsp_probe() so the sole
 * ShengQrtr IPCRTR router adopts the client-port hooks, then
 * elden_motion_w2_start() once ADSP bring-up begins, and
 * elden_motion_stop_for_reboot() strictly before RTC/UFS shutdown. */
void elden_motion_w2_prepare(void);
void elden_motion_w2_start(void);
int elden_motion_stop_for_reboot(void);
#ifdef __cplusplus
}
#endif
#endif
