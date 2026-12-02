/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "W2MotionProbe.h"
#include "Core.h"
#include "Hid.h"
#include "Orientation.h"
#include "NativeMemory.h"
#include "QrtrPorts.h"
#include "SensorRuntime.h"
#include "NativeHid.h"
#include "AdspChannel.h"
#include "../EldenSmmu/SharedNative.h"
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <kern/thread.h>
#include <kern/clock.h>
#include <pexpert/pexpert.h>
#include <libkern/zlib.h>
#include <sys/param.h>
#include <sys/systm.h>
#include <sys/proc.h>
#include <sys/vnode.h>
#include <sys/uio.h>
#include <sys/fcntl.h>
#include <sys/namei.h>
#include <sys/mount.h>
#include <stdarg.h>
#ifdef ELDEN_MOTION_PACK_SEED
#include "EldenSensorPackSeed.h"
#endif

extern "C" {
void elden_usb_log_putc(char);
int elden_smmu_w2_sensor_info(EldenSensorNativeMemory **mem_out, EldenSmmuNativeStatus *status_out);
int elden_smmu_w2_sensor_owner_info(EldenSensorNativeMemory **mem_out, EldenSmmuNativeStatus *status_out, uint64_t *owner_out, uint64_t *epoch_out);
extern volatile int32_t native_adsp_stats[16];
extern volatile int native_owner_data_status;
}

#if !ELDEN_ADSP_REAL_EPOCH
/* Epoch-channel adapter over the sole already-linked AdspProbe.o registry. */
namespace {
struct EpochChanWrap {
    ShengAdspChannel *ch = nullptr;
    EldenAdspEpochClient client = {};
    void *user_ctx = nullptr;
    uint32_t epoch = 0;
    uint32_t connected = 0;
    uint32_t callbacks = 0;
    uint32_t closing = 0;
    uint32_t close_epoch = 0;
    uint32_t fenced = 0;
};
static EpochChanWrap gEpochWraps[4] = {};
static uint32_t gEpochWrapCount = 0;

static void wrap_state_cb(void *ctx, int up) {
    auto *w = static_cast<EpochChanWrap *>(ctx);
    if (!w || __atomic_load_n(&w->closing, __ATOMIC_ACQUIRE)) return;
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
    if (!w || __atomic_load_n(&w->closing, __ATOMIC_ACQUIRE)) return;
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
    w->closing = 0;
    w->close_epoch = 0;
    w->fenced = 0;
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
            out->closing = __atomic_load_n(&gEpochWraps[i].closing, __ATOMIC_ACQUIRE);
            uint32_t f = __atomic_load_n(&gEpochWraps[i].fenced, __ATOMIC_ACQUIRE);
            if (out->closing && !f && !out->callbacks) {
                __atomic_store_n(&gEpochWraps[i].fenced, 1u, __ATOMIC_RELEASE);
                f = 1u;
            }
            out->close_sent = out->closing;
            out->close_acked = f;
            out->peer_closed = f;
            out->fenced = f;
            return 0;
        }
    }
    return -2;
}

extern "C" int elden_adsp_channel_close(ShengAdspChannel *ch, uint32_t channel_epoch) {
    if (!ch) return -2;
    uint32_t n = __atomic_load_n(&gEpochWrapCount, __ATOMIC_ACQUIRE);
    if (n > 4u) n = 4u;
    for (uint32_t i = 0; i < n; ++i) {
        if (gEpochWraps[i].ch == ch) {
            gEpochWraps[i].close_epoch = channel_epoch;
            __atomic_store_n(&gEpochWraps[i].closing, 1u, __ATOMIC_RELEASE);
            if (!__atomic_load_n(&gEpochWraps[i].callbacks, __ATOMIC_ACQUIRE)) {
                __atomic_store_n(&gEpochWraps[i].fenced, 1u, __ATOMIC_RELEASE);
            }
            return 0;
        }
    }
    return -2;
}
#endif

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

