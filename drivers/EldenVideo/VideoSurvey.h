// SPDX-License-Identifier: BSD-2-Clause-Patent
// EldenVideo V1: Pure read-only gated clock/GDSC/Iris/SMMU survey logic.
//
// Portable header (no XNU headers, zero stores, zero floating point):
//   1. Read GCC 4 video branches (VIDEO_AHB, VIDEO_XO, AXI0, AXI1).
//   2. Strictly ONLY when VIDEO_AHB is ON (CLK_ENABLE==1 && CLK_OFF==0), read VIDEO_CC.
//   3. Strictly ONLY when MVS0C GDSC is ON (PWR_ON==1) AND MVS0C clocks (GCC AXI1,
//      MVS0C, MVS0C_FREERUN) are ON, read whitelisted Iris controller status words.
//      Strictly ONLY when MVS0 GDSC and clocks (GCC AXI0, MVS0, MVS0_FREERUN) are
//      also ON, read VCODEC idle status words.
//   4. Read-only scan of Apps SMMU (0x15000000) for streams 0x1940..0x194f,
//      matching SMR/S2CR/CBAR/CBA2R/CB regs, free SMR groups, and free CB bitmap.
#pragma once

#include <stdint.h>
#include "VideoHw.h"

namespace eldenvideo {

// Strict software-branch check: requires CLK_ENABLE==1 and CLK_OFF==0.
inline bool branchOnStrict(uint32_t cbcr) {
    return (cbcr & kCbcrEnable) != 0u && (cbcr & kCbcrOff) == 0u;
}

// Hardware-clock-gated (HWCG) branch check: CLK_ENABLE==1 and (!CLK_OFF || HWCG).
inline bool branchOn(uint32_t cbcr) {
    return (cbcr & kCbcrEnable) != 0u &&
           ((cbcr & kCbcrOff) == 0u || (cbcr & kCbcrHwcg) != 0u);
}

// GDSCR bit 31: PWR_ON
inline bool gdscOn(uint32_t gdscr) {
    return ((gdscr >> 31) & 1u) != 0u;
}

// ---------------------------------------------------------------------------
// Clocks & GDSCs
// ---------------------------------------------------------------------------
struct Clocks {
    uint32_t gccAhb = 0;
    uint32_t gccXo = 0;
    uint32_t gccAxi0 = 0;
    uint32_t gccAxi1 = 0;

    bool ccRead = false;
    uint32_t pllMode = 0, pllOpmode = 0, pllState = 0, pllL = 0, pllAlpha = 0;
    uint32_t mvs0RcgCmd = 0, mvs0RcgCfg = 0, ahbRcgCmd = 0, ahbRcgCfg = 0;
    uint32_t mvs0cGdsc = 0, mvs0cGdscCfg = 0, mvs0Gdsc = 0, mvs0GdscCfg = 0;
    uint32_t mvs0c = 0, mvs0cFreerun = 0, mvs0cDiv2 = 0;
    uint32_t mvs0 = 0, mvs0Freerun = 0, mvs0FreerunMem = 0, mvs0Div = 0;
    uint32_t ahb = 0, xo = 0, sleep = 0, mvs0Shift = 0, mvs0cShift = 0;

