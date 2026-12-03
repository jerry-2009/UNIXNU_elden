/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Track AG-24 (Wave 30a): Cross-SKU (12GB/16GB) ARM SMMU-500 sCR0 Key-Bit Mask
 * Validator. Replaces hardcoded cr0 == 0x00230406u in DmaRoute.c and Select.c.
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#ifndef ELDEN_SMMU_CR0_MASK_H
#define ELDEN_SMMU_CR0_MASK_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ARM SMMU-500 sCR0 key architectural bits (0x00230406u baseline):
 *   bit 0:  CLIENTPD (MUST be 0 = translation active)
 *   bit 1:  GFIE     (Global Fault Interrupt Enable, MUST be 1)
 *   bit 2:  GFRE     (Global Fault Report Enable, MUST be 1)
 *   bit 10: USFCFG   (Unidentified Stream Fault Config, MUST be 1)
 *   bit 16: SMCFCFG  (Stream Match Conflict Fault Config, MUST be 1)
 *   bit 17: GCFGFIE  (Global Config Fault IRQ Enable, MUST be 1)
 *   bit 21: VMIDPNE  (allowed to vary across 12GB/16GB SKU firmware)
 */
#define ELDEN_SMMU_CR0_MUST_BE_ONE   ((1U << 1) | (1U << 2) | (1U << 10) | (1U << 16) | (1U << 17))
#define ELDEN_SMMU_CR0_MUST_BE_ZERO  (1U << 0)

static inline bool elden_smmu_cr0_valid(uint32_t cr0) {
    return (cr0 != 0xFFFFFFFFU) &&
           ((cr0 & ELDEN_SMMU_CR0_MUST_BE_ONE) == ELDEN_SMMU_CR0_MUST_BE_ONE) &&
           ((cr0 & ELDEN_SMMU_CR0_MUST_BE_ZERO) == 0U);
}

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_SMMU_CR0_MASK_H */
