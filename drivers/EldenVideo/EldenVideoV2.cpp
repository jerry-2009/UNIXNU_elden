// SPDX-License-Identifier: BSD-2-Clause-Patent
// EldenVideo V2: SM8750 Iris VPU 3.5 PAS 9 + SMMU 0x1940/0x1947 + HFI Gen2 SYS_INIT
// & graceful reboot teardown driver for TB322FC (Lenovo Y700 Elden).
//
// Default ON (zero extra boot-args bytes); disable anytime via `elden-video-v2=0`.
// Pure scalar ARM64 (-target-feature -neon -target-feature -fp-armv8), zero __mod_init_func.
#include <IOKit/IOLib.h>
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOLocks.h>
#include <kern/thread.h>
#include <kern/clock.h>
#include <libkern/crypto/sha2.h>
#include <libkern/zlib.h>
#include <pexpert/pexpert.h>
#include <stdarg.h>
#include <stdint.h>

#include "VideoV2Core.h"
#include "VideoV3Session.h"
#ifdef ELDEN_VIDEO_FW_SEED
#include "EldenVideoFirmwareSeed.h"
#endif

extern "C" {
int elden_recovery_armed(void);
extern volatile int native_owner_data_status;
extern volatile int elden_init_exec_accepted;
extern volatile int32_t native_adsp_stats[16];
void elden_usb_log_putc(char);
}

namespace {

using namespace eldenvideo;
using namespace eldenvideo::v2;

static void v2log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static void v2log(const char *fmt, ...) {
    char line[448];
    va_list args;
    va_start(args, fmt);
    vsnprintf(line, sizeof(line), fmt, args);
    va_end(args);
    for (const char *p = line; *p; ++p) {
        elden_usb_log_putc(*p);
    }
}

static inline uint32_t rd32(uintptr_t addr) {
    uint32_t value = 0u;
    __asm__ volatile("ldr %w0, [%1]\n\tdmb oshld" : "=r"(value) : "r"(addr) : "memory");
    return value;
}

static inline void wr32(uintptr_t addr, uint32_t value) {
    __asm__ volatile("str %w0, [%1]\n\tdsb sy" : : "r"(value), "r"(addr) : "memory");
}

static inline void dsbSy(void) {
    __asm__ volatile("dsb sy" ::: "memory");
}

static uint64_t nowUsKernel(void) {
    uint64_t ns = 0u;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns / 1000u;
}

static void cleanToPocKernel(const void *start, uint64_t length) {
    uint64_t ctr = 0u;
    __asm__ volatile("mrs %0, ctr_el0" : "=r"(ctr));
    const uintptr_t line = static_cast<uintptr_t>(4u) << ((ctr >> 16) & 15u);
    const uintptr_t begin = reinterpret_cast<uintptr_t>(start) & ~(line - 1u);
    const uintptr_t end = reinterpret_cast<uintptr_t>(start) + static_cast<uintptr_t>(length);
    for (uintptr_t a = begin; a < end; a += line) {
        __asm__ volatile("dc civac, %0" : : "r"(a) : "memory");
    }
    dsbSy();
}

// ARM64 SMCCC SMC #0 with INTERRUPTED (x0=1), WAITQ_SLEEP (x0=2), and EBUSY (x0=-12) handling.
static inline void smcInstruction(uint64_t r[8]) {
    register uint64_t x0 __asm__("x0") = r[0];
    register uint64_t x1 __asm__("x1") = r[1];
    register uint64_t x2 __asm__("x2") = r[2];
    register uint64_t x3 __asm__("x3") = r[3];
    register uint64_t x4 __asm__("x4") = r[4];
    register uint64_t x5 __asm__("x5") = r[5];
    register uint64_t x6 __asm__("x6") = r[6];
    register uint64_t x7 __asm__("x7") = r[7];
    __asm__ volatile("smc #0"
                     : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3), "+r"(x4), "+r"(x5), "+r"(x6), "+r"(x7)
                     :
                     : "x8", "x9", "x10", "x11", "x12", "x13", "x14", "x15", "x16", "x17", "memory");
    r[0] = x0; r[1] = x1; r[2] = x2; r[3] = x3;
    r[4] = x4; r[5] = x5; r[6] = x6; r[7] = x7;
}

