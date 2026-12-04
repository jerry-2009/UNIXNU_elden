#pragma once
// SPDX-License-Identifier: BSD-2-Clause-Patent
// Wave 26b anti-tearing helper: read-only SM8750 DPU 12.0 INTF_0..3 whitelist
// probe + TLMM GPIO 86 hardware TE fallback waiter.
// Strictly scalar integer arithmetic (0 FP / 0 SIMD) and zero MMIO writes.

#include <stdint.h>
#include <stddef.h>

#ifndef ELDEN_MDP_WAITER_HOST_TEST
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <pexpert/pexpert.h>
#endif

namespace elden_mdp {

// Verified SM8750 (sun) DPU 12.0 INTF_0..INTF_3 physical bases (MDSS 0x0AE00000)
static constexpr uint32_t kIntfCount         = 4u;
static constexpr uint64_t kIntfPhysBases[kIntfCount] = {
    0x0AE35000ull, // INTF_0 (DP0)
    0x0AE36000ull, // INTF_1 (DSI0 master)
    0x0AE37000ull, // INTF_2 (DSI1 bonded slave)
    0x0AE38000ull, // INTF_3 (DP1)
};
static constexpr uint64_t kIntf1PhysBase     = 0x0AE36000ull;
static constexpr uint64_t kIntf1MapSize      = 0x1000ull; // 4 KiB read-only page

// Verified SM8750 (sun) read-only clock diagnostic & TE GPIO addresses
static constexpr uint64_t kGccDispAhbPage    = 0x00127000ull; // +0x004 GCC_DISP_AHB_CLK
static constexpr uint32_t kGccDispAhbOff     = 0x004u;
static constexpr uint64_t kDispCcAhbPage     = 0x0AF08000ull; // +0x0B0 DISP_CC_MDSS_AHB_CLK
static constexpr uint32_t kDispCcAhbOff      = 0x0B0u;
static constexpr uint64_t kTeGpio86PhysBase  = 0x0F156000ull; // TLMM 0x0F100000 + 86 * 0x1000
static constexpr uint32_t kTeGpioInOutOff    = 0x004u;        // GPIO_IN_OUT bit 0

// SM8750 DPU 12.0 INTF_1 read-only register offsets
static constexpr uint32_t kRegTimingEngineEn = 0x000u; // bit 0: video timing engine enabled
static constexpr uint32_t kRegHsyncCtl       = 0x008u; // [31:16]: hsync_period
static constexpr uint32_t kRegVsyncPeriodF0  = 0x00Cu; // vtotal * hsync_period
static constexpr uint32_t kRegLineCountEn    = 0x0A8u; // bit 0: line counter enabled
static constexpr uint32_t kRegLineCount      = 0x0B0u; // INTF_LINE_COUNT
static constexpr uint32_t kRegTearCheckEn    = 0x284u; // bit 0: CMD mode tear check enabled
static constexpr uint32_t kRegTearIntCount   = 0x298u; // [15:0]: INTF_TEAR_INT_COUNT_VAL

// Safe presentation window and timeout constants (19.2 MHz cntpct_el0)
static constexpr uint32_t kDefaultVTotal     = 3400u;
static constexpr uint32_t kMinValidVTotal    = 1000u;
static constexpr uint32_t kMaxValidVTotal    = 8192u;
static constexpr uint32_t kSafeLineHigh      = 2700u;  // line >= 2700
static constexpr uint32_t kSafeLineLow       = 120u;   // line < 120
static constexpr uint32_t kPollDelayUs       = 25u;    // IODelay(25)
static constexpr uint64_t kMaxWaitTicks      = 76800ull; // 4 ms @ 19.2 MHz
static constexpr uint32_t kShortSpinMaxUs    = 750u;     // <=750 us micro-spin on IOWorkLoop
static constexpr uint64_t kShortSpinMaxTicks = 14400ull; // 750 us @ 19.2 MHz (~306 lines)
static constexpr uint32_t kDeferLeadUs       = 350u;     // wake 350 us early to absorb timer jitter
static constexpr uint32_t kDeferMinUs        = 200u;
static constexpr uint32_t kDeferMaxUs        = 6000u;
static constexpr uint64_t kMaxDeferTicks     = 153600ull; // 8 ms @ 19.2 MHz (1 frame @ 120 Hz)
static constexpr uint32_t kDefaultPeriodUs   = 8333u;    // 120 Hz nominal
static constexpr uint64_t kStallTripTicks    = 3840ull;  // 200 us @ 19.2 MHz
static constexpr uint64_t kTeProbeTicks      = 384000ull; // 20 ms @ 19.2 MHz (~2.4 frames @ 120 Hz)
static constexpr uint32_t kTeMaxConsecTo     = 8u;       // auto-trip TeGpio after 8 consecutive timeouts

enum class Mode : uint32_t {
    None   = 0u,
    Video  = 1u,
    Cmd    = 2u,
    TeGpio = 3u,
};

enum class WaitResult : uint32_t {
    Bypassed      = 0u, // disabled via boot-arg, tripped, or unsupported mode
    SafeImmediate = 1u, // already inside safe window on entry
    SafeWaited    = 2u, // entered safe window within 4 ms budget
    TimedOut      = 3u, // hit 4 ms hard timeout
    StallTripped  = 4u, // counter static for >= 200 us -> permanently disabled
    Deferred      = 5u, // caller should defer via non-blocking IOTimerEventSource
};

struct WaitStats {
    WaitResult result;
    uint32_t   startLine;
    uint32_t   endLine;
    uint32_t   polls;
    uint64_t   waitedTicks;
};

template <typename Ops>
class LineWaiterCore {
public:
    void reset(bool enableFlag) {
        enabled_     = enableFlag;
        tripped_     = false;
        initialized_ = false;
        mode_        = Mode::None;
        vtotal_      = kDefaultVTotal;
        totalCalls_  = 0ull;
        waitedCalls_ = 0ull;
        timeouts_    = 0ull;
    }

