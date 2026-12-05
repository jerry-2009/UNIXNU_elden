/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * Stage 5 Window 3 opt-in wake/sleep contract probe & shutdown hook (gated by boot-arg etw=1).
 * Verifies EldenWakePowerOwner bind, synchronous self-ack refusal (-16),
 * EldenNvt36536 0x50:13/11 OEM low-power command bytes (isolated loopback, zero touch disruption),
 * and clean stop -> retire before reboot.
 * Pure scalar ARM64, zero __mod_init_func, zero audio/motor/GPU.
 */
#include "PowerOwner.h"
#include "../EldenNvt36536/Protocol.h"
#include <IOKit/IOLib.h>
#include <pexpert/pexpert.h>
#include <stdarg.h>
#include <string.h>

extern "C" void elden_usb_log_putc(char);

namespace {
static constexpr uint64_t kW3WakeOwnerId = 0x45574b5733ULL; /* "EWKW3" */
static constexpr uint64_t kW3WakeEpoch = 1ULL;
static const char kW3WakeProviderName[] = "elden-w3-display-pm";

static uint32_t gStarted = 0;
static uint32_t gBound = 0;
static uint64_t gGen = 0;
static EldenWakePowerOwner gWakeOwner = {};
static int gSyncSelfAckRc = 0;
static uint32_t gResumeCalls = 0;

static void wlog(const char *fmt, ...) {
    char buf[320];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    for (const char *p = buf; *p; ++p) elden_usb_log_putc(*p);
}

static const char *wake_name(void *) {
    return kW3WakeProviderName;
}

static int wake_owner_epoch(void *, uint64_t *owner, uint64_t *epoch) {
    if (!owner || !epoch) return -22;
    *owner = kW3WakeOwnerId;
    *epoch = kW3WakeEpoch;
    return 0;
}

static int wake_admit(void *, uint64_t owner, uint64_t epoch, unsigned) {
    return (owner == kW3WakeOwnerId && epoch == kW3WakeEpoch) ? 0 : -116;
}

static int wake_request(void *, uint64_t owner, uint64_t epoch, unsigned) {
    if (owner != kW3WakeOwnerId || epoch != kW3WakeEpoch) return -116;
    /* Contract check: synchronous self-ack from inside request_wake MUST be refused (-16). */
    gSyncSelfAckRc = elden_wake_power_ready(&gWakeOwner, gGen, 1);
    return 0;
}

static int wake_resume(void *, uint64_t owner, uint64_t epoch) {
    if (owner != kW3WakeOwnerId || epoch != kW3WakeEpoch) return -116;
    __atomic_add_fetch(&gResumeCalls, 1u, __ATOMIC_ACQ_REL);
    return 0;
}

/* Isolated loopback transport to verify EldenNvt36536 0x50:13 / 0x50:11 command bytes without touching live SPI. */
struct LoopbackNvt {
    uint8_t last_cmd[2];
    uint32_t cmd_writes;
};

static int lb_transfer(void *ctx, const uint8_t *tx, uint8_t *rx, size_t n) {
    auto *lb = static_cast<LoopbackNvt *>(ctx);
    if (!lb || !tx || !n) return -22;
    if (rx) memset(rx, 0, n);
    /* NVT SPI byte() writes [((addr & 0x7f) | 0x80), value] after 3-byte page() select. */
    const uint8_t write_reg = (uint8_t)(((ELDEN_NVT_EVENT + 0x50u) & 0x7fu) | 0x80u);
    if (n == 2u && tx[0] == write_reg && (tx[1] == 0x13u || tx[1] == 0x11u)) {
        lb->last_cmd[0] = 0x50u;
        lb->last_cmd[1] = tx[1];
        lb->cmd_writes++;
    }
    return 0;
}

static void lb_delay(void *, unsigned) {}

static uint8_t gLbTxBuf[ELDEN_NVT_FW_CHUNK + 16];
static uint8_t gLbRxBuf[128];

static void verify_nvt_low_power_contract(int *gesture_ok, int *sleep_ok) {
    *gesture_ok = 0;
    *sleep_ok = 0;
    memset(gLbTxBuf, 0, sizeof(gLbTxBuf));
    memset(gLbRxBuf, 0, sizeof(gLbRxBuf));
    LoopbackNvt lb = {{0, 0}, 0};
    EldenNvtDevice dev = {};
    dev.context = &lb;
    dev.transfer = lb_transfer;
    dev.delay_us = lb_delay;
    dev.tx = gLbTxBuf;
    dev.rx = gLbRxBuf;
    dev.tx_bytes = sizeof(gLbTxBuf);
    dev.rx_bytes = sizeof(gLbRxBuf);
    dev.pid = 0x6097u;
    dev.identified = true;
    dev.ready = true;

    int rc_g = elden_nvt_low_power_command(&dev, true);
    if (rc_g == 0 && lb.last_cmd[0] == 0x50u && lb.last_cmd[1] == 0x13u) *gesture_ok = 1;
    lb.last_cmd[0] = 0;
    lb.last_cmd[1] = 0;
    int rc_s = elden_nvt_low_power_command(&dev, false);
    if (rc_s == 0 && lb.last_cmd[0] == 0x50u && lb.last_cmd[1] == 0x11u) *sleep_ok = 1;
}
}

