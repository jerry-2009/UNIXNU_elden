/* SPDX-License-Identifier: MIT */
/* Kernel-side Adreno 830 (A8XX) A2D hardware 90-degree rotated present.
 *
 * Used when logical display rotation is active (sfr=1 / sheng-fb-rotate=1 or 3,
 * 3040x1904 logical landscape -> 1904x3040 portrait GOP) so landscape frames run
 * directly through the Adreno 830 2D blitter (~4-10 ms) instead of scalar CPU
 * rotation (~515 ms), while preserving the CPU path as an automatic fallback.
 *
 * Register layout & rotation enum verified against Mesa freedreno a6xx.xml /
 * tu_clear_blit.cc (CHIP >= A8XX) and A830Regs.h / A830SelfTest.cpp:
 *   - a6xx_rotation: ROTATE_0=0, ROTATE_90=1 (CW 90), ROTATE_180=2,
 *                    ROTATE_270=3 (CCW 90: dst_x = src_y, dst_y = W - 1 - src_x)
 *   - GRAS_A2D_BLT_CNTL=0x8500, SRC_XMIN..YMAX=0x8501..0x8504 (<<8),
 *     DEST_TL=0x8505, DEST_BR=0x8506
 *   - RB_CCU_CACHE_CNTL=0x88E5 (A830 sysmem = 0x087009F0)
 *   - RB_A2D_BLT_CNTL=0x8C00, PIXEL_CNTL=0x8C01,
 *     DEST_BUFFER_INFO/BASE/PITCH=0x8C17..0x8C1A (pitch >> 6)
 *   - SP_A2D_OUTPUT_INFO=0xA9BF (OUTPUT_IFMT_2D_UINT=2, FMT6_32_UINT=0x4B, mask=0xF)
 *   - TPL1_A2D_SRC_TEXTURE_INFO/SIZE/BASE/PITCH=0xB2C0..0xB2C4 (pitch << 3)
 *   - TPL1_A2D_BLT_CNTL=0xB2D2 (A6XX_TEX_2D=1 << 29)
 *   - CP_BLIT=0x2C (OP_SCALE=3)
 */
namespace {

static inline uint32_t eldenPm4OddBit(uint32_t v) {
    uint32_t p = 1;
    while (v) { p ^= 1; v &= v - 1; }
    return p;
}
static inline uint32_t eldenPm4Type4(uint32_t reg, uint32_t count) {
    return 0x40000000u | count | (eldenPm4OddBit(count) << 7) | (reg << 8) | (eldenPm4OddBit(reg) << 27);
}
static inline uint32_t eldenPm4Type7(uint32_t op, uint32_t count) {
    return 0x70000000u | count | (eldenPm4OddBit(count) << 15) | (op << 16) | (eldenPm4OddBit(op) << 23);
}
static inline uint32_t eldenA2dRegXy(uint32_t x, uint32_t y) {
    return (x & 0x3FFFu) | ((y & 0x3FFFu) << 16);
}

struct EldenGpuRotatePresentState {
    static constexpr unsigned kSrcSlots = 16;
    static constexpr uint64_t kIbIova  = 0x100000000ULL;
    static constexpr uint64_t kDstIova = 0x104000000ULL;
    static constexpr uint64_t kSrcBase = 0x108000000ULL;
    static constexpr uint64_t kSrcStep = 0x04000000ULL; /* 64 MiB per slot */

    bool initAttempted = false;
    bool ready = false;
    NativeAdrenoProcessVm *vm = nullptr;
    NativeAdrenoMemory ibMem;
    uint64_t ibHandle = 0;
    NativeAdrenoMemory dstMem;
    uint64_t dstHandle = 0;
    uint64_t dstPhys = 0;
    size_t dstBytes = 0;