    bool controllerGateOpen = false;
    bool codecGateOpen = false;
    const char *why = "";
};

template <class Load>
void surveyGcc(Clocks &c, Load load, unsigned *loads) {
    c.gccAhb = load(kGccVideoAhbPa);
    c.gccXo = load(kGccVideoXoPa);
    c.gccAxi0 = load(kGccVideoAxi0Pa);
    c.gccAxi1 = load(kGccVideoAxi1Pa);
    if (loads) *loads += 4u;
}

template <class Load>
void surveyVideoCc(Clocks &c, Load load, bool allowVideoCc, unsigned *loads) {
    if (!allowVideoCc) {
        c.why = "videocc_disabled_by_arg";
        return;
    }
    // Strict V1 gate: VIDEO_AHB must have CLK_ENABLE==1 and CLK_OFF==0 before touching VIDEO_CC.
    if (!branchOnStrict(c.gccAhb)) {
        c.why = "gcc_video_ahb_off";
        return;
    }
    struct Word {
        uint32_t off;
        uint32_t *dst;
    };
    const Word words[] = {
        {kCcPll0Mode, &c.pllMode},
        {kCcPll0Opmode, &c.pllOpmode},
        {kCcPll0State, &c.pllState},
        {kCcPll0L, &c.pllL},
        {kCcPll0Alpha, &c.pllAlpha},
        {kCcMvs0RcgCmd, &c.mvs0RcgCmd},
        {kCcMvs0RcgCfg, &c.mvs0RcgCfg},
        {kCcAhbRcgCmd, &c.ahbRcgCmd},
        {kCcAhbRcgCfg, &c.ahbRcgCfg},
        {kCcMvs0cGdsc, &c.mvs0cGdsc},
        {kCcMvs0cGdscCfg, &c.mvs0cGdscCfg},
        {kCcMvs0Gdsc, &c.mvs0Gdsc},
        {kCcMvs0GdscCfg, &c.mvs0GdscCfg},
        {kCcMvs0cClk, &c.mvs0c},
        {kCcMvs0cFreerun, &c.mvs0cFreerun},
        {kCcMvs0cDiv2, &c.mvs0cDiv2},
        {kCcMvs0Clk, &c.mvs0},
        {kCcMvs0Freerun, &c.mvs0Freerun},
        {kCcMvs0FreerunMem, &c.mvs0FreerunMem},
        {kCcMvs0Div, &c.mvs0Div},
        {kCcAhbClk, &c.ahb},
        {kCcXoClk, &c.xo},
        {kCcSleepClk, &c.sleep},
        {kCcMvs0Shift, &c.mvs0Shift},
        {kCcMvs0cShift, &c.mvs0cShift},
    };
    for (const auto &w : words) {
        *w.dst = load(kVideoCcBase + w.off);
    }
    if (loads) *loads += static_cast<unsigned>(sizeof(words) / sizeof(words[0]));
    c.ccRead = true;

    if (!gdscOn(c.mvs0cGdsc)) {
        c.why = "mvs0c_gdsc_collapsed";
        return;
    }
    if (!branchOn(c.gccAxi1) || !branchOn(c.mvs0c) || !branchOn(c.mvs0cFreerun)) {
        c.why = "mvs0c_clocks_off";
        return;
    }
    c.controllerGateOpen = true;
    c.codecGateOpen = gdscOn(c.mvs0Gdsc) &&
                      branchOn(c.gccAxi0) &&
                      branchOn(c.mvs0) &&
                      branchOn(c.mvs0Freerun);
    c.why = c.codecGateOpen ? "controller_and_codec_on" : "controller_on_codec_off";
}

template <class Load>
Clocks surveyClocks(Load load, bool allowVideoCc, unsigned *loads) {
    Clocks c;
    surveyGcc(c, load, loads);
    surveyVideoCc(c, load, allowVideoCc, loads);
    return c;
}

inline uint64_t pllHz(uint32_t l, uint32_t alpha) {
    return kXoHz * (l & 0xffffu) + (kXoHz * (alpha & 0xffffu)) / 65536ull;
}

inline bool pllLocked(uint32_t mode) {
    return (mode >> 31) != 0u;
}

inline bool pllRunning(const Clocks &c) {
    return pllLocked(c.pllMode) && (c.pllOpmode & 7u) == 1u;
}

struct Rcg {
    bool rootOff;
    bool rootEn;
    unsigned source;
    unsigned halfDivider;
};

inline Rcg decodeRcg(uint32_t cmd, uint32_t cfg) {
    const unsigned field = cfg & 0x1fu;
    return {
        (cmd >> 31) != 0u,
        ((cmd >> 1) & 1u) != 0u,
        (cfg >> 8) & 7u,
        field ? (field + 1u) : 2u
    };
}

inline uint64_t mvs0SourceHz(const Clocks &c) {
    const Rcg r = decodeRcg(c.mvs0RcgCmd, c.mvs0RcgCfg);
    const uint64_t parent = (r.source == 0u) ? kXoHz
                          : (r.source == 1u) ? pllHz(c.pllL, c.pllAlpha)
                          : 0ull;
    return r.halfDivider ? (parent * 2ull) / r.halfDivider : 0ull;
}

inline uint64_t mvs0Hz(const Clocks &c) {
    return mvs0SourceHz(c) / ((c.mvs0Div & 0xfu) + 1ull);
}

inline int oppIndex(uint64_t hz) {
    const uint64_t mhz = hz / 1000000ull;
    for (unsigned i = 0; i < sizeof(kOppMHz) / sizeof(kOppMHz[0]); ++i) {
        if (mhz + 2ull >= kOppMHz[i] && mhz <= static_cast<uint64_t>(kOppMHz[i]) + 2ull) {
            return static_cast<int>(i);
        }
    }
    return -1;
}

inline const char *gdscState(uint32_t gdscr) {
    if (gdscOn(gdscr)) return ((gdscr >> 1) & 1u) ? "on-hw" : "on";
    if (gdscr & 1u) return "off-sw";
    return ((gdscr >> 1) & 1u) ? "off-hw" : "off";
}

// ---------------------------------------------------------------------------
// Iris Core (strictly gated & whitelisted read-only)
// ---------------------------------------------------------------------------
struct Core {
    bool controllerRead = false;
    bool codecRead = false;
    uint32_t hwVersion = 0;
    uint32_t ctrlInit = 0, ctrlStatus = 0;
    uint32_t qtblInfo = 0, qtblAddr = 0, sciaArg3 = 0, sfrAddr = 0;
    uint32_t ucAddr = 0, ucSize = 0;
    uint32_t h2xIntEn = 0, bridgeReset = 0, x2rpmh = 0;
    uint32_t intrStatus = 0, intrMask = 0;
    uint32_t dbgLpiCtl = 0, dbgLpiStatus = 0;
    uint32_t cpuNocLpiCtl = 0, cpuNocLpiStatus = 0;
    uint32_t spare0 = 0, powerStatus = 0, clockConfig = 0;
    uint32_t tzCpuStatus = 0, tzAxiClock = 0, tzFifoReset = 0;
    uint32_t aonLpiCtl = 0, aonLpiStatus = 0;
    uint32_t aonSwReset = 0, aonClkCtl = 0, aonSpare = 0;
    uint32_t aonVideoLpiCtl = 0, aonVideoLpiStatus = 0;
    uint32_t idle[kVppPipes] = {};
};

template <class Load>
Core surveyCore(const Clocks &c, Load load, unsigned *loads) {
    Core r;
    if (!c.controllerGateOpen) {
        return r;
    }
    struct Word {
        uint32_t off;
        uint32_t *dst;
    };
    const Word words[] = {
        {kWrapperHwVersion, &r.hwVersion},
        {kCtrlInit, &r.ctrlInit},
        {kCtrlStatus, &r.ctrlStatus},
        {kQtblInfo, &r.qtblInfo},
        {kQtblAddr, &r.qtblAddr},
        {kSciaCmdArg3, &r.sciaArg3},
        {kSfrAddr, &r.sfrAddr},
        {kUcRegionAddr, &r.ucAddr},
        {kUcRegionSize, &r.ucSize},
        {kH2xSoftIntEn, &r.h2xIntEn},
        {kAhbBridgeSyncReset, &r.bridgeReset},
        {kX2Rpmh, &r.x2rpmh},
        {kWrapperIntrStatus, &r.intrStatus},
        {kWrapperIntrMask, &r.intrMask},
        {kDebugBridgeLpiCtl, &r.dbgLpiCtl},
        {kDebugBridgeLpiStatus, &r.dbgLpiStatus},
        {kCpuNocLpiCtl, &r.cpuNocLpiCtl},
        {kCpuNocLpiStatus, &r.cpuNocLpiStatus},
        {kWrapperSpare0, &r.spare0},
        {kCorePowerStatus, &r.powerStatus},
        {kCoreClockConfig, &r.clockConfig},
        {kTzCpuStatus, &r.tzCpuStatus},
        {kTzAxiClockConfig, &r.tzAxiClock},
        {kTzQns4pdxFifoReset, &r.tzFifoReset},
        {kAonNocLpiCtl, &r.aonLpiCtl},
        {kAonNocLpiStatus, &r.aonLpiStatus},
        {kAonNocCoreSwReset, &r.aonSwReset},
        {kAonNocCoreClkCtl, &r.aonClkCtl},
        {kAonSpare, &r.aonSpare},
        {kAonVideoCtlNocLpiCtl, &r.aonVideoLpiCtl},
        {kAonVideoCtlNocLpiStatus, &r.aonVideoLpiStatus},
    };
    for (const auto &w : words) {
        if (!isAllowedIrisReadOffset(w.off)) continue;
        *w.dst = load(kIrisBase + w.off);
        if (loads) ++(*loads);
    }
    r.controllerRead = true;

    if (c.codecGateOpen) {
        for (unsigned i = 0; i < kVppPipes; ++i) {
            const uint32_t off = kVcodecIdleStatus + 4u * i;
            if (!isAllowedIrisReadOffset(off)) continue;
            r.idle[i] = load(kIrisBase + off);
            if (loads) ++(*loads);
        }
        r.codecRead = true;
    }
    return r;
}

enum class CoreState : uint8_t {
    Unknown,
    Cold,
    Unclocked,
    NoFirmware,
    FirmwareRunning,
    FirmwareError,
    OtherState,
};

inline unsigned ctrlError(uint32_t status) {
    return (status >> 1) & 0x7fu;
}

inline CoreState classifyCore(const Clocks &c, const Core &r) {
    if (!c.ccRead) return branchOnStrict(c.gccAhb) ? CoreState::Unknown : CoreState::Cold;
    if (!gdscOn(c.mvs0cGdsc)) return CoreState::Cold;
    if (!r.controllerRead) return CoreState::Unclocked;
    if (ctrlError(r.ctrlStatus) != 0u) return CoreState::FirmwareError;
    if ((r.ctrlStatus & 1u) != 0u) return CoreState::FirmwareRunning;
    if (!r.ctrlStatus && !r.qtblInfo && !r.qtblAddr && !r.ucAddr) return CoreState::NoFirmware;
    return CoreState::OtherState;
}

inline const char *coreStateName(CoreState s) {
    switch (s) {
    case CoreState::Unknown: return "unknown";
    case CoreState::Cold: return "cold";
    case CoreState::Unclocked: return "unclocked";
    case CoreState::NoFirmware: return "powered-no-firmware";
    case CoreState::FirmwareRunning: return "firmware-running";
    case CoreState::FirmwareError: return "firmware-error";
    case CoreState::OtherState: return "powered-other";
    }
    return "unknown";
}

// ---------------------------------------------------------------------------
// Apps SMMU (0x15000000) read-only SMR/S2CR & Context Bank survey
// ---------------------------------------------------------------------------
struct SmmuBank {
    uint32_t cbar = 0, cba2r = 0;
    uint32_t sctlr = 0, tcr2 = 0, ttbr0lo = 0, ttbr0hi = 0, tcr = 0, mair0 = 0, fsr = 0;
    bool read = false;
};

struct SmmuEntry {
    unsigned group = 0;
    uint32_t smr = 0;
    uint32_t s2cr = 0;
    SmmuBank bank;
};

struct SmmuSurvey {
    uint32_t scr0 = 0, idr0 = 0, idr1 = 0;
    uint32_t groups = 0, banks = 0, pages = 0;
    const char *error = nullptr;
    SmmuEntry found[8];
    unsigned count = 0;
    unsigned more = 0;
    unsigned freeGroups = 0;
    unsigned banksReferenced = 0;
    unsigned freeBanks = 0;
    uint32_t usedBankBits[4] = {0u, 0u, 0u, 0u};
    unsigned loads = 0;

