/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenNvramDualSlot.h"

uint32_t elden_nvram_crc32(const uint8_t *data, size_t len) {
    uint32_t crc = 0xFFFFFFFFU;
    for (size_t i = 0U; i < len; ++i) {
        crc ^= (uint32_t)data[i];
        for (uint32_t b = 0U; b < 8U; ++b) {
            uint32_t mask = (crc & 1U) ? 0xEDB88320U : 0U;
            crc = (crc >> 1) ^ mask;
        }
    }
    return ~crc;
}

uint32_t elden_nvram_adler32(const uint8_t *data, size_t len) {
    uint32_t a = 1U;
    uint32_t b = 0U;
    for (size_t i = 0U; i < len; ++i) {
        a = (a + (uint32_t)data[i]) % 65521U;
        b = (b + a) % 65521U;
    }
    return (b << 16) | a;
}

bool elden_nvram_slot_valid(const EldenNvramSlot *slot) {
    if (slot == NULL || slot->magic != ELDEN_NVRAM_MAGIC ||
        slot->seq == 0U || slot->payload_len == 0U || slot->payload_len > ELDEN_NVRAM_PAYLOAD_MAX) {
        return false;
    }
    if (elden_nvram_crc32(slot->payload, slot->payload_len) != slot->crc32) {
        return false;
    }
    if (elden_nvram_adler32(slot->payload, slot->payload_len) != slot->adler32) {
        return false;
    }
    return true;
}

void elden_nvram_store_init(EldenNvramDualStore *store) {
    if (store == NULL) return;
    uint8_t *p = (uint8_t *)store;
    for (size_t i = 0U; i < sizeof(*store); ++i) {
        p[i] = 0U;
    }
    store->write_back_pmic = 0U;
}

int elden_nvram_store_write(EldenNvramDualStore *store, const uint8_t *payload, uint32_t len) {
    if (store == NULL || payload == NULL || len == 0U || len > ELDEN_NVRAM_PAYLOAD_MAX) {
        return -22;
    }
    uint32_t target = (store->last_seq == 0U) ? 0U : (store->active_slot ^ 1U);
    EldenNvramSlot *s = &store->slots[target];
    s->magic = 0U; /* Invalidate header during write (power-loss safety) */
    s->seq = store->last_seq + 1U;
    s->payload_len = len;
    for (uint32_t i = 0U; i < len; ++i) {
        s->payload[i] = payload[i];
    }
    s->crc32 = elden_nvram_crc32(s->payload, len);
    s->adler32 = elden_nvram_adler32(s->payload, len);
    s->magic = ELDEN_NVRAM_MAGIC; /* Commit last */

    store->active_slot = target;
    store->last_seq = s->seq;
    store->write_back_pmic = 0U;
    return (int)target;
}

int elden_nvram_store_recover(EldenNvramDualStore *store, uint8_t *out_buf, uint32_t cap, uint32_t *out_len) {
    if (store == NULL || out_buf == NULL || out_len == NULL) {
        return -22;
    }
    bool v0 = elden_nvram_slot_valid(&store->slots[0]);
    bool v1 = elden_nvram_slot_valid(&store->slots[1]);
    if (!v0 && !v1) {
        return -5;
    }
    uint32_t pick = 0U;
    if (v0 && v1) {
        pick = (store->slots[1].seq > store->slots[0].seq) ? 1U : 0U;
    } else {
        pick = v1 ? 1U : 0U;
    }
    const EldenNvramSlot *s = &store->slots[pick];
    if (s->payload_len > cap) {
        return -22;
    }
    for (uint32_t i = 0U; i < s->payload_len; ++i) {
        out_buf[i] = s->payload[i];
    }
    *out_len = s->payload_len;
    store->active_slot = pick;
    store->last_seq = s->seq;
    return (int)pick;
}