static ScmCallResult invokeScm(uint32_t fid, uint32_t arginfo, uint64_t a0, uint64_t a1, uint64_t a2, uint64_t a3) {
    ScmCallResult res{};
    const uint64_t deadline = nowUsKernel() + 20000000ull; // 20s bounded budget
    const uint64_t orig[8] = {fid, arginfo, a0, a1, a2, a3, 0u, 0u};
    for (unsigned busyTry = 0; busyTry <= 20u; ++busyTry) {
        uint64_t cur[8];
        for (unsigned i = 0; i < 8u; ++i) cur[i] = orig[i];
        for (;;) {
            // INTERRUPTED continuation loop
            uint64_t regs[8];
            uint64_t x0 = cur[0], x6 = cur[6];
            for (;;) {
                if (res.calls >= 4096u || nowUsKernel() >= deadline) {
                    res.rc = -110;
                    return res;
                }
                for (unsigned i = 0; i < 8u; ++i) regs[i] = cur[i];
                regs[0] = x0;
                regs[6] = x6;
                ++res.calls;
                smcInstruction(regs);
                if (static_cast<int64_t>(regs[0]) != 1) break;
                x0 = 1u;
                x6 = regs[6];
            }
            res.x0 = static_cast<int64_t>(regs[0]);
            res.x1 = regs[1];
            if (res.x0 != 2) break; // Not WAITQ_SLEEP
            const uint32_t wqCtx = static_cast<uint32_t>(regs[1]);
            const uint32_t callCtx = static_cast<uint32_t>(regs[2]);
            bool woken = false;
            for (unsigned poll = 0; poll < 500u && !woken && nowUsKernel() < deadline; ++poll) {
                uint64_t gq[8] = {kScmWaitqGetWqCtx, 0u, 0u, 0u, 0u, 0u, 0u, 0u};
                ++res.calls;
                smcInstruction(gq);
                if (gq[0] == 0u && static_cast<uint32_t>(gq[1]) == wqCtx) {
                    woken = true;
                    break;
                }
                IOSleep(1);
            }
            if (!woken) {
                res.rc = -110;
                return res;
            }
            cur[0] = kScmWaitqResume;
            cur[1] = 1u; // ARGS(1, VAL)
            cur[2] = callCtx;
            cur[3] = 0u; cur[4] = 0u; cur[5] = 0u; cur[6] = 0u; cur[7] = 0u;
        }
        if (static_cast<int32_t>(static_cast<uint32_t>(res.x0)) == -12 && busyTry < 20u && nowUsKernel() < deadline) {
            IOSleep(30);
            continue;
        }
        res.rc = (res.x0 == 0 && static_cast<uint32_t>(res.x1) == 0u) ? 0 : -1;
        return res;
    }
    res.rc = -16;
    return res;
}

static voidpf videoZalloc(voidpf, uInt items, uInt size) {
    const vm_size_t bytes = static_cast<vm_size_t>(items) * static_cast<vm_size_t>(size);
    const vm_size_t total = bytes + 16u;
    uint64_t *p = static_cast<uint64_t *>(IOMallocData(total));
    if (!p) return nullptr;
    p[0] = total;
    p[1] = 0u;
    return static_cast<voidpf>(p + 2);
}

static void videoZfree(voidpf, voidpf addr) {
    if (!addr) return;
    uint64_t *p = static_cast<uint64_t *>(addr) - 2;
    const vm_size_t total = static_cast<vm_size_t>(p[0]);
    IOFreeData(p, total);
}

struct MappedPage {
    uint64_t pa;
    IOMemoryMap *map;
    uintptr_t va;
};

struct KernelHwV2 {
    static constexpr unsigned kMaxPages = 160u;
    MappedPage pages[kMaxPages] = {};
    unsigned pageCount = 0u;
    uint8_t *dbCopy = nullptr;
    IOBufferMemoryDescriptor *metaDesc = nullptr;
    IOMemoryMap *carveMap = nullptr;
    IOBufferMemoryDescriptor *ucDesc = nullptr;
    IOBufferMemoryDescriptor *tblDesc = nullptr;
    IOBufferMemoryDescriptor *arenaDesc = nullptr;
    IOMemoryMap *ucMap = nullptr;
    IOMemoryMap *arenaMap = nullptr;
    uint64_t *arenaPagesBuf = nullptr;
    uint32_t arenaPagesCap = 0u;
    bool ucPrepared = false;
    bool tblPrepared = false;
    bool arenaPrepared = false;

