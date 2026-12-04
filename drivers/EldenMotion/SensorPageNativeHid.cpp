/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Wave 25: Real iPadOS 17 Sensor Page IOHIDDevice publisher for EldenMotion.
 * Publishes 0x20/0x73 (Accel), 0x20/0x7a (Gyro), and 0x20/0x8a (Device
 * Orientation with 0xff00/0x23 -> 0xff15/0x02 64-bit mach_absolute_time()).
 * Pure scalar ARM64 (-target-feature -neon -fp-armv8); zero __mod_init_func
 * (stripped via llvm-objcopy and invoked explicitly via preModLoad/postModLoad). */
#include "OriginalHidDeviceABI.h"
#include "SensorPageHid.h"
#include "NativeHid.h"
#include "Hid.h"
#include "Core.h"
#if defined(__has_include)
#if __has_include("MotionOriginalAbi.h")
#include "MotionOriginalAbi.h"
#endif
#endif
/* Qualified iPadOS 17 (21H461) IOHIDEvent / IOHIDEventDriver ABI targets
 * (verified in lab/records/motion-hid-20261119/closure.json). */
#ifndef ELDEN_MOTION_ACCEL_EVENT
#define ELDEN_MOTION_ACCEL_EVENT 0xfffffff004afb970ULL
#endif
#ifndef ELDEN_MOTION_GYRO_EVENT
#define ELDEN_MOTION_GYRO_EVENT 0xfffffff004afb9c8ULL
#endif
#ifndef ELDEN_MOTION_DRIVER_DISPATCH
#define ELDEN_MOTION_DRIVER_DISPATCH 0xfffffff004aface8ULL
#endif
#ifndef ELDEN_MOTION_DRIVER_SET_PROPERTIES
#define ELDEN_MOTION_DRIVER_SET_PROPERTIES 0xfffffff004af5988ULL
#endif
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOWorkLoop.h>
#include <IOKit/IOTimerEventSource.h>
#include <IOKit/IOLib.h>
#include <libkern/c++/OSArray.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSIterator.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSString.h>
#include <kern/clock.h>
#include <mach/kmod.h>
#include <pexpert/pexpert.h>
#include <stdarg.h>

class IOCatalogue;
extern IOCatalogue *gIOCatalogue;
extern "C" bool elden_sensor_catalogue_add(IOCatalogue *, OSArray *, bool) __asm__("__ZN11IOCatalogue10addDriversEP7OSArrayb");
extern kmod_info_t g_kernel_kmod_info;

extern "C" {
void elden_usb_log_putc(char);
kern_return_t OSKextLoadKextWithIdentifier(const char *);
boolean_t ml_at_interrupt_context(void);
void elden_sensor_page_hid_static_init(void) __asm__("__GLOBAL__sub_I_SensorPageNativeHid.cpp");
}

class EldenSensorPageHid;