    Mode init(Ops &ops, bool enableFlag) {
        reset(enableFlag);
        if (!enabled_) {
            return Mode::None;
        }
        const uint32_t timingEn = ops.read32(kRegTimingEngineEn);
        const uint32_t lineEn   = ops.read32(kRegLineCountEn);
        if ((timingEn & 1u) != 0u && ((lineEn & 1u) != 0u || ops.read32(kRegLineCount) != 0u)) {
            mode_ = Mode::Video;
            const uint32_t hsyncCtl    = ops.read32(kRegHsyncCtl);
            const uint32_t hsyncPeriod = hsyncCtl >> 16;
            const uint32_t vsyncPeriod = ops.read32(kRegVsyncPeriodF0);
            uint32_t computed = kDefaultVTotal;
            if (hsyncPeriod != 0u) {
                const uint32_t q = vsyncPeriod / hsyncPeriod;
                if (q >= kMinValidVTotal && q <= kMaxValidVTotal) {
                    computed = q;
                }
            }
            vtotal_      = computed;
            initialized_ = true;
            return mode_;
        }
        const uint32_t tearEn = ops.read32(kRegTearCheckEn);
        if ((tearEn & 1u) != 0u) {
            mode_        = Mode::Cmd;
            vtotal_      = kDefaultVTotal;
            initialized_ = true;
            return mode_;
        }
        mode_        = Mode::None;
        initialized_ = false;
        return Mode::None;
    }

    static inline bool isSafeLine(uint32_t line) {
        return (line >= kSafeLineHigh) || (line < kSafeLineLow);
    }

    inline uint32_t readLine(Ops &ops) const {
        if (mode_ == Mode::Video) {
            return ops.read32(kRegLineCount);
        }
        if (mode_ == Mode::Cmd) {
            return ops.read32(kRegTearIntCount) & 0xFFFFu;
        }
        return 0u;
    }

