/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * Stage 5 Window 3 opt-in camera runtime probe & shutdown hook (gated by boot-arg eca=1).
 * Pure scalar ARM64, zero __mod_init_func, zero audio/motor/GPU.
 */
#include "CaptureSession.h"
#include "NativeClocks.h"
#include "Power.h"
#include "SharedI2c10.h"
#include "../EldenSmmu/SharedNative.h"
#include <IOKit/IOLib.h>
#include <kern/thread.h>
#include <pexpert/pexpert.h>
#include <stdarg.h>

extern "C" {
void elden_usb_log_putc(char);
int elden_smmu_w3_camera_info(EldenCameraNativeDma **dma_out, EldenSmmuNativeStatus *status_out,
                              uint64_t *owner_out, uint64_t *epoch_out);
}

namespace {
static uint32_t gStarted = 0;
static uint32_t gStopping = 0;
static uint32_t gWorkerDone = 0;

static uint64_t gOwner = 0;
static uint64_t gEpoch = 0;
static EldenCameraNativeDma *gDma = nullptr;
static EldenCameraPowerSession gPowerSession = {};
static uint32_t gPowerOpened = 0;
static EldenCameraNativeClocks *gClocks = nullptr;
static uint32_t gClocksOpened = 0;
static EldenCameraDmaCapture gDmaCapture = {};
static uint32_t gCaptureBound = 0;
static EldenCameraCaptureSession gSession = {};
static uint32_t gSessionBound = 0;
static uint32_t gSensorsActive[2] = {0, 0};

static void clog(const char *fmt, ...) {
    char buf[320];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    for (const char *p = buf; *p; ++p) elden_usb_log_putc(*p);
}

static int cam_power_admit(void *, uint64_t owner, uint64_t epoch, int cleanup) {
    if (owner != gOwner || epoch != gEpoch) return -116;
    if (!cleanup && __atomic_load_n(&gStopping, __ATOMIC_ACQUIRE)) return -19;
    return 0;
}

static int cam_power_inactive(void *, uint64_t owner, uint64_t epoch, unsigned sensor) {
    if (owner != gOwner || epoch != gEpoch || sensor > 1u) return -22;
    return __atomic_load_n(&gSensorsActive[sensor], __ATOMIC_ACQUIRE) ? -16 : 0;
}

static int cam_power_delay_us(void *, unsigned us) {
    IODelay(us);
    return 0;
}

static int cam_power_rail_unused(void *, uint64_t owner, uint64_t epoch, unsigned ldo) {
    if (owner != gOwner || epoch != gEpoch || ldo < 1u || ldo > 7u) return -22;
    return (__atomic_load_n(&gSensorsActive[0], __ATOMIC_ACQUIRE) ||
            __atomic_load_n(&gSensorsActive[1], __ATOMIC_ACQUIRE)) ? -16 : 0;
}

static int cam_clk_admit(void *, uint64_t owner, uint64_t epoch, unsigned) {
    if (owner != gOwner || epoch != gEpoch) return -116;
    return 0;
}
static int cam_clk_lock(void *, uint64_t owner, uint64_t epoch, int) {
    return (owner == gOwner && epoch == gEpoch) ? 0 : -116;
}
static int cam_clk_controllers(void *, uint64_t owner, uint64_t epoch, int) {
    return (owner == gOwner && epoch == gEpoch) ? 0 : -116;
}
static int cam_clk_dep(void *, uint64_t owner, uint64_t epoch, const EldenCameraClockRequest *, int, uint32_t *out) {
    if (owner != gOwner || epoch != gEpoch) return -116;
    if (out) *out = 1u;
    return 0;
}
static int cam_clk_consumer_idle(void *, uint64_t owner, uint64_t epoch, unsigned sensor, unsigned) {
    if (owner != gOwner || epoch != gEpoch || sensor > 1u) return -22;
    return __atomic_load_n(&gSensorsActive[sensor], __ATOMIC_ACQUIRE) ? -16 : 0;
}
static int cam_clk_sensor_idle(void *, uint64_t owner, uint64_t epoch, unsigned sensor) {
    if (owner != gOwner || epoch != gEpoch || sensor > 1u) return -22;
    return __atomic_load_n(&gSensorsActive[sensor], __ATOMIC_ACQUIRE) ? -16 : 0;
}
static int cam_clk_unused(void *, uint64_t owner, uint64_t epoch, unsigned) {
    if (owner != gOwner || epoch != gEpoch) return -116;
    return (__atomic_load_n(&gSensorsActive[0], __ATOMIC_ACQUIRE) ||
            __atomic_load_n(&gSensorsActive[1], __ATOMIC_ACQUIRE)) ? -16 : 0;
}

static int cam_board_admit(void *, uint64_t owner, uint64_t epoch, unsigned sensor, unsigned) {
    if (owner != gOwner || epoch != gEpoch || sensor > 1u) return -116;
    return 0;
}
static int cam_board_delay(void *, unsigned us) {
    IODelay(us);
    return 0;
}
static int cam_board_drain(void *, const EldenCameraPipelineConfig *) {
    return 0;
}
static int cam_board_buffer(void *, const EldenCameraPipelineConfig *, const EldenCameraBuffer *, int) {
    return 0;
}
static int cam_board_receiver_res(void *, const EldenCameraPipelineConfig *, int) {
    return 0;
}

static void camera_w3_worker(void *, wait_result_t) {
    clog("\nELDEN_CAMERA w3-worker begin\n");

    EldenSmmuNativeStatus smmu_st = {};
    int rc = elden_smmu_w3_camera_info(&gDma, &smmu_st, &gOwner, &gEpoch);
    if (rc || !gDma) {
        clog("\nELDEN_CAMERA smmu-info failed rc=%d\n", rc);
        __atomic_store_n(&gWorkerDone, 1u, __ATOMIC_RELEASE);
        return;
    }

    EldenCameraDmaView view = {};
    int vrc = elden_camera_dma_view(gDma, gOwner, gEpoch, &view);
    EldenCameraDmaStatus dst = {};
    (void)elden_camera_dma_status(gDma, &dst);
    clog("\nELDEN_CAMERA smmu ready=1 view_rc=%d sid=0x%x bank=%u slot=%u asid=%u bufs=%u iova=%llx fault=%u/%u\n",
         vrc, view.stream_id, view.lease.bank, view.lease.slot, view.lease.asid,
         view.count, (unsigned long long)view.iova, smmu_st.global_fault, smmu_st.faulted_groups);

    /* Open SharedI2c10 + WL2868C power session on the live EldenBacklight SE2 bus (bounded retry for boot order). */
    EldenCameraPowerOwner powner = {};
    powner.context = nullptr;
    powner.owner = gOwner;
    powner.epoch = gEpoch;
    powner.admit = cam_power_admit;
    powner.inactive = cam_power_inactive;
    powner.delay_us = cam_power_delay_us;
    powner.rail_unused = cam_power_rail_unused;

    int prc = -11;
    for (unsigned attempt = 0; attempt < 40u && !__atomic_load_n(&gStopping, __ATOMIC_ACQUIRE); ++attempt) {
        gPowerSession = {};
        prc = elden_camera_power_session_open(&gPowerSession, &powner);
        if (prc == 0) break;
        IOSleep(100);
    }
    if (prc == 0) {
        __atomic_store_n(&gPowerOpened, 1u, __ATOMIC_RELEASE);
        EldenCameraPowerStatus pst = {};
        (void)elden_camera_power_status(&gPowerSession.power, &pst);
        uint8_t chip_id = 0xffu, en_reg = 0xffu;
        int id_rc = elden_camera_i2c10_read(gPowerSession.bus.port, gOwner, gEpoch, 0x00u, &chip_id, 0);
        int en_rc = elden_camera_i2c10_read(gPowerSession.bus.port, gOwner, gEpoch, 0x0eu, &en_reg, 0);
        clog("\nELDEN_CAMERA shared-i2c10 open=0 wl2868c_id=0x%02x(rc=%d) en=0x%02x(rc=%d) orig_en=0x%02x ready=%u\n",
             chip_id, id_rc, en_reg, en_rc, pst.original_enable, pst.ready);
    } else {
        clog("\nELDEN_CAMERA shared-i2c10 open failed rc=%d\n", prc);
    }

    /* Open native camera clocks (CAMCC/BIST/TLMM) and bind DMA capture + CaptureSession. */
    EldenCameraNativeClockOwner cowner = {};
    cowner.context = nullptr;
    cowner.owner = gOwner;
    cowner.epoch = gEpoch;
    cowner.admit = cam_clk_admit;
    cowner.lock = cam_clk_lock;
    cowner.controllers = cam_clk_controllers;
    cowner.dependency = cam_clk_dep;
    cowner.consumer_idle = cam_clk_consumer_idle;
    cowner.sensor_idle = cam_clk_sensor_idle;
    cowner.root_unused = cam_clk_unused;
    cowner.domain_unused = cam_clk_unused;
    cowner.pins_unused = cam_clk_unused;

    int crc = elden_camera_native_clocks_open(&cowner, &gClocks);
    int pins_rc = -19;
    if (crc == 0 && gClocks) {
        __atomic_store_n(&gClocksOpened, 1u, __ATOMIC_RELEASE);
        pins_rc = elden_camera_native_pins_prepare(gClocks, gOwner, gEpoch);
    }
    clog("\nELDEN_CAMERA clocks open rc=%d ptr=%d pins_rc=%d\n", crc, gClocks ? 1 : 0, pins_rc);

    if (gPowerOpened && gClocksOpened && pins_rc == 0 && gDma) {
        EldenCameraBoardOwner bowner = {};
        bowner.context = nullptr;
        bowner.owner = gOwner;
        bowner.epoch = gEpoch;
        bowner.admit = cam_board_admit;
        bowner.delay_us = cam_board_delay;
        bowner.physical_drain = cam_board_drain;
        bowner.buffer = cam_board_buffer;
        bowner.receiver_resources = cam_board_receiver_res;

        int brc = elden_camera_dma_capture_bind(&gDmaCapture, gDma, gClocks, &gPowerSession, &bowner);
        if (brc == 0) __atomic_store_n(&gCaptureBound, 1u, __ATOMIC_RELEASE);
        int sbind = (brc == 0) ? elden_camera_capture_session_bind(&gSession, &gDmaCapture) : brc;
        if (sbind == 0) __atomic_store_n(&gSessionBound, 1u, __ATOMIC_RELEASE);
        clog("\nELDEN_CAMERA capture-session bind dma_rc=%d session_rc=%d owner=%llx epoch=%llu\n",
             brc, sbind, (unsigned long long)gOwner, (unsigned long long)gEpoch);
    }

    clog("\nELDEN_CAMERA w3-worker ready=1\n");
    __atomic_store_n(&gWorkerDone, 1u, __ATOMIC_RELEASE);
}
}