    uintptr_t pageVa(uint64_t pa) {
        const uint64_t base = pa & ~0xfffull;
        for (unsigned i = 0; i < pageCount; ++i) {
            if (pages[i].pa == base) return pages[i].va;
        }
        if (pageCount >= kMaxPages) return 0u;
        IODeviceMemory *mem = IODeviceMemory::withRange(base, 0x1000u);
        IOMemoryMap *map = mem ? mem->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
        if (mem) mem->release();
        if (!map) return 0u;
        const uintptr_t va = static_cast<uintptr_t>(map->getVirtualAddress());
        pages[pageCount++] = {base, map, va};
        return va;
    }

    void unmapAll() {
        for (unsigned i = 0; i < pageCount; ++i) {
            if (pages[i].map) pages[i].map->release();
            pages[i] = {0u, nullptr, 0u};
        }
        pageCount = 0u;
        if (dbCopy) {
            IOFreeData(dbCopy, kCmdDbBytes);
            dbCopy = nullptr;
        }
    }

    uint32_t rd(uint64_t pa) {
        const uintptr_t va = pageVa(pa);
        return va ? rd32(va + static_cast<uintptr_t>(pa & 0xfffu)) : 0xffffffffu;
    }
    void wr(uint64_t pa, uint32_t v) {
        const uintptr_t va = pageVa(pa);
        if (va) wr32(va + static_cast<uintptr_t>(pa & 0xfffu), v);
    }
    void delayUs(uint32_t us) { IODelay(us); }
    void sleepMs(uint32_t ms) { IOSleep(ms); }
    uint64_t nowUs() { return nowUsKernel(); }
    void barrier() { dsbSy(); }
    void cleanToPoc(const void *p, uint64_t bytes) { cleanToPocKernel(p, bytes); }
    bool drv2Take() { return true; }
    void drv2Give() {}

    const uint8_t *cmdDb(uint32_t *bytes) {
        *bytes = kCmdDbBytes;
        if (dbCopy) return dbCopy;
        uint8_t *copy = static_cast<uint8_t *>(IOMallocData(kCmdDbBytes));
        if (!copy) return nullptr;
        IODeviceMemory *m = IODeviceMemory::withRange(kCmdDbBase, kCmdDbBytes);
        IOMemoryMap *map = m ? m->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
        if (m) m->release();
        if (!map) {
            IOFreeData(copy, kCmdDbBytes);
            return nullptr;
        }
        const uintptr_t va = static_cast<uintptr_t>(map->getVirtualAddress());
        for (uint32_t i = 0; i < kCmdDbBytes; i += 4u) {
            const uint32_t w = rd32(va + i);
            memcpy(copy + i, &w, 4u);
        }
        map->release();
        dbCopy = copy;
        return dbCopy;
    }