    struct SrcSlot {
        IOMemoryDescriptor *desc = nullptr;
        size_t bytes = 0;
        uint64_t iova = 0;
        uint64_t handle = 0;
        uint64_t used = 0;
        NativeAdrenoMemory mem;
    };
    SrcSlot slots[kSrcSlots] = {};
    uint64_t useSeq = 0;
    uint64_t submittedCount = 0;
    uint64_t failedCount = 0;
    bool loggedInit = false;
};

static EldenGpuRotatePresentState gRotatePresent;

static IOReturn eldenRotatePresentEnsureInitLocked(uint64_t dstPhys, size_t dstMapBytes) {
    if (gRotatePresent.ready) {
        if (gRotatePresent.dstPhys == dstPhys && gRotatePresent.dstBytes == dstMapBytes)
            return kIOReturnSuccess;
        return kIOReturnBadArgument;
    }
    if (gRotatePresent.initAttempted) return kIOReturnNotReady;
    if (!g.context || !g.context->ready() || !g.submit || !g.output_bits) return kIOReturnNotReady;
    gRotatePresent.initAttempted = true;

    IOReturn rc = g.context->createVm(&gRotatePresent.vm);
    if (rc || !gRotatePresent.vm || !gRotatePresent.vm->vm()) {
        IOLog("ELDEN_GPU_PRESENT init fail step=createVm rc=0x%x\n", (unsigned)rc);
        return rc ? rc : kIOReturnNoMemory;
    }
    NativeAdrenoVm *vm = gRotatePresent.vm->vm();

    rc = gRotatePresent.ibMem.allocate(4096, g.output_bits, true, 4096);
    if (!rc) rc = gRotatePresent.ibMem.makeWriteCombined();
    if (!rc) rc = gRotatePresent.ibMem.declareSynchronized();
    if (!rc) rc = vm->map(&gRotatePresent.ibMem, 0, EldenGpuRotatePresentState::kIbIova, 1u /*R*/, 0, 2, &gRotatePresent.ibHandle);
    if (rc) {
        IOLog("ELDEN_GPU_PRESENT init fail step=ib rc=0x%x\n", (unsigned)rc);
        return rc;
    }

    rc = gRotatePresent.dstMem.importPhysical(dstPhys, dstMapBytes, g.output_bits);
    if (!rc) rc = vm->map(&gRotatePresent.dstMem, 0, EldenGpuRotatePresentState::kDstIova, 3u /*RW*/, 0, 2, &gRotatePresent.dstHandle);
    if (rc) {
        IOLog("ELDEN_GPU_PRESENT init fail step=dst pa=0x%llx bytes=%zu rc=0x%x\n",
            (unsigned long long)dstPhys, dstMapBytes, (unsigned)rc);
        return rc;
    }

    gRotatePresent.dstPhys = dstPhys;
    gRotatePresent.dstBytes = dstMapBytes;
    gRotatePresent.ready = true;
    return kIOReturnSuccess;
}

static IOReturn eldenRotatePresentMapSrcLocked(IOMemoryDescriptor *desc, size_t srcMapBytes, uint64_t *outIova) {
    for (unsigned i = 0; i < EldenGpuRotatePresentState::kSrcSlots; ++i) {
        auto &s = gRotatePresent.slots[i];
        if (s.desc == desc && s.bytes == srcMapBytes && s.handle) {
            s.used = ++gRotatePresent.useSeq;
            if (!s.mem.ownerUncached())
                (void)s.mem.publishForDevice(0, srcMapBytes, false, false, NativeAdrenoPhaseSubmit);
            *outIova = s.iova;
            return kIOReturnSuccess;
        }
    }
    unsigned victim = 0;
    for (unsigned i = 0; i < EldenGpuRotatePresentState::kSrcSlots; ++i) {
        if (!gRotatePresent.slots[i].desc) { victim = i; break; }
        if (gRotatePresent.slots[i].used < gRotatePresent.slots[victim].used) victim = i;
    }
    auto &slot = gRotatePresent.slots[victim];
    NativeAdrenoVm *vm = gRotatePresent.vm->vm();
    if (slot.desc) {
        (void)g.submit->waitAll(&g.clock, 500000);
        if (slot.handle) {
            IOReturn urc = vm->unmap(slot.handle);
            if (urc) return urc;
            slot.handle = 0;
        }
        IOReturn rrc = slot.mem.release();
        if (rrc) return rrc;
        slot.desc->release();
        slot.desc = nullptr;
        slot.bytes = 0;
        slot.used = 0;
    }
    const uint64_t iova = EldenGpuRotatePresentState::kSrcBase + uint64_t(victim) * EldenGpuRotatePresentState::kSrcStep;
    IOReturn rc = slot.mem.importDescriptor(desc, srcMapBytes, g.output_bits);
    if (rc) return rc;
    rc = vm->map(&slot.mem, 0, iova, 1u /*R*/, 0, 2, &slot.handle);
    if (rc) {
        (void)slot.mem.release();
        return rc;
    }
    if (!slot.mem.ownerUncached())
        (void)slot.mem.publishForDevice(0, srcMapBytes, false, false, NativeAdrenoPhaseSubmit);
    desc->retain();
    slot.desc = desc;
    slot.bytes = srcMapBytes;
    slot.iova = iova;
    slot.used = ++gRotatePresent.useSeq;
    *outIova = iova;
    return kIOReturnSuccess;
}

static size_t eldenBuildA830RotateBlitIb(uint32_t *w,
    uint64_t srcIova, uint64_t srcStride, uint32_t srcW, uint32_t srcH,
    uint64_t dstIova, uint64_t dstStride, uint32_t dstW, uint32_t dstH,
    uint32_t a2dRotate) {
    size_t n = 0;
    /* FMT6_32_UINT (0x4B), R2D_INT32 (7), mask 0xF, SOLID_COLOR=0, ROTATE=a2dRotate */
    const uint32_t bltCntl = (a2dRotate & 7u) | (0x4Bu << 8) | (0xFu << 20) | (7u << 24);
    const uint32_t outInfo = (2u << 1) | (0x4Bu << 3) | (0xFu << 12); /* OUTPUT_IFMT_2D_UINT, FMT6_32_UINT, mask 0xF */
    const uint32_t srcInfo = 0x4Bu | (1u << 20) | (1u << 22);         /* FMT6_32_UINT, TILE6_LINEAR, unk20=1, unk22=1 */

    w[n++] = eldenPm4Type7(0x17u /*CP_THREAD_CONTROL*/, 1);
    w[n++] = (1u << 31) | 1u; /* A8XX_CP_THREAD_SYNC | A8XX_CP_THREAD_BR */
    w[n++] = eldenPm4Type7(0x46u /*CP_EVENT_WRITE7*/, 1);
    w[n++] = 0x21u; /* A8XX_EVENT_CCU_CLEAN_COLOR */
    w[n++] = eldenPm4Type7(0x46u /*CP_EVENT_WRITE7*/, 1);
    w[n++] = 0x19u; /* A8XX_EVENT_CCU_INVALIDATE_COLOR */
    w[n++] = eldenPm4Type7(0x46u /*CP_EVENT_WRITE7*/, 1);
    w[n++] = 0x33u; /* A8XX_EVENT_CACHE_INVALIDATE7 */
    w[n++] = eldenPm4Type7(0x26u /*CP_WAIT_FOR_IDLE*/, 0);

    w[n++] = eldenPm4Type4(0x088E5u /*A8XX_RB_CCU_CACHE_CNTL*/, 1);
    w[n++] = 0x087009F0u; /* A830_RB_CCU_CACHE_CNTL_SYSMEM */

    w[n++] = eldenPm4Type4(0x08C00u /*A8XX_RB_A2D_BLT_CNTL..PIXEL_CNTL*/, 2);
    w[n++] = bltCntl;
    w[n++] = 0u; /* PIXEL_OP_DISABLED */

    w[n++] = eldenPm4Type4(0x08500u /*A8XX_GRAS_A2D_BLT_CNTL..DEST_BR*/, 7);
    w[n++] = bltCntl;
    w[n++] = 0u;                   /* SRC_XMIN */
    w[n++] = (srcW - 1u) << 8;     /* SRC_XMAX */
    w[n++] = 0u;                   /* SRC_YMIN */
    w[n++] = (srcH - 1u) << 8;     /* SRC_YMAX */
    w[n++] = eldenA2dRegXy(0u, 0u);
    w[n++] = eldenA2dRegXy(dstW - 1u, dstH - 1u);

    w[n++] = eldenPm4Type4(0x0B2D2u /*A8XX_TPL1_A2D_BLT_CNTL*/, 1);
    w[n++] = 1u << 29; /* A8XX_TEX_2D */

    w[n++] = eldenPm4Type4(0x0A9BFu /*A8XX_SP_A2D_OUTPUT_INFO*/, 1);
    w[n++] = outInfo;

    w[n++] = eldenPm4Type4(0x0B2C0u /*A8XX_TPL1_A2D_SRC_TEXTURE_INFO..PITCH*/, 5);
    w[n++] = srcInfo;
    w[n++] = (srcW & 0x7FFFu) | ((srcH & 0x7FFFu) << 15);
    w[n++] = uint32_t(srcIova);
    w[n++] = uint32_t(srcIova >> 32);
    w[n++] = uint32_t(srcStride) << 3; /* A7XX+/A8XX: PITCH in bits [23:3] */

    w[n++] = eldenPm4Type4(0x08C17u /*A8XX_RB_A2D_DEST_BUFFER_INFO..PITCH*/, 4);
    w[n++] = 0x4Bu; /* FMT6_32_UINT, TILE6_LINEAR, swap=0 */
    w[n++] = uint32_t(dstIova);
    w[n++] = uint32_t(dstIova >> 32);
    w[n++] = uint32_t(dstStride >> 6); /* RB_A2D_DEST_BUFFER_PITCH: bytes >> 6 */

    w[n++] = eldenPm4Type7(0x26u /*CP_WAIT_FOR_IDLE*/, 0);
    w[n++] = eldenPm4Type7(0x2Cu /*CP_BLIT*/, 1);
    w[n++] = 3u; /* A8XX_CP_BLIT_OP_SCALE */
    w[n++] = eldenPm4Type7(0x26u /*CP_WAIT_FOR_IDLE*/, 0);
    w[n++] = eldenPm4Type7(0x46u /*CP_EVENT_WRITE7*/, 1);
    w[n++] = 0x21u; /* A8XX_EVENT_CCU_CLEAN_COLOR */
    w[n++] = eldenPm4Type7(0x26u /*CP_WAIT_FOR_IDLE*/, 0);
    return n;
}

} // namespace

