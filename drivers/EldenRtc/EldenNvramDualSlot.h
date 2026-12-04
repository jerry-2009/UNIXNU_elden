/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 33a / Track AG-18a: Y700 Elden Dual-Slot Power-Loss-Safe NVRAM Store
 * (CRC32 + Apple CHRP Adler-32 guard, strictly zero physical PMIC writes).
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#ifndef ELDEN_NVRAM_DUAL_SLOT_H
#define ELDEN_NVRAM_DUAL_SLOT_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ELDEN_NVRAM_MAGIC       0x454E5652U /* 'ENVR' */
#define ELDEN_NVRAM_PAYLOAD_MAX 4096U

typedef struct {
    uint32_t magic;
    uint32_t seq;
    uint32_t payload_len;
    uint32_t crc32;
    uint32_t adler32; /* Apple CHRP NVRAM image checksum guard */
    uint8_t  payload[ELDEN_NVRAM_PAYLOAD_MAX];
} EldenNvramSlot;

typedef struct {
    EldenNvramSlot slots[2];
    uint32_t       active_slot;
    uint32_t       last_seq;
    uint32_t       write_back_pmic; /* Hard-invariant: always 0 */
} EldenNvramDualStore;

uint32_t elden_nvram_crc32(const uint8_t *data, size_t len);
uint32_t elden_nvram_adler32(const uint8_t *data, size_t len);
bool elden_nvram_slot_valid(const EldenNvramSlot *slot);

void elden_nvram_store_init(EldenNvramDualStore *store);
/* Writes to inactive slot with seq+1, CRC32 & Adler-32; returns slot index (0/1) or <0. */
int elden_nvram_store_write(EldenNvramDualStore *store, const uint8_t *payload, uint32_t len);
/* Selects highest-seq valid slot (auto-falls back on half-written/corrupt newer slot). */
int elden_nvram_store_recover(EldenNvramDualStore *store, uint8_t *out_buf, uint32_t cap, uint32_t *out_len);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_NVRAM_DUAL_SLOT_H */
