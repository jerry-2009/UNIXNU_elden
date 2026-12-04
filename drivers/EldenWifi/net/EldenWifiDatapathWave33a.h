/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * Wave 33a / Tracks AG-15 + AG-16 + AG-28:
 *   - AG-15: Lock-free direct ifnet_start wakeup coalescing & off-gNetGate TX passthrough
 *   - AG-16: 128-entry SPSC RX ring (kRxFlushBatch=96 < 128), TX hold_and_purge, BT SCO coex duty
 *   - AG-28: BLE concurrent scan WBM=0 TX freeze arbiter + EAPOL/DHCP priority lane
 * Pure scalar ARM64 C11 (-mgeneral-regs-only, 0 FP/SIMD, 0 __mod_init_func).
 */
#ifndef ELDEN_WIFI_DATAPATH_WAVE33A_H
#define ELDEN_WIFI_DATAPATH_WAVE33A_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ---- AG-15: Lock-free direct ifnet_start & off-gNetGate passthrough ---- */
typedef struct {
    uint32_t link_up;
    uint32_t wake_pending;
    uint32_t tx_inflight;
    uint32_t tx_ring_limit;
    uint64_t direct_wakes;
    uint64_t coalesced_wakes;
    uint64_t passthrough_packets;
    uint64_t gate_bypassed;
} EldenWlanFastpath;

void elden_wlan_fp_init(EldenWlanFastpath *fp, uint32_t tx_ring_limit);
void elden_wlan_fp_set_link(EldenWlanFastpath *fp, bool up);
bool elden_wlan_fp_request_ifnet_start(EldenWlanFastpath *fp);
void elden_wlan_fp_complete_ifnet_start(EldenWlanFastpath *fp);
bool elden_wlan_fp_try_tx_passthrough(EldenWlanFastpath *fp, bool holding_netgate);
void elden_wlan_fp_on_tx_done(EldenWlanFastpath *fp, uint32_t completed_count);

/* ---- AG-16: SPSC RX ring (kRxFlushBatch=96<128), TX hold_and_purge, BT coex ---- */
#define ELDEN_WIFI_RX_RING_SIZE   128U
#define ELDEN_WIFI_RX_FLUSH_BATCH 96U
#define ELDEN_WIFI_TX_RING_SIZE   128U

typedef struct {
    uint64_t mbuf_id;
    uint32_t byte_len;
    int16_t  rssi_dbm;
    uint16_t flags;
} EldenWifiRxDesc;

typedef struct {
    EldenWifiRxDesc ring[ELDEN_WIFI_RX_RING_SIZE];
    uint32_t head;
    uint32_t tail;
    uint64_t pushed;
    uint64_t popped;
    uint64_t dropped_full;
} EldenWifiSpscRxRing;

typedef struct {
    uint64_t mbuf_id;
    uint32_t byte_len;
} EldenWifiTxDesc;

typedef struct {
    EldenWifiTxDesc ring[ELDEN_WIFI_TX_RING_SIZE];
    uint32_t head;
    uint32_t tail;
    bool     tx_held;
    uint64_t enqueued;
    uint64_t dispatched;
    uint64_t purged_on_down;
    uint64_t backpressure_drops;
} EldenWifiTxQueue;

typedef enum {
    EldenCoexIdle        = 0,
    EldenCoexWifiActive  = 1,
    EldenCoexBtAcl       = 2,
    EldenCoexBtScoUrgent = 3,
} EldenCoexMode;

void elden_wifi_rx_init(EldenWifiSpscRxRing *r);
bool elden_wifi_rx_push(EldenWifiSpscRxRing *r, const EldenWifiRxDesc *desc);
uint32_t elden_wifi_rx_flush_batch(EldenWifiSpscRxRing *r, EldenWifiRxDesc *out, uint32_t max_batch);

void elden_wifi_tx_init(EldenWifiTxQueue *q);
bool elden_wifi_tx_enqueue(EldenWifiTxQueue *q, uint64_t mbuf_id, uint32_t byte_len);
uint32_t elden_wifi_tx_dispatch_batch(EldenWifiTxQueue *q, EldenWifiTxDesc *out, uint32_t max_batch);
uint32_t elden_wifi_tx_hold_and_purge(EldenWifiTxQueue *q);
void elden_wifi_tx_resume(EldenWifiTxQueue *q);
uint32_t elden_wifi_coex_tx_duty_pct(EldenCoexMode mode, bool bt_audio_active);

/* ---- AG-28: Wi-Fi / BLE Concurrent Scan WBM=0 TX Freeze Arbiter ---- */
#define ELDEN_WBM_STALL_TIMEOUT_US 50000ULL

typedef enum {
    EldenWifiPktNormalData = 0,
    EldenWifiPktEapol      = 1,
    EldenWifiPktDhcp       = 2,
} EldenWifiPktClass;

typedef struct {
    bool     handshake_active;
    bool     tx_held;
    uint32_t ble_scan_duty_pct;
    uint32_t inflight_tx;
    uint64_t last_wbm_reclaim_us;
    uint32_t eapol_completed;
    uint32_t wbm_stall_recoveries;
    uint32_t drained_on_stall;
} EldenWifiBtcoexArb;

void elden_btcoex_arb_init(EldenWifiBtcoexArb *a, uint64_t now_us);
bool elden_btcoex_arb_submit_tx(EldenWifiBtcoexArb *a, EldenWifiPktClass cls, uint64_t now_us);
void elden_btcoex_arb_on_wbm_reclaim(EldenWifiBtcoexArb *a, uint32_t count, bool eapol_done, uint64_t now_us);
bool elden_btcoex_arb_check_wbm_stall(EldenWifiBtcoexArb *a, uint64_t now_us);
EldenWifiPktClass elden_wifi_classify_eth_frame(const uint8_t *eth, size_t len);

#ifdef __cplusplus
}
#endif

#endif /* ELDEN_WIFI_DATAPATH_WAVE33A_H */
