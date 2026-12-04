extern "C" unsigned native_legacy_fb_cache_mode(void);
#include "NativeLegacyRequest.h"
#include "CopyPairs.h"
#include "NativeLegacySourceCache.h"
#include "NativeLatchSchedule.h"
#include "EldenMdpLineWaiter.h"
extern "C" {
#include "EldenDisplay165HzPacing.c"
#include "EldenPeriodEstimator.c"
#include "EldenDisplayFlipFsm.c"
}
// SPDX-License-Identifier: BSD-2-Clause-Patent
// Reuse the unchanged original generic framebuffer implementation. Unknown
// backend leaves stop; this class is not yet a published system display.
#include "OriginalLegacyFramebufferABI.h"
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IOWorkLoop.h>
#include <IOKit/IOInterruptEventSource.h>
#include <IOKit/IOTimerEventSource.h>
#include <kern/clock.h>
#include <IOKit/pwr_mgt/IOPM.h>
#include <IOKit/pwr_mgt/IOPMpowerState.h>
#include <libkern/c++/OSData.h>
#include <pexpert/pexpert.h>
extern "C" __attribute__((noreturn)) void native_legacy_backend_guard(unsigned,void *,void *);
extern "C" IOService *native_legacy_display_allocate(void);
extern "C" bool native_legacy_gop_mapping_observed(IOService *,IOMemoryMap *,uint32_t,uint32_t);
extern "C" void native_legacy_registration_observed(IOService *);
extern "C" void native_legacy_swap_stage(unsigned);
extern "C" void native_legacy_client_enter(task_t,uint32_t);
extern "C" void native_legacy_client_observed(IOReturn,IOUserClient *);
extern "C" void native_legacy_pm_observed(unsigned,IOReturn,unsigned long);
extern "C" IOMemoryDescriptor *native_legacy_surface_descriptor(OSObject *);
extern "C" uint64_t native_legacy_surface_width(OSObject *),native_legacy_surface_height(OSObject *);
extern "C" uint64_t native_legacy_surface_stride(OSObject *),native_legacy_surface_allocation(OSObject *);
extern "C" uint32_t native_legacy_surface_format(OSObject *),native_legacy_surface_planes(OSObject *);
extern "C" void native_legacy_frame_observed(unsigned kind,uint64_t count,uint64_t minx,uint64_t miny,uint64_t maxx,uint64_t maxy);
extern "C" void native_legacy_frame_colors_observed(const uint32_t *colors,const uint64_t *counts,uint64_t other);
extern "C" void native_legacy_swap_validation_observed(bool,unsigned,const void *,const void *);
// The surface of a rejected swap, as the validator read it: width, height, format, planes, stride, allocation, descriptor length.
extern "C" void native_legacy_surface_rejected(uint64_t,uint64_t,uint32_t,uint32_t,uint64_t,uint64_t,uint64_t);
extern "C" bool native_legacy_prepare_scanout(void);
extern "C" void native_legacy_transfer_observed(IOReturn,const void *,uint64_t);
extern "C" void native_legacy_copy_timing_observed(uint64_t ticks,uint64_t bytes);
extern "C" void native_legacy_retirement_observed(IOService *);
// GPU hand-off (boot-arg sheng-fb-gpu=1): the frame is offered to the privileged GPU client instead of being copied; the swap retires when the
// client reports the GPU copy done (native_legacy_gpu_complete). A refused offer or a failed copy uses the CPU copy below and is counted.
extern "C" bool native_legacy_gpu_offer(void *display,IOMemoryDescriptor *,uint64_t stride,uint32_t width,uint32_t height);
extern "C" void native_legacy_gpu_fallback_observed(int status);
// Swaps retired when the GPU client took the frame (before its copy finished), and copies that then failed after such a retirement.
extern "C" {volatile uint64_t native_legacy_early_retires,native_legacy_early_failures;}
// Display refresh tick (boot-arg sheng-vsync=<Hz>, 0 or absent: off). The original family sends the compositor's vsync message (type 5)
// through native_legacy_vsync_notify, the unchanged original sender, but only a platform subclass calls it from the panel's vblank and
// that subclass is not part of this port: without it the render server never saw a vsync. The GOP scanout has no vblank interrupt, so a
// work-loop timer stands in for it while at least one client has vsync notifications enabled. Events: 0 armed, 1 sent, 2 idle (no client),
// 3 late (deadline passed, cadence restarted), 4 started, 5 refresh properties reported at that rate.
extern "C" void native_legacy_vsync_notify(void *display,uint64_t timestamp,uint64_t continuousTime,uint64_t interval);
// The unchanged original setDisplayRefreshProperties: publishes IOMFBDisplayRefresh from slot 301 (getRefreshAttributes below).
extern "C" bool native_legacy_set_refresh_properties(void *display);
extern "C" void native_legacy_vsync_observed(unsigned event,unsigned hz);
extern "C" uint64_t mach_continuous_time(void);
// OPT-E1 / M4.8 GPU surface-fence and IRQ display-wake hooks (ported from GopFramebuffer-official).
// Weak imports preserve CPU-only builds when no GPU fence provider is linked.
struct NativeAdrenoSurfaceFenceInfo {
    uint32_t global_submitted;
    uint32_t global_retired;
    uint32_t ring_done[2];
    uint32_t surf_target[2];
    uint32_t recovery_epoch;
    uint32_t detail_state;
    uint32_t flags;
};
extern "C" bool native_adreno_fences(uint32_t *submitted,uint32_t *retired) __attribute__((weak_import));
extern "C" bool native_adreno_fences_detail(uint32_t *,uint32_t *,uint32_t *) __attribute__((weak_import));
extern "C" bool native_adreno_surface_fence(uint64_t first_pa,uint64_t mid_pa,uint64_t last_pa,NativeAdrenoSurfaceFenceInfo *info) __attribute__((weak_import));
extern "C" void native_adreno_register_display_wake(void (*cb)(void *ctx),void *ctx) __attribute__((weak_import));
extern "C" void native_adreno_arm_display_watch(uint32_t r0Target,uint32_t r1Target,uint32_t globalTarget,bool useSurface) __attribute__((weak_import));
extern "C" void native_adreno_disarm_display_watch(void) __attribute__((weak_import));
// Kernel-side Adreno 830 A2D 90-degree rotated present (EldenGpu); optional (non-zero -> CPU rotate fallback).
extern "C" int elden_gpu_rotate_present(IOMemoryDescriptor *srcMemory,uint64_t srcAllocation,uint64_t srcStride,
    uint32_t srcWidth,uint32_t srcHeight,uint64_t dstPhysical,uint64_t dstBytes,uint64_t dstStride,
    uint32_t dstWidth,uint32_t dstHeight,unsigned rotateMode) __attribute__((weak_import));

