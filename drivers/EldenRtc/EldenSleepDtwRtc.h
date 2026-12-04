/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 35a / Track AG-29:
 *   A. Unified setPowerState Suspend/Resume DAG (topological suspend, reverse resume,
 *      cycle detection, charger bypass exit before suspend, resume rollback).
 *   B. NT36536 Double-Tap-to-Wake (DTW) spatio-temporal anti-falsing filter
 *      (40..450 ms, <= 12 mm @ 16 px/mm = 192 px, edge/pocket rejection).
 *   C. Dual-slot CRC32 + Adler-32 RTC Offset/Alarm NVRAM Persistence (write_back_pmic=false).
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#ifndef ELDEN_SLEEP_DTW_RTC_H
#define ELDEN_SLEEP_DTW_RTC_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ---- A. PM DAG ---- */
#define ELDEN_PM_MAX_NODES   16U

typedef struct {
    uint32_t node_count;
    uint16_t deps_mask[ELDEN_PM_MAX_NODES]; /* bit j set => node i depends on node j */
    bool     suspended[ELDEN_PM_MAX_NODES];
    bool     charger_bypass_exited;
    uint32_t suspend_cycles;
    uint32_t resume_cycles;
} EldenPmDepGraph;

void elden_pm_dag_init(EldenPmDepGraph *g, uint32_t node_count);
bool elden_pm_dag_add_dep(EldenPmDepGraph *g, uint32_t child, uint32_t parent);
/* Outputs topological suspend order (children before parents); returns false if cycle detected. */
bool elden_pm_dag_plan_suspend(const EldenPmDepGraph *g, uint32_t out_order[ELDEN_PM_MAX_NODES]);
bool elden_pm_dag_suspend_all(EldenPmDepGraph *g, bool charger_bypass_active);
bool elden_pm_dag_resume_all(EldenPmDepGraph *g, int fail_node_idx);

/* ---- B. NT36536 Double-Tap-to-Wake ---- */
#define ELDEN_DTW_MIN_MS          40ULL
#define ELDEN_DTW_MAX_MS          450ULL
#define ELDEN_DTW_MIN_US          40000ULL
#define ELDEN_DTW_MAX_US          450000ULL
#define ELDEN_DTW_TOUCH_PERIOD_320HZ_US 3125ULL /* 320 Hz touch sampling cadence */
#define ELDEN_DTW_MAX_DIST_PX     192 /* 12 mm * 16 px/mm */
#define ELDEN_DTW_EDGE_GUARD_PX   48

typedef struct {
    bool     enabled;
    bool     has_first;
    int32_t  first_x;
    int32_t  first_y;
    uint64_t first_ms;
    uint32_t wakes;
} EldenDtwFilter;

void elden_dtw_init(EldenDtwFilter *f, bool enabled);
bool elden_dtw_feed_tap(EldenDtwFilter *f, int32_t x, int32_t y, uint64_t now_ms, bool pocket_prox);
bool elden_dtw_feed_tap_us(EldenDtwFilter *f, int32_t x, int32_t y, uint64_t now_us, bool pocket_prox);

/* ---- C. RTC Offset / Alarm Dual-Slot NVRAM Persistence (0 PMIC writes) ---- */
typedef struct {
    uint32_t magic;
    uint32_t seq;
    int64_t  rtc_offset_us;
    uint64_t alarm_utc_sec;
    uint32_t crc32;
    uint32_t adler32;
} EldenRtcNvramSlot;

typedef struct {
    EldenRtcNvramSlot slots[2];
    uint32_t          active_slot;
    uint32_t          last_seq;
    bool              write_back_pmic; /* Always false! */
} EldenRtcNvramPersist;

void elden_rtc_nvram_init(EldenRtcNvramPersist *p);
int elden_rtc_nvram_save(EldenRtcNvramPersist *p, int64_t offset_us, uint64_t alarm_sec);
int elden_rtc_nvram_load(EldenRtcNvramPersist *p, int64_t *out_offset_us, uint64_t *out_alarm_sec);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_SLEEP_DTW_RTC_H */