    bool dmaAlloc(DmaBundle &d) {
        const uint64_t ucTotal = (static_cast<uint64_t>(kUcBytes) + 4096u + 0x3fffu) & ~0x3fffull;
        const uint64_t tblTotal = (vsmmu::kSessionTablePages * 4096ull + 0x3fffu) & ~0x3fffull;
        ucDesc = IOBufferMemoryDescriptor::inTaskWithPhysicalMask(
            kernel_task, static_cast<IOOptionBits>(kIODirectionInOut), ucTotal, 0x0000000ffffff000ull);
        tblDesc = IOBufferMemoryDescriptor::inTaskWithPhysicalMask(
            kernel_task,
            static_cast<IOOptionBits>(kIODirectionInOut) | static_cast<IOOptionBits>(kIOMemoryPhysicallyContiguous),
            tblTotal, 0x0000000fffffc000ull);
        if (!ucDesc || !tblDesc) {
            dmaFree(d);
            return false;
        }
        if (ucDesc->prepare() != kIOReturnSuccess) {
            dmaFree(d);
            return false;
        }
        ucPrepared = true;
        if (tblDesc->prepare() != kIOReturnSuccess) {
            dmaFree(d);
            return false;
        }
        tblPrepared = true;
        void *ucCached = ucDesc->getBytesNoCopy();
        bzero(ucCached, ucTotal);
        cleanToPocKernel(ucCached, ucTotal);
        ucMap = ucDesc->createMappingInTask(kernel_task, 0, kIOMapAnywhere | kIOMapWriteCombineCache, 0, kUcBytes);
        if (!ucMap) {
            dmaFree(d);
            return false;
        }
        for (unsigned i = 0; i < vsmmu::kUcPages; ++i) {
            IOByteCount segLen = 0;
            const uint64_t pa = ucDesc->getPhysicalSegment(static_cast<IOByteCount>(i) * 4096u, &segLen, kIOMemoryMapperNone);
            if (!pa || (pa & 0xfffu) || segLen < 4096u) {
                dmaFree(d);
                return false;
            }
            d.pages[i] = pa;
        }
        IOByteCount scratchLen = 0;
        d.scratch = ucDesc->getPhysicalSegment(kUcBytes, &scratchLen, kIOMemoryMapperNone);
        if (!d.scratch || (d.scratch & 0xfffu) || scratchLen < 4096u) {
            dmaFree(d);
            return false;
        }
        IOByteCount tblLen = 0;
        d.tablesPa = tblDesc->getPhysicalSegment(0, &tblLen, kIOMemoryMapperNone);
        if (!d.tablesPa || (d.tablesPa & 0xfffu) || tblLen < vsmmu::kSessionTablePages * 4096u) {
            dmaFree(d);
            return false;
        }
        d.uc = reinterpret_cast<volatile uint32_t *>(ucMap->getVirtualAddress());
        d.tables = static_cast<uint64_t *>(tblDesc->getBytesNoCopy());
        d.tablePages = vsmmu::kSessionTablePages;
        bzero(d.tables, tblTotal);
        return true;
    }

    bool arenaAlloc(uint32_t bytes, volatile uint8_t **vaOut, uint64_t **pagesOut) {
        arenaFree();
        if (!bytes || (bytes & 0xfffu)) return false;
        const unsigned nPages = bytes / 4096u;
        arenaPagesBuf = static_cast<uint64_t *>(IOMallocData(static_cast<vm_size_t>(nPages) * sizeof(uint64_t)));
        if (!arenaPagesBuf) return false;
        arenaPagesCap = nPages;
        arenaDesc = IOBufferMemoryDescriptor::inTaskWithPhysicalMask(
            kernel_task, static_cast<IOOptionBits>(kIODirectionInOut), bytes, 0x0000000ffffff000ull);
        if (!arenaDesc || arenaDesc->prepare() != kIOReturnSuccess) {
            arenaFree();
            return false;
        }
        arenaPrepared = true;
        void *cached = arenaDesc->getBytesNoCopy();
        if (!cached) {
            arenaFree();
            return false;
        }
        bzero(cached, bytes);
        cleanToPocKernel(cached, bytes);
        for (unsigned i = 0u; i < nPages; ++i) {
            IOByteCount segLen = 0;
            const uint64_t pa = arenaDesc->getPhysicalSegment(static_cast<IOByteCount>(i) * 4096u, &segLen, kIOMemoryMapperNone);
            if (!pa || (pa & 0xfffu) || segLen < 4096u) {
                arenaFree();
                return false;
            }
            arenaPagesBuf[i] = pa;
        }
        arenaMap = arenaDesc->createMappingInTask(kernel_task, 0, kIOMapAnywhere | kIOMapWriteCombineCache, 0, bytes);
        if (!arenaMap) {
            arenaFree();
            return false;
        }
        *vaOut = reinterpret_cast<volatile uint8_t *>(arenaMap->getVirtualAddress());
        *pagesOut = arenaPagesBuf;
        return true;
    }

    void arenaFree() {
        if (arenaMap) { arenaMap->release(); arenaMap = nullptr; }
        if (arenaDesc) {
            if (arenaPrepared) { arenaDesc->complete(); arenaPrepared = false; }
            arenaDesc->release();
            arenaDesc = nullptr;
        }
        if (arenaPagesBuf) {
            IOFreeData(arenaPagesBuf, static_cast<vm_size_t>(arenaPagesCap) * sizeof(uint64_t));
            arenaPagesBuf = nullptr;
            arenaPagesCap = 0u;
        }
    }