/* ---- emo=2: Factory-cal pack.bin staging + EldenSensorRuntime (FastRPC + SSC + icm4x6xa_0) ---- */
static uint64_t gEmo2Owner = 0;
static uint64_t gEmo2Epoch = 0;
static uint64_t gEmo2CookieSeq = 0;
static uint32_t gEmo2Adopted = 0;
static EldenMotionNativeProducer gEmo2HidProducer = {};
static uint32_t gEmo2HidStarted = 0;
static uint32_t gEmo2HidBound = 0;
static uint32_t gEmo2AccelSamples = 0;
static uint32_t gEmo2GyroSamples = 0;
static uint32_t gEmo2RpcQuiet = 0;
static uint32_t gEmo2SuidEnumCount = 0;
static EldenMotionRotation gEmo2Rotation = {};

static uint32_t emo2_isqrt64(uint64_t x) {
    uint64_t r = 0, bit = 1ULL << 62;
    while (bit > x) bit >>= 2;
    while (bit) {
        if (x >= r + bit) { x -= r + bit; r = (r >> 1) + bit; }
        else r >>= 1;
        bit >>= 2;
    }
    return (uint32_t)r;
}

static int32_t emo2_f32_to_q16(uint32_t bits) {
    int exponent = (int)((bits >> 23) & 255u);
    if (exponent == 255) return INT32_MIN;
    if (!exponent) return 0;
    uint64_t product = (uint64_t)((bits & 0x7fffffu) | 0x800000u) * 65536ULL;
    int shift = exponent - 150;
    uint64_t v = 0;
    if (shift >= 0) {
        if (shift > 7) return INT32_MIN;
        v = product << shift;
    } else if (shift > -64) {
        v = (product + (1ULL << (-shift - 1))) >> -shift;
    }
    if (v > INT32_MAX) return INT32_MIN;
    return (bits >> 31) ? -(int32_t)v : (int32_t)v;
}

static int emo2_admit(void *, uint64_t owner, uint64_t epoch, int cleanup) {
    if (owner != gEmo2Owner || epoch != gEmo2Epoch) return -116;
    if (!cleanup && __atomic_load_n(&gStopping, __ATOMIC_ACQUIRE)) return -19;
    return 0;
}
static int emo2_pack_admit(void *, uint64_t owner, uint64_t epoch, const EldenSensorPackIdentity *, int cleanup) {
    return emo2_admit(nullptr, owner, epoch, cleanup);
}
static int emo2_reserve_cookie(void *, uint64_t owner, uint64_t epoch, uint64_t *out) {
    if (owner != gEmo2Owner || epoch != gEmo2Epoch || !out) return -116;
    uint64_t seq = __atomic_add_fetch(&gEmo2CookieSeq, 1ULL, __ATOMIC_ACQ_REL);
    *out = (seq << 4) | 2ULL; /* low 4 bits = 2 (sensors PD) */
    return 0;
}
static int emo2_complete_cookie(void *, uint64_t owner, uint64_t epoch, uint64_t cookie) {
    if (owner != gEmo2Owner || epoch != gEmo2Epoch || (cookie & 15ULL) != 2ULL) return -116;
    return 0;
}
static int emo2_retire_adsp(void *, uint64_t owner, uint64_t epoch, uint32_t, int) {
    return (owner == gEmo2Owner && epoch == gEmo2Epoch) ? 0 : -116;
}
static void emo2_rpc_trace(void *, const char *msg) {
    if (msg && *msg) {
        mlog("\nELDEN_MOTION_EMO2 rpc: %s\n", msg);
        const char *needle = "rpc quiet";
        for (const char *p = msg; *p; ++p) {
            unsigned k = 0;
            while (needle[k] && p[k] == needle[k]) ++k;
            if (!needle[k]) {
                __atomic_store_n(&gEmo2RpcQuiet, 1u, __ATOMIC_RELEASE);
                break;
            }
        }
    }
}
static int emo2_dummy_reserve(void *, uint64_t, uint64_t, const EldenSensorMemoryConfig *, EldenSensorMemoryLease *) { return -16; }
static int emo2_dummy_install(void *, uint64_t, uint64_t, const EldenSensorMemoryView *) { return -16; }
static int emo2_dummy_observe(void *, uint64_t, uint64_t, const EldenSensorMemoryView *, int) { return 0; }
static int emo2_dummy_withdraw(void *, uint64_t, uint64_t, const EldenSensorMemoryView *) { return 0; }

