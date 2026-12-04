/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenNvramDualSlot.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

int main(void) {
    EldenNvramDualStore store;
    elden_nvram_store_init(&store);
    assert(store.write_back_pmic == 0U);

    uint8_t buf[128];
    uint32_t out_len = 0U;
    assert(elden_nvram_store_recover(&store, buf, sizeof(buf), &out_len) == -5);

    const char *p1 = "erto=1793707239;boot=1";
    const char *p2 = "erto=1793707239;boot=2;tz=HKT";
    int s0 = elden_nvram_store_write(&store, (const uint8_t *)p1, (uint32_t)strlen(p1));
    assert(s0 == 0 && store.last_seq == 1U && store.write_back_pmic == 0U);
    int s1 = elden_nvram_store_write(&store, (const uint8_t *)p2, (uint32_t)strlen(p2));
    assert(s1 == 1 && store.last_seq == 2U);

    int r = elden_nvram_store_recover(&store, buf, sizeof(buf), &out_len);
    assert(r == 1 && out_len == strlen(p2) && memcmp(buf, p2, out_len) == 0);

    /* Corrupt newer slot Adler-32 -> must reject and auto-fallback to intact slot 0 */
    store.slots[1].adler32 ^= 0x00010001U;
    assert(!elden_nvram_slot_valid(&store.slots[1]));
    r = elden_nvram_store_recover(&store, buf, sizeof(buf), &out_len);
    assert(r == 0 && out_len == strlen(p1) && memcmp(buf, p1, out_len) == 0);

    /* Corrupt payload byte (power-loss half-write) -> must reject */
    store.slots[0].payload[0] ^= 0xFFU;
    assert(!elden_nvram_slot_valid(&store.slots[0]));
    assert(elden_nvram_store_recover(&store, buf, sizeof(buf), &out_len) == -5);

    /* Invalid args */
    assert(elden_nvram_store_write(&store, NULL, 10U) == -22);
    assert(elden_nvram_store_write(&store, (const uint8_t *)p1, 0U) == -22);
    assert(elden_nvram_store_write(&store, (const uint8_t *)p1, ELDEN_NVRAM_PAYLOAD_MAX + 1U) == -22);

    printf("TestEldenNvramDualSlot: PASS (dual-slot CRC32+Adler-32 + fallback + 0 PMIC writes)\n");
    return 0;
}