    bool isBankUsed(unsigned bank) const {
        if (bank >= banks || bank >= 128u) return true;
        return ((usedBankBits[bank / 32u] >> (bank % 32u)) & 1u) != 0u;
    }
};

inline bool smrCovers(uint32_t smr, uint16_t sid) {
    const uint32_t mask = (smr >> 16) & 0x7fffu;
    return (((smr ^ sid) & 0x7fffu) & ~mask) == 0u;
}

inline bool coherentWalks(const SmmuSurvey &s) {
    return ((s.idr0 >> 14) & 1u) != 0u;
}

template <class Read>
SmmuSurvey surveySmmu(unsigned detailLevel, Read rd) {
    SmmuSurvey r;
    auto ld = [&](uint32_t off) -> uint32_t {
        ++r.loads;
        return rd(off);
    };
    r.scr0 = ld(0x00u);
    r.idr0 = ld(0x20u);
    r.idr1 = ld(0x24u);
    r.groups = r.idr0 & 0xffu;
    if (r.groups > 128u) r.groups = 128u;
    r.banks = r.idr1 & 0xffu;
    r.pages = 1u << (((r.idr1 >> 28) & 7u) + 1u);
    if ((r.idr1 >> 31) != 0u || !r.groups || !r.banks || r.banks > 128u ||
        r.pages > 128u || static_cast<uint64_t>(r.pages + r.banks) * 4096ull > kSmmuBytes) {
        r.error = "unsupported_smmu_geometry";
        return r;
    }

    for (unsigned i = 0; i < r.groups; ++i) {
        const uint32_t smr = ld(0x800u + 4u * i);
        if ((smr & 0x80000000u) == 0u) {
            ++r.freeGroups;
            continue;
        }
        const uint32_t s2cr = ld(0xc00u + 4u * i);
        const unsigned type = (s2cr >> 16) & 3u;
        const unsigned bank = s2cr & 0xffu;
        if (type == 0u && bank < r.banks) {
            r.usedBankBits[bank / 32u] |= (1u << (bank % 32u));
        }
        bool hit = false;
        for (uint32_t sid = kStreamScanFirst; sid <= kStreamScanLast; ++sid) {
            if (smrCovers(smr, static_cast<uint16_t>(sid))) {
                hit = true;
                break;
            }
        }
        if (!hit) continue;
        if (r.count >= sizeof(r.found) / sizeof(r.found[0])) {
            ++r.more;
            continue;
        }
        SmmuEntry &e = r.found[r.count++];
        e.group = i;
        e.smr = smr;
        e.s2cr = s2cr;
        if (type != 0u || bank >= r.banks) continue;
        e.bank.cbar = ld(0x1000u + 4u * bank);
        e.bank.cba2r = ld(0x1800u + 4u * bank);
        if (detailLevel < 2u) continue;
        const uint32_t cb = (r.pages + bank) * 4096u;
        e.bank.sctlr = ld(cb + 0x00u);
        e.bank.tcr2 = ld(cb + 0x10u);
        e.bank.ttbr0lo = ld(cb + 0x20u);
        e.bank.ttbr0hi = ld(cb + 0x24u);
        e.bank.tcr = ld(cb + 0x30u);
        e.bank.mair0 = ld(cb + 0x38u);
        e.bank.fsr = ld(cb + 0x58u);
        e.bank.read = true;
    }

    for (unsigned b = 0; b < r.banks; ++b) {
        if (r.isBankUsed(b)) {
            ++r.banksReferenced;
        } else {
            ++r.freeBanks;
        }
    }
    return r;
}

inline const char *s2crTypeName(uint32_t s2cr) {
    const unsigned t = (s2cr >> 16) & 3u;
    return t == 0u ? "translate" : t == 1u ? "bypass" : t == 2u ? "fault" : "reserved";
}

inline const char *cbarTypeName(uint32_t cbar) {
    const unsigned t = (cbar >> 16) & 3u;
    return t == 0u ? "s2-only" : t == 1u ? "s1-s2bypass" : t == 2u ? "s1-s2fault" : "s1+s2";
}

inline const SmmuEntry *entryForStream(const SmmuSurvey &s, uint16_t sid) {
    for (unsigned i = 0; i < s.count; ++i) {
        if (smrCovers(s.found[i].smr, sid)) return &s.found[i];
    }
    return nullptr;
}

inline const char *streamStatusWord(const SmmuSurvey &s, uint16_t sid) {
    if (s.error || !s.idr1) return "unread";
    const SmmuEntry *e = entryForStream(s, sid);
    if (!e) return "none";
    const unsigned t = (e->s2cr >> 16) & 3u;
    if (t == 1u) return "bypass";
    if (t != 0u) return "fault";
    if (!e->bank.read) return "bank";
    return (e->bank.sctlr & 1u) ? "bank-on" : "bank-off";
}

} // namespace eldenvideo
