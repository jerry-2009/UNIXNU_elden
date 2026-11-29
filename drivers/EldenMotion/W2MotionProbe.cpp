/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "W2MotionProbe.h"
#include "Core.h"
#include "Hid.h"
#include "Orientation.h"
#include "NativeMemory.h"
#include "QrtrPorts.h"
#include "../EldenSmmu/SharedNative.h"
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <kern/thread.h>
#include <pexpert/pexpert.h>
#include <stdarg.h>

extern "C" {
void elden_usb_log_putc(char);
int elden_smmu_w2_sensor_info(EldenSensorNativeMemory **mem_out, EldenSmmuNativeStatus *status_out);
extern volatile int32_t native_adsp_stats[16];
}

/* Epoch-channel adapter over the sole already-linked AdspProbe.o registry. */
namespace {
struct EpochChanWrap {
    ShengAdspChannel *ch = nullptr;
    EldenAdspEpochClient client = {};
    void *user_ctx = nullptr;
    uint32_t epoch = 0;
    uint32_t connected = 0;
    uint32_t callbacks = 0;
};
static EpochChanWrap gEpochWraps[4] = {};
static uint32_t gEpochWrapCount = 0;

static void wrap_state_cb(void *ctx, int up) {
    auto *w = static_cast<EpochChanWrap *>(ctx);
    if (!w) return;
    __atomic_add_fetch(&w->callbacks, 1u, __ATOMIC_ACQ_REL);
    if (up) {
        uint32_t ep = __atomic_add_fetch(&w->epoch, 1u, __ATOMIC_ACQ_REL);
        __atomic_store_n(&w->connected, 1u, __ATOMIC_RELEASE);
        if (w->client.state) w->client.state(w->user_ctx, ep, 1);
    } else {
        uint32_t ep = __atomic_load_n(&w->epoch, __ATOMIC_ACQUIRE);
        __atomic_store_n(&w->connected, 0u, __ATOMIC_RELEASE);
        if (w->client.state) w->client.state(w->user_ctx, ep, 0);
    }
    __atomic_sub_fetch(&w->callbacks, 1u, __ATOMIC_ACQ_REL);
}

static void wrap_rx_cb(void *ctx, const uint8_t *data, uint32_t len) {
    auto *w = static_cast<EpochChanWrap *>(ctx);
    if (!w) return;
    __atomic_add_fetch(&w->callbacks, 1u, __ATOMIC_ACQ_REL);
    uint32_t ep = __atomic_load_n(&w->epoch, __ATOMIC_ACQUIRE);
    if (w->client.receive) w->client.receive(w->user_ctx, ep, data, len);
    __atomic_sub_fetch(&w->callbacks, 1u, __ATOMIC_ACQ_REL);
}
}

extern "C" ShengAdspChannel *elden_adsp_channel_epoch(
    const char *name, uint32_t size, uint32_t count, int initiator,
    const EldenAdspEpochClient *client, void *context) {
    if (!name || !client) return nullptr;
    uint32_t idx = __atomic_fetch_add(&gEpochWrapCount, 1u, __ATOMIC_ACQ_REL);
    if (idx >= 4u) return nullptr;
    EpochChanWrap *w = &gEpochWraps[idx];
    w->client = *client;
    w->user_ctx = context;
    w->epoch = 0;
    w->connected = 0;
    ShengAdspClient legacy = { wrap_state_cb, wrap_rx_cb };
    ShengAdspChannel *ch = sheng_adsp_channel(name, size, count, initiator, &legacy, w);
    w->ch = ch;
    return ch;
}

extern "C" int elden_adsp_channel_status(ShengAdspChannel *ch, EldenAdspChannelStatus *out) {
    if (!ch || !out) return -2;
    *out = {};
    uint32_t n = __atomic_load_n(&gEpochWrapCount, __ATOMIC_ACQUIRE);
    if (n > 4u) n = 4u;
    for (uint32_t i = 0; i < n; ++i) {
        if (gEpochWraps[i].ch == ch) {
            out->epoch = __atomic_load_n(&gEpochWraps[i].epoch, __ATOMIC_ACQUIRE);
            out->connected = __atomic_load_n(&gEpochWraps[i].connected, __ATOMIC_ACQUIRE);
            out->callbacks = __atomic_load_n(&gEpochWraps[i].callbacks, __ATOMIC_ACQUIRE);
            return 0;
        }
    }
    return -2;
}

