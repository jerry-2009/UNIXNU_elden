#pragma once
// SPDX-License-Identifier: BSD-2-Clause-Patent
// Wave 26 anti-tearing helper: read-only SM8750 DPU 12.0 INTF_1 line/TE waiter.
// Strictly scalar integer arithmetic (0 FP / 0 SIMD) and zero MMIO writes.

#include <stdint.h>
#include <stddef.h>

#ifndef ELDEN_MDP_WAITER_HOST_TEST
#include <IOKit/IOLib.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <pexpert/pexpert.h>
#endif

namespace elden_mdp {

static constexpr uint64_t kIntf1PhysBase     = 0x0AE36000ull;
static constexpr uint64_t kIntf1MapSize      = 0x1000ull; // 4 KiB read-only page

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
static constexpr uint64_t kStallTripTicks    = 3840ull;  // 200 us @ 19.2 MHz

enum class Mode : uint32_t {
    None  = 0u,
    Video = 1u,
    Cmd   = 2u,
};

enum class WaitResult : uint32_t {
    Bypassed      = 0u, // disabled via boot-arg, tripped, or unsupported mode
    SafeImmediate = 1u, // already inside safe window on entry
    SafeWaited    = 2u, // entered safe window within 4 ms budget
    TimedOut      = 3u, // hit 4 ms hard timeout
    StallTripped  = 4u, // counter static for >= 200 us -> permanently disabled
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
        if ((timingEn & 1u) != 0u && (lineEn & 1u) != 0u) {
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

    WaitResult waitSafeWindow(Ops &ops, WaitStats *outStats = nullptr) {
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

            if (elapsed >= kMaxWaitTicks) {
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
    void start() {
        stop();
        unsigned flag = 1u;
        PE_parse_boot_argn("elden-tear-wait", &flag, sizeof(flag));
        const bool enable = (flag != 0u);
        if (!enable) {
            core_.reset(false);
            IOLog("\nELDEN_TEAR_WAIT disabled via boot-arg elden-tear-wait=0\n");
            return;
        }
        desc_ = IOMemoryDescriptor::withPhysicalAddress(
            static_cast<IOPhysicalAddress>(kIntf1PhysBase),
            static_cast<IOByteCount>(kIntf1MapSize),
            kIODirectionIn);
        if (desc_ == nullptr) {
            core_.reset(false);
            IOLog("\nELDEN_TEAR_WAIT desc alloc failed phys=0x%llx\n", kIntf1PhysBase);
            return;
        }
        map_ = desc_->map(kIOMapAnywhere | kIOMapReadOnly | kIOMapInhibitCache);
        if (map_ == nullptr || map_->getVirtualAddress() == 0 || map_->getLength() < kIntf1MapSize) {
            stop();
            IOLog("\nELDEN_TEAR_WAIT ro-map failed phys=0x%llx\n", kIntf1PhysBase);
            return;
        }
        base_ = reinterpret_cast<const volatile uint8_t *>(map_->getVirtualAddress());
        KernelOps ops(base_);
        const Mode detected = core_.init(ops, true);
        IOLog("\nELDEN_TEAR_WAIT init mode=%u vtotal=%u phys=0x%llx\n",
              static_cast<unsigned>(detected), core_.vtotal(), kIntf1PhysBase);
    }

    void stop() {
        if (core_.totalCalls() > 0ull || core_.initialized()) {
            IOLog("\nELDEN_TEAR_WAIT stop mode=%u calls=%llu waited=%llu timeouts=%llu tripped=%u\n",
                  static_cast<unsigned>(core_.mode()), core_.totalCalls(), core_.waitedCalls(),
                  core_.timeouts(), core_.tripped() ? 1u : 0u);
        }
        core_.reset(false);
        base_ = nullptr;
        OSSafeReleaseNULL(map_);
        OSSafeReleaseNULL(desc_);
    }

    WaitResult waitBeforePresent(WaitStats *outStats = nullptr) {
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
        const WaitResult res = core_.waitSafeWindow(ops, &localStats);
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
};
#endif // !ELDEN_MDP_WAITER_HOST_TEST

} // namespace elden_mdp