// 32-bit BGRA, plain ('BGRA') or in Apple's lossless-compressed spelling ('&BGA', one plane): the GPU that renders the surface here writes plain rows
// either way (no compression is implemented), so the bytes are the same.
static inline bool nativeBgra(uint32_t format,uint32_t planes) {
    return (format==0x42475241 && !planes) || (format==0x26424741 && planes<=1);
}
// Logical-to-panel 90-degree presentation (boot-arg sheng-fb-rotate or compact alias sfr: 0 none, 1 CCW, 3 CW).
// /chosen/display-rotation and PE_Video.v_rotate stay 0; only IOMFB dimensions and the
// presentation blit are rotated (3040x1904 logical landscape -> 1904x3040 portrait GOP).
static unsigned eldenRotateMode() {
    static int mode=-1;
    if(mode<0){unsigned v=0;if(!PE_parse_boot_argn("sheng-fb-rotate",&v,sizeof v))PE_parse_boot_argn("sfr",&v,sizeof v);mode=(v==1||v==3)?(int)v:0;}
    return (unsigned)mode;
}
static void eldenPanelFromSystem(uint32_t width,uint32_t height,uint32_t *panelWidth,uint32_t *panelHeight) {
    if(eldenRotateMode()){*panelWidth=height;*panelHeight=width;}else{*panelWidth=width;*panelHeight=height;}
}
static inline int elden_fb_rotate_pixels(void *destination,uint64_t destinationBytes,
    const void *source,uint64_t sourceBytes,uint64_t sourceStride,
    uint32_t width,uint32_t height,unsigned mode) {
    if((mode!=1 && mode!=3) || !destination || !source || !width || !height || width>16384 || height>16384 ||
       !native_legacy_surface_bounds(width,height,sourceStride,sourceBytes,sourceBytes) ||
       destinationBytes<(uint64_t)width*height*4 || destinationBytes>UINTPTR_MAX ||
       sourceBytes>UINTPTR_MAX) return 0;
    uintptr_t src=(uintptr_t)source,dst=(uintptr_t)destination;
    if(src>UINTPTR_MAX-sourceBytes || dst>UINTPTR_MAX-destinationBytes) return 0;
    const uint32_t tile=32;
    for(uint32_t by=0;by<height;by+=tile) {
        const uint32_t ey=by+tile<height?by+tile:height;
        for(uint32_t bx=0;bx<width;bx+=tile) {
            const uint32_t ex=bx+tile<width?bx+tile:width;
            for(uint32_t y=by;y<ey;++y) {
                const unsigned char *in=(const unsigned char *)(src+(uint64_t)y*sourceStride);
                for(uint32_t x=bx;x<ex;++x) {
                    uint32_t value;
                    __builtin_memcpy(&value,in+(uint64_t)x*4,4);
                    const uint32_t dx=mode==1?y:height-1-y;
                    const uint32_t dy=mode==1?width-1-x:x;
                    __builtin_memcpy((unsigned char *)(dst+((uint64_t)dy*height+dx)*4),&value,4);
                }
            }
        }
    }
    return 1;
}
class NativeLegacyDisplay : public IOMobileFramebufferLegacy {
    OSDeclareDefaultStructors(NativeLegacyDisplay)
    IOMemoryMap *bootMapping=nullptr;
    uint32_t scanBudget=32;
    // Upstream mapping cache: bounded references under the display work-loop.
    struct SourceOps {
        IOMemoryMap *map(IOMemoryDescriptor *memory) {
            IOMemoryMap *mapping=memory->map(kIOMapAnywhere|kIOMapReadOnly);
            if(mapping && !mapping->getVirtualAddress())OSSafeReleaseNULL(mapping);
            return mapping;
        }
        uint64_t length(IOMemoryMap *mapping) {return mapping->getLength();}
        void retain(IOMemoryDescriptor *memory) {memory->retain();}
        void release(IOMemoryDescriptor *memory,IOMemoryMap *mapping) {OSSafeReleaseNULL(mapping);OSSafeReleaseNULL(memory);}
    };
    NativeLegacySourceCache<IOMemoryDescriptor,IOMemoryMap> sources;
    IOMemoryMap *sourceMapping(IOMemoryDescriptor *memory,uint64_t allocation) {SourceOps ops;return sources.lookup(ops,memory,allocation);}
    void dropSources() {SourceOps ops;sources.drop(ops);}
    void *shadow=nullptr;uint64_t shadowBytes=0;bool shadowValid=false;
    void *turned=nullptr;uint64_t turnedBytes=0;
    uint64_t rotateCopyCount=0;
    void releaseTurned() {if(turned){IOFreeAligned(turned,(vm_size_t)turnedBytes);turned=nullptr;turnedBytes=0;}}
    bool primary=false;
    bool logicalPM=false;
    bool transferred=false;
    // Every request the validator accepted and the family has not retired yet. A client may submit swap N+1 while swap N is still on the GPU
    // (int-131: swap 3 was validated during swap 2's GPU copy and one remembered pointer lost swap 2, which then never retired and left
    // every wait on it busy), so more than one can be pending.
    const OriginalLegacySwapRequest *validated[8]={};
    bool isValidated(const OriginalLegacySwapRequest *request) const {
        if(!request)return false;
        for(auto entry: validated)if(entry==request)return true;
        return false;
    }
    void removeValidated(const OriginalLegacySwapRequest *request) {for(auto &entry: validated)if(entry==request)entry=nullptr;}
    void addValidated(const OriginalLegacySwapRequest *request) {
        if(isValidated(request))return;
        for(auto &entry: validated)if(!entry){entry=request;return;}
        validated[0]=request;
    }
    const OriginalLegacySwapRequest *gpuRequest=nullptr;
    uint64_t gpuLength=0;
    bool gpuBypass=false;
    elden_mdp::EldenMdpLineWaiter mdpLineWaiter;
    EldenDisplayPacer dispPacer={};
    EldenPeriodEstimator dispPeriodEst={};
    EldenDisplayFlipFsm dispFlipFsm={};
    EldenRelbufQueue dispRelbuf={};
    bool dispPacingReady=false;
    uint64_t dispPacingSeq=0,dispPacingRelbufPushed=0,dispPacingRelbufPopped=0,dispPacingLastDeadlineNs=0;
    uint64_t gpuOfferAccepted=0,gpuOfferDeclined=0,gpuCopyStartTicks=0;
    // The swap of the frame the GPU client is copying already retired (boot-arg sheng-early-retire, default 1).
    bool gpuRetired=false;
    // The refresh tick runs on the family's work loop, the loop of the command gate that registers and removes the vsync clients, so the
    // client queue at +5592 never changes while the sender walks it.
    IOTimerEventSource *vsyncTimer=nullptr;
    uint64_t vsyncInterval=0,vsyncNext=0;
    uint64_t vsyncPllAnchor=0,vsyncPllMaxSlew=0;
    uint64_t latchLeadAbs=0,latchPollAbs=0;
    unsigned vsyncHz=0;
    bool vsyncArmed=false;
    // Feature toggles (all default ON; boot-arg =0 provides one-click fallback without growing boot-args):
    //   gop-vsync-pll=0/1, gop-latch-2stage=0/1, gop-surface-fence=0/1, gop-fence-irq=0/1.
    bool gopVsyncPll=true;
    bool gopLatch2Stage=true;
    bool gopSurfaceFence=true;
    bool gopFenceIrq=true;
    // Adaptive 2-stage PLL-aware latch timer state (Wave 3 R3-1 / 14894a4).
    IOTimerEventSource *latchTimer=nullptr;
    const OriginalLegacySwapRequest *latchRequest=nullptr;
    uint64_t latchStart=0,latchTarget=0;
    bool latchCoarseWake=false;
    uint64_t latchCoarseSleeps=0,latchFinePolls=0,latchCoarseOvershoots=0,latchDirectRetires=0;
    // VSync PLL telemetry.
    uint64_t vsyncLastTickAbs=0;
    uint64_t vsyncTickCount=0,vsyncLateCount=0,vsyncPllSlewCount=0;
    uint32_t vsyncPeriodMinUs=0xffffffffu,vsyncPeriodMaxUs=0,vsyncJitterMaxUs=0;
    // Per-surface GPU fence + IRQ display wake state (M4.7 c01b760 + M4.8 558108c).
    IOTimerEventSource *fenceTimer=nullptr;
    // Wave 28i: non-blocking tear-wait deferral timer (replaces 4 ms IODelay workloop stall).
    IOTimerEventSource *tearTimer=nullptr;
    const OriginalLegacySwapRequest *tearFor=nullptr;
    uint64_t tearStartTicks=0,tearLastTicks=0;
    uint32_t tearLastLine=0,tearDeferMaxUs=0;
    uint64_t tearDefers=0,tearDeferTimeouts=0;
    IOInterruptEventSource *fenceWakeSource=nullptr;
    const OriginalLegacySwapRequest *fenceFor=nullptr;
    uint32_t fenceTarget=0;
    uint64_t fenceSince=0;
    bool fenceCaptured=false,fenceSlow=false,fenceWatchArmed=false;
    bool e1HaveSurf=false;
    uint32_t e1SurfTarget[2]={0,0};
    uint32_t e1SurfEpoch=0;
    uint16_t e1Flags=0;
    uint64_t e1StartUs=0,e1SurfReadyUs=0,e1GlobalReadyUs=0;
    uint64_t fenceQueries=0,fenceHitR0=0,fenceHitR1=0,fenceHitNone=0,fenceHitFallback=0;
    uint64_t fenceEarlyVsGlobal=0,fenceWaits=0,fenceIrqWakes=0,fenceTimerFallbacks=0;
    uint64_t fenceWaitUsTotal=0,fenceSlowCount=0,fenceTimeoutForced=0;
    uint32_t fenceWaitUsMax=0;
    uint64_t fenceReportCount=0;

    static uint64_t nowUs() {
        uint64_t ns=0;absolutetime_to_nanoseconds(mach_absolute_time(),&ns);return ns/1000ull;
    }
    void logPllStats(const char *tag) {
        const uint32_t minUs=vsyncPeriodMinUs==0xffffffffu?0u:vsyncPeriodMinUs;
        IOLog("\nELDEN_GOP_PLL %s ticks=%llu late=%llu slew=%llu anchor=%u period_us=%u..%u jitter_max_us=%u coarse=%llu fine=%llu overshoot=%llu direct=%llu\n",
            tag,vsyncTickCount,vsyncLateCount,vsyncPllSlewCount,vsyncPllAnchor?1u:0u,
            minUs,vsyncPeriodMaxUs,vsyncJitterMaxUs,
            latchCoarseSleeps,latchFinePolls,latchCoarseOvershoots,latchDirectRetires);
    }
    void logFenceStats(const char *tag) {
        IOLog("\nELDEN_GOP_FENCE %s queries=%llu r0=%llu r1=%llu none=%llu fb=%llu early=%llu waits=%llu irq=%llu timer=%llu wait_total_us=%llu wait_max_us=%u slow=%llu forced=%llu\n",
            tag,fenceQueries,fenceHitR0,fenceHitR1,fenceHitNone,fenceHitFallback,
            fenceEarlyVsGlobal,fenceWaits,fenceIrqWakes,fenceTimerFallbacks,
            fenceWaitUsTotal,fenceWaitUsMax,fenceSlowCount,fenceTimeoutForced);
    }
    void logPacingStats(const char *tag) {
        if(!dispPacingReady)return;
        const uint64_t estNs=dispPeriodEst.estimated_period_ns;
        const uint64_t nomNs=dispPeriodEst.nominal_period_ns;
        const uint64_t errNs=(estNs>=nomNs)?(estNs-nomNs):(nomNs-estNs);
        IOLog("\nELDEN_DISPLAY_PACING %s hz=%u est_ns=%llu nom_ns=%llu err_ns=%llu samples=%u flips=%llu committed=%u latchup_resets=%u wdog_rec=%u suspend_flush=%u relbuf=%llu/%llu\n",
            tag,dispPacer.refresh_hz,estNs,nomNs,errNs,dispPeriodEst.count,
            dispPacingSeq,dispFlipFsm.flips_committed,dispPacer.latchup_resets,
            dispFlipFsm.wdog_recoveries,dispFlipFsm.suspend_flushes,
            dispPacingRelbufPushed,dispPacingRelbufPopped);
    }
    void disarmFenceWatch() {
        if(fenceWatchArmed) {
            fenceWatchArmed=false;
            if(&native_adreno_disarm_display_watch)native_adreno_disarm_display_watch();
        }
    }