namespace {
static constexpr uint64_t kW2MotionOwner = 0x454d4f5732ULL; /* "EMOW2" */
static constexpr uint64_t kW2MotionEpoch = 1ULL;
static constexpr uint32_t kSnsClientSvc = 0x190u; /* QMI SNS_CLIENT_SVC (400) */

static IOLock *gQrtrLock = nullptr;
static uint32_t gPrepared = 0;
static uint32_t gStarted = 0;
static uint32_t gStopping = 0;
static uint32_t gWorkerDone = 0;

static EldenQrtrPort *gSscPort = nullptr;
static uint32_t gSscServerUp = 0;
static EldenQrtrServer gSscServer = {};
static uint32_t gSscRxCount = 0;
static uint32_t gAccelFound = 0;
static uint32_t gGyroFound = 0;
static uint64_t gAccelClient = 0;
static uint64_t gGyroClient = 0;
static uint32_t gZeroClient = 0;
static EldenMotionSuid gAccelSuid = {};
static EldenMotionSuid gGyroSuid = {};
static uint32_t gAccelSamples = 0;
static uint32_t gGyroSamples = 0;
static uint32_t gHidEvents = 0;
static EldenMotionRotation gRotation = {};
static uint32_t gRotationReady = 0;

static void mlog(const char *fmt, ...) {
    char buf[320];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    for (const char *p = buf; *p; ++p) elden_usb_log_putc(*p);
}

static uint64_t now_ticks(void) {
    uint64_t t;
    __asm__ volatile("mrs %0, cntpct_el0" : "=r"(t));
    return t;
}

static void qrtr_lock_fn(void *) { if (gQrtrLock) IOLockLock(gQrtrLock); }
static void qrtr_unlock_fn(void *) { if (gQrtrLock) IOLockUnlock(gQrtrLock); }

static int qrtr_admit_fn(void *, uint64_t owner, uint64_t epoch, int cleanup) {
    if (owner != kW2MotionOwner || epoch != kW2MotionEpoch) return -116;
    if (!cleanup && __atomic_load_n(&gStopping, __ATOMIC_ACQUIRE)) return -19;
    return 0;
}

static int qrtr_retire_fn(void *, const EldenQrtrPortStatus *st) {
    return (st && !st->inflight) ? 0 : -16;
}

static void on_ssc_server(void *, uint64_t owner, uint64_t epoch, const EldenQrtrServer *srv, int up) {
    if (owner != kW2MotionOwner || epoch != kW2MotionEpoch || !srv) return;
    if (up) {
        gSscServer = *srv;
        __atomic_store_n(&gSscServerUp, 1u, __ATOMIC_RELEASE);
        mlog("\nELDEN_MOTION qrtr-server up svc=0x%x inst=%u node=%u port=%u\n",
             srv->service, srv->instance, srv->node, srv->port);
    } else {
        __atomic_store_n(&gSscServerUp, 0u, __ATOMIC_RELEASE);
        mlog("\nELDEN_MOTION qrtr-server down svc=0x%x node=%u port=%u\n",
             srv->service, srv->node, srv->port);
    }
}

static uint16_t rd16le(const uint8_t *p) { return (uint16_t)p[0] | ((uint16_t)p[1] << 8); }
static uint32_t rd32le(const uint8_t *p) { return (uint32_t)rd16le(p) | ((uint32_t)rd16le(p + 2) << 16); }
static uint64_t rd64le(const uint8_t *p) { return (uint64_t)rd32le(p) | ((uint64_t)rd32le(p + 4) << 32); }

static bool parse_zero_client_resp(const uint8_t *p, uint32_t n, uint16_t *txn_out, uint64_t *client_out) {
    if (!p || n < 7u || p[0] != 0x02u) return false;
    uint16_t txn = rd16le(p + 1);
    uint16_t msg = rd16le(p + 3);
    uint16_t tlen = rd16le(p + 5);
    if (msg != 0x0020u || (uint32_t)tlen + 7u != n) return false;
    uint32_t at = 7u;
    bool has_resp = false, has_cid = false;
    uint64_t cid = 0;
    while (at + 3u <= n) {
        uint8_t tag = p[at];
        uint16_t l = rd16le(p + at + 1);
        if (at + 3u + l > n) return false;
        if (tag == 0x02u && l == 4u) {
            if (rd16le(p + at + 3) != 0 || rd16le(p + at + 5) != 0) return false;
            has_resp = true;
        } else if (tag == 0x10u && l == 8u) {
            cid = rd64le(p + at + 3);
            has_cid = true;
        } else if (tag == 0x11u && l == 4u) {
            if (rd32le(p + at + 3) != 0) return false;
        }
        at += 3u + l;
    }
    if (!has_resp || !has_cid) return false;
    *txn_out = txn;
    *client_out = cid;
    return true;
}

static bool patch_ind_zero_client(const uint8_t *src, uint32_t n, uint8_t *dst, uint32_t cap) {
    if (!src || !dst || n < 7u || n > cap || src[0] != 0x04u) return false;
    uint16_t msg = rd16le(src + 3);
    uint16_t tlen = rd16le(src + 5);
    if ((msg != 0x0021u && msg != 0x0022u) || (uint32_t)tlen + 7u != n) return false;
    for (uint32_t i = 0; i < n; ++i) dst[i] = src[i];
    uint32_t at = 7u;
    while (at + 3u <= n) {
        uint8_t tag = dst[at];
        uint16_t l = rd16le(dst + at + 1);
        if (at + 3u + l > n) return false;
        if (tag == 0x01u && l == 8u && rd64le(dst + at + 3) == 0ULL) {
            dst[at + 3] = 1u;
            return true;
        }
        at += 3u + l;
    }
    return false;
}

static void on_ssc_receive(void *, uint64_t owner, uint64_t epoch, const EldenQrtrServer *srv,
                           const uint8_t *data, uint32_t length) {
    if (owner != kW2MotionOwner || epoch != kW2MotionEpoch || !srv || !data || !length) return;
    uint32_t rxn = __atomic_add_fetch(&gSscRxCount, 1u, __ATOMIC_ACQ_REL);
    uint64_t client = 0;
    int rc1 = elden_motion_client_response(data, length, 1u, &client);
    if (!gAccelClient && rc1 == 0 && client) {
        gAccelClient = client;
        mlog("\nELDEN_MOTION ssc-client accel client=%llu\n", (unsigned long long)client);
        return;
    }
    int rc2 = elden_motion_client_response(data, length, 2u, &client);
    if (!gGyroClient && rc2 == 0 && client) {
        gGyroClient = client;
        mlog("\nELDEN_MOTION ssc-client gyro client=%llu\n", (unsigned long long)client);
        return;
    }
    uint16_t rtxn = 0;
    uint64_t rcid = 0;
    if (parse_zero_client_resp(data, length, &rtxn, &rcid)) {
        uint64_t mapped = rcid ? rcid : 1ULL;
        if (!rcid) gZeroClient = 1u;
        if (rtxn == 1u && !gAccelClient) gAccelClient = mapped;
        if (rtxn == 2u && !gGyroClient) gGyroClient = mapped;
        mlog("\nELDEN_MOTION ssc-client txn=%u raw_client=%llu mapped=%llu\n",
             rtxn, (unsigned long long)rcid, (unsigned long long)mapped);
        return;
    }
    uint8_t patched[1024];
    const uint8_t *pkt = data;
    if (gZeroClient && patch_ind_zero_client(data, length, patched, sizeof(patched))) {
        pkt = patched;
    }
    EldenMotionSuid suid = {};
    if (!gAccelFound && gAccelClient &&
        elden_motion_discovery_report(pkt, length, gAccelClient, EldenMotionAccel, &suid) == 1) {
        gAccelSuid = suid;
        __atomic_store_n(&gAccelFound, 1u, __ATOMIC_RELEASE);
        mlog("\nELDEN_MOTION suid accel=%016llx:%016llx\n",
             (unsigned long long)suid.high, (unsigned long long)suid.low);
        return;
    }
    if (!gGyroFound && gGyroClient &&
        elden_motion_discovery_report(pkt, length, gGyroClient, EldenMotionGyro, &suid) == 1) {
        gGyroSuid = suid;
        __atomic_store_n(&gGyroFound, 1u, __ATOMIC_RELEASE);
        mlog("\nELDEN_MOTION suid gyro=%016llx:%016llx\n",
             (unsigned long long)suid.high, (unsigned long long)suid.low);
        return;
    }
    /* Decode real accel/gyro samples if SUIDs are live */
    EldenMotionSample samples[4] = {};
    if (gAccelFound && gAccelClient) {
        EldenMotionSpec spec = { gAccelSuid, EldenMotionAccel, EldenMotionMetersPerSecond2, 32 * 65536, {1, 2, 3} };
        int n = elden_motion_samples(pkt, length, gAccelClient, &spec, samples, 4);
        for (int i = 0; i < n; ++i) {
            uint32_t cnt = __atomic_add_fetch(&gAccelSamples, 1u, __ATOMIC_ACQ_REL);
            EldenMotionHidEvent ev = {};
            if (elden_motion_hid_event(&samples[i], 0u, cnt, &ev) == 0) {
                __atomic_add_fetch(&gHidEvents, 1u, __ATOMIC_ACQ_REL);
            }
            int32_t axis = 0;
            (void)elden_motion_rotation(&gRotation, &samples[i], 300000u, &axis);
            if (cnt <= 4) {
                mlog("\nELDEN_MOTION sample kind=accel n=%u q16=%d,%d,%d ts=%llu rot=%d\n",
                     cnt, ev.q16[0], ev.q16[1], ev.q16[2],
                     (unsigned long long)samples[i].timestamp_ticks, axis);
            }
        }
        if (n > 0) return;
    }
    if (gGyroFound && gGyroClient) {
        EldenMotionSpec spec = { gGyroSuid, EldenMotionGyro, EldenMotionRadiansPerSecond, 64 * 65536, {1, 2, 3} };
        int n = elden_motion_samples(pkt, length, gGyroClient, &spec, samples, 4);
        for (int i = 0; i < n; ++i) {
            uint32_t cnt = __atomic_add_fetch(&gGyroSamples, 1u, __ATOMIC_ACQ_REL);
            EldenMotionHidEvent ev = {};
            if (elden_motion_hid_event(&samples[i], 0u, cnt, &ev) == 0) {
                __atomic_add_fetch(&gHidEvents, 1u, __ATOMIC_ACQ_REL);
            }
            if (cnt <= 4) {
                mlog("\nELDEN_MOTION sample kind=gyro n=%u q16=%d,%d,%d ts=%llu\n",
                     cnt, ev.q16[0], ev.q16[1], ev.q16[2],
                     (unsigned long long)samples[i].timestamp_ticks);
            }
        }
        if (n > 0) return;
    }
    if (rxn <= 4) {
        char hex[49];
        uint32_t show = length < 24u ? length : 24u;
        static const char kHex[] = "0123456789abcdef";
        for (uint32_t i = 0; i < show; ++i) {
            hex[i * 2] = kHex[data[i] >> 4];
            hex[i * 2 + 1] = kHex[data[i] & 0xf];
        }
        hex[show * 2] = '\0';
        mlog("\nELDEN_MOTION qrtr-rx n=%u bytes=%u from=%u:%u rc1=%d rc2=%d hex=%s\n",
             rxn, length, srv->node, srv->port, rc1, rc2, hex);
    }
}

static void eldenMotionWorker(void *, wait_result_t) {
    EldenSensorNativeMemory *smem = nullptr;
    EldenSmmuNativeStatus ns = {};
    int smmu_rc = elden_smmu_w2_sensor_info(&smem, &ns);
    mlog("\nELDEN_MOTION begin smmu_rc=%d groups=%u routes=%u wifi_bank=%u sensor_bank=%u fault=%u/%u\n",
         smmu_rc, ns.shared.groups, ns.shared.route_count,
         ns.shared.selected_banks[0], ns.shared.selected_banks[2],
         ns.global_fault, ns.faulted_groups);

    /* Verify CoreMotion HID descriptors (accel + gyro) and Orientation consumer */
    uint32_t accel_dlen = 0, gyro_dlen = 0;
    const EldenMotionHidKind *ak = elden_motion_hid_kind(EldenMotionAccel);
    const EldenMotionHidKind *gk = elden_motion_hid_kind(EldenMotionGyro);
    const uint8_t *ad = elden_motion_hid_descriptor(EldenMotionAccel, &accel_dlen);
    const uint8_t *gd = elden_motion_hid_descriptor(EldenMotionGyro, &gyro_dlen);
    mlog("\nELDEN_MOTION hid accel=%s(%uB) gyro=%s(%uB) tick=%llu\n",
         (ak && ad) ? ak->product : "missing", accel_dlen,
         (gk && gd) ? gk->product : "missing", gyro_dlen,
         (unsigned long long)now_ticks());

    /* Verify Orientation consumer default-disabled contract (no fake samples) */
    EldenMotionConsumer orient = {};
    EldenMotionConsumerStatus ost = {};
    int orc = elden_motion_consumer_status(&orient, &ost);
    gRotationReady = (orc == 0 && ost.state == EldenConsDisabled) ? 1u : 0u;
    mlog("\nELDEN_MOTION orientation init_rc=%d state=%u ready=%u\n", orc, ost.state, gRotationReady);

    /* Open QRTR client port on sole existing ADSP IPCRTR router for SSC 0x190 */
    static const EldenQrtrClient kClient = { on_ssc_server, on_ssc_receive };
    gSscPort = elden_qrtr_port_open(kW2MotionOwner, kW2MotionEpoch, kSnsClientSvc,
                                    ELDEN_QRTR_ANY_INSTANCE, &kClient, nullptr);
    mlog("\nELDEN_MOTION qrtr-port open=%u svc=0x%x\n", gSscPort ? 1u : 0u, kSnsClientSvc);

    uint32_t disco_sent = 0;
    uint32_t accel_stream_sent = 0;
    uint32_t gyro_stream_sent = 0;
    uint8_t tx[256] = {};

    for (unsigned i = 0; i < 120 && !__atomic_load_n(&gStopping, __ATOMIC_ACQUIRE); ++i) {
        if (gSscPort && __atomic_load_n(&gSscServerUp, __ATOMIC_ACQUIRE)) {
            if (!disco_sent) {
                size_t n1 = elden_motion_discovery_request(tx, sizeof(tx), 1u, EldenMotionAccel);
                int rc1 = (n1 > 0) ? elden_qrtr_port_send(gSscPort, kW2MotionOwner, kW2MotionEpoch, &gSscServer, tx, (uint32_t)n1) : -22;
                size_t n2 = elden_motion_discovery_request(tx, sizeof(tx), 2u, EldenMotionGyro);
                int rc2 = (n2 > 0) ? elden_qrtr_port_send(gSscPort, kW2MotionOwner, kW2MotionEpoch, &gSscServer, tx, (uint32_t)n2) : -22;
                disco_sent = 1u;
                mlog("\nELDEN_MOTION disco-tx accel=%zu/%d gyro=%zu/%d\n", n1, rc1, n2, rc2);
            }
            if (!accel_stream_sent && __atomic_load_n(&gAccelFound, __ATOMIC_ACQUIRE)) {
                size_t n = elden_motion_sampling_request(tx, sizeof(tx), 3u, gAccelSuid, 10u, 0);
                int rc = (n > 0) ? elden_qrtr_port_send(gSscPort, kW2MotionOwner, kW2MotionEpoch, &gSscServer, tx, (uint32_t)n) : -22;
                accel_stream_sent = 1u;
                mlog("\nELDEN_MOTION stream-tx accel=%zu/%d hz=10\n", n, rc);
            }
            if (!gyro_stream_sent && __atomic_load_n(&gGyroFound, __ATOMIC_ACQUIRE)) {
                size_t n = elden_motion_sampling_request(tx, sizeof(tx), 4u, gGyroSuid, 10u, 0);
                int rc = (n > 0) ? elden_qrtr_port_send(gSscPort, kW2MotionOwner, kW2MotionEpoch, &gSscServer, tx, (uint32_t)n) : -22;
                gyro_stream_sent = 1u;
                mlog("\nELDEN_MOTION stream-tx gyro=%zu/%d hz=10\n", n, rc);
            }
        }
        IOSleep(250);
    }

    mlog("\nELDEN_MOTION summary adsp_stage=%d ssc_up=%u rx=%u accel_suid=%u gyro_suid=%u accel_samples=%u gyro_samples=%u hid=%u orient=%u\n",
         (int)native_adsp_stats[0],
         __atomic_load_n(&gSscServerUp, __ATOMIC_ACQUIRE),
         __atomic_load_n(&gSscRxCount, __ATOMIC_ACQUIRE),
         __atomic_load_n(&gAccelFound, __ATOMIC_ACQUIRE),
         __atomic_load_n(&gGyroFound, __ATOMIC_ACQUIRE),
         __atomic_load_n(&gAccelSamples, __ATOMIC_ACQUIRE),
         __atomic_load_n(&gGyroSamples, __ATOMIC_ACQUIRE),
         __atomic_load_n(&gHidEvents, __ATOMIC_ACQUIRE),
         gRotationReady);
    __atomic_store_n(&gWorkerDone, 1u, __ATOMIC_RELEASE);
    thread_terminate(current_thread());
}
}