namespace {

static void hlog(const char *fmt, ...) {
    char buf[320];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    for (const char *p = buf; *p; ++p) elden_usb_log_putc(*p);
}

static uint64_t now_ms_monotonic(void) {
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns / 1000000ULL;
}

static uint32_t isqrt64(uint64_t x) {
    uint64_t r = 0, bit = 1ULL << 62;
    while (bit > x) bit >>= 2;
    while (bit) {
        if (x >= r + bit) { x -= r + bit; r = (r >> 1) + bit; }
        else r >>= 1;
        bit >>= 2;
    }
    return (uint32_t)r;
}

struct ReportArg {
    const uint8_t *bytes;
    uint32_t length;
};

static IORegistryEntry *findEventDriver(IORegistryEntry *parent, unsigned depth) {
    if (!parent || !depth) return nullptr;
    OSIterator *it = parent->getChildIterator(gIOServicePlane);
    if (!it) return nullptr;
    IORegistryEntry *found = nullptr;
    unsigned count = 0;
    while (OSObject *child = it->getNextObject()) {
        if (++count > 32u) break;
        IORegistryEntry *entry = OSDynamicCast(IORegistryEntry, child);
        if (!entry) continue;
        if (entry->metaCast("IOHIDEventDriver")) {
            found = entry;
            break;
        }
        found = findEventDriver(entry, depth - 1u);
        if (found) break;
    }
    it->release();
    return found;
}

static unsigned countDriverClients(IORegistryEntry *driver) {
    if (!driver) return 0;
    unsigned clients = 0;
    OSIterator *it = driver->getChildIterator(gIOServicePlane);
    if (!it) return 0;
    while (it->getNextObject()) {
        if (clients < 255u) ++clients;
    }
    it->release();
    return clients;
}

static void stampEventDriver(IORegistryEntry *driver, unsigned kind) {
    if (!driver) return;
    IORegistryEntry *targets[2] = { driver, driver->getParentEntry(gIOServicePlane) };
    if (kind == ELDEN_SENSOR_HID_ORIENT) {
        OSArray *pairs = OSArray::withCapacity(1);
        if (pairs) {
            OSDictionary *pair = OSDictionary::withCapacity(2);
            OSNumber *page = OSNumber::withNumber(0x20ULL, 32);
            OSNumber *usage = OSNumber::withNumber(0x8aULL, 32);
            if (pair && page && usage) {
                pair->setObject("DeviceUsagePage", page);
                pair->setObject("DeviceUsage", usage);
                pairs->setObject(pair);
            }
            OSSafeReleaseNULL(page);
            OSSafeReleaseNULL(usage);
            OSSafeReleaseNULL(pair);
        }
        for (unsigned i = 0; i < 2u; ++i) {
            IORegistryEntry *t = targets[i];
            if (!t) continue;
            t->setProperty("Built-In", kOSBooleanTrue);
            t->setProperty("PrimaryUsagePage", 0x20ULL, 32);
            t->setProperty("PrimaryUsage", 0x8aULL, 32);
            if (pairs) t->setProperty("DeviceUsagePairs", pairs);
        }
        OSSafeReleaseNULL(pairs);
        return;
    }
    const unsigned appleUsage = (kind == ELDEN_SENSOR_HID_ACCEL) ? 3u : 9u;
    const unsigned sensorUsage = (kind == ELDEN_SENSOR_HID_ACCEL) ? 0x73u : 0x7au;
    OSArray *pairs = OSArray::withCapacity(2);
    const unsigned values[2][2] = { { 0xff00u, appleUsage }, { 0x20u, sensorUsage } };
    for (unsigned i = 0; pairs && i < 2u; ++i) {
        OSDictionary *pair = OSDictionary::withCapacity(2);
        OSNumber *page = OSNumber::withNumber((unsigned long long)values[i][0], 32);
        OSNumber *usage = OSNumber::withNumber((unsigned long long)values[i][1], 32);
        if (pair && page && usage) {
            pair->setObject("DeviceUsagePage", page);
            pair->setObject("DeviceUsage", usage);
            pairs->setObject(pair);
        }
        OSSafeReleaseNULL(page);
        OSSafeReleaseNULL(usage);
        OSSafeReleaseNULL(pair);
    }
    for (unsigned i = 0; i < 2u; ++i) {
        IORegistryEntry *t = targets[i];
        if (!t) continue;
        t->setProperty("Built-In", kOSBooleanTrue);
        t->setProperty("PrimaryUsagePage", 0xff00ULL, 32);
        t->setProperty("PrimaryUsage", (unsigned long long)appleUsage, 32);
        if (pairs) t->setProperty("DeviceUsagePairs", pairs);
    }
    OSSafeReleaseNULL(pairs);
}

static const char *kindName(unsigned kind) {
    if (kind == ELDEN_SENSOR_HID_ACCEL) return "accel";
    if (kind == ELDEN_SENSOR_HID_GYRO) return "gyro";
    if (kind == ELDEN_SENSOR_HID_ORIENT) return "orient";
    return "unknown";
}

static constexpr uint32_t kEldenSensorVendorID = 0x17efu;
static constexpr uint32_t kEldenSensorProbeScore = 10000u;

static uint32_t sensorProductId(unsigned kind) {
    if (kind == ELDEN_SENSOR_HID_ACCEL) return 0x5105u;
    if (kind == ELDEN_SENSOR_HID_GYRO) return 0x5106u;
    return 0x5107u;
}

static uint32_t sensorPrimaryUsagePage(unsigned kind) {
    return (kind == ELDEN_SENSOR_HID_ORIENT) ? 0x20u : 0xff00u;
}

static uint32_t sensorPrimaryUsage(unsigned kind) {
    if (kind == ELDEN_SENSOR_HID_ACCEL) return 0x03u;
    if (kind == ELDEN_SENSOR_HID_GYRO) return 0x09u;
    return 0x8au;
}

static OSArray *buildDeviceUsagePairs(unsigned kind) {
    if (kind == ELDEN_SENSOR_HID_ORIENT) {
        OSArray *pairs = OSArray::withCapacity(1);
        OSDictionary *pair = OSDictionary::withCapacity(2);
        OSNumber *page = OSNumber::withNumber(0x20ULL, 32);
        OSNumber *usage = OSNumber::withNumber(0x8aULL, 32);
        if (pairs && pair && page && usage) {
            pair->setObject("DeviceUsagePage", page);
            pair->setObject("DeviceUsage", usage);
            pairs->setObject(pair);
        } else {
            OSSafeReleaseNULL(pairs);
        }
        OSSafeReleaseNULL(page);
        OSSafeReleaseNULL(usage);
        OSSafeReleaseNULL(pair);
        return pairs;
    }
    const unsigned appleUsage = (kind == ELDEN_SENSOR_HID_ACCEL) ? 0x03u : 0x09u;
    const unsigned sensorUsage = (kind == ELDEN_SENSOR_HID_ACCEL) ? 0x73u : 0x7au;
    const unsigned values[2][2] = { { 0xff00u, appleUsage }, { 0x20u, sensorUsage } };
    OSArray *pairs = OSArray::withCapacity(2);
    for (unsigned i = 0; pairs && i < 2u; ++i) {
        OSDictionary *pair = OSDictionary::withCapacity(2);
        OSNumber *page = OSNumber::withNumber((unsigned long long)values[i][0], 32);
        OSNumber *usage = OSNumber::withNumber((unsigned long long)values[i][1], 32);
        if (pair && page && usage) {
            pair->setObject("DeviceUsagePage", page);
            pair->setObject("DeviceUsage", usage);
            pairs->setObject(pair);
        }
        OSSafeReleaseNULL(page);
        OSSafeReleaseNULL(usage);
        OSSafeReleaseNULL(pair);
    }
    return pairs;
}

static bool registerSensorEventDriverPersonality(unsigned kind) {
    static bool registered[ELDEN_SENSOR_HID_COUNT] = {};
    if (kind >= ELDEN_SENSOR_HID_COUNT) return false;
    if (registered[kind]) return true;
    if (!gIOCatalogue) return false;
    const uint32_t pid = sensorProductId(kind);
    const uint32_t usagePage = sensorPrimaryUsagePage(kind);
    const uint32_t usage = sensorPrimaryUsage(kind);
    OSDictionary *dict = OSDictionary::withCapacity(12);
    OSDictionary *pair = OSDictionary::withCapacity(2);
    OSArray *pairs = OSArray::withCapacity(1);
    OSArray *personalities = OSArray::withCapacity(1);
    const OSNumber *pageNum = OSNumber::withNumber((unsigned long long)usagePage, 32);
    const OSNumber *usageNum = OSNumber::withNumber((unsigned long long)usage, 32);
    const OSNumber *vendorNum = OSNumber::withNumber((unsigned long long)kEldenSensorVendorID, 32);
    const OSNumber *productNum = OSNumber::withNumber((unsigned long long)pid, 32);
    const OSNumber *scoreNum = OSNumber::withNumber((unsigned long long)kEldenSensorProbeScore, 32);
    const OSString *ioClass = OSString::withCString("IOHIDEventDriver");
    const OSString *provider = OSString::withCString("IOHIDInterface");
    const OSString *bundle = OSString::withCString("com.apple.iokit.IOHIDFamily");
    bool ok = dict && pair && pairs && personalities && pageNum && usageNum &&
              vendorNum && productNum && scoreNum && ioClass && provider && bundle;
    if (ok) {
        ok = pair->setObject("DeviceUsagePage", pageNum) &&
             pair->setObject("DeviceUsage", usageNum) &&
             pairs->setObject(pair) &&
             dict->setObject("IOClass", ioClass) &&
             dict->setObject("IOProviderClass", provider) &&
             dict->setObject("CFBundleIdentifier", bundle) &&
             dict->setObject("IOProbeScore", scoreNum) &&
             dict->setObject("VendorID", vendorNum) &&
             dict->setObject("ProductID", productNum) &&
             dict->setObject("DeviceUsagePairs", pairs) &&
             dict->setObject("PrimaryUsagePage", pageNum) &&
             dict->setObject("PrimaryUsage", usageNum) &&
             dict->setObject("Built-In", kOSBooleanTrue) &&
             personalities->setObject(dict) &&
             elden_sensor_catalogue_add(gIOCatalogue, personalities, false);
    }
    OSSafeReleaseNULL(personalities); OSSafeReleaseNULL(dict); OSSafeReleaseNULL(pair); OSSafeReleaseNULL(pairs);
    OSSafeReleaseNULL(pageNum); OSSafeReleaseNULL(usageNum); OSSafeReleaseNULL(vendorNum); OSSafeReleaseNULL(productNum);
    OSSafeReleaseNULL(scoreNum); OSSafeReleaseNULL(ioClass); OSSafeReleaseNULL(provider); OSSafeReleaseNULL(bundle);
    if (ok) registered[kind] = true;
    hlog("\nELDEN_MOTION_PERSONALITY kind=%u(%s) add=%u score=%u vid=0x%04x pid=0x%04x usage=0x%04x,0x%02x\n",
         kind, kindName(kind), (unsigned)ok, (unsigned)kEldenSensorProbeScore,
         (unsigned)kEldenSensorVendorID, (unsigned)pid, (unsigned)usagePage, (unsigned)usage);
    return ok;
}

struct SensorHidStats {
    uint32_t published;
    uint32_t bound;
    uint32_t clients;
    uint32_t sent;
    uint32_t errors;
    uint32_t dropped_no_driver;
    uint32_t last_rc;
};

using MotionEventFn = OSObject *(*)(uint64_t, int32_t, int32_t, int32_t, uint32_t, uint32_t, uint32_t, uint32_t);
using DispatchEventFn = void (*)(IOService *, OSObject *, uint32_t);
using MotionSetPropertiesFn = IOReturn (*)(IOService *, OSObject *);

static SensorHidStats gStats[ELDEN_SENSOR_HID_COUNT] = {};
static EldenMotionNativeProducer gProducer = {};
static EldenOrientState gOrientState = {};
static EldenMotionRotation gLegacyRotation = {};
static uint32_t gStarted = 0;
static uint32_t gBoundDemand = 0;
static uint32_t gStopping = 0;
static uint32_t gAccelSamples = 0;
static uint32_t gGyroSamples = 0;
static uint32_t gOrientDelivered = 0;
static uint64_t gOrientLastKeepaliveMs = 0;
static uintptr_t gHookTable[222] = {};
static uintptr_t *gOrigVptr = nullptr;
static uint32_t gHookState = 0; /* 0=uninit, 1=init, 2=ready */

static IOReturn intervalHook(IOService *drv, OSObject *object);

static bool installDriverIntervalHook(IOService *drv) {
    if (!drv) return false;
    uintptr_t *vptr = *(uintptr_t **)drv;
    if (!vptr) return false;
    if (vptr == gHookTable + 2) return true;
    if (vptr[44] != (uintptr_t)ELDEN_MOTION_DRIVER_SET_PROPERTIES) return false;
    uint32_t st = __atomic_load_n(&gHookState, __ATOMIC_ACQUIRE);
    if (st == 0u && __atomic_compare_exchange_n(&gHookState, &st, 1u, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        for (unsigned i = 0; i < 222u; ++i) gHookTable[i] = vptr[(int)i - 2];
        gHookTable[46] = (uintptr_t)&intervalHook; /* slot 44 = setProperties */
        __atomic_store_n(&gOrigVptr, vptr, __ATOMIC_RELEASE);
        __atomic_store_n(&gHookState, 2u, __ATOMIC_RELEASE);
    } else {
        while (__atomic_load_n(&gHookState, __ATOMIC_ACQUIRE) != 2u) {}
        if (vptr != __atomic_load_n(&gOrigVptr, __ATOMIC_ACQUIRE)) return false;
    }
    __atomic_store_n((uintptr_t **)drv, gHookTable + 2, __ATOMIC_RELEASE);
    return true;
}

} // namespace

class EldenSensorPageHid final : public IOHIDDevice {
    OSDeclareDefaultStructors(EldenSensorPageHid)
    IOTimerEventSource *timer = nullptr;
    bool driverBound = false;
public:
    IOWorkLoop *loop = nullptr;
    IOService *driver = nullptr;
    uint64_t last_ticks = 0;
    uint32_t sequence = 0;
    uint32_t last_hz = 0;
    uint32_t closed = 0;
    unsigned kind = ELDEN_SENSOR_HID_ACCEL;

