/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#pragma once
#include "ChargeRead.h"
#include <stdbool.h>
#ifdef __cplusplus
extern "C" {
#endif
enum EldenChargeField {
    EldenChargeStatus, EldenChargeHealth, EldenChargePresent, EldenChargeType,
    EldenChargeCapacity, EldenChargeVoltage, EldenChargeCurrent, EldenChargeTemperature,
    EldenChargeCounter, EldenChargeCycles, EldenChargeDesign, EldenChargeFull,
    EldenChargeTimeFull, EldenChargeTimeEmpty, EldenChargeUsbOnline, EldenChargeUsbVoltage,
    EldenChargeUsbCurrent, EldenChargeUsbMax, EldenChargeUsbLimit, EldenChargeUsbType,
    EldenChargeUsbAdapter, EldenChargeFg1Temperature, EldenChargeFg2Temperature,
    EldenChargeFg1Current, EldenChargeFg2Current, EldenChargeFg1Voltage, EldenChargeFg2Voltage,
    EldenChargeInputSuspended, EldenChargeEnabled, EldenChargeFg1Soc, EldenChargeFg2Soc,
    EldenChargeMainIbus, EldenChargeSlaveIbus, EldenChargeTotalIbus,
    EldenChargeUsb1Online, EldenChargeUsb2Online, EldenChargePpsStatus,
    EldenChargeWlsOnline, EldenChargeWlsVoltage, EldenChargeWlsCurrent, EldenChargeWlsLimit,
    EldenChargeWlsTemperature, EldenChargeUsbTemperature, EldenChargeUsbRealType,
    EldenChargeSc7603Lowpower, EldenChargeFieldCount
};
typedef struct {
    EldenChargeValue value[EldenChargeFieldCount];
    uint64_t valid;
    uint32_t epoch, cycle;
} EldenChargeRawSnapshot;
typedef struct {
    EldenChargeRawSnapshot working, committed;
    uint32_t epoch, cycles, responses, ignored, errors, timeouts, notifications;
    unsigned cursor, fields;
    bool up, active, pending, refresh_wanted, quarantined;
    int failed_field;
} EldenChargePoll;
enum {EldenChargePollIgnored=0, EldenChargePollAnswer=1, EldenChargePollCycle=2,
      EldenChargePollNotified=3, EldenChargePollStopped=-1};

/* Single executor. A timeout poisons the channel until a real fresh link;
 * there is no protocol nonce with which to distinguish a delayed same-query reply.
 * Only allowlisted GET requests are emitted, never charge/PD control commands.
 */
void elden_charge_poll_init(EldenChargePoll *poll, bool extended);
void elden_charge_poll_link(EldenChargePoll *poll, bool up);
void elden_charge_poll_refresh(EldenChargePoll *poll);
int elden_charge_poll_next(EldenChargePoll *poll, uint8_t out[24]);
/* Only when local queue refused the message before enqueueing any bytes. */
void elden_charge_poll_unsent(EldenChargePoll *poll);
void elden_charge_poll_timeout(EldenChargePoll *poll);
int elden_charge_poll_receive(EldenChargePoll *poll, const uint8_t *data, size_t bytes);
EldenChargeQuery elden_charge_poll_query(unsigned field);

/* Wave 28f read-only battery health / dual-cell date & SOH one-shot probe.
 * Strictly isolated from the 45-field EldenChargeRawSnapshot ABI and poll loop:
 * any per-field firmware error or timeout is recorded and skipped gracefully. */
enum EldenHealthProbeField {
    EldenHealthBattSoh = 0,
    EldenHealthFg1Prod,
    EldenHealthFg2Prod,
    EldenHealthFg1Act,
    EldenHealthFg2Act,
    EldenHealthFg1Soh,
    EldenHealthFg2Soh,
    EldenHealthFg1Cyc,
    EldenHealthFg2Cyc,
    EldenHealthAggProd,
    EldenHealthAggAct,
    EldenHealthAggSoh,
    EldenHealthProbeCount
};
typedef struct {
    uint32_t value[EldenHealthProbeCount];
    uint32_t fw_error[EldenHealthProbeCount];
    uint32_t valid_mask;
    uint32_t error_mask;
    unsigned cursor;
    bool active, pending, done;
} EldenHealthProbe;
enum {EldenHealthProbeIgnored = 0, EldenHealthProbeStep = 1, EldenHealthProbeDone = 2};
void elden_health_probe_init(EldenHealthProbe *probe);
void elden_health_probe_reset(EldenHealthProbe *probe);
void elden_health_probe_start(EldenHealthProbe *probe);
int elden_health_probe_next(EldenHealthProbe *probe, uint8_t out[24]);
void elden_health_probe_unsent(EldenHealthProbe *probe);
int elden_health_probe_timeout(EldenHealthProbe *probe);
int elden_health_probe_receive(EldenHealthProbe *probe, const uint8_t *data, size_t bytes);
EldenChargeQuery elden_health_probe_query(unsigned field);
#ifdef __cplusplus
}
#endif