extern "C" void elden_motion_w2_prepare(void) {
    unsigned emo = 0;
    PE_parse_boot_argn("emo", &emo, sizeof(emo));
    if (emo != 1) return;
    if (__atomic_exchange_n(&gPrepared, 1u, __ATOMIC_ACQ_REL)) return;
    gQrtrLock = IOLockAlloc();
    if (!gQrtrLock) return;
    EldenQrtrPortOps ops = {};
    ops.context = nullptr;
    ops.owner = kW2MotionOwner;
    ops.epoch = kW2MotionEpoch;
    ops.rx_intent_size = 2048u;
    ops.rx_intent_count = 8u;
    ops.lock = qrtr_lock_fn;
    ops.unlock = qrtr_unlock_fn;
    ops.admit = qrtr_admit_fn;
    ops.retire = qrtr_retire_fn;
    int rc = elden_qrtr_ports_prepare(&ops);
    mlog("\nELDEN_MOTION qrtr-prepare rc=%d\n", rc);
}

extern "C" void elden_motion_w2_start(void) {
    unsigned emo = 0;
    PE_parse_boot_argn("emo", &emo, sizeof(emo));
    if (emo != 1) return;
    if (__atomic_exchange_n(&gStarted, 1u, __ATOMIC_ACQ_REL)) return;
    thread_t t = nullptr;
    if (kernel_thread_start(eldenMotionWorker, nullptr, &t) == KERN_SUCCESS) {
        thread_deallocate(t);
    } else {
        mlog("\nELDEN_MOTION worker-start failed\n");
        __atomic_store_n(&gWorkerDone, 1u, __ATOMIC_RELEASE);
    }
}

extern "C" int elden_motion_stop_for_reboot(void) {
    unsigned emo = 0;
    PE_parse_boot_argn("emo", &emo, sizeof(emo));
    if (emo != 1) return 0;
    __atomic_store_n(&gStopping, 1u, __ATOMIC_RELEASE);
    if (gSscPort && __atomic_load_n(&gSscServerUp, __ATOMIC_ACQUIRE)) {
        (void)elden_qrtr_port_withdraw(gSscPort, kW2MotionOwner, kW2MotionEpoch, &gSscServer);
    }
    if (__atomic_load_n(&gStarted, __ATOMIC_ACQUIRE)) {
        for (unsigned i = 0; i < 30 && !__atomic_load_n(&gWorkerDone, __ATOMIC_ACQUIRE); ++i) {
            IOSleep(50);
        }
    }
    mlog("\nELDEN_MOTION stopped; maps retained\n");
    return 0;
}