    IOWorkLoop *getWorkLoop() const override { return loop; }

    OSString *newTransportString() const override {
        return OSString::withCString("SPU");
    }

    OSString *newProductString() const override {
        if (kind == ELDEN_SENSOR_HID_ACCEL) return OSString::withCString("Elden Accelerometer");
        if (kind == ELDEN_SENSOR_HID_GYRO) return OSString::withCString("Elden Gyroscope");
        return OSString::withCString("Elden Device Orientation");
    }

    IOReturn newReportDescriptor(IOMemoryDescriptor **out) const override {
        if (!out) return kIOReturnBadArgument;
        *out = nullptr;
        if (kind == ELDEN_SENSOR_HID_ACCEL || kind == ELDEN_SENSOR_HID_GYRO) {
            uint32_t size = 0;
            const uint8_t *p = elden_motion_hid_descriptor(kind + 1u, &size);
            if (!p || !size) return kIOReturnBadArgument;
            *out = IOBufferMemoryDescriptor::withBytes(p, size, kIODirectionNone);
            return *out ? kIOReturnSuccess : kIOReturnNoMemory;
        }
        uint8_t desc[ELDEN_SENSOR_MAX_DESC_BYTES];
        size_t len = elden_sensor_hid_build_descriptor(kind, 0, desc, sizeof(desc));
        if (!len) return kIOReturnBadArgument;
        *out = IOBufferMemoryDescriptor::withBytes(desc, len, kIODirectionNone);
        return *out ? kIOReturnSuccess : kIOReturnNoMemory;
    }