    WaitResult planNonBlocking(Ops &ops, uint32_t framePeriodUs, uint32_t *outLine, uint32_t *outDeferUs) {
        if (outLine) *outLine = 0u;
        if (outDeferUs) *outDeferUs = 0u;
        if (!enabled_ || tripped_ || !initialized_ || mode_ == Mode::None) {
            return WaitResult::Bypassed;
        }
        const uint32_t line = readLine(ops);
        if (outLine) *outLine = line;
        if (isSafeLine(line)) {
            ++totalCalls_;
            return WaitResult::SafeImmediate;
        }
        const uint32_t periodUs = (framePeriodUs >= 4000u && framePeriodUs <= 20000u) ? framePeriodUs : kDefaultPeriodUs;
        const uint32_t vt = (vtotal_ >= kMinValidVTotal && vtotal_ <= kMaxValidVTotal) ? vtotal_ : kDefaultVTotal;
        const uint32_t remLines = kSafeLineHigh - line;
        const uint32_t estUs = static_cast<uint32_t>((static_cast<uint64_t>(remLines) * periodUs) / vt);
        if (estUs <= kShortSpinMaxUs) {
            return WaitResult::SafeWaited; // close enough: finish with bounded <=750 us micro-spin
        }
        uint32_t sleepUs = (estUs > kDeferLeadUs) ? (estUs - kDeferLeadUs) : kDeferMinUs;
        if (sleepUs < kDeferMinUs) sleepUs = kDeferMinUs;
        if (sleepUs > kDeferMaxUs) sleepUs = kDeferMaxUs;
        if (outDeferUs) *outDeferUs = sleepUs;
        return WaitResult::Deferred;
    }

    bool tripIfStatic(uint32_t prevLine, uint64_t prevTicks, uint32_t curLine, uint64_t curTicks) {
        if (curLine == prevLine && curTicks >= prevTicks && (curTicks - prevTicks) >= kStallTripTicks) {
            tripped_ = true;
            return true;
        }
        return false;
    }

    WaitResult waitSafeWindow(Ops &ops, WaitStats *outStats = nullptr, uint64_t maxWaitTicks = kMaxWaitTicks) {
        ++totalCalls_;
        if (!enabled_ || tripped_ || !initialized_ || mode_ == Mode::None) {
            if (outStats != nullptr) {
                outStats->result      = WaitResult::Bypassed;
                outStats->startLine   = 0u;
                outStats->endLine     = 0u;
                outStats->polls       = 0u;
                outStats->waitedTicks = 0ull;
            }
            return WaitResult::Bypassed;
        }

        const uint64_t startTicks = ops.nowTicks();
        const uint32_t firstLine  = readLine(ops);
        if (isSafeLine(firstLine)) {
            if (outStats != nullptr) {
                outStats->result      = WaitResult::SafeImmediate;
                outStats->startLine   = firstLine;
                outStats->endLine     = firstLine;
                outStats->polls       = 0u;
                outStats->waitedTicks = 0ull;
            }
            return WaitResult::SafeImmediate;
        }

        ++waitedCalls_;
        uint32_t lastLine        = firstLine;
        uint64_t lastChangeTicks = startTicks;
        uint32_t polls           = 0u;

        for (;;) {
            ops.delayUs(kPollDelayUs);
            ++polls;
            const uint64_t nowTicks = ops.nowTicks();
            const uint64_t elapsed  = nowTicks - startTicks;
            const uint32_t curLine  = readLine(ops);

            if (isSafeLine(curLine)) {
                if (outStats != nullptr) {
                    outStats->result      = WaitResult::SafeWaited;
                    outStats->startLine   = firstLine;
                    outStats->endLine     = curLine;
                    outStats->polls       = polls;
                    outStats->waitedTicks = elapsed;
                }
                return WaitResult::SafeWaited;
            }

            if (curLine != lastLine) {
                lastLine        = curLine;
                lastChangeTicks = nowTicks;
            } else if ((nowTicks - lastChangeTicks) >= kStallTripTicks) {
                tripped_ = true;
                if (outStats != nullptr) {
                    outStats->result      = WaitResult::StallTripped;
                    outStats->startLine   = firstLine;
                    outStats->endLine     = curLine;
                    outStats->polls       = polls;
                    outStats->waitedTicks = elapsed;
                }
                return WaitResult::StallTripped;
            }

            if (elapsed >= maxWaitTicks) {
                ++timeouts_;
                if (outStats != nullptr) {
                    outStats->result      = WaitResult::TimedOut;
                    outStats->startLine   = firstLine;
                    outStats->endLine     = curLine;
                    outStats->polls       = polls;
                    outStats->waitedTicks = elapsed;
                }
                return WaitResult::TimedOut;
            }
        }
    }