extern "C" int elden_gpu_rotate_present(
    IOMemoryDescriptor *srcMemory, uint64_t srcAllocation, uint64_t srcStride,
    uint32_t srcWidth, uint32_t srcHeight,
    uint64_t dstPhysical, uint64_t dstBytes, uint64_t dstStride,
    uint32_t dstWidth, uint32_t dstHeight,
    unsigned rotateMode) {
    EldenGpuCallLease lease(&eldenGate);
    if (!lease) return kIOReturnNotReady;
    if (!g.published || !g.lock || !g.context || !g.submit || !g.clock.now_us) return kIOReturnNotReady;
    if (!srcMemory || !srcWidth || !srcHeight || !dstWidth || !dstHeight) return kIOReturnBadArgument;
    if (rotateMode != 0 && rotateMode != 1 && rotateMode != 3) return kIOReturnBadArgument;
    if (rotateMode == 0) {
        if (srcWidth != dstWidth || srcHeight != dstHeight) return kIOReturnBadArgument;
    } else {
        if (srcWidth != dstHeight || srcHeight != dstWidth) return kIOReturnBadArgument;
    }
    if (srcWidth > 16384 || srcHeight > 16384 || dstWidth > 16384 || dstHeight > 16384) return kIOReturnBadArgument;
    if ((srcStride & 63) || srcStride < uint64_t(srcWidth) * 4) return kIOReturnBadArgument;
    if ((dstStride & 63) || dstStride < uint64_t(dstWidth) * 4) return kIOReturnBadArgument;
    if ((dstPhysical & 4095) || !dstBytes) return kIOReturnBadArgument;

    const size_t srcMapBytes = size_t((srcAllocation + 4095ULL) & ~4095ULL);
    const size_t dstMapBytes = size_t((dstBytes + 4095ULL) & ~4095ULL);
    if (srcMapBytes < size_t(srcStride * srcHeight) || dstMapBytes < size_t(dstStride * dstHeight))
        return kIOReturnBadArgument;
    if (srcMapBytes > (64ULL << 20) || dstMapBytes > (64ULL << 20))
        return kIOReturnBadArgument;

    /* A8XX ROTATE_0 (0) = 0 deg (mode==0); ROTATE_270 (3) = 90 deg CCW (mode==1); ROTATE_90 (1) = 90 deg CW (mode==3). */
    const uint32_t a2dRotate = (rotateMode == 0) ? 0u : ((rotateMode == 1) ? 3u : 1u);
    uint32_t fence = 0;
    uint64_t srcIova = 0;
    IOReturn rc = kIOReturnSuccess;

    IOLockLock(g.lock);
    if (eldenGpuClosed(&eldenGate) || !g.published || g.ring->poisoned()) {
        IOLockUnlock(g.lock);
        return kIOReturnNotReady;
    }
    rc = eldenRotatePresentEnsureInitLocked(dstPhysical, dstMapBytes);
    if (!rc) rc = eldenRotatePresentMapSrcLocked(srcMemory, srcMapBytes, &srcIova);
    if (!rc) {
        uint32_t *ibWords = static_cast<uint32_t *>(gRotatePresent.ibMem.mapping());
        const size_t wordCount = eldenBuildA830RotateBlitIb(
            ibWords, srcIova, srcStride, srcWidth, srcHeight,
            EldenGpuRotatePresentState::kDstIova, dstStride, dstWidth, dstHeight, a2dRotate);
        __asm__ volatile("dsb sy" ::: "memory");
        NativeAdrenoSubmitBuffer ib{gRotatePresent.ibHandle, EldenGpuRotatePresentState::kIbIova, wordCount * 4};
        g.submit->nextPriority(0);
        rc = g.submit->submit(gRotatePresent.vm->vm(), &ib, 1, 0, &fence, &g.clock);
        g.submit->nextPriority(-1);
    }
    IOLockUnlock(g.lock);

    if (rc) {
        ++gRotatePresent.failedCount;
        if (gRotatePresent.failedCount <= 4)
            IOLog("ELDEN_GPU_PRESENT submit fail mode=%u a2d_rot=%u rc=0x%x\n", rotateMode, a2dRotate, (unsigned)rc);
        return rc;
    }

    /* Wait outside g.lock (same pattern as NativeAdrenoMethodWaitFence), bounded 200 ms. */
    const uint64_t began = g.clock.now_us(g.clock.cookie);
    const uint64_t timeoutUs = 200000ULL;
    rc = kIOReturnTimeout;
    for (;;) {
        const uint64_t waited = g.clock.now_us(g.clock.cookie) - began;
        if (waited >= timeoutUs || !fencePending(fence)) {
            IOLockLock(g.lock);
            rc = g.submit->wait(fence, &g.clock, 0);
            IOLockUnlock(g.lock);
            if (rc != kIOReturnTimeout || waited >= timeoutUs) break;
        }
        if (!g.clock.idle || g.clock.idle(g.clock.cookie)) {
            IOLockLock(g.lock);
            rc = g.submit->wait(fence, &g.clock, 0);
            IOLockUnlock(g.lock);
            break;
        }
    }

    if (rc) {
        ++gRotatePresent.failedCount;
        if (gRotatePresent.failedCount <= 4)
            IOLog("ELDEN_GPU_PRESENT wait fail fence=%u rc=0x%x\n", fence, (unsigned)rc);
        return rc;
    }

    ++gRotatePresent.submittedCount;
    if (!gRotatePresent.loggedInit) {
        gRotatePresent.loggedInit = true;
        IOLog("\nELDEN_GPU_PRESENT ok rotate_mode=%u a2d_rot=%u src=%ux%u(stride=%llu) dst=%ux%u(stride=%llu) pa=0x%llx fence=%u\n",
            rotateMode, a2dRotate, srcWidth, srcHeight, (unsigned long long)srcStride,
            dstWidth, dstHeight, (unsigned long long)dstStride, (unsigned long long)dstPhysical, fence);
    }
    return kIOReturnSuccess;
}