    bool ensureDriverBound() {
        if (driverBound) {
            IORegistryEntry *drv = findEventDriver(this, 4);
            if (drv) __atomic_store_n(&gStats[kind].clients, countDriverClients(drv), __ATOMIC_RELAXED);
            return true;
        }
        IORegistryEntry *drv = findEventDriver(this, 4);
        if (!drv) return false;
        stampEventDriver(drv, kind);
        bool hooked = false;
        if (kind == ELDEN_SENSOR_HID_ACCEL || kind == ELDEN_SENSOR_HID_GYRO) {
            IOService *svc = OSDynamicCast(IOService, drv);
            if (!svc) return false;
            hooked = installDriverIntervalHook(svc);
            svc->retain();
            __atomic_store_n(&driver, svc, __ATOMIC_RELEASE);
            /* Catch any ReportInterval set by CoreMotion before hook install. */
            OSObject *val = svc->copyProperty("ReportInterval");
            OSNumber *num = OSDynamicCast(OSNumber, val);
            uint32_t hz = 0;
            if (num && elden_motion_hid_interval(num->unsigned64BitValue(), &hz) == 0 &&
                hz != last_hz && gProducer.demand) {
                int drc = gProducer.demand(gProducer.context, gProducer.owner, gProducer.epoch, kind + 1u, hz);
                if (drc == 0) {
                    last_hz = hz;
                    hlog("\nELDEN_MOTION_HID interval-catch kind=%u(%s) hz=%u\n", kind, kindName(kind), hz);
                }
            }
            OSSafeReleaseNULL(val);
        }
        driverBound = true;
        unsigned cl = countDriverClients(drv);
        __atomic_store_n(&gStats[kind].bound, 1u, __ATOMIC_RELEASE);
        __atomic_store_n(&gStats[kind].clients, cl, __ATOMIC_RELEASE);
        hlog("\nELDEN_MOTION_HID driver-bound kind=%u(%s) clients=%u hooked=%u\n",
             kind, kindName(kind), cl, (unsigned)hooked);
        return true;
    }

    static void onTick(OSObject *owner, IOTimerEventSource *src) {
        auto *self = OSDynamicCast(EldenSensorPageHid, owner);
        if (!self || __atomic_load_n(&self->closed, __ATOMIC_ACQUIRE)) return;
        if (!self->ensureDriverBound()) {
            src->setTimeoutMS(50);
            return;
        }
        if (self->kind == ELDEN_SENSOR_HID_ORIENT &&
            gOrientState.state > ELDEN_ORIENT_UNKNOWN &&
            !__atomic_load_n(&gOrientDelivered, __ATOMIC_ACQUIRE)) {
            uint8_t report[ELDEN_SENSOR_ORIENT_REPORT_BYTES];
            if (elden_sensor_hid_encode_orient(gOrientState.state, mach_absolute_time(), report)) {
                IOReturn rc = self->sendLocked(report, sizeof(report));
                if (rc == kIOReturnSuccess) {
                    __atomic_store_n(&gOrientDelivered, 1u, __ATOMIC_RELEASE);
                    gOrientLastKeepaliveMs = now_ms_monotonic();
                    hlog("\nELDEN_MOTION_HID orient-initial state=%d(%s)\n",
                         gOrientState.state, elden_orient_name(gOrientState.state));
                }
            }
        }
        src->setTimeoutMS(1000);
    }