    bool     enabled()     const { return enabled_; }
    bool     tripped()     const { return tripped_; }
    bool     initialized() const { return initialized_; }
    Mode     mode()        const { return mode_; }
    uint32_t vtotal()      const { return vtotal_; }
    uint64_t totalCalls()  const { return totalCalls_; }
    uint64_t waitedCalls() const { return waitedCalls_; }
    uint64_t timeouts()    const { return timeouts_; }

private:
    bool     enabled_     = false;
    bool     tripped_     = false;
    bool     initialized_ = false;
    Mode     mode_        = Mode::None;
    uint32_t vtotal_      = kDefaultVTotal;
    uint64_t totalCalls_  = 0ull;
    uint64_t waitedCalls_ = 0ull;
    uint64_t timeouts_    = 0ull;
};

#ifndef ELDEN_MDP_WAITER_HOST_TEST
class EldenMdpLineWaiter {
private:
    struct KernelOps;
public:
    static inline uint32_t readOnePhysRo(uint64_t pagePhys, uint32_t off) {
        IOMemoryDescriptor *d = IOMemoryDescriptor::withPhysicalAddress(
            static_cast<IOPhysicalAddress>(pagePhys),
            static_cast<IOByteCount>(kIntf1MapSize),
            kIODirectionIn);
        if (d == nullptr) return 0u;
        IOMemoryMap *m = d->map(kIOMapAnywhere | kIOMapReadOnly | kIOMapInhibitCache);
        uint32_t val = 0u;
        if (m != nullptr && m->getVirtualAddress() != 0 && m->getLength() >= kIntf1MapSize && off <= (kIntf1MapSize - 4u)) {
            const volatile uint32_t *reg = reinterpret_cast<const volatile uint32_t *>(m->getVirtualAddress() + off);
            val = *reg;
        }
        OSSafeReleaseNULL(m);
        OSSafeReleaseNULL(d);
        return val;
    }