static int emo2_board_qualify(void *, uint64_t owner, uint64_t epoch, unsigned kind,
                              const EldenSscAttrs *attrs, EldenMotionSpec *out) {
    if (owner != gEmo2Owner || epoch != gEmo2Epoch || !attrs || !out) return -116;
    mlog("\nELDEN_MOTION_EMO2 qualify kind=%u name=%s vendor=%s type=%s rates=%u ranges=%u avail=%u phys=%u\n",
         kind, attrs->name, attrs->vendor, attrs->type, attrs->rate_count, attrs->range_count,
         attrs->available, attrs->physical);
    if (!attrs->available || !attrs->range_count) return -13;
    out->kind = kind;
    out->unit = (kind == EldenMotionAccel) ? EldenMotionMetersPerSecond2 : EldenMotionRadiansPerSecond;
    /* Exact HA2A1PT2 icm4x6xa_0_platform.orient = (+x, -y, -z), det = +1.
     * Under sheng-fb-rotate=1/3 or compact alias sfr=1/3 (90-degree logical landscape), apply +/-90 deg
     * Z-rotation even permutation (all SO(3), det = +1):
     *   rotate=0 -> { 1, -2, -3}
     *   rotate=1 -> { 2,  1, -3}  (Rz(+90) * diag(1,-1,-1))
     *   rotate=3 -> {-2, -1, -3}  (Rz(-90) * diag(1,-1,-1)) */
    unsigned fb_rot = 0;
    if (!PE_parse_boot_argn("sheng-fb-rotate", &fb_rot, sizeof(fb_rot))) {
        PE_parse_boot_argn("sfr", &fb_rot, sizeof(fb_rot));
    }
    if (fb_rot == 1) {
        out->mount[0] = 2;
        out->mount[1] = 1;
        out->mount[2] = -3;
    } else if (fb_rot == 3) {
        out->mount[0] = -2;
        out->mount[1] = -1;
        out->mount[2] = -3;
    } else {
        out->mount[0] = 1;
        out->mount[1] = -2;
        out->mount[2] = -3;
    }
    mlog("\nELDEN_MOTION_EMO2 mount kind=%u fb_rot=%u mount=%d,%d,%d\n",
         kind, (fb_rot == 1 || fb_rot == 3) ? fb_rot : 0U, (int)out->mount[0], (int)out->mount[1], (int)out->mount[2]);
    int32_t lo = emo2_f32_to_q16(attrs->ranges[0][0]);
    int32_t hi = emo2_f32_to_q16(attrs->ranges[0][1]);
    if (lo == INT32_MIN || hi == INT32_MIN) return -84;
    int64_t maxv = -(int64_t)lo;
    if (hi > maxv) maxv = hi;
    if (maxv <= 0 || maxv > 1000LL * 65536LL) return -22;
    out->max_abs_q16 = (int32_t)maxv;
    return 0;
}

static int emo2_board_map_time(void *, uint64_t owner, uint64_t epoch, uint64_t ssc_ticks, uint64_t *mach_ticks) {
    if (owner != gEmo2Owner || epoch != gEmo2Epoch || !ssc_ticks || !mach_ticks) return -22;
    /* SM8750 ADSP SSC QTimer and AP cntpct_el0 share the same 19.2 MHz Always-On counter */
    *mach_ticks = ssc_ticks;
    return 0;
}