    bool start(IOService *provider) override {
        loop = IOWorkLoop::workLoop();
        if (!loop) return false;
        if (!setProperty("HIDDefaultBehavior", kOSBooleanTrue) ||
            !setProperty("Built-In", kOSBooleanTrue) ||
            !setProperty("VendorID", (unsigned long long)kEldenSensorVendorID, 32) ||
            !setProperty("ProductID", (unsigned long long)sensorProductId(kind), 32) ||
            !setProperty("PrimaryUsagePage", (unsigned long long)sensorPrimaryUsagePage(kind), 32) ||
            !setProperty("PrimaryUsage", (unsigned long long)sensorPrimaryUsage(kind), 32)) {
            return false;
        }
        OSArray *pairs = buildDeviceUsagePairs(kind);
        bool pairsOk = pairs && setProperty("DeviceUsagePairs", pairs);
        OSSafeReleaseNULL(pairs);
        if (!pairsOk) return false;
        registerSensorEventDriverPersonality(kind);
        if (!IOHIDDevice::start(provider)) return false;
        timer = IOTimerEventSource::timerEventSource(this, &EldenSensorPageHid::onTick);
        if (!timer || loop->addEventSource(timer) != kIOReturnSuccess) {
            OSSafeReleaseNULL(timer);
            IOHIDDevice::stop(provider);
            return false;
        }
        timer->setTimeoutMS(50);
        return true;
    }

    IOReturn sendLocked(const uint8_t *bytes, uint32_t length) {
        if (__atomic_load_n(&closed, __ATOMIC_ACQUIRE)) return kIOReturnNotReady;
        if (!ensureDriverBound()) {
            __atomic_add_fetch(&gStats[kind].dropped_no_driver, 1u, __ATOMIC_RELAXED);
            return kIOReturnNotReady;
        }
        IOBufferMemoryDescriptor *buf = IOBufferMemoryDescriptor::withBytes(bytes, length, kIODirectionNone);
        IOReturn rc = buf ? handleReport(buf, 0, 0) : kIOReturnNoMemory;
        OSSafeReleaseNULL(buf);
        __atomic_store_n(&gStats[kind].last_rc, (uint32_t)rc, __ATOMIC_RELAXED);
        if (rc == kIOReturnSuccess) {
            __atomic_add_fetch(&gStats[kind].sent, 1u, __ATOMIC_RELAXED);
        } else {
            __atomic_add_fetch(&gStats[kind].errors, 1u, __ATOMIC_RELAXED);
        }
        return rc;
    }

    static IOReturn sendAction(OSObject *owner, void *arg, void *, void *, void *) {
        auto *self = OSDynamicCast(EldenSensorPageHid, owner);
        auto *r = static_cast<ReportArg *>(arg);
        if (!self || !r || !r->bytes || !r->length) return kIOReturnBadArgument;
        return self->sendLocked(r->bytes, r->length);
    }

    IOReturn submitReport(const uint8_t *bytes, uint32_t length) {
        if (!loop || __atomic_load_n(&closed, __ATOMIC_ACQUIRE)) return kIOReturnNotReady;
        ReportArg arg = { bytes, length };
        return loop->runAction(&EldenSensorPageHid::sendAction, this, &arg);
    }

    IOReturn dispatchSampleLocked(const EldenMotionSample *s) {
        if (!s || __atomic_load_n(&closed, __ATOMIC_ACQUIRE) || s->kind != kind + 1u) {
            return kIOReturnNotReady;
        }
        if (!ensureDriverBound()) {
            __atomic_add_fetch(&gStats[kind].dropped_no_driver, 1u, __ATOMIC_RELAXED);
            return kIOReturnNotReady;
        }
        IOService *drv = __atomic_load_n(&driver, __ATOMIC_ACQUIRE);
        if (!drv) {
            __atomic_add_fetch(&gStats[kind].dropped_no_driver, 1u, __ATOMIC_RELAXED);
            return kIOReturnNotReady;
        }
        if (s->suid.low != gProducer.suid[kind].low || s->suid.high != gProducer.suid[kind].high) {
            return kIOReturnNotPermitted;
        }
        if (!s->timestamp_ticks || s->timestamp_ticks <= last_ticks || sequence == UINT32_MAX) {
            return kIOReturnNotPermitted;
        }
        EldenMotionHidEvent ev = {};
        uint32_t nextSeq = sequence + 1u;
        if (elden_motion_hid_event(s, gProducer.negate_axes[kind], nextSeq, &ev) != 0) {
            __atomic_add_fetch(&gStats[kind].errors, 1u, __ATOMIC_RELAXED);
            return kIOReturnBadArgument;
        }
        MotionEventFn make = (MotionEventFn)(kind == ELDEN_SENSOR_HID_ACCEL
                                             ? ELDEN_MOTION_ACCEL_EVENT
                                             : ELDEN_MOTION_GYRO_EVENT);
        OSObject *event = make(ev.timestamp_ticks, ev.q16[0], ev.q16[1], ev.q16[2], 0, 0, ev.sequence, 0);
        if (!event) {
            __atomic_add_fetch(&gStats[kind].errors, 1u, __ATOMIC_RELAXED);
            return kIOReturnNoMemory;
        }
        ((DispatchEventFn)ELDEN_MOTION_DRIVER_DISPATCH)(drv, event, 0);
        event->release();
        sequence = nextSeq;
        last_ticks = s->timestamp_ticks;
        __atomic_store_n(&gStats[kind].last_rc, (uint32_t)kIOReturnSuccess, __ATOMIC_RELAXED);
        __atomic_add_fetch(&gStats[kind].sent, 1u, __ATOMIC_RELAXED);
        return kIOReturnSuccess;
    }

