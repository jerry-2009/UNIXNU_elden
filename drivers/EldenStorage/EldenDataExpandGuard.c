/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Track AG-27 (Wave 32a): Pure-scalar ARM64 LUN0 APFS Data expand LBA/container
 * bounds guard and unexpected power-loss REBOOT_FENCE recovery state machine.
 * Zero disk writes, zero GPT modification, zero Android userdata access.
 */
#include "EldenDataExpandGuard.h"
#include <stddef.h>

static bool elden_lba_ranges_overlap(uint64_t a0, uint64_t a1, uint64_t b0, uint64_t b1) {
    return a0 < b1 && b0 < a1;
}

bool elden_lun0_expand_bounds_valid(const EldenLun0Layout *lay,
                                    uint64_t target_start_lba,
                                    uint64_t target_end_lba,
                                    uint64_t byte_offset_check,
                                    bool existing_nx_superblock,
                                    bool allow_format) {
    if (lay == NULL || target_end_lba <= target_start_lba) return false;
    /* Must be 4 KiB sector aligned */
    if ((byte_offset_check & (ELDEN_LUN0_SECTOR_BYTES - 1ULL)) != 0ULL) return false;
    /* Must stay strictly inside ipados partition (never modify GPT!) */
    if (target_start_lba < lay->ipados_part_start || target_end_lba > lay->ipados_part_end) return false;
    /* Hard isolation from primary GPT, backup GPT, and Android userdata */
    if (target_start_lba < lay->primary_gpt_end_lba || target_end_lba > lay->backup_gpt_start_lba) return false;
    if (elden_lba_ranges_overlap(target_start_lba, target_end_lba,
                                 lay->android_userdata_start, lay->android_userdata_end)) {
        return false;
    }
    /* Never blindly format over existing APFS NXSB user data! */
    if (existing_nx_superblock && allow_format) return false;
    return true;
}

void elden_fence_init(EldenPowerlossFence *f) {
    if (f == NULL) return;
    f->state = EldenFenceCleanClosed;
    f->epoch = 0U;
    f->cache_flushed = true;
    f->half_written_tx = false;
    f->dirty_recoveries = 0U;
}

void elden_fence_begin_write_epoch(EldenPowerlossFence *f) {
    if (f == NULL) return;
    f->state = EldenFenceDirtyOpen;
    f->epoch++;
    f->cache_flushed = false;
    f->half_written_tx = true;
}

bool elden_fence_commit_and_close(EldenPowerlossFence *f, bool cache_flush_ok) {
    if (f == NULL || !cache_flush_ok) return false;
    f->cache_flushed = true;
    f->half_written_tx = false;
    f->state = EldenFenceCleanClosed;
    return true;
}

bool elden_fence_cold_boot_recover(EldenPowerlossFence *f, bool journal_replay_ok) {
    if (f == NULL) return false;
    if (f->state == EldenFenceCleanClosed && !f->half_written_tx) {
        return true;
    }
    f->dirty_recoveries++;
    if (journal_replay_ok) {
        f->half_written_tx = false;
        f->state = EldenFenceCleanClosed;
        return true;
    }
    /* Failed replay -> degrade safely to read-only (never corrupt APFS container!) */
    f->state = EldenFenceReadOnlyDegr;
    return false;
}