#ifdef ELDEN_MOTION_PACK_SEED
static voidpf emo2_zalloc(voidpf, uInt items, uInt size) {
    size_t bytes = (size_t)items * size + 16u;
    uint8_t *blk = (uint8_t *)IOMallocData(bytes);
    if (!blk) return Z_NULL;
    bzero(blk, bytes);
    memcpy(blk, &bytes, sizeof(bytes));
    return blk + 16u;
}
static void emo2_zfree(voidpf, voidpf addr) {
    if (!addr) return;
    uint8_t *blk = (uint8_t *)addr - 16u;
    size_t bytes = 0;
    memcpy(&bytes, blk, sizeof(bytes));
    IOFreeData(blk, bytes);
}
static int emo2_ensure_dir(const char *parent_path, const char *child_name, vfs_context_t ctx) {
    char full[128];
    snprintf(full, sizeof(full), "%s/%s", parent_path, child_name);
    vnode_t existing = NULLVP;
    if (vnode_lookup(full, VNODE_LOOKUP_NOFOLLOW, &existing, ctx) == 0 && existing) {
        vnode_put(existing);
        return 0;
    }
    vnode_t dvp = NULLVP;
    int err = vnode_lookup(parent_path, VNODE_LOOKUP_NOFOLLOW, &dvp, ctx);
    if (err || !dvp) return err ? err : ENOENT;
    struct componentname cn;
    bzero(&cn, sizeof(cn));
    cn.cn_nameiop = CREATE;
    cn.cn_flags = ISLASTCN;
    cn.cn_pnbuf = (char *)child_name;
    cn.cn_pnlen = (int)strlen(child_name) + 1;
    cn.cn_nameptr = (char *)child_name;
    cn.cn_namelen = (int)strlen(child_name);
    struct vnode_attr va;
    VATTR_INIT(&va);
    VATTR_SET(&va, va_type, VDIR);
    VATTR_SET(&va, va_mode, 0755);
    VATTR_SET(&va, va_uid, 0);
    VATTR_SET(&va, va_gid, 0);
    vnode_t svp = NULLVP;
    err = VNOP_MKDIR(dvp, &svp, &cn, &va, ctx);
    if (svp) vnode_put(svp);
    vnode_put(dvp);
    return (err == EEXIST) ? 0 : err;
}
static int emo2_stage_pack_bin(void) {
    vfs_context_t ctx = vfs_context_kernel();
    int err = emo2_ensure_dir("/private/var", "ngpu", ctx);
    if (!err) err = emo2_ensure_dir("/private/var/ngpu", "sensors", ctx);
    if (err) {
        mlog("\nELDEN_MOTION_EMO2 stage-dir err=%d\n", err);
        return err;
    }
    const char *path = "/private/var/ngpu/sensors/pack.bin";
    vnode_t vp = NULLVP;
    if (vnode_open(path, FREAD | O_NOFOLLOW, 0, 0, &vp, ctx) == 0 && vp) {
        struct vnode_attr va;
        VATTR_INIT(&va);
        VATTR_WANTED(&va, va_data_size);
        VATTR_WANTED(&va, va_mode);
        VATTR_WANTED(&va, va_uid);
        VATTR_WANTED(&va, va_gid);
        bool ok = (vnode_getattr(vp, &va, ctx) == 0 &&
                   va.va_data_size == ELDEN_PACK_RAW_BYTES &&
                   (va.va_mode & 07777) == 0444 &&
                   va.va_uid == 0 && va.va_gid == 0);
        vnode_close(vp, FREAD, ctx);
        if (ok) {
            mlog("\nELDEN_MOTION_EMO2 pack-staged cached=1 bytes=%u mode=0444\n", ELDEN_PACK_RAW_BYTES);
            return 0;
        }
    }
    uint8_t *raw = (uint8_t *)IOMallocData(ELDEN_PACK_RAW_BYTES);
    if (!raw) return ENOMEM;
    z_stream zs;
    bzero(&zs, sizeof(zs));
    zs.zalloc = emo2_zalloc;
    zs.zfree = emo2_zfree;
    zs.next_in = (Bytef *)(uintptr_t)elden_sensor_pack_seed_zlib;
    zs.avail_in = (uInt)sizeof(elden_sensor_pack_seed_zlib);
    zs.next_out = raw;
    zs.avail_out = (uInt)ELDEN_PACK_RAW_BYTES;
    int zrc = inflateInit(&zs);
    int fin = (zrc == Z_OK) ? inflate(&zs, Z_FINISH) : zrc;
    if (zrc == Z_OK) inflateEnd(&zs);
    if (fin != Z_STREAM_END || zs.total_out != ELDEN_PACK_RAW_BYTES) {
        IOFreeData(raw, ELDEN_PACK_RAW_BYTES);
        mlog("\nELDEN_MOTION_EMO2 inflate-err zrc=%d fin=%d out=%lu\n", zrc, fin, (unsigned long)zs.total_out);
        return EINVAL;
    }
    vp = NULLVP;
    err = vnode_open(path, O_CREAT | FWRITE | O_NOFOLLOW, 0644, 0, &vp, ctx);
    if (!err && vp) {
        struct vnode_attr va;
        VATTR_INIT(&va);
        VATTR_SET(&va, va_mode, 0644);
        (void)vnode_setattr(vp, &va, ctx);
        int resid = 0;
        err = vn_rdwr(UIO_WRITE, vp, (caddr_t)raw, (int)ELDEN_PACK_RAW_BYTES, 0,
                      UIO_SYSSPACE, IO_NOAUTH | IO_UNIT, vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx));
        if (!err && resid) err = EIO;
        if (!err) {
            VATTR_INIT(&va);
            VATTR_SET(&va, va_data_size, ELDEN_PACK_RAW_BYTES);
            VATTR_SET(&va, va_uid, 0);
            VATTR_SET(&va, va_gid, 0);
            VATTR_SET(&va, va_mode, 0444);
            err = vnode_setattr(vp, &va, ctx);
        }
        if (!err) err = VNOP_FSYNC(vp, MNT_WAIT, ctx);
        int cerr = vnode_close(vp, FWRITE, ctx);
        if (!err) err = cerr;
    }
    IOFreeData(raw, ELDEN_PACK_RAW_BYTES);
    mlog("\nELDEN_MOTION_EMO2 pack-staged cached=0 bytes=%u err=%d mode=0444\n", ELDEN_PACK_RAW_BYTES, err);
    return err;
}
#endif

