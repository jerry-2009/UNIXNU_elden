// SPDX-License-Identifier: BSD-2-Clause-Patent
// EldenVideo V1: Thin XNU read-only boot-time probe for SM8750 Iris VPU 3.5.
//
// Default ON (zero extra boot-args bytes); disable anytime via `elden-video-survey=0`.
// Hard V1 redline:
//   - Strictly READ-ONLY (no MMIO store instruction anywhere in this translation unit).
//   - Zero firmware writes, zero HFI, zero PAS 9 power-on, zero clock/GDSC/SMMU writes.
//   - Never touches CPU_CS_A2HSOFTINTCLR (+0xa001c) or CPU_IC_SOFTINT (+0xa0150).
//   - Pure scalar ARM64 (-mgeneral-regs-only / -neon / -fp-armv8), zero __mod_init_func.
#include <IOKit/IOLib.h>
#include <IOKit/IODeviceMemory.h>
#include <kern/thread.h>
#include <pexpert/pexpert.h>
#include <stdarg.h>
#include <stdint.h>

#include "VideoSurvey.h"

extern "C" {
int elden_recovery_armed(void);
extern volatile int native_owner_data_status;
extern volatile int elden_init_exec_accepted;
void elden_usb_log_putc(char);
}

namespace {

using namespace eldenvideo;

struct MappedPage {
    uint64_t pa;
    IOMemoryMap *map;
    uintptr_t va;
};

constexpr unsigned kMaxPages = 64u;
static MappedPage gPages[kMaxPages];
static unsigned gPageCount = 0u;
static unsigned gMapFailures = 0u;
static unsigned gAttempted = 0u;

static void report(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static void report(const char *fmt, ...) {
    char line[384];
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

static uintptr_t mapPageVa(uint64_t pa) {
    const uint64_t base = pa & ~0xfffull;
    for (unsigned i = 0; i < gPageCount; ++i) {
        if (gPages[i].pa == base) return gPages[i].va;
    }
    if (gPageCount >= kMaxPages) return 0u;
    IODeviceMemory *mem = IODeviceMemory::withRange(base, 0x1000u);
    IOMemoryMap *map = mem ? mem->map(kIOMapAnywhere | kIOMapInhibitCache) : nullptr;
    if (mem) mem->release();
    if (!map) return 0u;
    const uintptr_t va = static_cast<uintptr_t>(map->getVirtualAddress());
    gPages[gPageCount] = {base, map, va};
    ++gPageCount;
    return va;
}

static void unmapAll(void) {
    for (unsigned i = 0; i < gPageCount; ++i) {
        if (gPages[i].map) gPages[i].map->release();
        gPages[i] = {0u, nullptr, 0u};
    }
    gPageCount = 0u;
}

static uint32_t mmioLoad(uint64_t pa) {
    // Double safety guard: never touch forbidden Iris side-effect registers.
    if (pa == kIrisBase + kForbiddenCpuCsA2hSoftIntClr ||
        pa == kIrisBase + kForbiddenCpuIcSoftInt) {
        return 0xffffffffu;
    }
    const uintptr_t va = mapPageVa(pa);
    if (!va) {
        ++gMapFailures;
        return 0xffffffffu;
    }
    return rd32(va + static_cast<uintptr_t>(pa & 0xfffu));
}

static void formatFreeCbRanges(const SmmuSurvey &smmu, char *buf, size_t cap) {
    size_t pos = 0u;
    buf[0] = '\0';
    unsigned b = 0u;
    bool first = true;
    while (b < smmu.banks) {
        if (smmu.isBankUsed(b)) {
            ++b;
            continue;
        }
        const unsigned start = b;
        while (b + 1u < smmu.banks && !smmu.isBankUsed(b + 1u)) {
            ++b;
        }
        const unsigned end = b;
        int n = 0;
        if (start == end) {
            n = snprintf(buf + pos, cap - pos, "%s%u", first ? "" : ",", start);
        } else {
            n = snprintf(buf + pos, cap - pos, "%s%u-%u", first ? "" : ",", start, end);
        }
        first = false;
        if (n <= 0 || static_cast<size_t>(n) >= cap - pos) {
            break;
        }
        pos += static_cast<size_t>(n);
        ++b;
    }
    if (first && cap > 4u) {
        snprintf(buf, cap, "none");
    }
}

static void surveyWorker(void *, wait_result_t) {
    // Wait for USB CDC serial & baseline boot gate (same discipline as CpuPerfSurvey).
    for (unsigned i = 0;
         i < 12000u && (!elden_recovery_armed() || native_owner_data_status || !elden_init_exec_accepted);
         ++i) {
        IOSleep(10);
    }
    if (!elden_recovery_armed() || native_owner_data_status || !elden_init_exec_accepted) {
        report("\nELDEN_VIDEO_SURVEY skipped reason=baseline_gate_not_ready\n");
        thread_terminate(current_thread());
        return;
    }
    // Brief settle so early boot burst finishes before structured telemetry lines.
    IOSleep(500);

    unsigned totalLoads = 0u;
    gMapFailures = 0u;

    report("\nELDEN_VIDEO_SURVEY begin version=1 readonly=1 writes=0 pas_calls=0 hfi=0\n");

    const Clocks clk = surveyClocks(mmioLoad, true, &totalLoads);
    report("\nELDEN_VIDEO_SURVEY gcc ahb=0x%08x(%s) xo=0x%08x(%s) axi0=0x%08x(%s) axi1=0x%08x(%s) gate=%s\n",
           clk.gccAhb, branchOnStrict(clk.gccAhb) ? "on" : "off",
           clk.gccXo, branchOnStrict(clk.gccXo) ? "on" : "off",
           clk.gccAxi0, branchOn(clk.gccAxi0) ? "on" : "off",
           clk.gccAxi1, branchOn(clk.gccAxi1) ? "on" : "off",
           clk.why);

    if (clk.ccRead) {
        const uint64_t pllMHz = pllHz(clk.pllL, clk.pllAlpha) / 1000000ull;
        const uint64_t mvs0MHz = mvs0Hz(clk) / 1000000ull;
        const int opp = oppIndex(mvs0Hz(clk));
        report("\nELDEN_VIDEO_SURVEY videocc pll0_mode=0x%08x(%s) opmode=0x%08x l=0x%x alpha=0x%x pll_mhz=%llu mvs0_rcg=0x%08x/0x%08x div=0x%08x mvs0_mhz=%llu opp=%d\n",
               clk.pllMode, pllRunning(clk) ? "run" : "off",
               clk.pllOpmode, clk.pllL & 0xffffu, clk.pllAlpha & 0xffffu,
               static_cast<unsigned long long>(pllMHz),
               clk.mvs0RcgCmd, clk.mvs0RcgCfg, clk.mvs0Div,
               static_cast<unsigned long long>(mvs0MHz), opp);
        report("\nELDEN_VIDEO_SURVEY gdsc mvs0c=0x%08x(%s) cfg=0x%08x mvs0=0x%08x(%s) cfg=0x%08x branches mvs0c=0x%08x/%08x mvs0=0x%08x/%08x ahb=0x%08x xo=0x%08x\n",
               clk.mvs0cGdsc, gdscState(clk.mvs0cGdsc), clk.mvs0cGdscCfg,
               clk.mvs0Gdsc, gdscState(clk.mvs0Gdsc), clk.mvs0GdscCfg,
               clk.mvs0c, clk.mvs0cFreerun, clk.mvs0, clk.mvs0Freerun,
               clk.ahb, clk.xo);
    } else {
        report("\nELDEN_VIDEO_SURVEY videocc read=0 skipped=1 reason=%s\n", clk.why);
    }

    const Core core = surveyCore(clk, mmioLoad, &totalLoads);
    const CoreState state = classifyCore(clk, core);
    if (core.controllerRead) {
        report("\nELDEN_VIDEO_SURVEY core state=%s hw_ver=0x%08x ctrl_init=0x%08x ctrl_status=0x%08x qtbl=0x%08x/0x%08x uc=0x%08x+0x%08x pwr=0x%08x clk=0x%08x tz_cpu=0x%08x\n",
               coreStateName(state), core.hwVersion, core.ctrlInit, core.ctrlStatus,
               core.qtblInfo, core.qtblAddr, core.ucAddr, core.ucSize,
               core.powerStatus, core.clockConfig, core.tzCpuStatus);
        if (core.codecRead) {
            report("\nELDEN_VIDEO_SURVEY codec idle=0x%08x,0x%08x,0x%08x,0x%08x\n",
                   core.idle[0], core.idle[1], core.idle[2], core.idle[3]);
        } else {
            report("\nELDEN_VIDEO_SURVEY codec read=0 reason=mvs0_off\n");
        }
    } else {
        report("\nELDEN_VIDEO_SURVEY core state=%s controller_read=0 codec_read=0 reason=%s\n",
               coreStateName(state), clk.why);
    }

    const SmmuSurvey smmu = surveySmmu(2u, [](uint32_t off) -> uint32_t {
        return mmioLoad(kSmmuBase + off);
    });
    totalLoads += smmu.loads;
    report("\nELDEN_VIDEO_SURVEY smmu scr0=0x%08x idr0=0x%08x idr1=0x%08x groups=%u free_groups=%u banks=%u used_banks=%u free_banks=%u pages=%u coherent=%u err=%s\n",
           smmu.scr0, smmu.idr0, smmu.idr1, smmu.groups, smmu.freeGroups,
           smmu.banks, smmu.banksReferenced, smmu.freeBanks, smmu.pages,
           coherentWalks(smmu) ? 1u : 0u,
           smmu.error ? smmu.error : "none");

    if (!smmu.error) {
        if (smmu.count == 0u) {
            report("\nELDEN_VIDEO_SURVEY smmu_streams range=0x1940-0x194f matches=0 s1940=none s1947=none\n");
        } else {
            for (unsigned i = 0; i < smmu.count; ++i) {
                const SmmuEntry &e = smmu.found[i];
                report("\nELDEN_VIDEO_SURVEY smmu_match grp=%u smr=0x%08x(id=0x%x,mask=0x%x) s2cr=0x%08x(%s,cb=%u) cbar=0x%08x(%s) cba2r=0x%08x cb_read=%u sctlr=0x%08x fsr=0x%08x\n",
                       e.group, e.smr, e.smr & 0x7fffu, (e.smr >> 16) & 0x7fffu,
                       e.s2cr, s2crTypeName(e.s2cr), e.s2cr & 0xffu,
                       e.bank.cbar, cbarTypeName(e.bank.cbar), e.bank.cba2r,
                       e.bank.read ? 1u : 0u, e.bank.sctlr, e.bank.fsr);
            }
        }
        char freeList[192];
        formatFreeCbRanges(smmu, freeList, sizeof(freeList));
        report("\nELDEN_VIDEO_SURVEY smmu_free_cbs count=%u list=%s\n", smmu.freeBanks, freeList);
    }

    report("\nELDEN_VIDEO_SURVEY end state=%s cc_read=%u ctrl_read=%u codec_read=%u s1940=%s s1947=%s free_groups=%u free_cbs=%u loads=%u pages=%u map_fail=%u writes=0\n",
           coreStateName(state),
           clk.ccRead ? 1u : 0u,
           core.controllerRead ? 1u : 0u,
           core.codecRead ? 1u : 0u,
           streamStatusWord(smmu, kStreamNs),
           streamStatusWord(smmu, kStreamNsPxl),
           smmu.freeGroups,
           smmu.freeBanks,
           totalLoads,
           gPageCount,
           gMapFailures);

    unmapAll();
    thread_terminate(current_thread());
}

} // namespace

extern "C" void elden_video_survey_start(void) {
    unsigned enabled = 1u;
    PE_parse_boot_argn("elden-video-survey", &enabled, sizeof(enabled));
    if (enabled == 0u || __atomic_exchange_n(&gAttempted, 1u, __ATOMIC_ACQ_REL) != 0u) {
        return;
    }
    thread_t thread = nullptr;
    if (kernel_thread_start(surveyWorker, nullptr, &thread) == KERN_SUCCESS) {
        thread_deallocate(thread);
    } else {
        report("\nELDEN_VIDEO_SURVEY refused worker_alloc\n");
    }
}