extern "C" void elden_wake_w3_start(void) {
    unsigned etw = 0;
    PE_parse_boot_argn("etw", &etw, sizeof(etw));
    if (etw != 1u) return;
    uint32_t expected = 0;
    if (!__atomic_compare_exchange_n(&gStarted, &expected, 1u, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return;

    EldenWakePowerProvider prov = {};
    prov.context = nullptr;
    prov.name = wake_name;
    prov.owner_epoch = wake_owner_epoch;
    prov.admit = wake_admit;
    prov.request_wake = wake_request;

    int brc = elden_wake_power_bind(&gWakeOwner, &prov, kW3WakeProviderName, wake_resume, nullptr, &gGen);
    if (brc == 0) {
        __atomic_store_n(&gBound, 1u, __ATOMIC_RELEASE);
    }
    int req_rc = -1;
    int clear_rc = -1;
    if (brc == 0 && gWakeOwner.installed.request_wake) {
        req_rc = gWakeOwner.installed.request_wake(gWakeOwner.installed.context, kW3WakeOwnerId, kW3WakeEpoch, 1u);
        /* Clear pending request honestly with ready=0 (no fabricated panel resume). */
        clear_rc = elden_wake_power_ready(&gWakeOwner, gGen, 0);
    }
    int g_ok = 0, s_ok = 0;
    verify_nvt_low_power_contract(&g_ok, &s_ok);
    EldenWakePowerStatus st = {};
    (void)elden_wake_power_status(&gWakeOwner, &st);
    wlog("\nELDEN_WAKE ready=%u bind_rc=%d gen=%llu provider=%s req_rc=%d sync_self_ack_rc=%d clear_rc=%d nvt_0x50_13=%d nvt_0x50_11=%d rejected=%u\n",
         (brc == 0 && gSyncSelfAckRc == EldenWakePowerBusy && g_ok && s_ok) ? 1u : 0u,
         brc, (unsigned long long)gGen, kW3WakeProviderName,
         req_rc, gSyncSelfAckRc, clear_rc, g_ok, s_ok, st.rejected);
}

extern "C" int elden_wake_stop_for_reboot(void) {
    if (!__atomic_load_n(&gStarted, __ATOMIC_ACQUIRE)) return 0;
    int s_rc = 0, r_rc = 0;
    if (__atomic_load_n(&gBound, __ATOMIC_ACQUIRE)) {
        s_rc = elden_wake_power_stop(&gWakeOwner, gGen);
        r_rc = elden_wake_power_retire(&gWakeOwner, gGen);
    }
    wlog("\nELDEN_WAKE stopped stop_rc=%d retire_rc=%d\n", s_rc, r_rc);
    return s_rc ? s_rc : r_rc;
}