static void eldenMotionEmo2Worker(void *, wait_result_t) {
    for (unsigned i = 0; i < 120 && !__atomic_load_n(&gStopping, __ATOMIC_ACQUIRE); ++i) {
        if (native_owner_data_status == 0) break;
        IOSleep(250);
    }
    mlog("\nELDEN_MOTION_EMO2 data_status=%d adopted=%u adsp_stage=%d\n",
         native_owner_data_status, gEmo2Adopted, (int)native_adsp_stats[0]);
#ifdef ELDEN_MOTION_PACK_SEED
    if (native_owner_data_status == 0 && !__atomic_load_n(&gStopping, __ATOMIC_ACQUIRE)) {
        (void)emo2_stage_pack_bin();
    }
#endif
    if (gEmo2Adopted && !__atomic_load_n(&gStopping, __ATOMIC_ACQUIRE)) {
        int rc = elden_sensor_runtime_start(gEmo2Owner, gEmo2Epoch);
        mlog("\nELDEN_MOTION_EMO2 runtime-start rc=%d\n", rc);
    }
    uint32_t last_stage = 0, last_pack = 0, last_mstage = 0;
    int32_t last_rpc = -999;
    uint32_t requery_sent = 0, last_calls = 0, last_opens = 0, stable_ticks = 0, quiet_ticks = 0;
    for (unsigned i = 0; i < 240 && !__atomic_load_n(&gStopping, __ATOMIC_ACQUIRE); ++i) {
        EldenSensorRuntimeStatus st = {};
        if (elden_sensor_runtime_status(&st) == 0) {
            if (st.stage != last_stage || st.pack.state != last_pack ||
                st.rpc.stage != last_rpc || st.motion.stage != last_mstage || (i % 10 == 0)) {
                last_stage = st.stage;
                last_pack = st.pack.state;
                last_rpc = st.rpc.stage;
                last_mstage = st.motion.stage;
                mlog("\nELDEN_MOTION_EMO2 status stage=%u err=%d ep=%u bind=%u list=%u pack=%u(err=%d,bytes=%llu) rpc=%d(err=%d,calls=%u,opens=%u,reads=%u,miss=%u) motion=%u(err=%d,rerr=%d,pkts=%u,samp=%u)\n",
                     st.stage, st.runtime_error, st.endpoint_open, st.binding_open, st.listener_ready,
                     st.pack.state, st.pack.error, (unsigned long long)st.pack.bytes,
                     st.rpc.stage, st.rpc.error, st.rpc.calls, st.rpc.opens, st.rpc.reads, st.rpc.missing,
                     st.motion.stage, st.motion.error, st.motion.runtime_error, st.motion.packets, st.motion.samples);
            }
            if (st.rpc.opens >= 100u && st.motion.stage >= 2u) {
                if (st.rpc.calls == last_calls && st.rpc.opens == last_opens) {
                    ++stable_ticks;
                } else {
                    stable_ticks = 0u;
                }
                if (__atomic_load_n(&gEmo2RpcQuiet, __ATOMIC_ACQUIRE)) {
                    ++quiet_ticks;
                }
                if (!requery_sent && !st.motion.hid_started && (quiet_ticks >= 3u || stable_ticks >= 4u)) {
                    int rrc = elden_motion_native_ssc_requery(gEmo2Owner, gEmo2Epoch);
                    requery_sent = 1u;
                    mlog("\nELDEN_MOTION_EMO2 requery-tx opens=%u calls=%u quiet=%u stable=%u rc=%d\n",
                         st.rpc.opens, st.rpc.calls, quiet_ticks, stable_ticks, rrc);
                }
            }
            last_calls = st.rpc.calls;
            last_opens = st.rpc.opens;
        }
        IOSleep(500);
    }
    __atomic_store_n(&gWorkerDone, 1u, __ATOMIC_RELEASE);
    thread_terminate(current_thread());
}
}