    void hashActiveNv12(const volatile uint8_t *base, char text[65]) {
        SHA256_CTX ctx;
        SHA256_Init(&ctx);
        eldenvideo::v3::traverseActiveNv12(base, [&](const uint8_t *row, uint32_t n) {
            SHA256_Update(&ctx, row, n);
        });
        uint8_t digest[32] = {};
        SHA256_Final(digest, &ctx);
        eldenvideo::v3::hexDigest(digest, text);
    }

    void dmaFree(DmaBundle &d) {
        arenaFree();
        if (ucMap) { ucMap->release(); ucMap = nullptr; }
        if (ucDesc) {
            if (ucPrepared) { ucDesc->complete(); ucPrepared = false; }
            ucDesc->release();
            ucDesc = nullptr;
        }
        if (tblDesc) {
            if (tblPrepared) { tblDesc->complete(); tblPrepared = false; }
            tblDesc->release();
            tblDesc = nullptr;
        }
        d.uc = nullptr;
        d.tables = nullptr;
        d.tablesPa = 0u;
    }

    uint8_t *fwMetadataAlloc(uint64_t bytes, uint64_t *pa) {
        fwMetadataFree();
        metaDesc = IOBufferMemoryDescriptor::inTaskWithPhysicalMask(
            kernel_task,
            static_cast<IOOptionBits>(kIODirectionInOut) | static_cast<IOOptionBits>(kIOMemoryPhysicallyContiguous),
            bytes, 0x0000000ffffff000ull);
        if (!metaDesc || metaDesc->prepare() != kIOReturnSuccess) {
            if (metaDesc) { metaDesc->release(); metaDesc = nullptr; }
            return nullptr;
        }
        *pa = metaDesc->getPhysicalSegment(0, nullptr, kIOMemoryMapperNone);
        return static_cast<uint8_t *>(metaDesc->getBytesNoCopy());
    }

    void fwMetadataFree() {
        if (!metaDesc) return;
        metaDesc->complete();
        metaDesc->release();
        metaDesc = nullptr;
    }

    volatile uint8_t *carveoutMap(uint64_t pa, uint64_t bytes) {
        IODeviceMemory *m = IODeviceMemory::withRange(pa, bytes);
        carveMap = m ? m->map(kIOMapAnywhere | kIOMapWriteCombineCache) : nullptr;
        if (m) m->release();
        return carveMap ? reinterpret_cast<volatile uint8_t *>(carveMap->getVirtualAddress()) : nullptr;
    }

    void carveoutUnmap() {
        if (carveMap) { carveMap->release(); carveMap = nullptr; }
    }

    ScmCallResult scmPasInit(uint64_t metaPa) {
        // ARGS(2, VAL=0, RW=2) => 2 | (0 << 4) | (2 << 6) = 0x82
        return invokeScm(kScmPasInitImage, 0x82u, kPasId, metaPa, 0u, 0u);
    }
    ScmCallResult scmPasMemSetup(uint64_t pa, uint64_t bytes) {
        return invokeScm(kScmPasMemSetup, 3u, kPasId, pa, bytes, 0u);
    }
    ScmCallResult scmPasAuth() {
        return invokeScm(kScmPasAuthAndReset, 1u, kPasId, 0u, 0u, 0u);
    }
    ScmCallResult scmMpVideoVar(uint32_t a, uint32_t b, uint32_t c, uint32_t d) {
        return invokeScm(kScmMpVideoVar, 4u, a, b, c, d);
    }
    ScmCallResult scmPasShutdown() {
        return invokeScm(kScmPasShutdown, 1u, kPasId, 0u, 0u, 0u);
    }
};

struct RuntimeBox {
    KernelHwV2 hw{};
    BringupV2<KernelHwV2> bringup;
    eldenvideo::v3::SessionV3<BringupV2<KernelHwV2>> session;
    RuntimeBox() : bringup(hw), session(bringup) {}
};

static unsigned gStarted = 0u;
static volatile unsigned gStopRequested = 0u;
static volatile unsigned gWorkerActive = 0u;
static RuntimeBox *gBox = nullptr;

