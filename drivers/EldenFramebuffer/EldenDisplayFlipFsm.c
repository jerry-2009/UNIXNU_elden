/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenDisplayFlipFsm.h"
#include <stddef.h>

static uint64_t elden_flip_clamp_period(uint64_t period_ns) {
    if (period_ns == 0ULL) return ELDEN_FLIP_165HZ_NS;
    if (period_ns < ELDEN_FLIP_MIN_PERIOD_NS) return ELDEN_FLIP_MIN_PERIOD_NS;
    if (period_ns > ELDEN_FLIP_MAX_PERIOD_NS) return ELDEN_FLIP_MAX_PERIOD_NS;
    return period_ns;
}

void elden_disp_flip_init(EldenDisplayFlipFsm *f, uint64_t period_ns) {
    if (f == NULL) return;
    f->power = EldenDispAwake;
    f->period_ns = elden_flip_clamp_period(period_ns);
    f->pending_buf_id = 0ULL;
    f->active_buf_id = 0ULL;
    f->pending_submit_ns = 0ULL;
    f->wdog_deadline_ns = 0ULL;
    f->wdog_armed = false;
    f->flips_committed = 0U;
    f->wdog_recoveries = 0U;
    f->suspend_flushes = 0U;
}

bool elden_disp_flip_set_period(EldenDisplayFlipFsm *f, uint64_t period_ns) {
    if (f == NULL || period_ns == 0ULL) return false;
    f->period_ns = elden_flip_clamp_period(period_ns);
    if (f->wdog_armed) {
        f->wdog_deadline_ns = f->pending_submit_ns + f->period_ns * ELDEN_FLIP_WDOG_FRAMES;
    }
    return true;
}

bool elden_disp_flip_submit(EldenDisplayFlipFsm *f, uint64_t buf_id, uint64_t now_ns) {
    if (f == NULL || buf_id == 0ULL || f->power != EldenDispAwake) return false;
    f->pending_buf_id = buf_id;
    f->pending_submit_ns = now_ns;
    /* Coalesced watchdog: only arm if not already armed (avoids per-frame timer churn) */
    if (!f->wdog_armed) {
        f->wdog_armed = true;
        f->wdog_deadline_ns = now_ns + f->period_ns * ELDEN_FLIP_WDOG_FRAMES;
    }
    return true;
}

uint64_t elden_disp_flip_on_vsync_isr(EldenDisplayFlipFsm *f, uint64_t now_ns) {
    (void)now_ns;
    if (f == NULL || f->power != EldenDispAwake || f->pending_buf_id == 0ULL) return 0ULL;
    uint64_t committed = f->pending_buf_id;
    f->active_buf_id = committed;
    f->pending_buf_id = 0ULL;
    f->wdog_armed = false;
    f->flips_committed++;
    return committed;
}

bool elden_disp_flip_watchdog_tick(EldenDisplayFlipFsm *f, uint64_t now_ns) {
    if (f == NULL || !f->wdog_armed || now_ns < f->wdog_deadline_ns) return false;
    /* Latch-up recovery: force-retire stalled pending slot */
    f->pending_buf_id = 0ULL;
    f->wdog_armed = false;
    f->wdog_recoveries++;
    return true;
}

uint32_t elden_disp_flip_suspend(EldenDisplayFlipFsm *f) {
    if (f == NULL) return 0U;
    uint32_t flushed = (f->pending_buf_id != 0ULL) ? 1U : 0U;
    f->pending_buf_id = 0ULL;
    f->wdog_armed = false;
    f->power = EldenDispSuspended;
    f->suspend_flushes += flushed;
    return flushed;
}

void elden_disp_flip_resume(EldenDisplayFlipFsm *f) {
    if (f == NULL) return;
    f->pending_buf_id = 0ULL;
    f->wdog_armed = false;
    f->power = EldenDispAwake;
}