extern "C" void elden_motion_emo2_log_suid(const char *dtype, unsigned count, unsigned more, uint64_t hi, uint64_t lo) {
    if (!dtype) dtype = "";
    if (dtype[0] == '<' && dtype[1] == 'S') {
        mlog("\nELDEN_MOTION_EMO2 suid-enum DONE total=%u\n",
             __atomic_load_n(&gEmo2SuidEnumCount, __ATOMIC_ACQUIRE));
        return;
    }
    uint32_t idx = __atomic_add_fetch(&gEmo2SuidEnumCount, 1u, __ATOMIC_ACQ_REL);
    mlog("\nELDEN_MOTION_EMO2 suid-enum #%u type=%s count=%u more=%u suid=%016llx:%016llx\n",
         idx, dtype, count, more, (unsigned long long)hi, (unsigned long long)lo);
}

extern "C" void elden_motion_emo2_log_pkt(const char *tag, int rc, unsigned conn, const uint8_t *data, uint32_t size) {
    char hex[76];
    unsigned show = size < 24u ? size : 24u;
    static const char kHex[] = "0123456789abcdef";
    unsigned pos = 0;
    for (unsigned i = 0; i < show && data && pos + 3 < sizeof(hex); ++i) {
        if (i) hex[pos++] = ' ';
        hex[pos++] = kHex[(data[i] >> 4) & 0xfu];
        hex[pos++] = kHex[data[i] & 0xfu];
    }
    hex[pos] = 0;
    mlog("\nELDEN_MOTION_EMO2 %s conn=%u rc=%d len=%u hdr=[%s]\n",
         tag ? tag : "pkt", conn, rc, size, hex);
}


