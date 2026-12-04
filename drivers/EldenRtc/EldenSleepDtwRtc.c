/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenSleepDtwRtc.h"

#define ELDEN_RTC_NVRAM_MAGIC 0x5254434EU /* 'RTCN' */

static uint32_t ag29_calc_crc32(const uint8_t *d, size_t n) {
    uint32_t c = 0xFFFFFFFFU;
    for (size_t i = 0U; i < n; ++i) {
        c ^= (uint32_t)d[i];
        for (uint32_t b = 0U; b < 8U; ++b) {
            c = (c >> 1) ^ ((c & 1U) ? 0xEDB88320U : 0U);
        }
    }
    return ~c;
}

static uint32_t ag29_calc_adler32(const uint8_t *d, size_t n) {
    uint32_t a = 1U, b = 0U;
    for (size_t i = 0U; i < n; ++i) {
        a = (a + (uint32_t)d[i]) % 65521U;
        b = (b + a) % 65521U;
    }
    return (b << 16) | a;
}

void elden_pm_dag_init(EldenPmDepGraph *g, uint32_t node_count) {
    if (g == NULL) return;
    uint8_t *p = (uint8_t *)g;
    for (size_t i = 0U; i < sizeof(*g); ++i) p[i] = 0U;
    g->node_count = (node_count <= ELDEN_PM_MAX_NODES) ? node_count : ELDEN_PM_MAX_NODES;
}

bool elden_pm_dag_add_dep(EldenPmDepGraph *g, uint32_t child, uint32_t parent) {
    if (g == NULL || child >= g->node_count || parent >= g->node_count || child == parent) return false;
    g->deps_mask[child] |= (uint16_t)(1U << parent);
    return true;
}

bool elden_pm_dag_plan_suspend(const EldenPmDepGraph *g, uint32_t out_order[ELDEN_PM_MAX_NODES]) {
    if (g == NULL || out_order == NULL) return false;
    uint32_t in_deg[ELDEN_PM_MAX_NODES];
    bool placed[ELDEN_PM_MAX_NODES];
    for (uint32_t i = 0U; i < g->node_count; ++i) {
        in_deg[i] = 0U;
        placed[i] = false;
    }
    /* Suspend children BEFORE parents: parent waits on all children */
    for (uint32_t c = 0U; c < g->node_count; ++c) {
        for (uint32_t p = 0U; p < g->node_count; ++p) {
            if ((g->deps_mask[c] & (1U << p)) != 0U) in_deg[p]++;
        }
    }
    uint32_t out_n = 0U;
    for (uint32_t step = 0U; step < g->node_count; ++step) {
        int pick = -1;
        for (uint32_t i = 0U; i < g->node_count; ++i) {
            if (!placed[i] && in_deg[i] == 0U) { pick = (int)i; break; }
        }
        if (pick < 0) return false; /* Cycle detected! */
        placed[pick] = true;
        out_order[out_n++] = (uint32_t)pick;
        for (uint32_t p = 0U; p < g->node_count; ++p) {
            if ((g->deps_mask[pick] & (1U << p)) != 0U) in_deg[p]--;
        }
    }
    return true;
}

bool elden_pm_dag_suspend_all(EldenPmDepGraph *g, bool charger_bypass_active) {
    if (g == NULL) return false;
    uint32_t order[ELDEN_PM_MAX_NODES];
    if (!elden_pm_dag_plan_suspend(g, order)) return false;
    /* Mandatory pre-suspend gate: exit charger bypass stop-charge before sleeping */
    g->charger_bypass_exited = charger_bypass_active;
    for (uint32_t i = 0U; i < g->node_count; ++i) {
        g->suspended[order[i]] = true;
    }
    g->suspend_cycles++;
    return true;
}

bool elden_pm_dag_resume_all(EldenPmDepGraph *g, int fail_node_idx) {
    if (g == NULL) return false;
    uint32_t order[ELDEN_PM_MAX_NODES];
    if (!elden_pm_dag_plan_suspend(g, order)) return false;
    /* Strict reverse order: parents resume BEFORE children */
    for (int i = (int)g->node_count - 1; i >= 0; --i) {
        uint32_t node = order[i];
        if ((int)node == fail_node_idx) {
            /* Roll back already-resumed nodes back to suspended */
            for (int j = (int)g->node_count - 1; j > i; --j) {
                g->suspended[order[j]] = true;
            }
            return false;
        }
        g->suspended[node] = false;
    }
    g->resume_cycles++;
    return true;
}