extern "C" void elden_camera_w3_start(void) {
    unsigned eca = 0;
    PE_parse_boot_argn("eca", &eca, sizeof(eca));
    if (eca != 1u) return;
    uint32_t expected = 0;
    if (!__atomic_compare_exchange_n(&gStarted, &expected, 1u, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return;
    thread_t th = THREAD_NULL;
    kern_return_t kr = kernel_thread_start(camera_w3_worker, nullptr, &th);
    if (kr == KERN_SUCCESS && th) {
        thread_deallocate(th);
    } else {
        clog("\nELDEN_CAMERA thread-start failed kr=%d\n", (int)kr);
        __atomic_store_n(&gWorkerDone, 1u, __ATOMIC_RELEASE);
    }
}

extern "C" int elden_camera_stop_for_reboot(void) {
    if (!__atomic_load_n(&gStarted, __ATOMIC_ACQUIRE)) return 0;
    __atomic_store_n(&gStopping, 1u, __ATOMIC_RELEASE);
    for (unsigned i = 0; i < 40u && !__atomic_load_n(&gWorkerDone, __ATOMIC_ACQUIRE); ++i) {
        IOSleep(50);
    }
    int s_rc = 0, c_rc = 0, p_rc = 0;
    if (__atomic_load_n(&gSessionBound, __ATOMIC_ACQUIRE)) {
        s_rc = elden_camera_capture_session_shutdown(&gSession);
    }
    if (__atomic_load_n(&gClocksOpened, __ATOMIC_ACQUIRE) && gClocks) {
        c_rc = elden_camera_native_clocks_stop(gClocks, gOwner, gEpoch);
    }
    if (__atomic_load_n(&gPowerOpened, __ATOMIC_ACQUIRE)) {
        p_rc = elden_camera_power_session_stop(&gPowerSession);
    }
    clog("\nELDEN_CAMERA stopped session_rc=%d clocks_rc=%d power_rc=%d\n", s_rc, c_rc, p_rc);
    return s_rc ? s_rc : (c_rc ? c_rc : p_rc);
}