    void start() {
        stop();
        unsigned flag = 1u;
        PE_parse_boot_argn("elden-tear-wait", &flag, sizeof(flag));
        const bool enable = (flag != 0u);
        asyncMode_ = (flag == 1u);
        if (!enable) {
            core_.reset(false);
            IOLog("\nELDEN_TEAR_WAIT disabled via boot-arg elden-tear-wait=0\n");
            return;
        }
        // Read-only clock diagnostics (0 MMIO writes)
        const uint32_t gccAhb  = readOnePhysRo(kGccDispAhbPage, kGccDispAhbOff);
        const uint32_t dispAhb = readOnePhysRo(kDispCcAhbPage, kDispCcAhbOff);
        IOLog("\nELDEN_TEAR_WAIT clk gcc_ahb=0x%x disp_ahb=0x%x\n", gccAhb, dispAhb);

        // Probe verified SM8750 INTF_0..INTF_3 read-only whitelist
        for (uint32_t idx = 0u; idx < kIntfCount; ++idx) {
            const uint64_t phys = kIntfPhysBases[idx];
            IOMemoryDescriptor *d = IOMemoryDescriptor::withPhysicalAddress(
                static_cast<IOPhysicalAddress>(phys),
                static_cast<IOByteCount>(kIntf1MapSize),
                kIODirectionIn);
            if (d == nullptr) continue;
            IOMemoryMap *m = d->map(kIOMapAnywhere | kIOMapReadOnly | kIOMapInhibitCache);
            if (m == nullptr || m->getVirtualAddress() == 0 || m->getLength() < kIntf1MapSize) {
                OSSafeReleaseNULL(m);
                OSSafeReleaseNULL(d);
                continue;
            }
            const volatile uint8_t *b = reinterpret_cast<const volatile uint8_t *>(m->getVirtualAddress());
            KernelOps ops(b);
            const uint32_t teEn    = ops.read32(kRegTimingEngineEn);
            const uint32_t lcEn    = ops.read32(kRegLineCountEn);
            const uint32_t lcVal   = ops.read32(kRegLineCount);
            const uint32_t tearEn  = ops.read32(kRegTearCheckEn);
            const uint32_t tearCnt = ops.read32(kRegTearIntCount);
            IOLog("\nELDEN_TEAR_WAIT probe intf=%u phys=0x%llx te_en=0x%x lc_en=0x%x lc=%u tear_en=0x%x tear_cnt=0x%x\n",
                  idx, phys, teEn, lcEn, lcVal, tearEn, tearCnt);
            const Mode detected = core_.init(ops, true);
            if (detected != Mode::None) {
                desc_ = d;
                map_  = m;
                base_ = b;
                activePhys_ = phys;
                activeIntf_ = idx;
                IOLog("\nELDEN_TEAR_WAIT init mode=%u intf=%u vtotal=%u phys=0x%llx\n",
                      static_cast<unsigned>(detected), idx, core_.vtotal(), phys);
                return;
            }
            OSSafeReleaseNULL(m);
            OSSafeReleaseNULL(d);
        }

        // Fallback: read-only TLMM GPIO 86 (mdp_vsync TE pin) probe over 20 ms
        desc_ = IOMemoryDescriptor::withPhysicalAddress(
            static_cast<IOPhysicalAddress>(kTeGpio86PhysBase),
            static_cast<IOByteCount>(kIntf1MapSize),
            kIODirectionIn);
        if (desc_ != nullptr) {
            map_ = desc_->map(kIOMapAnywhere | kIOMapReadOnly | kIOMapInhibitCache);
        }
        if (map_ == nullptr || map_->getVirtualAddress() == 0 || map_->getLength() < kIntf1MapSize) {
            stop();
            IOLog("\nELDEN_TEAR_WAIT init mode=0 (no active INTF, TE GPIO map failed)\n");
            return;
        }
        base_ = reinterpret_cast<const volatile uint8_t *>(map_->getVirtualAddress());
        KernelOps teOps(base_);
        const uint64_t t0 = teOps.nowTicks();
        uint32_t prev = teOps.read32(kTeGpioInOutOff) & 1u;
        uint32_t rises = 0u;
        uint64_t firstRise = 0ull, lastRise = 0ull;
        while ((teOps.nowTicks() - t0) < kTeProbeTicks) {
            teOps.delayUs(kPollDelayUs);
            const uint32_t cur = teOps.read32(kTeGpioInOutOff) & 1u;
            if (cur != 0u && prev == 0u) {
                const uint64_t now = teOps.nowTicks();
                if (rises == 0u) firstRise = now;
                lastRise = now;
                ++rises;
            }
            prev = cur;
        }
        const uint64_t avgPeriod = (rises >= 2u) ? ((lastRise - firstRise) / (rises - 1u)) : 0ull;
        const uint32_t hz = (avgPeriod > 0ull) ? static_cast<uint32_t>(19200000ull / avgPeriod) : 0u;
        IOLog("\nELDEN_TEAR_WAIT te_gpio=86 phys=0x%llx rises=%u period_ticks=%llu hz=%u\n",
              kTeGpio86PhysBase, rises, avgPeriod, hz);
        if (rises >= 1u) {
            teGpioActive_ = true;
            teGpioTripped_ = false;
            teConsecTimeouts_ = 0u;
            teCalls_ = 0ull;
            teWaited_ = 0ull;
            teTimeouts_ = 0ull;
            activePhys_ = kTeGpio86PhysBase;
            IOLog("\nELDEN_TEAR_WAIT init mode=3 te_gpio=86 hz=%u phys=0x%llx\n", hz, kTeGpio86PhysBase);
            return;
        }
        stop();
        IOLog("\nELDEN_TEAR_WAIT init mode=0 (no active INTF and TE GPIO 86 static)\n");
    }

