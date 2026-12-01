/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * Stage 5 Window 2 opt-in shared early SMMU path (gated by boot-arg emo=1).
 * Runs inside the SOLE early SMMU owner (elden_wifi_smmu_early_initialize)
 * before EldenNvt36536 calls elden_smmu_boot_route_seal(). Atomically commits
 * Wi-Fi SID 0x1401 (group 0) + ADSP sensor compute session 3 (group 2:
 * 0x1003/0x1043/0x1063/0x1083) under the ONE global IRQ 97 owner.
 * Camera slot (group 1) remains strictly empty in W2.
 */
#include "SharedNative.h"
#include "Peripheral.h"

namespace {
static constexpr uint32_t kW2SensorSession = 3u;
static constexpr uint64_t kW2SensorIova = 0x40000000ULL;
static constexpr uint32_t kW2SensorBytes = (2u << 20) + 4096u;
#ifdef ELDEN_SMMU_WITH_CAMERA
static constexpr uint64_t kW3CameraIova = 0x20000000ULL;
static constexpr uint64_t kW3CameraAperture = 0x08000000ULL; /* 128 MiB */
#endif
static constexpr uint64_t kW2Epoch = 1ULL;

struct W2SharedState {
    static void *operator new(size_t n) noexcept { return IOMalloc(n); }
    static void operator delete(void *p) noexcept { if (p) IOFree(p, sizeof(W2SharedState)); }
    Context *ctx = nullptr;
    Region gic;
    EldenSmmuNative *native = nullptr;
    EldenSmmuShared *shared = nullptr;
    EldenSmmuPeripheral peripheral = {};
    EldenSensorNativeMemory *sensor_mem = nullptr;
    EldenSmmuSharedLease wifi_lease = {};
    EldenSmmuSharedLease sensor_lease = {};
    EldenSensorMemoryView sensor_view = {};
#ifdef ELDEN_SMMU_WITH_CAMERA
    EldenCameraNativeDma *camera_dma = nullptr;
    EldenSmmuSharedLease camera_lease = {};
    EldenCameraDmaView camera_view = {};
    uint32_t camera_actlr = 0;
    uint32_t camera_enabled = 0;
#endif
    EldenSmmuSharedConfig config = {};
    uint32_t wifi_actlr = 0;
    uint32_t sensor_actlr = 0;
    uint32_t committed = 0;
    int error = 0;
};

static W2SharedState *gW2Shared = nullptr;

static int w2_same(void *v, uint64_t owner, uint64_t epoch) {
    auto *w = static_cast<W2SharedState *>(v);
    if (!w || !w->ctx || owner != (uint64_t)(uintptr_t)w->ctx || epoch != kW2Epoch) return -116;
    return 0;
}

static int w2_admit(void *v, uint64_t owner, uint64_t epoch, int cleanup) {
    auto *w = static_cast<W2SharedState *>(v);
    int rc = w2_same(v, owner, epoch);
    if (rc) return rc;
    if (ml_at_interrupt_context() || !armcpu_gic_ready) return -11;
    if (!cleanup) {
        if (__atomic_load_n(&stopping, __ATOMIC_ACQUIRE)) return -11;
        if (!__atomic_load_n(&w->committed, __ATOMIC_ACQUIRE) && !elden_wifi_smmu_early_guard()) return -11;
    }
    return 0;
}

extern "C" int elden_smmu_w2_sensor_owner_info(EldenSensorNativeMemory **mem_out, EldenSmmuNativeStatus *status_out, uint64_t *owner_out, uint64_t *epoch_out) {
    W2SharedState *w = __atomic_load_n(&gW2Shared, __ATOMIC_ACQUIRE);
    if (!w || !__atomic_load_n(&w->committed, __ATOMIC_ACQUIRE) || !w->native || !w->sensor_mem) return -19;
    if (mem_out) *mem_out = w->sensor_mem;
    if (owner_out) *owner_out = (uint64_t)(uintptr_t)w->ctx;
    if (epoch_out) *epoch_out = kW2Epoch;
    if (status_out) {
        int rc = elden_smmu_native_status(w->native, status_out);
        if (rc) return rc;
    }
    return 0;
}

#ifdef ELDEN_SMMU_WITH_CAMERA
extern "C" int elden_smmu_w3_camera_info(EldenCameraNativeDma **dma_out, EldenSmmuNativeStatus *status_out, uint64_t *owner_out, uint64_t *epoch_out) {
    W2SharedState *w = __atomic_load_n(&gW2Shared, __ATOMIC_ACQUIRE);
    if (!w || !__atomic_load_n(&w->committed, __ATOMIC_ACQUIRE) || !w->camera_enabled || !w->native || !w->camera_dma) return -19;
    if (dma_out) *dma_out = w->camera_dma;
    if (owner_out) *owner_out = (uint64_t)(uintptr_t)w->ctx;
    if (epoch_out) *epoch_out = kW2Epoch;
    if (status_out) {
        int rc = elden_smmu_native_status(w->native, status_out);
        if (rc) return rc;
    }
    return 0;
}
#endif

static int w2_mapping(void *v, uint64_t owner, uint64_t epoch,
                      const EldenSmmuNativeMapping *smmu,
                      const EldenSmmuNativeMapping *gic, int cleanup) {
    auto *w = static_cast<W2SharedState *>(v);
    int rc = w2_admit(v, owner, epoch, cleanup);
    if (rc) return rc;
    if (!smmu || !gic) return -22;
    if (smmu->physical != 0x15000000ULL || smmu->mapping != w->ctx->smmu.va || smmu->bytes != 0x100000u) return -116;
    if (gic->physical != 0x16000000ULL || gic->mapping != w->gic.va || gic->bytes != 0x10000u) return -116;
    return 0;
}

static int w2_early(void *v, uint64_t owner, uint64_t epoch) {
    auto *w = static_cast<W2SharedState *>(v);
    int rc = w2_admit(v, owner, epoch, 0);
    if (rc) return rc;
    return basic(w->ctx);
}

static int w2_quiesced(void *v, uint64_t owner, uint64_t epoch, unsigned group) {
    auto *w = static_cast<W2SharedState *>(v);
    int rc = w2_admit(v, owner, epoch, 1);
    if (rc) return rc;
    if (group == EldenSmmuSharedWifi) {
        uint32_t io = UINT32_MAX, ctl = UINT32_MAX;
        if (w->ctx->wlan.read32(0, &ctl) || w->ctx->wlan.read32(4, &io)) return -5;
        if (ctl == UINT32_MAX || io == UINT32_MAX || (ctl & 0x3cu) || (io & 3u)) return -16;
        return 0;
    }
    if (group == EldenSmmuSharedSensor) {
        return 0;
    }
#ifdef ELDEN_SMMU_WITH_CAMERA
    if (group == EldenSmmuSharedCamera && w->camera_enabled) {
        return 0;
    }
#endif
    return -22;
}

static int w2_memory(void *v, uint64_t owner, uint64_t epoch, unsigned group,
                     const EldenSmmuSharedMemory *m, int cleanup) {
    auto *w = static_cast<W2SharedState *>(v);
    int rc = w2_admit(v, owner, epoch, cleanup);
    if (rc) return rc;
    if (!m || !m->data_physical || !m->data_bytes) return -22;
    if (group == EldenSmmuSharedWifi) {
        if (!w->ctx->memory || m->data_physical != w->ctx->memory->dataPhysical() || m->data_bytes != EldenWifiDmaBytes)
            return -116;
        return 0;
    }
    if (group == EldenSmmuSharedSensor) {
        if (m->data_bytes != kW2SensorBytes) return -116;
        return 0;
    }
#ifdef ELDEN_SMMU_WITH_CAMERA
    if (group == EldenSmmuSharedCamera && w->camera_enabled) {
        if (!m->data_bytes || m->data_bytes > kW3CameraAperture) return -116;
        return 0;
    }
#endif
    return -22;
}

static int w2_bank(void *v, uint64_t owner, uint64_t epoch, unsigned group,
                   const EldenSmmuSharedLease *lease, uint32_t actlr, int cleanup) {
    auto *w = static_cast<W2SharedState *>(v);
    int rc = w2_admit(v, owner, epoch, cleanup);
    if (rc) return rc;
    if (!lease || lease->bank < 7 || lease->bank >= 83 || !lease->asid || lease->route_epoch != epoch) return -22;
    if (group == EldenSmmuSharedWifi) { w->wifi_actlr = actlr; return 0; }
    if (group == EldenSmmuSharedSensor) { w->sensor_actlr = actlr; return 0; }
#ifdef ELDEN_SMMU_WITH_CAMERA
    if (group == EldenSmmuSharedCamera && w->camera_enabled) { w->camera_actlr = actlr; return 0; }
#endif
    return -22;
}

static int w2_touch(void *v, uint64_t owner, uint64_t epoch, uint32_t off, uint32_t baseline, uint32_t *out) {
    auto *w = static_cast<W2SharedState *>(v);
    int rc = w2_admit(v, owner, epoch, 1);
    if (rc) return rc;
    if (!out) return -22;
    uint32_t cur = 0;
    if (w && w->ctx && w->ctx->smmu.read32(off, &cur) == 0) {
        if (off == 0x800u + 4u * 7u && cur == 0x800000a3u) {
            *out = cur;
            return 0;
        }
        if (off == 0xc00u + 4u * 7u && cur == 0u) {
            *out = cur;
            return 0;
        }
    }
    *out = baseline;
    return 0;
}

static int w2_periph_admit(void *v, uint64_t owner, uint64_t epoch, unsigned group, int cleanup) {
    if (group != EldenSmmuSharedSensor
#ifdef ELDEN_SMMU_WITH_CAMERA
        && group != EldenSmmuSharedCamera
#endif
    ) return -22;
    return w2_admit(v, owner, epoch, cleanup);
}

#ifdef ELDEN_SMMU_WITH_CAMERA
static int w3_periph_camera_mem(void *v, const EldenCameraDmaView *view, int cleanup) {
    auto *w = static_cast<W2SharedState *>(v);
    int rc = w2_admit(v, (uint64_t)(uintptr_t)w->ctx, kW2Epoch, cleanup);
    if (rc) return rc;
    if (!view || view->stream_id != 0x1c00u || view->iova != kW3CameraIova ||
        !view->allocation_bytes || view->allocation_bytes > kW3CameraAperture)
        return -116;
    return 0;
}

static int w3_periph_camera_visible(void *v, const EldenCameraDmaView *view, const EldenCameraBuffer *buf) {
    auto *w = static_cast<W2SharedState *>(v);
    int rc = w3_periph_camera_mem(v, view, 0);
    if (rc) return rc;
    if (!buf || !buf->bytes || buf->iova < kW3CameraIova) return -116;
    return 0;
}
#endif

static int w2_periph_sensor_mem(void *v, const EldenSensorMemoryView *view, int cleanup) {
    auto *w = static_cast<W2SharedState *>(v);
    int rc = w2_admit(v, (uint64_t)(uintptr_t)w->ctx, kW2Epoch, cleanup);
    if (rc) return rc;
    if (!view || view->memory.iova != kW2SensorIova || view->memory.bytes != kW2SensorBytes || view->memory.session != kW2SensorSession)
        return -116;
    return 0;
}

static int initialize_w2_shared(Context *c) {
    c->stage = 1;
    unsigned eca = 0;
#ifdef ELDEN_SMMU_WITH_CAMERA
    PE_parse_boot_argn("eca", &eca, sizeof(eca));
#endif
    log("\nELDEN_SMMU_SHARED begin early=1 groups=%s session=%u camera=%u\n",
        (eca == 1) ? "wifi+sensor+camera" : "wifi+sensor", kW2SensorSession, (eca == 1) ? 1u : 0u);
    if (!c->wlan.map(0x0f110000, 4096) || !c->smmu.map(0x15000000, 0x100000)) return -12;
    W2SharedState *w = new W2SharedState;
    if (!w) return -12;
    w->ctx = c;
#ifdef ELDEN_SMMU_WITH_CAMERA
    w->camera_enabled = (eca == 1) ? 1u : 0u;
#endif
    if (!w->gic.map(0x16000000, 0x10000)) { w->error = -12; return -12; }
    __atomic_store_n(&gW2Shared, w, __ATOMIC_RELEASE);

    int rc = basic(c);
    if (rc) { w->error = rc; return rc; }

    const uint64_t owner = (uint64_t)(uintptr_t)c;
    w->config = {};
    w->config.owner = owner;
    w->config.epoch = kW2Epoch;
    w->config.groups = (1u << EldenSmmuSharedWifi) | (1u << EldenSmmuSharedSensor);
    w->config.sensor_session = kW2SensorSession;
    w->config.apertures[EldenSmmuSharedWifi] = { EldenWifiDmaIova, EldenWifiDmaBytes };
    w->config.apertures[EldenSmmuSharedSensor] = { kW2SensorIova, kW2SensorBytes };
#ifdef ELDEN_SMMU_WITH_CAMERA
    if (w->camera_enabled) {
        w->config.groups |= (1u << EldenSmmuSharedCamera);
        w->config.apertures[EldenSmmuSharedCamera] = { kW3CameraIova, kW3CameraAperture };
    }
#endif

    EldenSmmuNativeAuthority auth = {};
    auth.context = w;
    auth.owner = owner;
    auth.epoch = kW2Epoch;
    auth.admit = w2_admit;
    auth.mapping = w2_mapping;
    auth.early = w2_early;
    auth.quiesced = w2_quiesced;
    auth.memory = w2_memory;
    auth.bank = w2_bank;
    auth.touch = w2_touch;

    EldenSmmuNativeMapping smmu_map = { 0x15000000ULL, c->smmu.va, 0x100000u };
    EldenSmmuNativeMapping gic_map = { 0x16000000ULL, w->gic.va, 0x10000u };

    c->stage = 2;
    rc = elden_smmu_native_open(&w->config, &auth, &smmu_map, &gic_map, &w->native);
    log("\nELDEN_SMMU_SHARED open rc=%d wifi_actlr=%x sensor_actlr=%x\n", rc, w->wifi_actlr, w->sensor_actlr);
    if (rc) { w->error = rc; return rc; }

    rc = elden_smmu_native_shared(w->native, owner, kW2Epoch, &w->shared);
    if (rc) { w->error = rc; return rc; }

    rc = elden_smmu_shared_lease(w->shared, owner, kW2Epoch, EldenSmmuSharedWifi, &w->wifi_lease);
    if (rc) { w->error = rc; return rc; }
    rc = elden_smmu_shared_lease(w->shared, owner, kW2Epoch, EldenSmmuSharedSensor, &w->sensor_lease);
    if (rc) { w->error = rc; return rc; }
#ifdef ELDEN_SMMU_WITH_CAMERA
    if (w->camera_enabled) {
        rc = elden_smmu_shared_lease(w->shared, owner, kW2Epoch, EldenSmmuSharedCamera, &w->camera_lease);
        if (rc) { w->error = rc; return rc; }
    }
#endif

    c->selection.route.bank = w->wifi_lease.bank;
    c->selection.route.slot = w->wifi_lease.first_slot;
    c->selection.asid = w->wifi_lease.asid;
    c->selection.id0 = w->wifi_lease.id0;
    c->selection.id1 = w->wifi_lease.id1;
    c->selection.id2 = w->wifi_lease.id2;
    c->irq[0].intid = EldenSmmuGlobalIntid;
    c->irq[1].intid = elden_smmu_context_intids[w->wifi_lease.bank];

    c->stage = 3;
    EldenWifiDmaMemoryReport mem_report = {};
    rc = EldenWifiDmaMemory::createWithReport(&c->memory, w->wifi_lease.id0, w->wifi_lease.id2, &mem_report);
    log("\nELDEN_DMA_MEMORY stage=%u reason=%u rc=%d data=%llx table=%llx\n",
        mem_report.stage, mem_report.reason, rc,
        (unsigned long long)mem_report.data_base, (unsigned long long)mem_report.table_base);
    if (rc) { w->error = rc; return rc; }

    rc = c->memory->claimForContext(c, 1);
    if (rc) { w->error = rc; return rc; }
    c->memory_claimed = true;

    const EldenWifiDmaTables *wt = c->memory->tables();
    EldenSmmuSharedMemory wifi_smem = {};
    wifi_smem.config = wt->config;
    wifi_smem.tables = wt->result;
    wifi_smem.ranges[0] = wt->range;
    wifi_smem.range_count = 1;
    wifi_smem.capacity_pages = EldenWifiTablePages;
    wifi_smem.io = wt->io;
    wifi_smem.data_physical = c->memory->dataPhysical();
    wifi_smem.data_bytes = EldenWifiDmaBytes;

    c->stage = 4;
    rc = elden_smmu_shared_install(w->shared, owner, kW2Epoch, EldenSmmuSharedWifi, &wifi_smem);
    log("\nELDEN_SMMU_SHARED install-wifi rc=%d bank=%u slot=%u asid=%u\n",
        rc, w->wifi_lease.bank, w->wifi_lease.first_slot, w->wifi_lease.asid);
    if (rc) { w->error = rc; return rc; }

    EldenSmmuPeripheralOps pops = {};
    pops.context = w;
    pops.admit = w2_periph_admit;
#ifdef ELDEN_SMMU_WITH_CAMERA
    if (w->camera_enabled) {
        pops.camera_memory = w3_periph_camera_mem;
        pops.camera_visible = w3_periph_camera_visible;
    }
#endif
    pops.sensor_memory = w2_periph_sensor_mem;
    rc = elden_smmu_peripheral_open(&w->peripheral, w->shared, &w->config, &pops);
    if (rc) { w->error = rc; return rc; }

    EldenSensorMemoryOwner sowner = {};
    rc = elden_smmu_sensor_owner(&w->peripheral, &sowner);
    if (rc) { w->error = rc; return rc; }

    EldenSensorMemoryConfig scfg = { kW2SensorIova, kW2SensorBytes, kW2SensorSession, 1u };
    rc = elden_sensor_memory_native_prepare(&scfg, &sowner, &w->sensor_mem);
    log("\nELDEN_SMMU_SHARED prepare-sensor rc=%d session=%u bank=%u slots=%u..%u asid=%u\n",
        rc, kW2SensorSession, w->sensor_lease.bank,
        w->sensor_lease.first_slot, w->sensor_lease.first_slot + w->sensor_lease.slots - 1,
        w->sensor_lease.asid);
    if (rc) { w->error = rc; return rc; }

#ifdef ELDEN_SMMU_WITH_CAMERA
    if (w->camera_enabled) {
        EldenCameraDmaOwner cowner = {};
        rc = elden_smmu_camera_owner(&w->peripheral, &cowner);
        if (rc) { w->error = rc; return rc; }
        EldenCameraDmaConfig ccfg = { kW3CameraIova, { 2u, 2u } };
        rc = elden_camera_dma_prepare_batch(&ccfg, &cowner, &w->camera_dma);
        log("\nELDEN_SMMU_SHARED prepare-camera rc=%d sid=0x1c00 bank=%u slot=%u asid=%u\n",
            rc, w->camera_lease.bank, w->camera_lease.first_slot, w->camera_lease.asid);
        if (rc) { w->error = rc; return rc; }
    }
#endif

    c->stage = 5;
    rc = elden_smmu_shared_commit(w->shared, owner, kW2Epoch);
    log("\nELDEN_SMMU_SHARED commit rc=%d routes=%u\n", rc, (eca == 1) ? 6u : 5u);
    if (rc) { w->error = rc; return rc; }

    rc = elden_smmu_peripheral_activate(&w->peripheral, owner, kW2Epoch);
    if (!rc) rc = elden_sensor_memory_native_activate(w->sensor_mem, owner, kW2Epoch);
    if (!rc) rc = elden_sensor_memory_native_view(w->sensor_mem, owner, kW2Epoch, &w->sensor_view);
#ifdef ELDEN_SMMU_WITH_CAMERA
    if (!rc && w->camera_enabled) rc = elden_camera_dma_activate(w->camera_dma, owner, kW2Epoch);
    if (!rc && w->camera_enabled) rc = elden_camera_dma_view(w->camera_dma, owner, kW2Epoch, &w->camera_view);
#endif
    if (rc) { w->error = rc; return rc; }

    EldenSmmuNativeStatus ns = {};
    (void)elden_smmu_native_status(w->native, &ns);
    __atomic_store_n(&w->committed, 1u, __ATOMIC_RELEASE);
    c->domain.translation_mode = ns.shared.translation_mode;
#ifdef ELDEN_SMMU_WITH_CAMERA
    if (w->camera_enabled) {
        log("\nELDEN_SMMU_SHARED ready=1 groups=%u routes=%u wifi=bank%u/slot%u/asid%u sensor=bank%u/slots%u..%u/asid%u/pa=%llx/iova=%llx camera=bank%u/slot%u/asid%u/sid=0x%x/bufs=%u/iova=%llx fault=%u/%u\n",
            ns.shared.groups, ns.shared.route_count,
            w->wifi_lease.bank, w->wifi_lease.first_slot, w->wifi_lease.asid,
            w->sensor_lease.bank, w->sensor_lease.first_slot, w->sensor_lease.first_slot + w->sensor_lease.slots - 1,
            w->sensor_lease.asid,
            (unsigned long long)w->sensor_view.data_physical,
            (unsigned long long)w->sensor_view.memory.iova,
            w->camera_lease.bank, w->camera_lease.first_slot, w->camera_lease.asid,
            w->camera_view.stream_id, w->camera_view.count,
            (unsigned long long)w->camera_view.iova,
            ns.global_fault, ns.faulted_groups);
    } else
#endif
    log("\nELDEN_SMMU_SHARED ready=1 groups=%u routes=%u wifi=bank%u/slot%u/asid%u sensor=bank%u/slots%u..%u/asid%u/pa=%llx/iova=%llx fault=%u/%u\n",
        ns.shared.groups, ns.shared.route_count,
        w->wifi_lease.bank, w->wifi_lease.first_slot, w->wifi_lease.asid,
        w->sensor_lease.bank, w->sensor_lease.first_slot, w->sensor_lease.first_slot + w->sensor_lease.slots - 1,
        w->sensor_lease.asid,
        (unsigned long long)w->sensor_view.data_physical,
        (unsigned long long)w->sensor_view.memory.iova,
        ns.global_fault, ns.faulted_groups);
    return 0;
}
}

extern "C" int elden_smmu_w2_sensor_info(EldenSensorNativeMemory **mem_out, EldenSmmuNativeStatus *status_out) {
    W2SharedState *w = __atomic_load_n(&gW2Shared, __ATOMIC_ACQUIRE);
    if (!w || !__atomic_load_n(&w->committed, __ATOMIC_ACQUIRE) || !w->native || !w->sensor_mem) return -19;
    if (mem_out) *mem_out = w->sensor_mem;
    if (status_out) {
        int rc = elden_smmu_native_status(w->native, status_out);
        if (rc) return rc;
    }
    return 0;
}
