/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "EldenWifiDatapathWave33a.h"
#include <assert.h>
#include <stdio.h>

int main(void) {
    /* AG-15: Lock-free direct ifnet_start coalescing + off-gNetGate TX passthrough */
    EldenWlanFastpath fp;
    elden_wlan_fp_init(&fp, 4U);
    assert(!elden_wlan_fp_request_ifnet_start(&fp));
    assert(!elden_wlan_fp_try_tx_passthrough(&fp, false));
    elden_wlan_fp_set_link(&fp, true);
    assert(elden_wlan_fp_request_ifnet_start(&fp));
    assert(!elden_wlan_fp_request_ifnet_start(&fp));
    assert(fp.direct_wakes == 1ULL && fp.coalesced_wakes == 1ULL);
    elden_wlan_fp_complete_ifnet_start(&fp);
    assert(elden_wlan_fp_request_ifnet_start(&fp));
    assert(!elden_wlan_fp_try_tx_passthrough(&fp, true)); /* must reject under gNetGate */
    for (uint32_t i = 0U; i < 4U; ++i) assert(elden_wlan_fp_try_tx_passthrough(&fp, false));
    assert(!elden_wlan_fp_try_tx_passthrough(&fp, false)); /* ring limit */
    elden_wlan_fp_on_tx_done(&fp, 2U);
    assert(fp.tx_inflight == 2U && elden_wlan_fp_try_tx_passthrough(&fp, false));

    /* AG-16: SPSC RX ring (128, kRxFlushBatch=96<128), TX hold_and_purge, BT SCO duty */
    EldenWifiSpscRxRing rx;
    elden_wifi_rx_init(&rx);
    for (uint32_t i = 0U; i < ELDEN_WIFI_RX_RING_SIZE; ++i) {
        EldenWifiRxDesc d = { .mbuf_id = (uint64_t)(i + 1U), .byte_len = 1500U, .rssi_dbm = -55, .flags = 0U };
        assert(elden_wifi_rx_push(&rx, &d));
    }
    EldenWifiRxDesc over = { .mbuf_id = 999U, .byte_len = 64U, .rssi_dbm = -55, .flags = 0U };
    assert(!elden_wifi_rx_push(&rx, &over));
    assert(rx.dropped_full == 1ULL);

    EldenWifiRxDesc drained[ELDEN_WIFI_RX_RING_SIZE];
    uint32_t b1 = elden_wifi_rx_flush_batch(&rx, drained, 128U);
    assert(b1 == ELDEN_WIFI_RX_FLUSH_BATCH && b1 == 96U);
    uint32_t b2 = elden_wifi_rx_flush_batch(&rx, drained, 128U);
    assert(b2 == 32U && rx.popped == 128ULL);

    EldenWifiTxQueue tx;
    elden_wifi_tx_init(&tx);
    for (uint32_t i = 0U; i < 16U; ++i) assert(elden_wifi_tx_enqueue(&tx, i + 10U, 128U));
    uint32_t purged = elden_wifi_tx_hold_and_purge(&tx);
    assert(purged == 16U && tx.tx_held && !elden_wifi_tx_enqueue(&tx, 99U, 64U));
    elden_wifi_tx_resume(&tx);
    assert(elden_wifi_tx_enqueue(&tx, 100U, 64U));
    assert(elden_wifi_coex_tx_duty_pct(EldenCoexBtScoUrgent, true) == 30U);
    assert(elden_wifi_coex_tx_duty_pct(EldenCoexBtAcl, true) == 60U);
    assert(elden_wifi_coex_tx_duty_pct(EldenCoexBtAcl, false) == 80U);
    assert(elden_wifi_coex_tx_duty_pct(EldenCoexWifiActive, false) == 100U);

    /* AG-28: BLE concurrent scan WBM=0 TX freeze arbiter + EAPOL/DHCP priority lane */
    EldenWifiBtcoexArb arb;
    elden_btcoex_arb_init(&arb, 1000ULL);
    assert(arb.ble_scan_duty_pct == 100U);
    assert(elden_btcoex_arb_submit_tx(&arb, EldenWifiPktEapol, 1000ULL));
    assert(arb.handshake_active && arb.ble_scan_duty_pct == 10U);
    assert(!elden_btcoex_arb_check_wbm_stall(&arb, 1000ULL + ELDEN_WBM_STALL_TIMEOUT_US - 1ULL));
    assert(elden_btcoex_arb_check_wbm_stall(&arb, 1000ULL + ELDEN_WBM_STALL_TIMEOUT_US));
    assert(arb.wbm_stall_recoveries == 1U && arb.drained_on_stall == 1U && arb.ble_scan_duty_pct == 100U);

    assert(elden_btcoex_arb_submit_tx(&arb, EldenWifiPktEapol, 60000ULL));
    assert(arb.ble_scan_duty_pct == 10U);
    elden_btcoex_arb_on_wbm_reclaim(&arb, 1U, true, 62000ULL);
    assert(arb.eapol_completed == 1U && !arb.handshake_active && arb.ble_scan_duty_pct == 100U);

    uint8_t eapol_frame[16] = {0};
    eapol_frame[12] = 0x88U; eapol_frame[13] = 0x8EU;
    assert(elden_wifi_classify_eth_frame(eapol_frame, sizeof(eapol_frame)) == EldenWifiPktEapol);

    printf("TestWifiDatapathWave33a: PASS (AG-15 fastpath + AG-16 SPSC/purge/SCO + AG-28 WBM=0/EAPOL)\n");
    return 0;
}