    void stop() {
        if (core_.totalCalls() > 0ull || core_.initialized()) {
            IOLog("\nELDEN_TEAR_WAIT stop mode=%u calls=%llu waited=%llu timeouts=%llu tripped=%u\n",
                  static_cast<unsigned>(core_.mode()), core_.totalCalls(), core_.waitedCalls(),
                  core_.timeouts(), core_.tripped() ? 1u : 0u);
        }
        if (teGpioActive_ || teCalls_ > 0ull) {
            IOLog("\nELDEN_TEAR_WAIT stop mode=3 te_gpio=86 calls=%llu waited=%llu timeouts=%llu tripped=%u\n",
                  teCalls_, teWaited_, teTimeouts_, teGpioTripped_ ? 1u : 0u);
        }
        core_.reset(false);
        teGpioActive_ = false;
        asyncMode_ = false;
        teGpioTripped_ = false;
        teConsecTimeouts_ = 0u;
        activePhys_ = 0ull;
        activeIntf_ = 0u;
        base_ = nullptr;
        OSSafeReleaseNULL(map_);
        OSSafeReleaseNULL(desc_);
    }

    bool asyncDeferEnabled() const {
        return asyncMode_ && !teGpioActive_ && base_ != nullptr && core_.enabled() && !core_.tripped() && core_.initialized();
    }

    uint64_t nowTicks() const {
        uint64_t t = 0ull;
        __asm__ volatile("isb\n\tmrs %0, cntpct_el0" : "=r"(t));
        return t;
    }

    WaitResult planNonBlocking(uint32_t framePeriodUs, uint32_t *outLine, uint32_t *outDeferUs) {
        if (!asyncDeferEnabled()) {
            if (outLine) *outLine = 0u;
            if (outDeferUs) *outDeferUs = 0u;
            return WaitResult::Bypassed;
        }
        KernelOps ops(base_);
        return core_.planNonBlocking(ops, framePeriodUs, outLine, outDeferUs);
    }

    bool checkDeferredStall(uint32_t prevLine, uint64_t prevTicks, uint32_t curLine, uint64_t curTicks) {
        if (!core_.tripIfStatic(prevLine, prevTicks, curLine, curTicks)) return false;
        IOLog("\nELDEN_TEAR_WAIT deferred stall tripped line=%u ticks=%llu -> permanently bypassed\n",
              curLine, curTicks - prevTicks);
        return true;
    }