    static IOReturn dispatchAction(OSObject *owner, void *arg, void *, void *, void *) {
        auto *self = OSDynamicCast(EldenSensorPageHid, owner);
        auto *s = static_cast<const EldenMotionSample *>(arg);
        return self ? self->dispatchSampleLocked(s) : kIOReturnBadArgument;
    }

    IOReturn submitSample(const EldenMotionSample *s) {
        if (!loop || !s || __atomic_load_n(&closed, __ATOMIC_ACQUIRE)) return kIOReturnNotReady;
        return loop->runAction(&EldenSensorPageHid::dispatchAction, this, const_cast<EldenMotionSample *>(s));
    }

    static IOReturn demandAction(OSObject *owner, void *drvObj, void *propsObj, void *, void *);

    static IOReturn closeAction(OSObject *owner, void *, void *, void *, void *) {
        auto *self = OSDynamicCast(EldenSensorPageHid, owner);
        if (!self) return kIOReturnBadArgument;
        __atomic_store_n(&self->closed, 1u, __ATOMIC_RELEASE);
        if (self->timer) self->timer->cancelTimeout();
        return kIOReturnSuccess;
    }

    void quiesce() {
        __atomic_store_n(&closed, 1u, __ATOMIC_RELEASE);
        if (loop) (void)loop->runAction(&EldenSensorPageHid::closeAction, this);
    }

    void stop(IOService *provider) override {
        __atomic_store_n(&closed, 1u, __ATOMIC_RELEASE);
        if (timer) {
            timer->cancelTimeout();
            if (loop) loop->removeEventSource(timer);
            OSSafeReleaseNULL(timer);
        }
        IOHIDDevice::stop(provider);
    }