static bool inflateFirmware(uint8_t **outBuf, uint64_t *outSize) {
#ifdef ELDEN_VIDEO_FW_SEED
    uint8_t *raw = static_cast<uint8_t *>(IOMallocData(ELDEN_VIDEO_FW_RAW_BYTES));
    if (!raw) return false;
    z_stream zs;
    bzero(&zs, sizeof(zs));
    zs.zalloc = videoZalloc;
    zs.zfree = videoZfree;
    zs.next_in = reinterpret_cast<Bytef *>(const_cast<unsigned char *>(elden_video_fw_seed_zlib));
    zs.avail_in = static_cast<uInt>(sizeof(elden_video_fw_seed_zlib));
    zs.next_out = raw;
    zs.avail_out = static_cast<uInt>(ELDEN_VIDEO_FW_RAW_BYTES);
    const int zrc = inflateInit(&zs);
    const int fin = (zrc == Z_OK) ? inflate(&zs, Z_FINISH) : zrc;
    if (zrc == Z_OK) inflateEnd(&zs);
    if (fin != Z_STREAM_END || zs.total_out != ELDEN_VIDEO_FW_RAW_BYTES) {
        IOFreeData(raw, ELDEN_VIDEO_FW_RAW_BYTES);
        return false;
    }
    uint8_t digest[32] = {};
    SHA256_CTX ctx;
    SHA256_Init(&ctx);
    SHA256_Update(&ctx, raw, ELDEN_VIDEO_FW_RAW_BYTES);
    SHA256_Final(digest, &ctx);
    unsigned diff = 0u;
    for (unsigned i = 0; i < 32u; ++i) diff |= static_cast<unsigned>(digest[i] ^ elden_video_fw_sha256[i]);
    if (diff != 0u) {
        IOFreeData(raw, ELDEN_VIDEO_FW_RAW_BYTES);
        return false;
    }
    *outBuf = raw;
    *outSize = ELDEN_VIDEO_FW_RAW_BYTES;
    return true;
#else
    (void)outBuf;
    (void)outSize;
    return false;
#endif
}