    WaitResult waitBeforePresent(WaitStats *outStats = nullptr, uint64_t maxWaitTicks = kMaxWaitTicks) {
        if (teGpioActive_) {
            ++teCalls_;
            if (base_ == nullptr || teGpioTripped_) {
                if (outStats != nullptr) {
                    *outStats = { WaitResult::Bypassed, 0u, 0u, 0u, 0ull };
                }
                return WaitResult::Bypassed;
            }
            KernelOps ops(base_);
            const uint64_t t0 = ops.nowTicks();
            uint32_t prev = ops.read32(kTeGpioInOutOff) & 1u;
            WaitStats st = { WaitResult::SafeImmediate, prev, prev, 0u, 0ull };
            if (prev != 0u) {
                teConsecTimeouts_ = 0u;
            } else {
                ++teWaited_;
                uint32_t polls = 0u;
                bool sawRise = false;
                uint64_t elapsed = 0ull;
                uint32_t cur = prev;
                for (;;) {
                    ops.delayUs(kPollDelayUs);
                    ++polls;
                    elapsed = ops.nowTicks() - t0;
                    cur = ops.read32(kTeGpioInOutOff) & 1u;
                    if (cur != 0u) {
                        sawRise = true;
                        break;
                    }
                    if (elapsed >= kMaxWaitTicks) {
                        break;
                    }
                }
                st.endLine = cur;
                st.polls = polls;
                st.waitedTicks = elapsed;
                if (sawRise) {
                    st.result = WaitResult::SafeWaited;
                    teConsecTimeouts_ = 0u;
                } else {
                    st.result = WaitResult::TimedOut;
                    ++teTimeouts_;
                    ++teConsecTimeouts_;
                    if (teConsecTimeouts_ >= kTeMaxConsecTo) {
                        teGpioTripped_ = true;
                        st.result = WaitResult::StallTripped;
                        IOLog("\nELDEN_TEAR_WAIT te_gpio=86 stall tripped after %u timeouts -> permanently bypassed\n",
                              teConsecTimeouts_);
                    }
                }
            }
            if (teCalls_ <= 4ull || (teCalls_ & 15ull) == 0ull || st.result == WaitResult::StallTripped) {
                IOLog("\nELDEN_TEAR_WAIT mode=3 call=%llu res=%u te=%u->%u polls=%u ticks=%llu waited=%llu timeouts=%llu\n",
                      teCalls_, static_cast<unsigned>(st.result), st.startLine, st.endLine,
                      st.polls, st.waitedTicks, teWaited_, teTimeouts_);
            }
            if (outStats != nullptr) *outStats = st;
            return st.result;
        }
        if (base_ == nullptr || !core_.enabled() || core_.tripped()) {
            if (outStats != nullptr) {
                outStats->result      = WaitResult::Bypassed;
                outStats->startLine   = 0u;
                outStats->endLine     = 0u;
                outStats->polls       = 0u;
                outStats->waitedTicks = 0ull;
            }
            return WaitResult::Bypassed;
        }
        KernelOps ops(base_);
        WaitStats localStats = { WaitResult::Bypassed, 0u, 0u, 0u, 0ull };
        const WaitResult res = core_.waitSafeWindow(ops, &localStats, maxWaitTicks);
        if (res == WaitResult::StallTripped) {
            IOLog("\nELDEN_TEAR_WAIT stall tripped line=%u polls=%u ticks=%llu -> permanently bypassed\n",
                  localStats.endLine, localStats.polls, localStats.waitedTicks);
        } else {
            const uint64_t calls = core_.totalCalls();
            if (calls <= 4ull || (calls & 15ull) == 0ull || res == WaitResult::TimedOut) {
                IOLog("\nELDEN_TEAR_WAIT call=%llu res=%u line=%u->%u polls=%u ticks=%llu waited=%llu timeouts=%llu\n",
                      calls, static_cast<unsigned>(res), localStats.startLine, localStats.endLine,
                      localStats.polls, localStats.waitedTicks, core_.waitedCalls(), core_.timeouts());
            }
        }
        if (outStats != nullptr) {
            *outStats = localStats;
        }
        return res;
    }

    const LineWaiterCore<KernelOps> &core() const { return core_; }

private:
    struct KernelOps {
        const volatile uint8_t *base;
        explicit KernelOps(const volatile uint8_t *b) : base(b) {}

        inline uint32_t read32(uint32_t offset) const {
            if (offset > (kIntf1MapSize - 4u)) {
                return 0u;
            }
            const volatile uint32_t *reg =
                reinterpret_cast<const volatile uint32_t *>(base + offset);
            return *reg;
        }

        inline uint64_t nowTicks() const {
            uint64_t t = 0ull;
            __asm__ volatile("isb\n\tmrs %0, cntpct_el0" : "=r"(t));
            return t;
        }

        inline void delayUs(uint32_t us) const {
            IODelay(us);
        }
    };

    IOMemoryDescriptor          *desc_ = nullptr;
    IOMemoryMap                 *map_  = nullptr;
    const volatile uint8_t      *base_ = nullptr;
    LineWaiterCore<KernelOps>    core_;
    uint64_t                     activePhys_       = 0ull;
    uint32_t                     activeIntf_       = 0u;
    bool                         asyncMode_        = false;
    bool                         teGpioActive_     = false;
    bool                         teGpioTripped_    = false;
    uint32_t                     teConsecTimeouts_ = 0u;
    uint64_t                     teCalls_          = 0ull;
    uint64_t                     teWaited_         = 0ull;
    uint64_t                     teTimeouts_       = 0ull;
};
#endif // !ELDEN_MDP_WAITER_HOST_TEST

} // namespace elden_mdp