    bool vsyncWanted() const {
        const void *head=nullptr;memcpy(&head,reinterpret_cast<const unsigned char *>(this)+5592,sizeof(head));return head;
    }
    // Selector 72's registration of a vsync client ends in kickSwapQueue (slot 290), which arms the tick; the tick stops by itself once
    // the last client is removed.
    void armVsync() {
        if(!vsyncTimer || vsyncArmed || !vsyncWanted())return;
        vsyncArmed=true;vsyncNext=mach_absolute_time()+vsyncInterval;
        vsyncTimer->wakeAtTime(vsyncNext);native_legacy_vsync_observed(0,vsyncHz);
    }
    static void vsyncFired(OSObject *owner,IOTimerEventSource *) {static_cast<NativeLegacyDisplay *>(owner)->vsyncTick();}
    void vsyncTick() {
        vsyncArmed=false;
        if(!vsyncTimer)return;
        if(!vsyncWanted()){native_legacy_vsync_observed(2,vsyncHz);return;}
        const uint64_t now=mach_absolute_time();
        ++vsyncTickCount;
        if(vsyncLastTickAbs && now>vsyncLastTickAbs) {
            uint64_t dtNs=0;absolutetime_to_nanoseconds(now-vsyncLastTickAbs,&dtNs);
            const uint32_t dtUs=(uint32_t)(dtNs/1000ull);
            if(dtUs<vsyncPeriodMinUs)vsyncPeriodMinUs=dtUs;
            if(dtUs>vsyncPeriodMaxUs)vsyncPeriodMaxUs=dtUs;
            const uint32_t nomUs=vsyncHz?(1000000u/vsyncHz):8333u;
            const uint32_t jit=dtUs>=nomUs?(dtUs-nomUs):(nomUs-dtUs);
            if(jit>vsyncJitterMaxUs)vsyncJitterMaxUs=jit;
        }
        vsyncLastTickAbs=now;
        if(dispPacingReady) {
            uint64_t nowNs=0;absolutetime_to_nanoseconds(now,&nowNs);
            const uint64_t estNs=elden_period_est_push(&dispPeriodEst,nowNs);
            if(estNs)dispFlipFsm.period_ns=estNs;
            const uint64_t committed=elden_disp_flip_on_vsync_isr(&dispFlipFsm,nowNs);
            if(committed!=0ull && elden_relbuf_push(&dispRelbuf,committed,nowNs))++dispPacingRelbufPushed;
            (void)elden_disp_flip_watchdog_tick(&dispFlipFsm,nowNs);
            uint64_t rbId=0,rbTs=0;
            while(elden_relbuf_pop(&dispRelbuf,&rbId,&rbTs))++dispPacingRelbufPopped;
            if(vsyncTickCount==64)logPacingStats("vsync");
        }
        native_legacy_vsync_notify(this,now,mach_continuous_time(),vsyncInterval);
        native_legacy_vsync_observed(1,vsyncHz);
        vsyncNext+=vsyncInterval;
        if(vsyncNext<=now){vsyncNext=now+vsyncInterval;++vsyncLateCount;native_legacy_vsync_observed(3,vsyncHz);}
        // M4.7 P0-6 (c01b760): smooth PLL phase-lock of vsyncNext to vsyncPllAnchor.
        if(gopVsyncPll && vsyncInterval && vsyncPllMaxSlew && vsyncPllAnchor &&
           now>=vsyncPllAnchor && (now-vsyncPllAnchor)<=vsyncInterval*16ull && vsyncNext>vsyncPllAnchor) {
            const uint64_t rem=(vsyncNext-vsyncPllAnchor)%vsyncInterval;
            if(rem<=vsyncInterval/2) {
                uint64_t step=rem/2;
                if(step>vsyncPllMaxSlew)step=vsyncPllMaxSlew;
                const uint64_t minNext=now+vsyncInterval/2;
                if(vsyncNext>minNext) {
                    const uint64_t avail=vsyncNext-minNext;
                    if(step>avail)step=avail;
                    if(step){vsyncNext-=step;++vsyncPllSlewCount;}
                }
            } else {
                uint64_t step=(vsyncInterval-rem)/2;
                if(step>vsyncPllMaxSlew)step=vsyncPllMaxSlew;
                if(step){vsyncNext+=step;++vsyncPllSlewCount;}
            }
        }
        if(vsyncTickCount==120 || vsyncTickCount==600 || vsyncTickCount==1200 ||
           vsyncTickCount==2400 || vsyncTickCount==4800 || vsyncTickCount==9600) {
            logPllStats("vsync");
            logFenceStats("vsync");
            logPacingStats("vsync");
        }
        vsyncArmed=true;vsyncTimer->wakeAtTime(vsyncNext);
    }
    void startVsync() {
        unsigned hz=0;PE_parse_boot_argn("sheng-vsync",&hz,sizeof(hz));
        if(!hz || hz>240 || !primary || !bootMapping || vsyncTimer)return;
        IOWorkLoop *loop=getWorkLoop();
        if(!loop)return;
        IOTimerEventSource *timer=IOTimerEventSource::timerEventSource(this,&NativeLegacyDisplay::vsyncFired);
        if(!timer)return;
        if(loop->addEventSource(timer)!=kIOReturnSuccess){timer->release();return;}
        nanoseconds_to_absolutetime(1000000000ull/hz,&vsyncInterval);
        nanoseconds_to_absolutetime(500000ull,&vsyncPllMaxSlew);
        nanoseconds_to_absolutetime(300000ull,&latchLeadAbs);
        nanoseconds_to_absolutetime(150000ull,&latchPollAbs);
        if(vsyncInterval && vsyncPllMaxSlew>vsyncInterval/4)vsyncPllMaxSlew=vsyncInterval/4;
        vsyncHz=hz;vsyncTimer=timer;native_legacy_vsync_observed(4,hz);
        uint64_t intervalNs=0;absolutetime_to_nanoseconds(vsyncInterval,&intervalNs);
        {
            uint64_t nowNs=0;absolutetime_to_nanoseconds(mach_absolute_time(),&nowNs);
            const uint32_t pacerHz=elden_disp_period_ns_for_hz(hz)?hz:120u;
            const uint64_t nomNs=elden_disp_period_ns_for_hz(pacerHz);
            elden_disp_pacer_init(&dispPacer,pacerHz,nowNs);
            elden_period_est_init(&dispPeriodEst,nomNs);
            elden_disp_flip_init(&dispFlipFsm,nomNs);
            elden_relbuf_init(&dispRelbuf);
            dispPacingSeq=0;dispPacingRelbufPushed=0;dispPacingRelbufPopped=0;dispPacingLastDeadlineNs=0;
            dispPacingReady=true;
            IOLog("\nELDEN_DISPLAY_PACING init hz=%u nominal_ns=%llu max_drift_ns=%u flip_wdog_frames=%u relbuf_slots=%u\n",
                dispPacer.refresh_hz,dispPacer.period_ns,dispPacer.max_phase_drift_ns,
                ELDEN_FLIP_WDOG_FRAMES,ELDEN_DISP_RELBUF_SLOTS);
        }
        IOLog("\nELDEN_GOP_PLL init pll=%u latch2=%u surf_fence=%u fence_irq=%u wake_sym=%u surf_sym=%u hz=%u interval_us=%llu\n",
            gopVsyncPll?1u:0u,gopLatch2Stage?1u:0u,gopSurfaceFence?1u:0u,gopFenceIrq?1u:0u,
            (&native_adreno_register_display_wake!=nullptr)?1u:0u,
            (&native_adreno_surface_fence!=nullptr)?1u:0u,
            hz,intervalNs/1000ull);
        // A client may already have registered: arm under the gate, like the registration does.
        loop->runAction([](OSObject *owner,void *,void *,void *,void *)->IOReturn {
            static_cast<NativeLegacyDisplay *>(owner)->armVsync();return kIOReturnSuccess;
        },this);
    }
    void stopVsync() {
        if(dispPacingReady){logPacingStats("stop");dispPacingReady=false;}
        if(latchTimer)latchTimer->cancelTimeout();
        if(tearTimer)tearTimer->cancelTimeout();
        tearFor=nullptr;
        vsyncPllAnchor=0;latchCoarseWake=false;latchRequest=nullptr;
        if(!vsyncTimer)return;
        vsyncTimer->cancelTimeout();
        if(IOWorkLoop *loop=getWorkLoop())loop->removeEventSource(vsyncTimer);
        OSSafeReleaseNULL(vsyncTimer);vsyncArmed=false;
    }
    // Wave 3 R3-1 (14894a4): adaptive 2-stage PLL-aware latch timer.
    void armLatchTimer(bool initial) {
        if(!latchTimer)return;
        if(!gopVsyncPll) {
            latchCoarseWake=false;
            latchTimer->setTimeoutUS(500);
            return;
        }
        const uint64_t now=mach_absolute_time();
        const native_latch::Config cfg={gopVsyncPll,gopLatch2Stage,vsyncInterval,latchLeadAbs,latchPollAbs};
        const native_latch::Plan plan=native_latch::planArm(cfg,vsyncPllAnchor,now,initial);
        latchCoarseWake=plan.coarseWake;
        switch(plan.mode) {
        case native_latch::Mode::LegacyTimeout500US:
            latchTimer->setTimeoutUS(500);
            break;
        case native_latch::Mode::CoarseWakeAt:
            ++latchCoarseSleeps;
            latchTimer->wakeAtTime(plan.deadline);
            break;
        case native_latch::Mode::FineWakeAt:
            ++latchFinePolls;
            latchTimer->wakeAtTime(plan.deadline);
            break;
        case native_latch::Mode::FineTimeout150US:
            ++latchFinePolls;
            latchTimer->setTimeoutUS(150);
            break;
        }
    }
    static void latchFired(OSObject *owner,IOTimerEventSource *) {static_cast<NativeLegacyDisplay *>(owner)->latchTick();}
    void latchTick() {
        if(!latchRequest)return;
        const uint64_t latchNow=mach_absolute_time();
        uint64_t ns=0;absolutetime_to_nanoseconds(latchNow-latchStart,&ns);
        const bool pending=(latchNow<latchTarget), late=(ns>=50000000ull);
        if(pending && !late){armLatchTimer(false);return;}
        if(native_latch::finishLatch(gopVsyncPll,false,late,latchNow,vsyncPllAnchor,latchCoarseWake)==native_latch::LatchOutcome::CoarseOvershoot) {
            ++latchCoarseOvershoots;
        }
        const OriginalLegacySwapRequest *request=latchRequest;
        latchRequest=nullptr;
        finishTransfer(request);
    }
    // M4.8 Component C: lock-free GPU IRQ wake callback -> IOInterruptEventSource -> workLoop fenceTick(true).
    static void fenceWakeCallback(void *ctx) {
        auto *d=static_cast<NativeLegacyDisplay *>(ctx);
        if(d && d->fenceWakeSource)d->fenceWakeSource->interruptOccurred(nullptr,nullptr,0);
    }
    static void fenceWakeFired(OSObject *owner,IOInterruptEventSource *,int) {
        static_cast<NativeLegacyDisplay *>(owner)->fenceTick(true);
    }
    static void fenceFired(OSObject *owner,IOTimerEventSource *) {
        static_cast<NativeLegacyDisplay *>(owner)->fenceTick(false);
    }
    static void tearFired(OSObject *owner,IOTimerEventSource *) {
        static_cast<NativeLegacyDisplay *>(owner)->tearTick();
    }
    void tearTick() {
        if(!tearFor)return;
        if(!transferred && !latchRequest)kickSwapQueue();
    }
    bool tearReady(const OriginalLegacySwapRequest *request) {
        if(!mdpLineWaiter.asyncDeferEnabled() || !tearTimer) {
            tearFor=nullptr;
            mdpLineWaiter.waitBeforePresent();
            return true;
        }
        const uint32_t periodUs=vsyncHz?(1000000u/vsyncHz):elden_mdp::kDefaultPeriodUs;
        uint32_t curLine=0,deferUs=0;
        const elden_mdp::WaitResult plan=mdpLineWaiter.planNonBlocking(periodUs,&curLine,&deferUs);
        const uint64_t now=mdpLineWaiter.nowTicks();
        if(tearFor==request && mdpLineWaiter.checkDeferredStall(tearLastLine,tearLastTicks,curLine,now)) {
            tearTimer->cancelTimeout();tearFor=nullptr;return true;
        }
        if(plan==elden_mdp::WaitResult::Bypassed || plan==elden_mdp::WaitResult::SafeImmediate) {
            tearTimer->cancelTimeout();tearFor=nullptr;return true;
        }
        if(plan==elden_mdp::WaitResult::Deferred) {
            if(tearFor!=request){tearFor=request;tearStartTicks=now;}
            if((now-tearStartTicks)<elden_mdp::kMaxDeferTicks) {
                tearLastLine=curLine;tearLastTicks=now;
                ++tearDefers;
                if(deferUs>tearDeferMaxUs)tearDeferMaxUs=deferUs;
                if(tearDefers<=4ull || (tearDefers&31ull)==0ull)
                    IOLog("\nELDEN_TEAR_WAIT defer count=%llu line=%u sleep_us=%u max_us=%u timeouts=%llu\n",
                        tearDefers,curLine,deferUs,tearDeferMaxUs,tearDeferTimeouts);
                tearTimer->setTimeoutUS(deferUs);
                return false;
            }
            ++tearDeferTimeouts;
            tearTimer->cancelTimeout();tearFor=nullptr;return true;
        }
        // Within <=750 us of kSafeLineHigh: finish cleanly with bounded micro-spin.
        tearTimer->cancelTimeout();tearFor=nullptr;
        mdpLineWaiter.waitBeforePresent(nullptr,elden_mdp::kShortSpinMaxTicks);
        return true;
    }
    void fenceTick(bool fromIrq) {
        if(!fenceFor)return;
        if(fromIrq) {
            if(fenceTimer)fenceTimer->cancelTimeout();
            fenceWatchArmed=false;
            ++fenceIrqWakes;
        } else if(fenceWatchArmed) {
            fenceWatchArmed=false;
            if(&native_adreno_disarm_display_watch)native_adreno_disarm_display_watch();
            ++fenceTimerFallbacks;
        }
        if(!transferred && !latchRequest)kickSwapQueue();
    }
    void startPllAndFence() {
        IOWorkLoop *loop=getWorkLoop();
        if(!loop)return;
        if(!latchTimer) {
            IOTimerEventSource *lt=IOTimerEventSource::timerEventSource(this,&NativeLegacyDisplay::latchFired);
            if(lt) {
                if(loop->addEventSource(lt)==kIOReturnSuccess)latchTimer=lt;
                else lt->release();
            }
        }
        if(!fenceTimer) {
            IOTimerEventSource *ft=IOTimerEventSource::timerEventSource(this,&NativeLegacyDisplay::fenceFired);
            if(ft) {
                if(loop->addEventSource(ft)==kIOReturnSuccess)fenceTimer=ft;
                else ft->release();
            }
        }
        if(!tearTimer) {
            IOTimerEventSource *tt=IOTimerEventSource::timerEventSource(this,&NativeLegacyDisplay::tearFired);
            if(tt) {
                if(loop->addEventSource(tt)==kIOReturnSuccess)tearTimer=tt;
                else tt->release();
            }
        }
        if(gopFenceIrq && !fenceWakeSource && &native_adreno_register_display_wake) {
            IOInterruptEventSource *ws=IOInterruptEventSource::interruptEventSource(this,&NativeLegacyDisplay::fenceWakeFired);
            if(ws) {
                if(loop->addEventSource(ws)==kIOReturnSuccess) {
                    ws->enable();
                    fenceWakeSource=ws;
                    native_adreno_register_display_wake(&NativeLegacyDisplay::fenceWakeCallback,this);
                } else {
                    ws->release();
                }
            }
        }
    }
    void stopPllAndFence() {
        disarmFenceWatch();
        if(&native_adreno_register_display_wake)native_adreno_register_display_wake(nullptr,nullptr);
        if(fenceWakeSource) {
            fenceWakeSource->disable();
            if(IOWorkLoop *loop=getWorkLoop())loop->removeEventSource(fenceWakeSource);
            OSSafeReleaseNULL(fenceWakeSource);
        }
        if(fenceTimer) {
            fenceTimer->cancelTimeout();
            if(IOWorkLoop *loop=getWorkLoop())loop->removeEventSource(fenceTimer);
            OSSafeReleaseNULL(fenceTimer);
        }
        if(tearTimer) {
            tearTimer->cancelTimeout();
            if(IOWorkLoop *loop=getWorkLoop())loop->removeEventSource(tearTimer);
            OSSafeReleaseNULL(tearTimer);
        }
        tearFor=nullptr;tearStartTicks=0;tearLastTicks=0;tearLastLine=0;
        if(latchTimer) {
            latchTimer->cancelTimeout();
            if(IOWorkLoop *loop=getWorkLoop())loop->removeEventSource(latchTimer);
            OSSafeReleaseNULL(latchTimer);
        }
        fenceFor=nullptr;fenceTarget=0;fenceSince=0;fenceCaptured=false;fenceSlow=false;
        e1HaveSurf=false;e1SurfTarget[0]=e1SurfTarget[1]=0;e1SurfEpoch=0;e1Flags=0;
        latchRequest=nullptr;vsyncPllAnchor=0;latchCoarseWake=false;
    }
    bool gpuWrote(const OriginalLegacySwapRequest *request,IOMemoryDescriptor *memory,uint64_t allocation) {
        if(!gopSurfaceFence && !gopFenceIrq)return true;
        if(!&native_adreno_surface_fence && !&native_adreno_fences_detail && !&native_adreno_fences)return true;
        if(fenceFor!=request) {
            disarmFenceWatch();
            fenceFor=request;fenceTarget=0;fenceSince=0;fenceCaptured=false;fenceSlow=false;
            e1HaveSurf=false;e1SurfTarget[0]=e1SurfTarget[1]=0;e1SurfEpoch=0;
            e1StartUs=e1SurfReadyUs=e1GlobalReadyUs=0;e1Flags=0;
        }
        uint32_t submitted=0,retired=0,detail[3]={0,0,4};
        NativeAdrenoSurfaceFenceInfo sfi={};
        bool known=false;
        uint64_t firstPa=0,midPa=0,lastPa=0;
        if(gopSurfaceFence && &native_adreno_surface_fence && memory && allocation>=4096) {
            IOByteCount segLen=0;
            const uint64_t len=memory->getLength()<allocation?memory->getLength():allocation;
            const uint64_t midOff=(len/2ull)&~0xfffull;
            const uint64_t lastOff=(len>4096ull?(len-4096ull):0ull)&~0xfffull;
            firstPa=memory->getPhysicalSegment(0,&segLen,kIOMemoryMapperNone)&~0xfffull;
            midPa=memory->getPhysicalSegment(midOff,&segLen,kIOMemoryMapperNone)&~0xfffull;
            lastPa=memory->getPhysicalSegment(lastOff,&segLen,kIOMemoryMapperNone)&~0xfffull;
        }
        const bool useE1Query=(gopSurfaceFence && &native_adreno_surface_fence!=nullptr && firstPa!=0);
        if(useE1Query) {
            known=native_adreno_surface_fence(firstPa,midPa,lastPa,&sfi);
            submitted=sfi.global_submitted;retired=sfi.global_retired;
            detail[0]=sfi.ring_done[0];detail[1]=sfi.ring_done[1];detail[2]=sfi.detail_state;
        } else {
            known=&native_adreno_fences_detail?native_adreno_fences_detail(&submitted,&retired,detail):
                (&native_adreno_fences && native_adreno_fences(&submitted,&retired));
        }
        if(known && !fenceCaptured) {
            fenceTarget=submitted;fenceCaptured=true;
            if(useE1Query) {
                e1StartUs=nowUs();
                e1SurfTarget[0]=sfi.surf_target[0];e1SurfTarget[1]=sfi.surf_target[1];
                e1SurfEpoch=sfi.recovery_epoch;
                e1Flags=(uint16_t)(sfi.flags&0xFu);
                e1HaveSurf=true;
                ++fenceQueries;
                if(sfi.flags&1u)++fenceHitFallback;
                else {
                    if(sfi.flags&2u)++fenceHitR0;
                    if(sfi.flags&4u)++fenceHitR1;
                    if(!(sfi.flags&6u))++fenceHitNone;
                }
            }
        }
        const bool globalDone=known && fenceCaptured && int32_t(retired-fenceTarget)>=0;
        bool surfDone=globalDone;
        if(useE1Query && known && e1HaveSurf) {
            if(sfi.recovery_epoch!=e1SurfEpoch) {
                e1Flags|=(1u<<4);
                surfDone=globalDone;
            } else if(e1Flags&1u) {
                surfDone=globalDone;
            } else {
                const bool r0=(e1SurfTarget[0]==0) || (int32_t(sfi.ring_done[0]-e1SurfTarget[0])>=0);
                const bool r1=(e1SurfTarget[1]==0) || (int32_t(sfi.ring_done[1]-e1SurfTarget[1])>=0);
                surfDone=r0 && r1;
            }
            const uint64_t now=nowUs();
            if(surfDone && !e1SurfReadyUs)e1SurfReadyUs=now;
            if(globalDone && !e1GlobalReadyUs)e1GlobalReadyUs=now;
        }
        bool ready=(gopSurfaceFence && e1HaveSurf)?surfDone:globalDone;
        if(!ready && fenceSince) {
            uint64_t ns=0;absolutetime_to_nanoseconds(mach_absolute_time()-fenceSince,&ns);
            if(ns>=500000000ull){++fenceTimeoutForced;ready=true;}
        }
        if(ready) {
            disarmFenceWatch();
            if(fenceTimer)fenceTimer->cancelTimeout();
            if(fenceSince) {
                uint64_t ns=0;absolutetime_to_nanoseconds(mach_absolute_time()-fenceSince,&ns);
                const uint32_t us=(uint32_t)(ns/1000ull);
                fenceWaitUsTotal+=us;
                if(us>fenceWaitUsMax)fenceWaitUsMax=us;
            }
            if(e1HaveSurf && gopSurfaceFence && !globalDone)++fenceEarlyVsGlobal;
            fenceFor=nullptr;
            ++fenceReportCount;
            if(fenceReportCount==1 || fenceReportCount==4 || fenceReportCount==8 ||
               fenceReportCount==16 || fenceReportCount==32 || fenceReportCount==64) {
                logFenceStats("frame");
                logPllStats("frame");
            }
            return true;
        }
        if(!fenceSince){fenceSince=mach_absolute_time();++fenceWaits;}
        uint64_t ns=0;absolutetime_to_nanoseconds(mach_absolute_time()-fenceSince,&ns);
        if(ns>=250000000ull && !fenceSlow){++fenceSlowCount;fenceSlow=true;}
        if(fenceTimer) {
            const bool useIrq=gopFenceIrq && known && fenceCaptured && fenceWakeSource && &native_adreno_arm_display_watch;
            if(useIrq) {
                const bool useSurf=gopSurfaceFence && e1HaveSurf && !(e1Flags&((1u<<0)|(1u<<4)));
                fenceWatchArmed=true;
                native_adreno_arm_display_watch(e1SurfTarget[0],e1SurfTarget[1],fenceTarget,useSurf);
                fenceTimer->setTimeoutUS(2000);
            } else {
                fenceTimer->setTimeoutUS(200);
            }
        }
        return false;
    }
public:
    // Called by the GPU client's completion (any thread): the swap is finished on the framebuffer's work loop.
    void gpuComplete(int status) {
        struct Args {NativeLegacyDisplay *display;int status;} args={this,status};
        IOWorkLoop *loop=getWorkLoop();
        auto action=[](OSObject *,void *a0,void *,void *,void *)->IOReturn {
            Args *a=static_cast<Args *>(a0);a->display->finishGpuSwap(a->status);return kIOReturnSuccess;
        };
        if(loop)loop->runAction(action,this,&args);else finishGpuSwap(status);
    }
    void free() override {mdpLineWaiter.stop();stopPllAndFence();stopVsync();if(logicalPM){PMstop();logicalPM=false;}primary=false;releaseTurned();dropSources();OSSafeReleaseNULL(bootMapping);IOMobileFramebufferLegacy::free();}
    void stop(IOService *provider) override {
        stopVsync();
        mdpLineWaiter.stop();
        stopPllAndFence();
        transferred=false;for(auto &entry: validated)entry=nullptr;gpuRequest=nullptr;gpuRetired=false;
        if(logicalPM){PMstop();logicalPM=false;}
        primary=false;IOMobileFramebufferLegacy::stop(provider);releaseTurned();dropSources();OSSafeReleaseNULL(bootMapping);
    }
    // The panel is already lit by the firmware's GOP framebuffer, which is the one thing the original code's power-state word (display+5840,
    // the "powered" half of the state pair next to +5836) is meant to say; the platform subclass that normally writes it is not part of this
    // port, so without it the user client's wait (selector 6) answers kIOReturnBusy forever and the compositor never presents. This is the
    // original state setter (virtual 354, the one the original code calls with this same request shape) with only the powered word named.
    void announcePoweredByFirmware() {
        struct StateRequest {uint32_t skipRequested,requested,skipPowered,powered;uint8_t changed;uint8_t pad[11];} request={1,0,0,1,1,{}};
        typedef int (*Setter)(void *,StateRequest *,bool);
        Setter setter=reinterpret_cast<Setter *>(*reinterpret_cast<void **>(this))[354];
        setter(this,&request,false);
    }
    bool start(IOService *provider) override {
        if(!startDisplay(provider))return false;
        unsigned pllMode=1;PE_parse_boot_argn("gop-vsync-pll",&pllMode,sizeof(pllMode));
        gopVsyncPll=(pllMode!=0);
        unsigned latch2Stage=1;PE_parse_boot_argn("gop-latch-2stage",&latch2Stage,sizeof(latch2Stage));
        gopLatch2Stage=(gopVsyncPll && latch2Stage!=0);
        unsigned sfMode=1;PE_parse_boot_argn("gop-surface-fence",&sfMode,sizeof(sfMode));
        gopSurfaceFence=(sfMode!=0);
        unsigned irqMode=1;PE_parse_boot_argn("gop-fence-irq",&irqMode,sizeof(irqMode));
        gopFenceIrq=(irqMode!=0);
        mdpLineWaiter.start();
        startPllAndFence();
        startVsync();return true;
    }
    bool startDisplay(IOService *provider) {
        if(!IOMobileFramebufferLegacy::start(provider))return false;
        if(primary && bootMapping)announcePoweredByFirmware();
        unsigned enabled=0;PE_parse_boot_argn("offline-legacy-pm",&enabled,sizeof(enabled));
        if(!enabled)return true;
        unsigned phase=0;PE_parse_boot_argn("offline-legacy-phase",&phase,sizeof(phase));
        if(enabled!=1 || phase!=4 || !provider || !bootMapping || !primary) {
            native_legacy_pm_observed(1,kIOReturnNotReady,0);IOMobileFramebufferLegacy::stop(provider);return false;
        }
        // Actual IOKit PM lifecycle for logical scanout scheduling only. GOP
        // provides no panel power switch: neither state advertises physical
        // power output, power control or a hardware power transition.
        static IOPMPowerState states[2]={};
        states[0].version=states[1].version=1;
        states[1].capabilityFlags=kIOPMDeviceUsable;
        PMinit();logicalPM=initialized;
        if(!logicalPM){native_legacy_pm_observed(1,kIOReturnNotReady,0);IOMobileFramebufferLegacy::stop(provider);return false;}
        provider->joinPMtree(this);
        IOReturn status=registerPowerDriver(this,states,2);native_legacy_pm_observed(1,status,0);
        if(status==kIOReturnSuccess){status=changePowerStateToPriv(1);native_legacy_pm_observed(2,status,1);}
        if(status!=kIOReturnSuccess){PMstop();logicalPM=false;IOMobileFramebufferLegacy::stop(provider);return false;}
        return true;
    }
    IOReturn setPowerState(unsigned long ordinal,IOService *device) override {
        if(!logicalPM)return IOMobileFramebufferLegacy::setPowerState(ordinal,device);
        if(ordinal>1 || !bootMapping){native_legacy_pm_observed(3,kIOReturnUnsupported,ordinal);return kIOReturnUnsupported;}
        native_legacy_pm_observed(3,kIOReturnSuccess,ordinal);
        IOReturn status=IOMobileFramebufferLegacy::setPowerState(ordinal,device);
        if(ordinal==0) {
            if(dispPacingReady)(void)elden_disp_flip_suspend(&dispFlipFsm);
            dropSources();
        } else if(dispPacingReady) {
            elden_disp_flip_resume(&dispFlipFsm);
        }
        native_legacy_pm_observed(4,status,ordinal);return status;
    }
    // The explicit offline system-client experiment publishes only the real
    // GOP mode. Unknown backend calls retain their stop-with-caller guards.
    void registerService(IOOptionBits options=0) override {
        unsigned enabled=0;PE_parse_boot_argn("offline-legacy-register",&enabled,sizeof(enabled));
        if(enabled!=1)native_legacy_backend_guard(84,this,__builtin_return_address(0));
        // Nothing in the family publishes IOMFBDisplayRefresh (its platform subclass does), and without it the render server keeps its own
        // 1/60 s heartbeat (int-210: refresh=0). Publish it before any client can find the display, only when sheng-vsync asks for more.
        unsigned hz=0;PE_parse_boot_argn("sheng-vsync",&hz,sizeof(hz));
        if(primary && hz>60 && hz<=240)native_legacy_set_refresh_properties(this);
        IOService::registerService(options);native_legacy_registration_observed(this);
    }
    bool isMainDisplay() override {return primary;}
    // The render server paces its display timer by the minimum refresh interval in IOMFBDisplayRefresh (int-209: no vsync client ever
    // registered, frames came every 16.7 ms), and the generic slot 301 fixes it at 1/60 s. With sheng-vsync=<Hz> it reports the panel's
    // own rate instead; the maximum interval and the step keep the original values. Words in 32.32 seconds, then their mach times.
    // The original maximum interval is 1/24 s (int-240), which offers the render server a 24 to sheng-vsync Hz range. The panel has no
    // variable refresh, so sheng-vsync-fixed=1 reports the maximum interval equal to the minimum: one fixed rate.
    bool getRefreshAttributes(uint64_t *words,bool fixed) override {
        if(!IOMobileFramebufferLegacy::getRefreshAttributes(words,fixed) || !words)return false;
        unsigned hz=0;PE_parse_boot_argn("sheng-vsync",&hz,sizeof(hz));
        if(hz<=60 || hz>240)return true;
        unsigned locked=0;PE_parse_boot_argn("sheng-vsync-fixed",&locked,sizeof(locked));
        const uint64_t interval=(1ull<<32)/hz;
        uint64_t machTime=0;nanoseconds_to_absolutetime(interval*1000000000ull>>32,&machTime);
        words[0]=interval;words[1]=machTime;
        if(fixed || locked==1){words[2]=interval;words[3]=machTime;}
        native_legacy_vsync_observed(5,hz);
        return true;
    }
    // A swap the client submitted while the previous one was still on its way (transferred) is not kicked by the family again: without the
    // re-kick after each retirement it waited for the next submission (int-143: every offer came one frame late, a still screen showed the
    // previous frame until the user touched it again). A retirement inside a kick only asks the running kick to loop.
    bool kicking=false,rekick=false;
    void kickSwapQueue() override {
        armVsync();
        if(kicking){rekick=true;return;}
        kicking=true;
        do {
            rekick=false;
            kickOnce();
            gpuBypass=false;
        } while(rekick && !transferred);
        kicking=false;
    }
    void kickOnce() {
        unsigned enabled=0;PE_parse_boot_argn("offline-legacy-transfer",&enabled,sizeof(enabled));
        if(enabled!=1 || transferred || !logicalPM || !bootMapping || !primary)return;
        const OriginalLegacySwapRequest *request=pendingSwapRequest();
        if(!request || !isValidated(request))return;
        // This bounded first-frame transfer preserves the original queue's
        // resource ownership. Separately gated retirement follows the copy;
        // neither path signals a hardware fence, announces a vblank or
        // claims general producer synchronization.
        // The owned GPU instrument completes its work before submission.
        // The separate original software-renderer experiment uses completed
        // synchronous CPU surfaces, with no GPU or display fence fabricated.
        OSObject *surface=nullptr;
        memcpy(&surface,reinterpret_cast<const unsigned char *>(request)+2624,sizeof(surface));
        if(!surface) {
            // Validated blank swap (all layers disabled over black): solid-fill the actual GOP.
            PE_Video blank={};
            uint32_t bw=0,bh=0,pw=0,ph=0;getDisplayDimensions(&bw,&bh);eldenPanelFromSystem(bw,bh,&pw,&ph);
            uint64_t blankLength=(uint64_t)bw*bh*4;
            if(PE_current_console(&blank) || blank.v_baseAddr!=bootMapping->getPhysicalAddress() ||
               blank.v_width!=pw || blank.v_height!=ph || blank.v_depth!=32 || blank.v_rotate ||
               !native_legacy_surface_bounds(pw,ph,blank.v_rowBytes,bootMapping->getLength(),bootMapping->getLength())) {
                native_legacy_transfer_observed(kIOReturnNotReady,request,0);return;
            }
            if(!native_legacy_prepare_scanout()) {native_legacy_transfer_observed(kIOReturnNotReady,request,0);return;}
            if(!native_legacy_fill_pixels(reinterpret_cast<volatile void *>(bootMapping->getVirtualAddress()),
                bootMapping->getLength(),blank.v_rowBytes,pw,ph,0xff000000U)) {
                native_legacy_transfer_observed(kIOReturnBadArgument,request,0);return;
            }
            __asm__ volatile("dsb sy" ::: "memory");
            shadowValid=false;
            transferred=true;
            native_legacy_frame_observed(1,0,0,0,0,0);
            {const uint32_t colors[4]={0xff000000U,0,0,0};const uint64_t counts[4]={(uint64_t)bw*bh,0,0,0};native_legacy_frame_colors_observed(colors,counts,0);}
            native_legacy_transfer_observed(kIOReturnSuccess,request,blankLength);
            finishTransfer(request);
            return;
        }
        if(!surface->metaCast("IOSurface"))return;
        IOMemoryDescriptor *memory=native_legacy_surface_descriptor(surface);
        PE_Video video={};
        uint32_t width=0,height=0,panelWidth=0,panelHeight=0;getDisplayDimensions(&width,&height);eldenPanelFromSystem(width,height,&panelWidth,&panelHeight);
        const unsigned turn=eldenRotateMode();
        uint64_t length=(uint64_t)width*height*4;
        uint64_t sourceStride=native_legacy_surface_stride(surface);
        uint64_t allocation=native_legacy_surface_allocation(surface);
        if(!memory || !memory->metaCast("IOMemoryDescriptor") || !native_legacy_surface_bounds(width,height,sourceStride,allocation,memory->getLength()) ||
           native_legacy_surface_width(surface)<width || native_legacy_surface_height(surface)<height ||
           !nativeBgra(native_legacy_surface_format(surface),native_legacy_surface_planes(surface)) ||
           PE_current_console(&video) || video.v_baseAddr!=bootMapping->getPhysicalAddress() ||
           video.v_width!=panelWidth || video.v_height!=panelHeight || video.v_depth!=32 || video.v_rotate ||
           !native_legacy_surface_bounds(panelWidth,panelHeight,video.v_rowBytes,bootMapping->getLength(),bootMapping->getLength())) {
            native_legacy_transfer_observed(kIOReturnNotReady,request,0);return;
        }
        // The diagnostic renderer repaints the page over the scanout until it is told the system owns the display; the GPU path needs that as much
        // as the CPU copy (int-093: accepted swaps were GPU-copied under a page that kept drawing).
        if(!gpuBypass) {
            if(!native_legacy_prepare_scanout()) {native_legacy_transfer_observed(kIOReturnNotReady,request,0);return;}
        }
        if(!gpuBypass && elden_gpu_rotate_present) {
            if(!gpuWrote(request,memory,allocation))return;
            if(!tearReady(request))return;
            uint64_t rotStart=0;__asm__ volatile("isb\n\tmrs %0, cntpct_el0":"=r"(rotStart));
            int rotRc=elden_gpu_rotate_present(memory,allocation,sourceStride,width,height,
                video.v_baseAddr,bootMapping->getLength(),video.v_rowBytes,panelWidth,panelHeight,turn);
            if(rotRc==0) {
                uint64_t rotEnd=0;__asm__ volatile("isb\n\tmrs %0, cntpct_el0":"=r"(rotEnd));
                ++gpuOfferAccepted;
                if(gpuOfferAccepted==1 || gpuOfferAccepted==4 || gpuOfferAccepted==8 || gpuOfferAccepted==16 || gpuOfferAccepted==32 || gpuOfferAccepted==64 || gpuOfferAccepted==128)
                    IOLog("\nELDEN_DISPLAY gpu_present accepted=%llu declined=%llu early_retires=%llu early_fail=%llu\n",
                        gpuOfferAccepted,gpuOfferDeclined,native_legacy_early_retires,native_legacy_early_failures);
                if(gpuOfferAccepted<=8 || (gpuOfferAccepted%64)==0)
                    IOLog("\nELDEN_DISPLAY GPU copy bytes=%llu ticks=%llu status=0\n",length,rotEnd-rotStart);
                shadowValid=false;
                const uint64_t doneAbs=mach_absolute_time();
                if(dispPacingReady) {
                    uint64_t doneNs=0;absolutetime_to_nanoseconds(doneAbs,&doneNs);
                    dispPacingLastDeadlineNs=elden_disp_pacer_next_deadline(&dispPacer,doneNs,doneNs);
                    (void)elden_disp_flip_submit(&dispFlipFsm,++dispPacingSeq,doneNs);
                    if(gpuOfferAccepted==1 || gpuOfferAccepted==16 || gpuOfferAccepted==64 || gpuOfferAccepted==128)
                        logPacingStats("present");
                }
                transferred=true;
                native_legacy_transfer_observed(kIOReturnSuccess,request,length);
                if(gopVsyncPll && latchTimer && vsyncInterval && vsyncArmed &&
                   vsyncNext>doneAbs && (vsyncNext-doneAbs)<=vsyncInterval) {
                    latchRequest=request;
                    latchStart=doneAbs;
                    latchTarget=vsyncNext;
                    armLatchTimer(true);
                } else {
                    if(gopVsyncPll && !vsyncPllAnchor)vsyncPllAnchor=doneAbs;
                    ++latchDirectRetires;
                    finishTransfer(request);
                }
                return;
            }
        }
        if(!gpuBypass && !turn && native_legacy_gpu_offer(this,memory,sourceStride,width,height)) {
            // Fallback to legacy userspace GPU presenter only if kernel A2D present is unavailable or fails.
            __asm__ volatile("isb\n\tmrs %0, cntpct_el0":"=r"(gpuCopyStartTicks));
            ++gpuOfferAccepted;
            if(gpuOfferAccepted==1 || gpuOfferAccepted==4 || gpuOfferAccepted==8 || gpuOfferAccepted==16 || gpuOfferAccepted==32 || gpuOfferAccepted==64 || gpuOfferAccepted==128)
                IOLog("\nELDEN_DISPLAY gpu_present accepted=%llu declined=%llu early_retires=%llu early_fail=%llu\n",
                    gpuOfferAccepted,gpuOfferDeclined,native_legacy_early_retires,native_legacy_early_failures);
            native_legacy_swap_stage(1);
            shadowValid=false;gpuRequest=request;gpuLength=length;transferred=true;
            unsigned early=1;PE_parse_boot_argn("sheng-early-retire",&early,sizeof(early));
            if(early==1 && retireSwap(request,true)) {
                gpuRetired=true;native_legacy_early_retires=native_legacy_early_retires+1;
            }
            return;
        }
        if(!gpuBypass && (elden_gpu_rotate_present || !turn)) {
            ++gpuOfferDeclined;
            if(gpuOfferDeclined==1 || gpuOfferDeclined==4 || gpuOfferDeclined==8 || gpuOfferDeclined==16 || gpuOfferDeclined==32 || gpuOfferDeclined==64)
                IOLog("\nELDEN_DISPLAY gpu_declined declined=%llu accepted=%llu\n",gpuOfferDeclined,gpuOfferAccepted);
        }
        IOMemoryMap *source=sourceMapping(memory,allocation);
        if(!source || !source->getVirtualAddress() || source->getLength()<allocation) {
            native_legacy_transfer_observed(kIOReturnNoMemory,request,0);return;
        }
        // Wait non-blockingly for the GPU to finish writing this IOSurface before CPU copy to GOP.
        if(!gpuWrote(request,memory,allocation))return;

        if(!turn && !native_legacy_copy_layout(reinterpret_cast<volatile void *>(bootMapping->getVirtualAddress()),
            bootMapping->getLength(),video.v_rowBytes,reinterpret_cast<const void *>(source->getVirtualAddress()),
            source->getLength(),sourceStride,width,height)) {
            native_legacy_transfer_observed(kIOReturnBadArgument,request,0);return;
        }
        // The two content scans read every pixel again; they only describe the first frames (the probe keeps 32).
        if(scanBudget) {
            --scanBudget;
            uint64_t scan[5];
            if(native_legacy_frame_scan(reinterpret_cast<const void *>(source->getVirtualAddress()),source->getLength(),sourceStride,width,height,scan))
                native_legacy_frame_observed(0,scan[0],scan[1],scan[2],scan[3],scan[4]);
            uint32_t colors[4];uint64_t counts[4],other=0;
            if(native_legacy_frame_colors(reinterpret_cast<const void *>(source->getVirtualAddress()),source->getLength(),sourceStride,width,height,colors,counts,&other))
                native_legacy_frame_colors_observed(colors,counts,other);
        }
        if(!native_legacy_prepare_scanout()) {
            native_legacy_transfer_observed(kIOReturnNotReady,request,0);return;
        }
        int pairSelection=-2;
        uint64_t copyStart;__asm__ volatile("isb\n\tmrs %0, cntpct_el0":"=r"(copyStart));
        uint64_t stored=UINT64_MAX;
        {
            // Store only what changed since the previous frame (the scanout memory is slow device memory).
            uint64_t need=(uint64_t)width*height*4;
            // Differential copy is opt-in (sheng-fb-diff=1): on hardware it reads the whole source every frame and was not faster
            // than the plain copy (143-285 ms per swap either way), and the first boots with it were followed by an unresponsive
            // lock screen that disappeared with the plain copy (int-005).
            static int diffOff=-1;
            if(diffOff<0){unsigned v=0;PE_parse_boot_argn("sheng-fb-diff",&v,sizeof v);diffOff=(v!=1);}
            if(!diffOff && !turn && !shadow && need<=(64ull<<20)){shadow=IOMallocAligned((vm_size_t)need,16384);if(shadow){shadowBytes=need;shadowValid=false;}}
            if(!diffOff && !turn && shadow && shadowBytes>=need)
                stored=native_legacy_copy_diff(reinterpret_cast<volatile void *>(bootMapping->getVirtualAddress()),
                    bootMapping->getLength(),video.v_rowBytes,reinterpret_cast<const void *>(source->getVirtualAddress()),
                    source->getLength(),sourceStride,width,height,shadow,shadowValid);
            if(stored!=UINT64_MAX)shadowValid=true;
        }
        if(stored==UINT64_MAX && turn) {
            shadowValid=false;
            if(turnedBytes<length)releaseTurned();
            if(!turned){turned=IOMallocAligned((vm_size_t)length,16384);if(turned)turnedBytes=length;}
            if(!turned){native_legacy_transfer_observed(kIOReturnNoMemory,request,0);return;}
            if(!elden_fb_rotate_pixels(turned,turnedBytes,reinterpret_cast<const void *>(source->getVirtualAddress()),
                source->getLength(),sourceStride,width,height,turn)) {
                native_legacy_transfer_observed(kIOReturnBadArgument,request,0);return;
            }
            int copied=elden_fb_copy_pairs((bootMapping->getMapOptions()&kIOMapCacheMask)==kIOMapWriteCombineCache,
                reinterpret_cast<volatile void *>(bootMapping->getVirtualAddress()),
                bootMapping->getLength(),video.v_rowBytes,turned,turnedBytes,(uint64_t)panelWidth*4,panelWidth,panelHeight);
            pairSelection=copied;
            if(copied<0)copied=native_legacy_copy_pixels(reinterpret_cast<volatile void *>(bootMapping->getVirtualAddress()),
                bootMapping->getLength(),video.v_rowBytes,turned,turnedBytes,(uint64_t)panelWidth*4,panelWidth,panelHeight);
            if(!copied){native_legacy_transfer_observed(kIOReturnBadArgument,request,0);return;}
            stored=length;
        }
        if(stored==UINT64_MAX) {
            shadowValid=false;
            int copied=elden_fb_copy_pairs((bootMapping->getMapOptions()&kIOMapCacheMask)==kIOMapWriteCombineCache,
                reinterpret_cast<volatile void *>(bootMapping->getVirtualAddress()),
                bootMapping->getLength(),video.v_rowBytes,reinterpret_cast<const void *>(source->getVirtualAddress()),
                source->getLength(),sourceStride,width,height);
            pairSelection=copied;
            if(copied<0)copied=native_legacy_copy_pixels(reinterpret_cast<volatile void *>(bootMapping->getVirtualAddress()),
                bootMapping->getLength(),video.v_rowBytes,reinterpret_cast<const void *>(source->getVirtualAddress()),
                source->getLength(),sourceStride,width,height);
            if(!copied) {
                native_legacy_transfer_observed(kIOReturnBadArgument,request,0);return;
            }
            stored=length;
        }
        __asm__ volatile("dsb sy" ::: "memory");
        {
            uint64_t copyEnd;__asm__ volatile("isb\n\tmrs %0, cntpct_el0":"=r"(copyEnd));
            uint64_t copyTicks=copyEnd-copyStart;
            native_legacy_copy_timing_observed(copyTicks,stored);
            if(turn) {
                ++rotateCopyCount;
                if(rotateCopyCount<=8 || (rotateCopyCount%64)==0)
                    IOLog("\nELDEN_DISPLAY rotate_copy count=%llu bytes=%llu ticks=%llu mode=%u\n",rotateCopyCount,stored,copyTicks,turn);
            }
        }
        static unsigned pairReport;
        if(pairSelection!=-2&&pairReport++<2)IOLog("ELDEN_FB_COPY pairs=%d\n",pairSelection);
        const uint64_t doneAbs=mach_absolute_time();
        if(dispPacingReady) {
            uint64_t doneNs=0;absolutetime_to_nanoseconds(doneAbs,&doneNs);
            dispPacingLastDeadlineNs=elden_disp_pacer_next_deadline(&dispPacer,doneNs,doneNs);
            (void)elden_disp_flip_submit(&dispFlipFsm,++dispPacingSeq,doneNs);
        }
        transferred=true;
        native_legacy_transfer_observed(kIOReturnSuccess,request,length);
        if(gopVsyncPll && latchTimer && vsyncInterval && vsyncArmed &&
           vsyncNext>doneAbs && (vsyncNext-doneAbs)<=vsyncInterval) {
            latchRequest=request;
            latchStart=doneAbs;
            latchTarget=vsyncNext;
            armLatchTimer(true);
        } else {
            if(gopVsyncPll && !vsyncPllAnchor)vsyncPllAnchor=doneAbs;
            ++latchDirectRetires;
            finishTransfer(request);
        }
    }
    // The GPU client reported its copy (status 0) or lost it. Success retires the swap like a finished copy; anything else uses the CPU copy.
    void finishGpuSwap(int status) {
        const OriginalLegacySwapRequest *request=gpuRequest;
        if(!request)return;
        gpuRequest=nullptr;
        {
            uint64_t gpuCopyEndTicks=0;__asm__ volatile("isb\n\tmrs %0, cntpct_el0":"=r"(gpuCopyEndTicks));
            if(gpuOfferAccepted<=8 || (gpuOfferAccepted%64)==0 || status!=0)
                IOLog("\nELDEN_DISPLAY GPU copy bytes=%llu ticks=%llu status=%d\n",gpuLength,gpuCopyEndTicks-gpuCopyStartTicks,status);
        }
        if(gpuRetired) {
            // The swap retired when the client took it; its copy ending only releases the next frame. A failed copy loses this frame
            // (the next one takes the CPU copy).
            gpuRetired=false;
            if(status==0)native_legacy_transfer_observed(kIOReturnSuccess,request,gpuLength);
            else {native_legacy_early_failures=native_legacy_early_failures+1;native_legacy_gpu_fallback_observed(status);gpuBypass=true;}
            transferred=false;kickSwapQueue();return;
        }
        if(status==0) {
            native_legacy_transfer_observed(kIOReturnSuccess,request,gpuLength);
            finishTransfer(request,true);return;
        }
        native_legacy_gpu_fallback_observed(status);
        transferred=false;gpuBypass=true;kickSwapQueue();
    }
    // Hands the pending head to the unchanged family's completion. Leaves transferred alone: the callers decide when the next frame may go.
    bool retireSwap(const OriginalLegacySwapRequest *request,bool force) {
        unsigned retire=0,cpuPresent=0;
        PE_parse_boot_argn("offline-legacy-retire",&retire,sizeof(retire));
        PE_parse_boot_argn("offline-legacy-cpu-present",&cpuPresent,sizeof(cpuPresent));
        if(!(retire==1 || cpuPresent==1 || force))return false;
        if(!activateOnlyPendingSwap(request))return false;
        removeValidated(request);
        IOMobileFramebufferLegacy::completeCurrentSwap();
        native_legacy_retirement_observed(this);
        return true;
    }
    // Separately gated retirement after a real scanout store, shared by copied and blank frames.
    void finishTransfer(const OriginalLegacySwapRequest *request,bool force=false) {
        // Only after the real copy and store barrier: select the actual pending head and let the unchanged family release it and wake
        // waiters. This reports memory scanout completion, not a panel vblank or hardware fence.
        if(!retireSwap(request,force))return;
        // The unchanged family has retired this generation and released its current reference. Permit the next independently validated
        // single pending frame. Keep the latch set while completion can reenter this method, and whenever retirement remains disabled.
        transferred=false;
        kickSwapQueue();
    }
    IOReturn collectCompletionReports(uint32_t,void *,uint32_t *count,uint32_t) override {
        // The original completion helper passes null optional outputs and
        // ignores this IOReturn. GOP exposes no hardware completion telemetry.
        if(count)*count=0;
        return kIOReturnUnsupported;
    }
    bool validateSwap(const OriginalLegacySwapRequest *request) override {
        // Qualified original request fields are packed; use memcpy for each
        // access. Accept only one full-frame, untransformed, nonplanar BGRA
        // surface with real original backing memory. No generic capability
        // or success is supplied for other layer/format/geometry contracts.
        auto bytes=reinterpret_cast<const unsigned char *>(request);
        auto word=[&](unsigned offset){uint32_t value=0;memcpy(&value,bytes+offset,4);return value;};
        OSObject *surface=nullptr;unsigned reason=1;bool accepted=false;
        unsigned enabled=0;PE_parse_boot_argn("offline-legacy-validate",&enabled,sizeof(enabled));
        if(enabled==1 && logicalPM && primary && bootMapping && request) {
            reason=2;OSObject *surfaces[4]={};memcpy(surfaces,bytes+2624,sizeof(surfaces));surface=surfaces[0];
            uint32_t width=0,height=0;getDisplayDimensions(&width,&height);
            if(surface && surface->metaCast("IOSurface") && !surfaces[1] && !surfaces[2] && !surfaces[3] &&
               native_legacy_single_layer_state(word(792),word(796),word(800))) {
                reason=3;bool rectangles=true;
                const unsigned rectOffsets[]={17,81};
                for(unsigned offset: rectOffsets) {
                    uint32_t rect[4]={};memcpy(rect,bytes+offset,sizeof(rect));
                    rectangles=rectangles && rect[0]==0 && rect[1]==0 && rect[2]==width && rect[3]==height;
                }
                bool options=true;for(unsigned offset=804;offset<=812;offset+=4)options=options && word(offset)==0;
                if(width && height && rectangles && options && word(816)==width && word(820)==height) {
                    reason=4;
                    IOMemoryDescriptor *memory=native_legacy_surface_descriptor(surface);
                    // A surface larger than the display (rows or lines padded to the GPU's alignment) is accepted: only the visible rectangle,
                    // which the request's rectangles already name as the whole display, is copied.
                    if(native_legacy_surface_width(surface)>=width && native_legacy_surface_height(surface)>=height &&
                       nativeBgra(native_legacy_surface_format(surface),native_legacy_surface_planes(surface)) &&
                       memory && memory->metaCast("IOMemoryDescriptor") &&
                       native_legacy_surface_bounds(width,height,native_legacy_surface_stride(surface),
                           native_legacy_surface_allocation(surface),memory->getLength())) {
                        reason=0;accepted=true;
                    } else {
                        native_legacy_surface_rejected(native_legacy_surface_width(surface),native_legacy_surface_height(surface),
                            native_legacy_surface_format(surface),native_legacy_surface_planes(surface),native_legacy_surface_stride(surface),
                            native_legacy_surface_allocation(surface),memory?memory->getLength():0);
                    }
                }
            }
        }
        if(!accepted && reason==2 && !surface && enabled==1) {
            // No surface in any slot and every updated layer disabled over black: present a blank screen.
            OSObject *none[4]={};memcpy(none,bytes+2624,sizeof(none));
            uint32_t width=0,height=0;getDisplayDimensions(&width,&height);
            bool options=true;for(unsigned offset=804;offset<=812;offset+=4)options=options && word(offset)==0;
            if(!none[0] && !none[1] && !none[2] && !none[3] && width && height && options &&
               word(816)==width && word(820)==height && native_legacy_blank_state(word(792),word(796),word(800))) {
                reason=5;accepted=true;
            }
        }
        if(accepted)addValidated(request);else removeValidated(request);
        native_legacy_swap_validation_observed(accepted,reason,request,surface);return accepted;
    }
    // The original slot-188 caller passes a uint32_t output and consumes an
    // IOReturn. Its implementation assumes an AppleARMIODevice provider.
    // Query our actual generic provider instead; GOP supplies no dot pitch.
    IOReturn getDotPitch(uint32_t *pitch) override {
        if(!pitch)return kIOReturnBadArgument;
        *pitch=0;IOService *provider=getProvider();if(!provider)return kIOReturnNotReady;
        OSObject *property=provider->getProperty("dot-pitch");
        if(!property)return kIOReturnNotFound;
        OSData *data=OSDynamicCast(OSData,property);
        if(!data || data->getLength()!=sizeof(*pitch))return kIOReturnBadArgument;
        memcpy(pitch,data->getBytesNoCopy(),sizeof(*pitch));return kIOReturnSuccess;
    }
    // Selector 74 enumerates optional frame-info trace keys, not display
    // modes. This backend implements no trace-key subscription contract.
    IOReturn supportedFrameInfo(uint32_t,uint32_t *count,char *key,uint32_t *mask) override {
        if(!count || !key || !mask)return kIOReturnBadArgument;
        *count=0;*mask=0;bzero(key,64);return kIOReturnUnsupported;
    }
    IOReturn newUserClient(task_t task,void *security,UInt32 type,IOUserClient **client) override {
        native_legacy_client_enter(task,type);
        IOReturn status=IOMobileFramebufferLegacy::newUserClient(task,security,type,client);
        native_legacy_client_observed(status,status==kIOReturnSuccess && client?*client:nullptr);return status;
    }
    bool startHardware() override {
        unsigned enabled=0;
        PE_parse_boot_argn("offline-legacy-gop",&enabled,sizeof(enabled));
        if(enabled!=1)return false;
        PE_Video video={};IOService *provider=getProvider();
        if(!provider || PE_current_console(&video) || !video.v_baseAddr ||
           !video.v_width || !video.v_height || video.v_depth!=32 || video.v_rotate ||
           video.v_width>16384 || video.v_height>16384 || video.v_rowBytes<video.v_width*4 ||
           video.v_rowBytes>UINT64_MAX/video.v_height)return false;
        unsigned cache=native_legacy_fb_cache_mode();if(!cache)return false;
        IOMemoryMap *mapping=provider->mapDeviceMemoryWithIndex(0,cache==2?kIOMapWriteCombineCache:kIOMapInhibitCache);
        if(!mapping)return false;
        bool valid=mapping->getVirtualAddress() && mapping->getPhysicalAddress()==video.v_baseAddr &&
                   mapping->getLength()==video.v_rowBytes*video.v_height;
        if(valid) {
            uint32_t systemWidth=0,systemHeight=0;
            if(eldenRotateMode()){systemWidth=(uint32_t)video.v_height;systemHeight=(uint32_t)video.v_width;}
            else{systemWidth=(uint32_t)video.v_width;systemHeight=(uint32_t)video.v_height;}
            installBootDimensions(systemWidth,systemHeight);
            uint32_t width=0,height=0;getDisplayDimensions(&width,&height);
            valid=width==systemWidth && height==systemHeight;
            if(valid) {
                OSSafeReleaseNULL(bootMapping);bootMapping=mapping;mapping=nullptr;primary=video.v_display==1;
                uint32_t panelWidth=0,panelHeight=0;eldenPanelFromSystem(width,height,&panelWidth,&panelHeight);
                valid=native_legacy_gop_mapping_observed(this,bootMapping,panelWidth,panelHeight);
                if(valid)IOLog("\nELDEN_DISPLAY fb_rotate mode=%u logical=%ux%u panel=%ux%u v_rotate=%lu\n",
                    eldenRotateMode(),width,height,(unsigned)video.v_width,(unsigned)video.v_height,(unsigned long)video.v_rotate);
            }
        }
        OSSafeReleaseNULL(mapping);return valid;
    }
#define LEAF(n) __attribute__((noreturn,noinline)) void opaque##n() override { native_legacy_backend_guard(n,this,__builtin_return_address(0)); }
    LEAF(211)
    LEAF(245)
    LEAF(246)
    LEAF(306)
    LEAF(307)
    LEAF(338)
    LEAF(345)
#undef LEAF
};
OSDefineMetaClassAndStructors(NativeLegacyDisplay,IOMobileFramebufferLegacy)
IOService *native_legacy_display_allocate(void) {return new NativeLegacyDisplay;}
extern "C" void native_legacy_gpu_complete(void *display,int status) {if(display)static_cast<NativeLegacyDisplay *>(display)->gpuComplete(status);}