static void v2Worker(void *, wait_result_t) {
    // Wait for USB CDC + baseline boot gate
    for (unsigned i = 0;
         i < 12000u && !__atomic_load_n(&gStopRequested, __ATOMIC_ACQUIRE) &&
         (!elden_recovery_armed() || native_owner_data_status || !elden_init_exec_accepted);
         ++i) {
        IOSleep(10);
    }
    if (__atomic_load_n(&gStopRequested, __ATOMIC_ACQUIRE) ||
        !elden_recovery_armed() || native_owner_data_status || !elden_init_exec_accepted) {
        v2log("\nELDEN_VIDEO_V2 skipped reason=baseline_gate_not_ready\n");
        thread_terminate(current_thread());
        return;
    }
    // Wait for ADSP PAS load to settle & give GPU startup time to finish SCM/RPMh cleanly
    for (unsigned w = 0; w < 400u && !__atomic_load_n(&gStopRequested, __ATOMIC_ACQUIRE); ++w) {
        const int32_t st = __atomic_load_n(&native_adsp_stats[0], __ATOMIC_ACQUIRE);
        if (st < 0 || st >= 10) break;
        IOSleep(10);
    }
    for (unsigned s = 0; s < 30u && !__atomic_load_n(&gStopRequested, __ATOMIC_ACQUIRE); ++s) {
        IOSleep(100);
    }
    if (__atomic_load_n(&gStopRequested, __ATOMIC_ACQUIRE)) {
        thread_terminate(current_thread());
        return;
    }

    __atomic_store_n(&gWorkerActive, 1u, __ATOMIC_RELEASE);
    uint8_t *fwBuf = nullptr;
    uint64_t fwSize = 0u;
    if (!inflateFirmware(&fwBuf, &fwSize)) {
        v2log("\nELDEN_VIDEO_V2 fail stage=fw_inflate rc=%d\n", kErrFwPin);
        __atomic_store_n(&gWorkerActive, 0u, __ATOMIC_RELEASE);
        thread_terminate(current_thread());
        return;
    }
    v2log("\nELDEN_VIDEO_V2 begin fw_bytes=%llu pas_id=%u carveout=0x%llx+0x%x\n",
          static_cast<unsigned long long>(fwSize), kPasId,
          static_cast<unsigned long long>(kCarveoutBase), kCarveoutBytes);

    RuntimeBox *box = new RuntimeBox();
    if (!box) {
        IOFreeData(fwBuf, fwSize);
        v2log("\nELDEN_VIDEO_V2 fail stage=box_alloc rc=%d\n", kErrNoMemory);
        __atomic_store_n(&gWorkerActive, 0u, __ATOMIC_RELEASE);
        thread_terminate(current_thread());
        return;
    }
    __atomic_store_n(&gBox, box, __ATOMIC_RELEASE);

    const int rc = box->bringup.run(fwBuf, fwSize);
    IOFreeData(fwBuf, fwSize);

    const Report &r = box->bringup.rep;
    v2log("\nELDEN_VIDEO_V2 mdt phdrs=%u loadable=%u span=0x%llx meta=%llu stored=%llu\n",
          r.mdtPhdrs, r.mdtLoadable, static_cast<unsigned long long>(r.mdtSpan),
          static_cast<unsigned long long>(r.mdtMetaBytes), static_cast<unsigned long long>(r.mdtStoredBytes));
    v2log("\nELDEN_VIDEO_V2 power gdsc_mvs0c=0x%08x gdsc_mvs0=0x%08x pll0=0x%08x hw_ver=0x%08x rpmh_reqs=%u\n",
          r.gdscMvs0c, r.gdscMvs0, r.pllMode, r.hwVer, box->bringup.rpmhSt.requests);
    v2log("\nELDEN_VIDEO_V2 smmu bank=%u grp0=%u grp1=%u fsr=0x%08x\n",
          r.smmuBank, r.smmuGrp0, r.smmuGrp1, r.smmuFsr);
    v2log("\nELDEN_VIDEO_V2 scm init=%d(%lld/0x%llx/%u) mem=%d(%lld/0x%llx/%u) auth=%d(%lld/0x%llx/%u) mpvar=%d(%lld/0x%llx/%u)\n",
          r.pasInit.rc, static_cast<long long>(r.pasInit.x0), static_cast<unsigned long long>(r.pasInit.x1), r.pasInit.calls,
          r.pasMemSetup.rc, static_cast<long long>(r.pasMemSetup.x0), static_cast<unsigned long long>(r.pasMemSetup.x1), r.pasMemSetup.calls,
          r.pasAuth.rc, static_cast<long long>(r.pasAuth.x0), static_cast<unsigned long long>(r.pasAuth.x1), r.pasAuth.calls,
          r.mpVideoVar.rc, static_cast<long long>(r.mpVideoVar.x0), static_cast<unsigned long long>(r.mpVideoVar.x1), r.mpVideoVar.calls);
    v2log("\nELDEN_VIDEO_V2 hfi boot_ok=%u ctrl_status=0x%08x sys_init_done=%u ver_ok=%u hdrs=%u pkts=%u us=%llu wd=%u fw_ver=[%s]\n",
          r.hfiBootOk ? 1u : 0u, r.ctrlStatus, r.sysInitDone ? 1u : 0u, r.versionOk ? 1u : 0u,
          r.hfiHeaders, r.hfiPackets, static_cast<unsigned long long>(r.handshakeUs), r.watchdog,
          r.fwVersion[0] ? r.fwVersion : "-");
    v2log("\nELDEN_VIDEO_V2 end rc=%d stage=%s err=%s sfr=[%s]\n",
          rc, r.failedStage, errorName(rc), r.sfr[0] ? r.sfr : "-");

    if (rc == kOk && !__atomic_load_n(&gStopRequested, __ATOMIC_ACQUIRE)) {
        unsigned v3Enabled = 1u;
        PE_parse_boot_argn("elden-video-v3", &v3Enabled, sizeof(v3Enabled));
        if (v3Enabled != 0u) {
            v2log("\nELDEN_VIDEO_V3 begin codec=h264 res=%ux%u au_bytes=%u arena_mb=%u\n",
                  eldenvideo::v3::kWidth, eldenvideo::v3::kHeight,
                  static_cast<unsigned>(sizeof(eldenvideo::v3::kAccessUnit)),
                  eldenvideo::v3::kArenaBytes / (1024u * 1024u));
            const int v3rc = box->session.run();
            const eldenvideo::v3::DecodeReport &dr = box->session.rep;
            v2log("\nELDEN_VIDEO_V3 psc count=%u res=0x%08x crop=0x%08x/0x%08x depth=0x%08x n=%u profile=%u level=%u returned=0x%08x\n",
                  dr.pscCount, dr.psc.resolution, dr.psc.crop[0], dr.psc.crop[1],
                  dr.psc.depth, dr.psc.n, dr.psc.profile, dr.psc.level, dr.psc.returned);
            v2log("\nELDEN_VIDEO_V3 decode ok=%u filled_len=%u etb=%u ebd=%u fbd=%u raw_idx=%u releases=%u drain_ack=%u last=%u us=%llu fsr=0x%08x wd=%u\n",
                  (v3rc == kOk) ? 1u : 0u, dr.filledLen, dr.etb, dr.ebd, dr.decoded,
                  dr.rawIndex, dr.releases, dr.drainAck ? 1u : 0u, dr.last ? 1u : 0u,
                  static_cast<unsigned long long>(dr.decodeUs), dr.smmuFsr, dr.watchdog);
            v2log("\nELDEN_VIDEO_V3 nv12 y=%u/%u/%u u=%u/%u/%u v=%u/%u/%u crc32=0x%08x sha256=%s golden=%u valid=%u\n",
                  dr.nv12.yMin, dr.nv12.yMean, dr.nv12.yMax,
                  dr.nv12.uMin, dr.nv12.uMean, dr.nv12.uMax,
                  dr.nv12.vMin, dr.nv12.vMean, dr.nv12.vMax,
                  dr.nv12.crc32, dr.nv12.sha256[0] ? dr.nv12.sha256 : "-",
                  dr.nv12.goldenMatch ? 1u : 0u, dr.nv12.pixelValid ? 1u : 0u);
            v2log("\nELDEN_VIDEO_V3 close stop_raw=%u stop_in=%u closed=%u unmap=%u arena_freed=%u close_rc=%d\n",
                  dr.stopRaw ? 1u : 0u, dr.stopInput ? 1u : 0u, dr.closed ? 1u : 0u,
                  dr.arenaUnmapped ? 1u : 0u, dr.arenaFreed ? 1u : 0u, dr.closeRc);
            v2log("\nELDEN_VIDEO_V3 end rc=%d stage=%s err=%s err_type=0x%08x err_flags=0x%08x port=%u\n",
                  v3rc, dr.failedStage, errorName(v3rc), dr.errorType, dr.errorFlags, dr.errorPort);
        } else {
            v2log("\nELDEN_VIDEO_V3 skipped reason=boot_arg_disabled\n");
        }
    }

    __atomic_store_n(&gWorkerActive, 0u, __ATOMIC_RELEASE);
    thread_terminate(current_thread());
}

} // namespace

