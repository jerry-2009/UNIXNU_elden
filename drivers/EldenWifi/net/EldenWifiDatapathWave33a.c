/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenWifiDatapathWave33a.h"

/* ---- AG-15 ---- */
void elden_wlan_fp_init(EldenWlanFastpath *fp, uint32_t tx_ring_limit) {
    if (fp == NULL) return;
    fp->link_up = 0U;
    fp->wake_pending = 0U;
    fp->tx_inflight = 0U;
    fp->tx_ring_limit = (tx_ring_limit > 0U) ? tx_ring_limit : 64U;
    fp->direct_wakes = 0ULL;
    fp->coalesced_wakes = 0ULL;
    fp->passthrough_packets = 0ULL;
    fp->gate_bypassed = 0ULL;
}

void elden_wlan_fp_set_link(EldenWlanFastpath *fp, bool up) {
    if (fp == NULL) return;
    __atomic_store_n(&fp->link_up, up ? 1U : 0U, __ATOMIC_RELEASE);
}

bool elden_wlan_fp_request_ifnet_start(EldenWlanFastpath *fp) {
    if (fp == NULL || __atomic_load_n(&fp->link_up, __ATOMIC_ACQUIRE) == 0U) {
        return false;
    }
    uint32_t expected = 0U;
    if (__atomic_compare_exchange_n(&fp->wake_pending, &expected, 1U, false,
                                    __ATOMIC_ACQ_REL, __ATOMIC_RELAXED)) {
        __atomic_fetch_add(&fp->direct_wakes, 1ULL, __ATOMIC_RELAXED);
        return true;
    }
    __atomic_fetch_add(&fp->coalesced_wakes, 1ULL, __ATOMIC_RELAXED);
    return false;
}

void elden_wlan_fp_complete_ifnet_start(EldenWlanFastpath *fp) {
    if (fp == NULL) return;
    __atomic_store_n(&fp->wake_pending, 0U, __ATOMIC_RELEASE);
}

