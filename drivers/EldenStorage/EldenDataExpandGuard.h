/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Track AG-27 (Wave 32a): Non-GPT-Modifying LUN0 APFS Data Safe Expand LBA Bounds
 * Validator & Unexpected Power-Loss REBOOT_FENCE / Remount Recovery State Machine.
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#ifndef ELDEN_DATA_EXPAND_GUARD_H
#define ELDEN_DATA_EXPAND_GUARD_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_LUN0_SECTOR_BYTES    4096ULL
#define ELDEN_APFS_NX_MAGIC        0x4253584EU /* 'NXSB' */

typedef struct {
    uint64_t primary_gpt_end_lba;    /* Exclusive end of primary GPT (must never overlap) */
    uint64_t android_userdata_start; /* Inclusive */
    uint64_t android_userdata_end;   /* Exclusive */
    uint64_t ipados_part_start;      /* Inclusive LUN0 ipados partition start LBA */
    uint64_t ipados_part_end;        /* Exclusive LUN0 ipados partition end LBA */
    uint64_t backup_gpt_start_lba;   /* Inclusive start of backup GPT */
} EldenLun0Layout;

typedef enum {
    EldenFenceCleanClosed   = 0,
    EldenFenceDirtyOpen     = 1,
    EldenFenceReadOnlyDegr  = 2,
} EldenFenceState;

typedef struct {
    EldenFenceState state;
    uint32_t        epoch;
    bool            cache_flushed;
    bool            half_written_tx;
    uint32_t        dirty_recoveries;
} EldenPowerlossFence;

/* Validates non-GPT-modifying APFS container expand [target_start_lba, target_end_lba). */
bool elden_lun0_expand_bounds_valid(const EldenLun0Layout *lay,
                                    uint64_t target_start_lba,
                                    uint64_t target_end_lba,
                                    uint64_t byte_offset_check,
                                    bool existing_nx_superblock,
                                    bool allow_format);

void elden_fence_init(EldenPowerlossFence *f);
void elden_fence_begin_write_epoch(EldenPowerlossFence *f);
bool elden_fence_commit_and_close(EldenPowerlossFence *f, bool cache_flush_ok);
/* Cold-boot recovery after power-loss: returns true if writable, false if degraded read-only. */
bool elden_fence_cold_boot_recover(EldenPowerlossFence *f, bool journal_replay_ok);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_DATA_EXPAND_GUARD_H */