void elden_dtw_init(EldenDtwFilter *f, bool enabled) {
    if (f == NULL) return;
    f->enabled = enabled;
    f->has_first = false;
    f->first_x = 0; f->first_y = 0;
    f->first_ms = 0ULL;
    f->wakes = 0U;
}

bool elden_dtw_feed_tap(EldenDtwFilter *f, int32_t x, int32_t y, uint64_t now_ms, bool pocket_prox) {
    if (f == NULL || !f->enabled || pocket_prox) {
        if (f != NULL) f->has_first = false;
        return false;
    }
    /* Edge guard (1904x3040) */
    if (x < ELDEN_DTW_EDGE_GUARD_PX || x >= (1904 - ELDEN_DTW_EDGE_GUARD_PX) ||
        y < ELDEN_DTW_EDGE_GUARD_PX || y >= (3040 - ELDEN_DTW_EDGE_GUARD_PX)) {
        f->has_first = false;
        return false;
    }
    if (!f->has_first) {
        f->has_first = true;
        f->first_x = x; f->first_y = y; f->first_ms = now_ms;
        return false;
    }
    uint64_t dt = (now_ms >= f->first_ms) ? (now_ms - f->first_ms) : 0ULL;
    int64_t dx = (int64_t)x - (int64_t)f->first_x;
    int64_t dy = (int64_t)y - (int64_t)f->first_y;
    int64_t d2 = dx * dx + dy * dy;
    int64_t max_d2 = (int64_t)ELDEN_DTW_MAX_DIST_PX * ELDEN_DTW_MAX_DIST_PX;

    if (dt >= ELDEN_DTW_MIN_MS && dt <= ELDEN_DTW_MAX_MS && d2 <= max_d2) {
        f->has_first = false;
        f->wakes++;
        return true;
    }
    /* Reset anchor to latest tap */
    f->first_x = x; f->first_y = y; f->first_ms = now_ms;
    return false;
}

bool elden_dtw_feed_tap_us(EldenDtwFilter *f, int32_t x, int32_t y, uint64_t now_us, bool pocket_prox) {
    return elden_dtw_feed_tap(f, x, y, now_us / 1000ULL, pocket_prox);
}

void elden_rtc_nvram_init(EldenRtcNvramPersist *p) {
    if (p == NULL) return;
    uint8_t *b = (uint8_t *)p;
    for (size_t i = 0U; i < sizeof(*p); ++i) b[i] = 0U;
    p->write_back_pmic = false; /* Iron law: 0 PMIC writes */
}

static bool ag29_rtc_slot_valid(const EldenRtcNvramSlot *s) {
    if (s->magic != ELDEN_RTC_NVRAM_MAGIC || s->seq == 0U) return false;
    const size_t body_len = offsetof(EldenRtcNvramSlot, crc32);
    return ag29_calc_crc32((const uint8_t *)s, body_len) == s->crc32 &&
           ag29_calc_adler32((const uint8_t *)s, body_len) == s->adler32;
}

int elden_rtc_nvram_save(EldenRtcNvramPersist *p, int64_t offset_us, uint64_t alarm_sec) {
    if (p == NULL) return -22;
    p->write_back_pmic = false;
    uint32_t target = (p->last_seq == 0U) ? 0U : (p->active_slot ^ 1U);
    EldenRtcNvramSlot *s = &p->slots[target];
    s->magic = ELDEN_RTC_NVRAM_MAGIC;
    s->seq = p->last_seq + 1U;
    s->rtc_offset_us = offset_us;
    s->alarm_utc_sec = alarm_sec;
    const size_t body_len = offsetof(EldenRtcNvramSlot, crc32);
    s->crc32 = ag29_calc_crc32((const uint8_t *)s, body_len);
    s->adler32 = ag29_calc_adler32((const uint8_t *)s, body_len);
    p->active_slot = target;
    p->last_seq = s->seq;
    return (int)target;
}

int elden_rtc_nvram_load(EldenRtcNvramPersist *p, int64_t *out_offset_us, uint64_t *out_alarm_sec) {
    if (p == NULL || out_offset_us == NULL || out_alarm_sec == NULL) return -22;
    bool v0 = ag29_rtc_slot_valid(&p->slots[0]);
    bool v1 = ag29_rtc_slot_valid(&p->slots[1]);
    if (!v0 && !v1) return -5;
    uint32_t pick = (v0 && v1) ? ((p->slots[1].seq > p->slots[0].seq) ? 1U : 0U) : (v1 ? 1U : 0U);
    *out_offset_us = p->slots[pick].rtc_offset_us;
    *out_alarm_sec = p->slots[pick].alarm_utc_sec;
    p->active_slot = pick;
    p->last_seq = p->slots[pick].seq;
    return (int)pick;
}