bool elden_wlan_fp_try_tx_passthrough(EldenWlanFastpath *fp, bool holding_netgate) {
    if (fp == NULL || holding_netgate || __atomic_load_n(&fp->link_up, __ATOMIC_ACQUIRE) == 0U) {
        return false;
    }
    uint32_t cur = __atomic_load_n(&fp->tx_inflight, __ATOMIC_ACQUIRE);
    while (cur < fp->tx_ring_limit) {
        if (__atomic_compare_exchange_n(&fp->tx_inflight, &cur, cur + 1U, false,
                                        __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
            __atomic_fetch_add(&fp->passthrough_packets, 1ULL, __ATOMIC_RELAXED);
            __atomic_fetch_add(&fp->gate_bypassed, 1ULL, __ATOMIC_RELAXED);
            return true;
        }
    }
    return false;
}

void elden_wlan_fp_on_tx_done(EldenWlanFastpath *fp, uint32_t completed_count) {
    if (fp == NULL || completed_count == 0U) return;
    uint32_t cur = __atomic_load_n(&fp->tx_inflight, __ATOMIC_ACQUIRE);
    for (;;) {
        uint32_t next = (cur > completed_count) ? (cur - completed_count) : 0U;
        if (__atomic_compare_exchange_n(&fp->tx_inflight, &cur, next, false,
                                        __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
            return;
        }
    }
}

/* ---- AG-16 ---- */
void elden_wifi_rx_init(EldenWifiSpscRxRing *r) {
    if (r == NULL) return;
    uint8_t *p = (uint8_t *)r;
    for (size_t i = 0U; i < sizeof(*r); ++i) p[i] = 0U;
}

bool elden_wifi_rx_push(EldenWifiSpscRxRing *r, const EldenWifiRxDesc *desc) {
    if (r == NULL || desc == NULL || desc->mbuf_id == 0ULL) return false;
    uint32_t h = __atomic_load_n(&r->head, __ATOMIC_RELAXED);
    uint32_t t = __atomic_load_n(&r->tail, __ATOMIC_ACQUIRE);
    if ((h - t) >= ELDEN_WIFI_RX_RING_SIZE) {
        r->dropped_full++;
        return false;
    }
    r->ring[h & (ELDEN_WIFI_RX_RING_SIZE - 1U)] = *desc;
    __atomic_store_n(&r->head, h + 1U, __ATOMIC_RELEASE);
    r->pushed++;
    return true;
}

uint32_t elden_wifi_rx_flush_batch(EldenWifiSpscRxRing *r, EldenWifiRxDesc *out, uint32_t max_batch) {
    if (r == NULL || out == NULL || max_batch == 0U) return 0U;
    uint32_t limit = (max_batch > ELDEN_WIFI_RX_FLUSH_BATCH) ? ELDEN_WIFI_RX_FLUSH_BATCH : max_batch;
    uint32_t t = __atomic_load_n(&r->tail, __ATOMIC_RELAXED);
    uint32_t h = __atomic_load_n(&r->head, __ATOMIC_ACQUIRE);
    uint32_t avail = h - t;
    uint32_t count = (avail < limit) ? avail : limit;
    for (uint32_t i = 0U; i < count; ++i) {
        out[i] = r->ring[(t + i) & (ELDEN_WIFI_RX_RING_SIZE - 1U)];
    }
    __atomic_store_n(&r->tail, t + count, __ATOMIC_RELEASE);
    r->popped += count;
    return count;
}

void elden_wifi_tx_init(EldenWifiTxQueue *q) {
    if (q == NULL) return;
    uint8_t *p = (uint8_t *)q;
    for (size_t i = 0U; i < sizeof(*q); ++i) p[i] = 0U;
}

bool elden_wifi_tx_enqueue(EldenWifiTxQueue *q, uint64_t mbuf_id, uint32_t byte_len) {
    if (q == NULL || mbuf_id == 0ULL) return false;
    if (q->tx_held || (q->head - q->tail) >= ELDEN_WIFI_TX_RING_SIZE) {
        q->backpressure_drops++;
        return false;
    }
    q->ring[q->head & (ELDEN_WIFI_TX_RING_SIZE - 1U)].mbuf_id = mbuf_id;
    q->ring[q->head & (ELDEN_WIFI_TX_RING_SIZE - 1U)].byte_len = byte_len;
    q->head++;
    q->enqueued++;
    return true;
}

uint32_t elden_wifi_tx_dispatch_batch(EldenWifiTxQueue *q, EldenWifiTxDesc *out, uint32_t max_batch) {
    if (q == NULL || out == NULL || max_batch == 0U || q->tx_held) return 0U;
    uint32_t avail = q->head - q->tail;
    uint32_t count = (avail < max_batch) ? avail : max_batch;
    for (uint32_t i = 0U; i < count; ++i) {
        out[i] = q->ring[(q->tail + i) & (ELDEN_WIFI_TX_RING_SIZE - 1U)];
    }
    q->tail += count;
    q->dispatched += count;
    return count;
}

uint32_t elden_wifi_tx_hold_and_purge(EldenWifiTxQueue *q) {
    if (q == NULL) return 0U;
    q->tx_held = true;
    uint32_t purged = q->head - q->tail;
    q->tail = q->head;
    q->purged_on_down += purged;
    return purged;
}

void elden_wifi_tx_resume(EldenWifiTxQueue *q) {
    if (q != NULL) q->tx_held = false;
}

uint32_t elden_wifi_coex_tx_duty_pct(EldenCoexMode mode, bool bt_audio_active) {
    if (mode == EldenCoexBtScoUrgent) return 30U;
    if (mode == EldenCoexBtAcl && bt_audio_active) return 60U;
    if (mode == EldenCoexBtAcl) return 80U;
    return 100U;
}

/* ---- AG-28 ---- */
void elden_btcoex_arb_init(EldenWifiBtcoexArb *a, uint64_t now_us) {
    if (a == NULL) return;
    a->handshake_active     = false;
    a->tx_held              = false;
    a->ble_scan_duty_pct    = 100U;
    a->inflight_tx          = 0U;
    a->last_wbm_reclaim_us  = now_us;
    a->eapol_completed      = 0U;
    a->wbm_stall_recoveries = 0U;
    a->drained_on_stall     = 0U;
}

bool elden_btcoex_arb_submit_tx(EldenWifiBtcoexArb *a, EldenWifiPktClass cls, uint64_t now_us) {
    if (a == NULL || a->tx_held) return false;
    if (cls == EldenWifiPktEapol || cls == EldenWifiPktDhcp) {
        a->handshake_active  = true;
        a->ble_scan_duty_pct = 10U;
    }
    if (a->inflight_tx == 0U) {
        a->last_wbm_reclaim_us = now_us;
    }
    a->inflight_tx++;
    return true;
}

void elden_btcoex_arb_on_wbm_reclaim(EldenWifiBtcoexArb *a, uint32_t count, bool eapol_done, uint64_t now_us) {
    if (a == NULL) return;
    a->inflight_tx = (count >= a->inflight_tx) ? 0U : (a->inflight_tx - count);
    a->last_wbm_reclaim_us = now_us;
    if (eapol_done) {
        a->eapol_completed++;
        a->handshake_active  = false;
        a->ble_scan_duty_pct = 100U;
    }
}

bool elden_btcoex_arb_check_wbm_stall(EldenWifiBtcoexArb *a, uint64_t now_us) {
    if (a == NULL || a->inflight_tx == 0U) return false;
    if (now_us < a->last_wbm_reclaim_us + ELDEN_WBM_STALL_TIMEOUT_US) {
        return false;
    }
    a->drained_on_stall += a->inflight_tx;
    a->inflight_tx = 0U;
    a->tx_held = false;
    a->handshake_active = false;
    a->ble_scan_duty_pct = 100U;
    a->wbm_stall_recoveries++;
    a->last_wbm_reclaim_us = now_us;
    return true;
}

EldenWifiPktClass elden_wifi_classify_eth_frame(const uint8_t *eth, size_t len) {
    if (eth == NULL || len < 14U) return EldenWifiPktNormalData;
    uint16_t ethertype = (uint16_t)(((uint16_t)eth[12] << 8) | eth[13]);
    if (ethertype == 0x888EU) {
        return EldenWifiPktEapol;
    }
    if (ethertype == 0x0800U && len >= 42U) {
        const uint8_t *ip = eth + 14U;
        uint32_t ihl = (uint32_t)(ip[0] & 0x0FU) * 4U;
        if ((ip[0] >> 4) == 4U && ihl >= 20U && len >= 14U + ihl + 8U && ip[9] == 17U) {
            const uint8_t *udp = ip + ihl;
            uint16_t sp = (uint16_t)(((uint16_t)udp[0] << 8) | udp[1]);
            uint16_t dp = (uint16_t)(((uint16_t)udp[2] << 8) | udp[3]);
            if ((sp == 67U || sp == 68U) && (dp == 67U || dp == 68U)) {
                return EldenWifiPktDhcp;
            }
        }
    }
    return EldenWifiPktNormalData;
}