extern "C" void elden_video_v2_start(void) {
    unsigned enabled = 1u;
    PE_parse_boot_argn("elden-video-v2", &enabled, sizeof(enabled));
    if (enabled == 0u || __atomic_exchange_n(&gStarted, 1u, __ATOMIC_ACQ_REL) != 0u) {
        return;
    }
    thread_t thread = nullptr;
    if (kernel_thread_start(v2Worker, nullptr, &thread) == KERN_SUCCESS) {
        thread_deallocate(thread);
    } else {
        v2log("\nELDEN_VIDEO_V2 refused worker_alloc\n");
    }
}

extern "C" int elden_video_v2_stop_for_reboot(void) {
    __atomic_store_n(&gStopRequested, 1u, __ATOMIC_RELEASE);
    for (unsigned i = 0; i < 200u && __atomic_load_n(&gWorkerActive, __ATOMIC_ACQUIRE); ++i) {
        IOSleep(10);
    }
    RuntimeBox *box = __atomic_load_n(&gBox, __ATOMIC_ACQUIRE);
    if (!box) {
        v2log("\nELDEN_VIDEO_V2 shutdown skipped=1 reason=not_active\n");
        return 0;
    }
    const int trc = box->bringup.teardown();
    const Report &r = box->bringup.rep;
    v2log("\nELDEN_VIDEO_V2 shutdown rc=%d pas_shutdown=%d(%lld/0x%llx/%u) smmu_detached=%u power_off=%u dma_freed=%u\n",
          trc, r.pasShutdown.rc, static_cast<long long>(r.pasShutdown.x0),
          static_cast<unsigned long long>(r.pasShutdown.x1), r.pasShutdown.calls,
          r.smmuDetached ? 1u : 0u, r.powerOffOk ? 1u : 0u, r.dmaFreed ? 1u : 0u);
    if (trc == 0) {
        box->hw.unmapAll();
    }
    return trc;
}
