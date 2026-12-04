/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenDisplay165HzPacing.h"
#include <stddef.h>

uint64_t elden_disp_period_ns_for_hz(uint32_t hz) {
    switch (hz) {
    case 165U: return ELDEN_DISP_PERIOD_NS_165HZ;
    case 144U: return ELDEN_DISP_PERIOD_NS_144HZ;
    case 120U: return ELDEN_DISP_PERIOD_NS_120HZ;
    case 90U:  return ELDEN_DISP_PERIOD_NS_90HZ;
    case 60U:  return ELDEN_DISP_PERIOD_NS_60HZ;
    default:   return 0ULL;
    }
}

uint64_t elden_disp_period_ns_clamped(uint32_t hz) {
    if (hz < ELDEN_DISP_MIN_HZ) hz = ELDEN_DISP_MIN_HZ;
    if (hz > ELDEN_DISP_MAX_HZ) hz = ELDEN_DISP_MAX_HZ;
    uint64_t exact = elden_disp_period_ns_for_hz(hz);
    if (exact != 0ULL) return exact;
    return (1000000000ULL + ((uint64_t)hz >> 1)) / (uint64_t)hz;
}

uint32_t elden_disp_frame_budget_us_for_hz(uint32_t hz) {
    if (hz < ELDEN_DISP_MIN_HZ || hz > ELDEN_DISP_MAX_HZ) return 0U;
    switch (hz) {
    case 165U: return ELDEN_DISP_BUDGET_US_165HZ;
    case 144U: return ELDEN_DISP_BUDGET_US_144HZ;
    case 120U: return ELDEN_DISP_BUDGET_US_120HZ;
    case 90U:  return ELDEN_DISP_BUDGET_US_90HZ;
    case 60U:  return ELDEN_DISP_BUDGET_US_60HZ;
    default:   return (uint32_t)(1000000ULL / (uint64_t)hz);
    }
}

uint32_t elden_disp_phase_budget_ns(uint64_t period_ns) {
    if (period_ns == 0ULL) return 0U;
    if (period_ns < ELDEN_DISP_MIN_PERIOD_NS) period_ns = ELDEN_DISP_MIN_PERIOD_NS;
    if (period_ns > ELDEN_DISP_MAX_PERIOD_NS) period_ns = ELDEN_DISP_MAX_PERIOD_NS;
    return (uint32_t)(period_ns / 4ULL);
}

int elden_disp_pacer_init(EldenDisplayPacer *p, uint32_t refresh_hz, uint64_t initial_vsync_ns) {
    if (p == NULL) return -22;
    uint64_t period = elden_disp_period_ns_for_hz(refresh_hz);
    if (period == 0ULL) return -22;
    p->refresh_hz = refresh_hz;
    p->period_ns = period;
    p->anchor_vsync_ns = initial_vsync_ns;
    p->last_present_ns = initial_vsync_ns;
    p->max_phase_drift_ns = elden_disp_phase_budget_ns(period);
    p->consecutive_late = 0U;
    p->latchup_resets = 0U;
    return 0;
}

int elden_disp_pacer_set_refresh(EldenDisplayPacer *p, uint32_t refresh_hz, uint64_t now_ns) {
    if (p == NULL) return -22;
    uint64_t period = elden_disp_period_ns_for_hz(refresh_hz);
    if (period == 0ULL) return -22;
    p->refresh_hz = refresh_hz;
    p->period_ns = period;
    p->anchor_vsync_ns = now_ns;
    p->max_phase_drift_ns = elden_disp_phase_budget_ns(period);
    p->consecutive_late = 0U;
    return 0;
}

uint64_t elden_disp_pacer_next_deadline(EldenDisplayPacer *p, uint64_t now_ns, uint64_t target_ns) {
    uint64_t req = (target_ns > now_ns) ? target_ns : now_ns;

    /* Re-anchor after long idle (> 4 frames) so accumulated integer drift stays bounded */
    if (now_ns > p->anchor_vsync_ns && now_ns > p->last_present_ns + (p->period_ns * 4ULL)) {
        uint64_t elapsed = now_ns - p->anchor_vsync_ns;
        uint64_t k = elapsed / p->period_ns;
        uint64_t snapped = p->anchor_vsync_ns + k * p->period_ns;
        uint64_t drift = now_ns - snapped;
        if (drift > (uint64_t)p->max_phase_drift_ns) {
            p->anchor_vsync_ns = snapped + p->period_ns;
        }
    }

    /* 2-frame latch-up protection: if 2 consecutive frames miss deadline, snap anchor to now */
    if (target_ns > 0ULL && now_ns > target_ns + p->period_ns) {
        p->consecutive_late++;
        if (p->consecutive_late >= 2U) {
            p->anchor_vsync_ns = now_ns;
            p->consecutive_late = 0U;
            p->latchup_resets++;
        }
    } else {
        p->consecutive_late = 0U;
    }

    uint64_t base = p->anchor_vsync_ns;
    uint64_t deadline = base;
    if (req > base) {
        uint64_t steps = (req - base + p->period_ns - 1ULL) / p->period_ns;
        deadline = base + steps * p->period_ns;
    }
    p->last_present_ns = deadline;
    return deadline;
}

void elden_relbuf_init(EldenRelbufQueue *q) {
    if (q == NULL) return;
    for (uint32_t i = 0U; i < ELDEN_DISP_RELBUF_SLOTS; ++i) {
        q->ring[i].buffer_id = 0ULL;
        q->ring[i].retire_ns = 0ULL;
        q->ring[i].ready = 0U;
    }
    q->head = 0U;
    q->tail = 0U;
}

bool elden_relbuf_push(EldenRelbufQueue *q, uint64_t buffer_id, uint64_t retire_ns) {
    uint32_t h = __atomic_load_n(&q->head, __ATOMIC_RELAXED);
    uint32_t t = __atomic_load_n(&q->tail, __ATOMIC_ACQUIRE);
    if ((h - t) >= ELDEN_DISP_RELBUF_SLOTS) {
        return false;
    }
    EldenRelbufEntry *e = &q->ring[h & (ELDEN_DISP_RELBUF_SLOTS - 1U)];
    e->buffer_id = buffer_id;
    e->retire_ns = retire_ns;
    __atomic_store_n(&e->ready, 1U, __ATOMIC_RELEASE);
    __atomic_store_n(&q->head, h + 1U, __ATOMIC_RELEASE);
    return true;
}

bool elden_relbuf_pop(EldenRelbufQueue *q, uint64_t *out_buffer_id, uint64_t *out_retire_ns) {
    uint32_t t = __atomic_load_n(&q->tail, __ATOMIC_RELAXED);
    uint32_t h = __atomic_load_n(&q->head, __ATOMIC_ACQUIRE);
    if (t == h) {
        return false;
    }
    EldenRelbufEntry *e = &q->ring[t & (ELDEN_DISP_RELBUF_SLOTS - 1U)];
    if (__atomic_load_n(&e->ready, __ATOMIC_ACQUIRE) == 0U) {
        return false;
    }
    *out_buffer_id = e->buffer_id;
    *out_retire_ns = e->retire_ns;
    __atomic_store_n(&e->ready, 0U, __ATOMIC_RELEASE);
    __atomic_store_n(&q->tail, t + 1U, __ATOMIC_RELEASE);
    return true;
}