extern "C" int elden_motion_native_hid_start(const EldenMotionNativeProducer *p) {
    if (!p || !p->demand) return -22;
    gEmo2HidProducer = *p;
    __atomic_store_n(&gEmo2HidStarted, 1u, __ATOMIC_RELEASE);
    mlog("\nELDEN_MOTION_EMO2 hid-start accel_suid=%016llx:%016llx gyro_suid=%016llx:%016llx\n",
         (unsigned long long)p->suid[0].high, (unsigned long long)p->suid[0].low,
         (unsigned long long)p->suid[1].high, (unsigned long long)p->suid[1].low);
    return 0;
}

extern "C" int elden_motion_native_hid_bind(uint64_t owner, uint64_t epoch) {
    if (!__atomic_load_n(&gEmo2HidStarted, __ATOMIC_ACQUIRE)) return -19;
    if (owner != gEmo2HidProducer.owner || epoch != gEmo2HidProducer.epoch) return -116;
    uint32_t expected = 0;
    if (__atomic_compare_exchange_n(&gEmo2HidBound, &expected, 1u, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        int rc1 = gEmo2HidProducer.demand(gEmo2HidProducer.context, owner, epoch, EldenMotionAccel, 10u);
        int rc2 = gEmo2HidProducer.demand(gEmo2HidProducer.context, owner, epoch, EldenMotionGyro, 10u);
        mlog("\nELDEN_MOTION_EMO2 hid-bind demand10hz accel_rc=%d gyro_rc=%d\n", rc1, rc2);
    }
    return 1;
}

extern "C" int elden_motion_native_hid_packet(const EldenMotionSample *s) {
    if (!s) return -22;
    if (s->kind == EldenMotionAccel) {
        uint32_t cnt = __atomic_add_fetch(&gEmo2AccelSamples, 1u, __ATOMIC_ACQ_REL);
        int32_t axis = 0;
        (void)elden_motion_rotation(&gEmo2Rotation, s, 300000u, &axis);
        if (cnt <= 8u || (cnt % 50u == 0u)) {
            int64_t x = s->q16[0], y = s->q16[1], z = s->q16[2];
            uint64_t mag_q16 = emo2_isqrt64((uint64_t)(x * x + y * y + z * z));
            uint32_t mag_mms2 = (uint32_t)((mag_q16 * 1000ULL) >> 16);
            mlog("\nELDEN_MOTION_EMO2 sample kind=accel n=%u q16=%d,%d,%d mag_mms2=%u ts=%llu rot=%d\n",
                 cnt, s->q16[0], s->q16[1], s->q16[2], mag_mms2,
                 (unsigned long long)s->timestamp_ticks, axis);
        }
    } else if (s->kind == EldenMotionGyro) {
        uint32_t cnt = __atomic_add_fetch(&gEmo2GyroSamples, 1u, __ATOMIC_ACQ_REL);
        if (cnt <= 8u || (cnt % 50u == 0u)) {
            mlog("\nELDEN_MOTION_EMO2 sample kind=gyro n=%u q16=%d,%d,%d ts=%llu\n",
                 cnt, s->q16[0], s->q16[1], s->q16[2],
                 (unsigned long long)s->timestamp_ticks);
        }
    }
    return 0;
}

extern "C" int elden_motion_native_hid_stop(uint64_t owner, uint64_t epoch) {
    if (__atomic_load_n(&gEmo2HidStarted, __ATOMIC_ACQUIRE) &&
        owner == gEmo2HidProducer.owner && epoch == gEmo2HidProducer.epoch && gEmo2HidProducer.demand) {
        (void)gEmo2HidProducer.demand(gEmo2HidProducer.context, owner, epoch, EldenMotionAccel, 0u);
        (void)gEmo2HidProducer.demand(gEmo2HidProducer.context, owner, epoch, EldenMotionGyro, 0u);
    }
    return 0;
}

extern "C" void elden_motion_w2_prepare(void) {
    unsigned emo = 0;
    PE_parse_boot_argn("emo", &emo, sizeof(emo));
    if (emo != 1 && emo != 2) return;
    if (__atomic_exchange_n(&gPrepared, 1u, __ATOMIC_ACQ_REL)) return;
    gQrtrLock = IOLockAlloc();
    if (!gQrtrLock) return;
    if (emo == 2) {
        EldenSensorNativeMemory *smem = nullptr;
        EldenSmmuNativeStatus ns = {};
        int irc = elden_smmu_w2_sensor_owner_info(&smem, &ns, &gEmo2Owner, &gEmo2Epoch);
        if (irc || !smem || !gEmo2Owner || !gEmo2Epoch) {
            mlog("\nELDEN_MOTION_EMO2 smmu-info failed rc=%d\n", irc);
            return;
        }
        EldenSensorRuntimeConfig cfg = {};
        cfg.memory = { 0x40000000ULL, (2u << 20) + 4096u, 3u, 1u };
        cfg.memory_owner = { nullptr, gEmo2Owner, gEmo2Epoch, emo2_admit, emo2_dummy_reserve, emo2_dummy_install, emo2_dummy_observe, emo2_dummy_withdraw, nullptr };
        cfg.adsp = { nullptr, gEmo2Owner, gEmo2Epoch, emo2_admit, emo2_reserve_cookie, emo2_complete_cookie, emo2_retire_adsp, emo2_rpc_trace };
        cfg.rpc_intent_size = 2048u;
        cfg.rpc_intent_count = 8u;
        cfg.qrtr = { nullptr, gEmo2Owner, gEmo2Epoch, 2048u, 8u, qrtr_lock_fn, qrtr_unlock_fn, emo2_admit, qrtr_retire_fn };
        cfg.pack = { nullptr, gEmo2Owner, gEmo2Epoch, emo2_pack_admit };
#ifdef ELDEN_MOTION_PACK_SEED
        cfg.seal = elden_sensor_pack_seal;
#endif
        cfg.board = { nullptr, emo2_admit, emo2_board_qualify, emo2_board_map_time, 500000u, 20000u, {0, 0} };
        int rc = elden_sensor_runtime_adopt(&cfg, smem);
        gEmo2Adopted = (rc == 0) ? 1u : 0u;
        mlog("\nELDEN_MOTION_EMO2 adopt rc=%d owner=%llx epoch=%llu groups=%u routes=%u fault=%u/%u\n",
             rc, (unsigned long long)gEmo2Owner, (unsigned long long)gEmo2Epoch,
             ns.shared.groups, ns.shared.route_count, ns.global_fault, ns.faulted_groups);
        return;
    }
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
    if (emo != 1 && emo != 2) return;
    if (__atomic_exchange_n(&gStarted, 1u, __ATOMIC_ACQ_REL)) return;
    thread_t t = nullptr;
    thread_continue_t fn = (emo == 2) ? eldenMotionEmo2Worker : eldenMotionWorker;
    if (kernel_thread_start(fn, nullptr, &t) == KERN_SUCCESS) {
        thread_deallocate(t);
    } else {
        mlog("\nELDEN_MOTION worker-start failed\n");
        __atomic_store_n(&gWorkerDone, 1u, __ATOMIC_RELEASE);
    }
}

extern "C" int elden_motion_stop_for_reboot(void) {
    unsigned emo = 0;
    PE_parse_boot_argn("emo", &emo, sizeof(emo));
    if (emo != 1 && emo != 2) return 0;
    __atomic_store_n(&gStopping, 1u, __ATOMIC_RELEASE);
    if (emo == 2) {
        int ok = elden_sensor_runtime_recovery_stop();
        if (__atomic_load_n(&gStarted, __ATOMIC_ACQUIRE)) {
            for (unsigned i = 0; i < 30 && !__atomic_load_n(&gWorkerDone, __ATOMIC_ACQUIRE); ++i) {
                IOSleep(50);
            }
        }
        mlog("\nELDEN_MOTION_EMO2 stopped ok=%d accel=%u gyro=%u; maps retained\n",
             ok, __atomic_load_n(&gEmo2AccelSamples, __ATOMIC_ACQUIRE), __atomic_load_n(&gEmo2GyroSamples, __ATOMIC_ACQUIRE));
        return 0;
    }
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