    void free() override {
        OSSafeReleaseNULL(driver);
        OSSafeReleaseNULL(loop);
        IOHIDDevice::free();
    }
};

OSDefineMetaClassAndStructors(EldenSensorPageHid, IOHIDDevice)

namespace {
static EldenSensorPageHid *gDevices[ELDEN_SENSOR_HID_COUNT] = {};
}

namespace {
static IOReturn intervalHook(IOService *drv, OSObject *object) {
    EldenSensorPageHid *dev = nullptr;
    for (unsigned i = 0; i < 2u; ++i) {
        auto *p = __atomic_load_n(&gDevices[i], __ATOMIC_ACQUIRE);
        if (p && __atomic_load_n(&p->driver, __ATOMIC_ACQUIRE) == drv) {
            dev = p;
            break;
        }
    }
    if (!dev || !dev->loop) {
        return ((MotionSetPropertiesFn)ELDEN_MOTION_DRIVER_SET_PROPERTIES)(drv, object);
    }
    return dev->loop->runAction(&EldenSensorPageHid::demandAction, dev, drv, object);
}
} // namespace

IOReturn EldenSensorPageHid::demandAction(OSObject *owner, void *drvObj, void *propsObj, void *, void *) {
    auto *dev = OSDynamicCast(EldenSensorPageHid, owner);
    auto *drv = static_cast<IOService *>(drvObj);
    auto *obj = static_cast<OSObject *>(propsObj);
    if (!dev || __atomic_load_n(&dev->driver, __ATOMIC_ACQUIRE) != drv ||
        __atomic_load_n(&dev->closed, __ATOMIC_ACQUIRE) || __atomic_load_n(&gStopping, __ATOMIC_ACQUIRE)) {
        return kIOReturnNotReady;
    }
    OSDictionary *dict = OSDynamicCast(OSDictionary, obj);
    OSObject *val = dict ? dict->getObject("ReportInterval") : nullptr;
    uint32_t hz = dev->last_hz;
    uint64_t intervalUs = 0;
    if (val) {
        auto *num = OSDynamicCast(OSNumber, val);
        if (!num) return kIOReturnBadArgument;
        intervalUs = num->unsigned64BitValue();
        if (elden_motion_hid_interval(intervalUs, &hz) != 0) return kIOReturnBadArgument;
        int drc = gProducer.demand(gProducer.context, gProducer.owner, gProducer.epoch, dev->kind + 1u, hz);
        if (drc == EldenMotionPeer && hz > 100u) {
            /* Gracefully clamp if iOS asks > sensor max rate (e.g. 400Hz on 200Hz ICM-4x6xa). */
            static const uint32_t kFallbacks[] = { 200u, 100u, 50u, 10u };
            for (unsigned f = 0; f < 4u && drc != 0; ++f) {
                if (kFallbacks[f] < hz) {
                    drc = gProducer.demand(gProducer.context, gProducer.owner, gProducer.epoch, dev->kind + 1u, kFallbacks[f]);
                    if (drc == 0) hz = kFallbacks[f];
                }
            }
        }
        if (drc != 0) return kIOReturnNotReady;
        hlog("\nELDEN_MOTION_HID interval kind=%u(%s) us=%llu hz=%u->%u\n",
             dev->kind, kindName(dev->kind), (unsigned long long)intervalUs, dev->last_hz, hz);
    }
    IOReturn rc = ((MotionSetPropertiesFn)ELDEN_MOTION_DRIVER_SET_PROPERTIES)(drv, obj);
    if (rc == kIOReturnSuccess) {
        dev->last_hz = hz;
    } else if (val) {
        (void)gProducer.demand(gProducer.context, gProducer.owner, gProducer.epoch, dev->kind + 1u, dev->last_hz);
    }
    return rc;
}

extern "C" int elden_motion_native_hid_start(const EldenMotionNativeProducer *p) {
    if (!p || !p->demand || ml_at_interrupt_context()) return -22;
    uint32_t expected = 0;
    if (!__atomic_compare_exchange_n(&gStarted, &expected, 1u, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        return -16;
    }
    gProducer = *p;
    elden_orient_init(&gOrientState);
    __atomic_store_n(&gStopping, 0u, __ATOMIC_RELEASE);
    __atomic_store_n(&gOrientDelivered, 0u, __ATOMIC_RELEASE);
    gOrientLastKeepaliveMs = 0;

    hlog("\nELDEN_MOTION_EMO2 hid-start accel_suid=%016llx:%016llx gyro_suid=%016llx:%016llx\n",
         (unsigned long long)p->suid[0].high, (unsigned long long)p->suid[0].low,
         (unsigned long long)p->suid[1].high, (unsigned long long)p->suid[1].low);

    kern_return_t k1 = OSKextLoadKextWithIdentifier("com.apple.iokit.IOHIDFamily");
    kern_return_t k2 = OSKextLoadKextWithIdentifier("com.apple.iokit.IOHIDEventDriver");
    void *modHandle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);
    if (!modHandle) {
        hlog("\nELDEN_MOTION_HID preModLoad failed k1=%x k2=%x\n", (unsigned)k1, (unsigned)k2);
        return -19;
    }
    elden_sensor_page_hid_static_init();
    kern_return_t postRc = OSMetaClass::postModLoad(modHandle);
    if (postRc != KERN_SUCCESS) {
        hlog("\nELDEN_MOTION_HID postModLoad failed rc=%x\n", (unsigned)postRc);
        return -19;
    }

    IOService *resource = IOService::getResourceService();
    if (!resource) {
        hlog("\nELDEN_MOTION_HID getResourceService returned null\n");
        return -19;
    }

    unsigned pubCount = 0;
    for (unsigned k = 0; k < ELDEN_SENSOR_HID_COUNT; ++k) {
        auto *dev = new EldenSensorPageHid;
        if (!dev) continue;
        dev->kind = k;
        if (!dev->init() || !dev->attach(resource) || !dev->start(resource)) {
            dev->detach(resource);
            dev->release();
            hlog("\nELDEN_MOTION_HID publish-failed kind=%u(%s)\n", k, kindName(k));
            continue;
        }
        __atomic_store_n(&gDevices[k], dev, __ATOMIC_RELEASE);
        __atomic_store_n(&gStats[k].published, 1u, __ATOMIC_RELEASE);
        ++pubCount;
    }
    hlog("\nELDEN_MOTION_HID published=%u/3 accel=0xff00/0x03 gyro=0xff00/0x09 orient=0x20/0x8a(ts=0xff15/0x02)\n",
         pubCount);
    return pubCount == ELDEN_SENSOR_HID_COUNT ? 0 : -19;
}

extern "C" int elden_motion_native_hid_bind(uint64_t owner, uint64_t epoch) {
    if (!__atomic_load_n(&gStarted, __ATOMIC_ACQUIRE)) return -19;
    if (owner != gProducer.owner || epoch != gProducer.epoch) return -116;
    uint32_t expected = 0;
    if (__atomic_compare_exchange_n(&gBoundDemand, &expected, 1u, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        int rc1 = gProducer.demand(gProducer.context, owner, epoch, EldenMotionAccel, 10u);
        int rc2 = gProducer.demand(gProducer.context, owner, epoch, EldenMotionGyro, 10u);
        auto *adev = __atomic_load_n(&gDevices[ELDEN_SENSOR_HID_ACCEL], __ATOMIC_ACQUIRE);
        auto *gdev = __atomic_load_n(&gDevices[ELDEN_SENSOR_HID_GYRO], __ATOMIC_ACQUIRE);
        if (adev && rc1 == 0) adev->last_hz = 10u;
        if (gdev && rc2 == 0) gdev->last_hz = 10u;
        hlog("\nELDEN_MOTION_EMO2 hid-bind demand10hz accel_rc=%d gyro_rc=%d\n", rc1, rc2);
    }
    return 1;
}

extern "C" int elden_motion_native_hid_packet(const EldenMotionSample *s) {
    if (!s) return -22;
    if (__atomic_load_n(&gStopping, __ATOMIC_ACQUIRE)) return 0;

    if (s->kind == EldenMotionAccel) {
        uint32_t cnt = __atomic_add_fetch(&gAccelSamples, 1u, __ATOMIC_ACQ_REL);
        int32_t axis = 0;
        (void)elden_motion_rotation(&gLegacyRotation, s, 300000u, &axis);

        auto *dev = __atomic_load_n(&gDevices[ELDEN_SENSOR_HID_ACCEL], __ATOMIC_ACQUIRE);
        if (dev) (void)dev->submitSample(s);

        int32_t oq16[3] = { s->q16[0], s->q16[1], s->q16[2] };
        uint8_t neg = gProducer.negate_axes[ELDEN_SENSOR_HID_ACCEL];
        for (unsigned i = 0; i < 3u; ++i) {
            if ((neg & (1u << i)) && oq16[i] != INT32_MIN) oq16[i] = -oq16[i];
        }

        uint64_t nowMs = now_ms_monotonic();
        int changed = elden_orient_update(&gOrientState, oq16[0], oq16[1], oq16[2], nowMs);
        auto *odev = __atomic_load_n(&gDevices[ELDEN_SENSOR_HID_ORIENT], __ATOMIC_ACQUIRE);
        if (odev && gOrientState.state > ELDEN_ORIENT_UNKNOWN) {
            bool delivered = __atomic_load_n(&gOrientDelivered, __ATOMIC_ACQUIRE) != 0;
            bool keepalive = delivered && (nowMs >= gOrientLastKeepaliveMs) &&
                             (nowMs - gOrientLastKeepaliveMs >= 5000ULL);
            if (changed > 0 || !delivered || keepalive) {
                if (keepalive && changed <= 0) {
                    uint8_t clr[ELDEN_SENSOR_ORIENT_REPORT_BYTES];
                    if (elden_sensor_hid_encode_orient(-1, mach_absolute_time(), clr)) {
                        (void)odev->submitReport(clr, sizeof(clr));
                    }
                }
                uint8_t orep[ELDEN_SENSOR_ORIENT_REPORT_BYTES];
                if (elden_sensor_hid_encode_orient(gOrientState.state, mach_absolute_time(), orep)) {
                    IOReturn orc = odev->submitReport(orep, sizeof(orep));
                    if (orc == kIOReturnSuccess) {
                        __atomic_store_n(&gOrientDelivered, 1u, __ATOMIC_RELEASE);
                        gOrientLastKeepaliveMs = nowMs;
                        if (changed > 0) {
                            hlog("\nELDEN_MOTION_HID orient-change state=%d(%s) ts=%llu\n",
                                 changed, elden_orient_name(changed), (unsigned long long)mach_absolute_time());
                        }
                    }
                }
            }
        }

        if (cnt <= 8u || (cnt % 50u == 0u)) {
            int64_t x = s->q16[0], y = s->q16[1], z = s->q16[2];
            uint64_t mag_q16 = isqrt64((uint64_t)(x * x + y * y + z * z));
            uint32_t mag_mms2 = (uint32_t)((mag_q16 * 1000ULL) >> 16);
            hlog("\nELDEN_MOTION_EMO2 sample kind=accel n=%u q16=%d,%d,%d mag_mms2=%u ts=%llu rot=%d\n",
                 cnt, s->q16[0], s->q16[1], s->q16[2], mag_mms2,
                 (unsigned long long)s->timestamp_ticks, axis);
        }
        if (cnt == 10u || (cnt % 50u == 0u)) {
            hlog("\nELDEN_MOTION_HID stats pub=%u/%u/%u bound=%u/%u/%u sent=%u/%u/%u err=%u/%u/%u drop=%u/%u/%u orient=%d(%s) cl=%u/%u/%u\n",
                 gStats[0].published, gStats[1].published, gStats[2].published,
                 gStats[0].bound, gStats[1].bound, gStats[2].bound,
                 gStats[0].sent, gStats[1].sent, gStats[2].sent,
                 gStats[0].errors, gStats[1].errors, gStats[2].errors,
                 gStats[0].dropped_no_driver, gStats[1].dropped_no_driver, gStats[2].dropped_no_driver,
                 gOrientState.state, elden_orient_name(gOrientState.state),
                 gStats[0].clients, gStats[1].clients, gStats[2].clients);
        }
    } else if (s->kind == EldenMotionGyro) {
        uint32_t cnt = __atomic_add_fetch(&gGyroSamples, 1u, __ATOMIC_ACQ_REL);
        auto *dev = __atomic_load_n(&gDevices[ELDEN_SENSOR_HID_GYRO], __ATOMIC_ACQUIRE);
        if (dev) (void)dev->submitSample(s);
        if (cnt <= 8u || (cnt % 50u == 0u)) {
            hlog("\nELDEN_MOTION_EMO2 sample kind=gyro n=%u q16=%d,%d,%d ts=%llu\n",
                 cnt, s->q16[0], s->q16[1], s->q16[2],
                 (unsigned long long)s->timestamp_ticks);
        }
    }
    return 0;
}

extern "C" int elden_motion_native_hid_stop(uint64_t owner, uint64_t epoch) {
    __atomic_store_n(&gStopping, 1u, __ATOMIC_RELEASE);
    for (unsigned k = 0; k < ELDEN_SENSOR_HID_COUNT; ++k) {
        auto *dev = __atomic_load_n(&gDevices[k], __ATOMIC_ACQUIRE);
        if (dev) dev->quiesce();
    }
    if (__atomic_load_n(&gStarted, __ATOMIC_ACQUIRE) &&
        owner == gProducer.owner && epoch == gProducer.epoch && gProducer.demand) {
        (void)gProducer.demand(gProducer.context, owner, epoch, EldenMotionAccel, 0u);
        (void)gProducer.demand(gProducer.context, owner, epoch, EldenMotionGyro, 0u);
    }
    hlog("\nELDEN_MOTION_HID stop pub=%u/%u/%u bound=%u/%u/%u sent=%u/%u/%u err=%u/%u/%u orient=%d(%s) samples=%u/%u\n",
         gStats[0].published, gStats[1].published, gStats[2].published,
         gStats[0].bound, gStats[1].bound, gStats[2].bound,
         gStats[0].sent, gStats[1].sent, gStats[2].sent,
         gStats[0].errors, gStats[1].errors, gStats[2].errors,
         gOrientState.state, elden_orient_name(gOrientState.state),
         __atomic_load_n(&gAccelSamples, __ATOMIC_ACQUIRE),
         __atomic_load_n(&gGyroSamples, __ATOMIC_ACQUIRE));
    return 0;
}
