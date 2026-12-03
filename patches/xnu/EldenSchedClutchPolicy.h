/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Track AG-12 (Wave 30b): Y700 Elden (SM8750 8-core Oryon / xnu-10063.141.1)
 * sched_clutch Boot DF Starvation Cap & 16-bit ASID / Local TLB Flush Policy.
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#ifndef ELDEN_SCHED_CLUTCH_POLICY_H
#define ELDEN_SCHED_CLUTCH_POLICY_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_HAS_16BIT_ASID                1U
#define ELDEN_SM8750_CPU_COUNT              8U
#define ELDEN_CLUTCH_CRITICAL_FLOOR_FG      12U
#define ELDEN_CLUTCH_CRITICAL_FLOOR_IN      10U
#define ELDEN_CLUTCH_CRITICAL_FLOOR_DF      8U

typedef enum {
    EldenBucketFG = 0,
    EldenBucketIN = 1,
    EldenBucketDF = 2,
    EldenBucketUT = 3,
    EldenBucketBG = 4,
} EldenClutchBucket;

/*
 * Caps pending ageout bucket_load to 2 * pset_cpu_count (per-pset, multi-cluster safe),
 * preventing boot concurrency storms from stretching Default(DF) ageout past 123 ms.
 */
static inline uint32_t elden_sched_clutch_capped_load(uint32_t raw_load, uint32_t pset_cpu_count) {
    uint32_t cpus = (pset_cpu_count > 0U) ? pset_cpu_count : 1U;
    uint32_t cap = cpus * 2U;
    return (raw_load > cap) ? cap : raw_load;
}

static inline uint32_t elden_sched_clutch_apply_critical_floor(EldenClutchBucket bucket,
                                                               bool tg_critical,
                                                               uint32_t score) {
    if (!tg_critical) {
        return score;
    }
    uint32_t floor_val = 0U;
    if (bucket == EldenBucketFG) floor_val = ELDEN_CLUTCH_CRITICAL_FLOOR_FG;
    else if (bucket == EldenBucketIN) floor_val = ELDEN_CLUTCH_CRITICAL_FLOOR_IN;
    else if (bucket == EldenBucketDF) floor_val = ELDEN_CLUTCH_CRITICAL_FLOOR_DF;
    return (score < floor_val) ? floor_val : score;
}

static inline bool elden_idle_resume_use_local_tlb_flush(bool has_16bit_asid) {
    return has_16bit_asid;
}

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_SCHED_CLUTCH_POLICY_H */
