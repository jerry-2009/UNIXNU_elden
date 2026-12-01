// SPDX-License-Identifier: BSD-2-Clause-Patent
// EldenVideo V2: Portable SM8750 Iris VPU 3.5 bringup & graceful teardown engine:
//   - RPMh (cmd-db + Apps RSC DRV-2) with MMCX >= NOM_L1 (0x140) display floor guard
//   - GCC / VIDEO_CC / Taycan ELU PLL0 (720 MHz) / RCG2 / MVS0C + MVS0 GDSC (240 MHz OPP)
//   - Apps SMMU Stage-1 context bank & 0x1940/0x1947 routing (TCR2 SEP=7, MAIR0=0x44)
//   - PAS ID 9 (init_image, mem_setup, 8-byte WC segment load, auth_and_reset, MP_VIDEO_VAR, shutdown)
//   - HFI Gen2 queues, boot words, SYS_INIT (+7 UBWC 5.0 props), IMAGE_VERSION & debug/SFR capture
//   - Clean shutdown sequence strictly prior to ELDEN_UFS_IDLE / REBOOT_FENCE
#pragma once

#include <stddef.h>
#include <stdint.h>
#include "VideoV2Hw.h"
#include "VideoMdt.h"
#include "VideoSurvey.h"

namespace eldenvideo {
namespace v2 {

// ---------------------------------------------------------------------------
// MMIO helper with bounded polling
// ---------------------------------------------------------------------------
template <class Hw>
struct Ops {
    Hw &hw;
    uint32_t writes = 0u;

    uint32_t rd(uint64_t pa) { return hw.rd(pa); }
    void wr(uint64_t pa, uint32_t v) {
        ++writes;
        hw.wr(pa, v);
    }
    void set(uint64_t pa, uint32_t bits) { wr(pa, rd(pa) | bits); }
    void clear(uint64_t pa, uint32_t bits) { wr(pa, rd(pa) & ~bits); }
    void update(uint64_t pa, uint32_t mask, uint32_t val) { wr(pa, (rd(pa) & ~mask) | (val & mask)); }

    template <class Pred>
    bool pollFor(uint64_t pa, Pred pred, uint32_t timeoutUs, uint32_t stepUs, uint32_t *lastOut = nullptr) {
        const uint32_t step = stepUs ? stepUs : 1u;
        const uint32_t tries = (timeoutUs / step) + 1u;
        uint32_t v = 0u;
        for (uint32_t i = 0; i < tries; ++i) {
            v = rd(pa);
            if (pred(v)) {
                if (lastOut) *lastOut = v;
                return true;
            }
            if (i + 1u < tries) hw.delayUs(step);
        }
        if (lastOut) *lastOut = v;
        return false;
    }
    bool poll(uint64_t pa, uint32_t mask, uint32_t want, uint32_t timeoutUs, uint32_t stepUs, uint32_t *lastOut = nullptr) {
        return pollFor(pa, [mask, want](uint32_t v) { return (v & mask) == want; }, timeoutUs, stepUs, lastOut);
    }
};

// ---------------------------------------------------------------------------
// RPMh: cmd-db + Apps RSC DRV-2 ACTIVE TCS
// ---------------------------------------------------------------------------
namespace rpmh {

constexpr uint32_t kMagic = 0x0c0330dbu;
constexpr uint32_t kDataOffset = 144u;
constexpr uint32_t kEntryBytes = 24u;
constexpr unsigned kSlaves = 8u;
constexpr unsigned kSlaveArc = 3u;
constexpr unsigned kSlaveBcm = 5u;
constexpr unsigned kMaxLevels = 16u;

struct Entry {
    uint32_t addr = 0u, slave = 0u, auxOffset = 0u, auxLen = 0u;
};
struct Arc {
    uint32_t addr = 0u;
    uint16_t vlvl[kMaxLevels] = {};
    unsigned count = 0u;
};
struct Resources {
    Arc mxc{}, mmcx{};
    uint32_t mm1 = 0u;
    int error = -1;
};

inline int findEntry(const uint8_t *db, uint32_t bytes, const char *name, unsigned slave, Entry *out) {
    if (!db || bytes < kDataOffset || mdt::le32(db + 4) != kMagic) return -1;
    uint8_t key[8] = {};
    unsigned len = 0u;
    while (len < 8u && name[len]) {
        key[len] = static_cast<uint8_t>(name[len]);
        ++len;
    }
    if (!len || name[len]) return -2;
    unsigned matches = 0u;
    Entry e{};
    for (unsigned s = 0; s < kSlaves; ++s) {
        const uint8_t *h = db + 8u + 16u * s;
        const uint32_t id = mdt::le16(h);
        const uint32_t table = kDataOffset + mdt::le16(h + 2);
        const uint32_t data = kDataOffset + mdt::le16(h + 4);
        const uint32_t count = mdt::le16(h + 6);
        if (!id) break;
        if (table > bytes || count > (bytes - table) / kEntryBytes || data > bytes) return -3;
        for (uint32_t n = 0; n < count; ++n) {
            const uint8_t *p = db + table + kEntryBytes * n;
            bool same = true;
            for (unsigned i = 0; i < 8u && same; ++i) same = (p[i] == key[i]);
            if (!same) continue;
            ++matches;
            e.slave = id;
            e.addr = mdt::le32(p + 16);
            e.auxLen = mdt::le16(p + 20);
            e.auxOffset = data + mdt::le16(p + 22);
        }
    }
    if (matches != 1u || e.slave != slave || (e.addr >> 16) != slave || (e.addr & 3u) ||
        e.auxOffset > bytes || e.auxLen > bytes - e.auxOffset) {
        return -3;
    }
    *out = e;
    return 0;
}

inline int parseArc(const uint8_t *db, uint32_t bytes, const char *name, Arc *a) {
    Entry e{};
    const int rc = findEntry(db, bytes, name, kSlaveArc, &e);
    if (rc) return rc;
    const uint32_t entries = e.auxLen / 2u;
    if (!entries || entries > kMaxLevels) return -3;
    Arc out{};
    out.addr = e.addr;
    for (uint32_t i = 0; i < entries; ++i) out.vlvl[i] = mdt::le16(db + e.auxOffset + 2u * i);
    out.count = 1u;
    while (out.count < entries && out.vlvl[out.count]) ++out.count;
    if (out.count < 2u) return -3;
    *a = out;
    return 0;
}

inline Resources parseResources(const uint8_t *db, uint32_t bytes) {
    Resources r{};
    Entry bcm{};
    if (parseArc(db, bytes, "mxc.lvl", &r.mxc) != 0) { r.error = -1; return r; }
    if (parseArc(db, bytes, "mmcx.lvl", &r.mmcx) != 0) { r.error = -2; return r; }
    if (findEntry(db, bytes, "MM1", kSlaveBcm, &bcm) != 0) { r.error = -3; return r; }
    r.mm1 = bcm.addr;
    if (r.mxc.addr == r.mmcx.addr || r.mm1 == r.mxc.addr || r.mm1 == r.mmcx.addr) {
        r.error = -4;
        return r;
    }
    r.error = 0;
    return r;
}

inline bool arcLevel(const Arc &a, uint32_t vlvl, uint32_t *hlvl) {
    for (uint32_t h = 0; h < a.count; ++h) {
        if (a.vlvl[h] >= vlvl) {
            *hlvl = h;
            return true;
        }
    }
    return false;
}

constexpr uint32_t kRscId = 0x00u, kRscConfig = 0x0cu;
constexpr uint32_t kIrqEnable = kRscTcsBlock, kIrqStatus = kRscTcsBlock + 4u, kIrqClear = kRscTcsBlock + 8u;
constexpr unsigned kDrvId = 2u;
constexpr uint32_t kMsgIdWrite = 0x00010108u, kCmdComplete = 0x00010100u;
constexpr uint32_t kAmcEnable = 1u << 16, kAmcTrigger = 1u << 24;
constexpr unsigned kReadbackTries = 100u, kCompletePolls = 100u;

struct Layout {
    uint32_t wait, control, status, enable, msgid, stride;
};
inline Layout layoutFor(uint32_t id) {
    return ((id >> 16) & 0xffu) == 2u
               ? Layout{0x10u, 0x14u, 0x18u, 0x1cu, 0x30u, 20u}
               : Layout{0x20u, 0x24u, 0x28u, 0x2cu, 0x34u, 24u};
}
struct Cmd {
    uint32_t addr, data;
};
struct State {
    bool stuck[kRscActiveTcs] = {};
    bool railsVoted = false;
    bool mm1Voted = false;
    uint32_t mxcHlvl = 0u;
    uint32_t mmcxHlvl = 0u;
    uint32_t requests = 0u;
    uint32_t lastTcs = 0xffffffffu;
    uint32_t lastPolls = 0u;
};

template <class O>
bool wrChecked(O &ops, uint32_t reg, uint32_t val) {
    ops.wr(kRscDrv2Base + reg, val);
    for (unsigned i = 0; i < kReadbackTries; ++i) {
        if (ops.rd(kRscDrv2Base + reg) == val) return true;
        ops.hw.delayUs(1);
    }
    return false;
}

template <class O>
int send(O &ops, const Cmd *cmds, unsigned n, State &st) {
    if (!n || n > 4u) return kErrArgument;
    if (!ops.hw.drv2Take()) return kErrRpmh;
    const uint32_t id = ops.rd(kRscDrv2Base + kRscId);
    const uint32_t cfg = ops.rd(kRscDrv2Base + kRscConfig);
    const uint32_t major = (id >> 16) & 0xffu;
    const uint32_t ntcs = (cfg >> (6u * kDrvId)) & 0x3fu;
    const uint32_t ncmd = (cfg >> 27) & 0x1fu;
    if ((major != 2u && major != 3u) || ntcs < kRscActiveTcs || ntcs > 16u || ncmd < 3u || ncmd > 16u || n > ncmd) {
        ops.hw.drv2Give();
        return kErrRpmh;
    }
    const Layout l = layoutFor(id);
    unsigned slot = kRscActiveTcs;
    for (unsigned t = 0; t < kRscActiveTcs; ++t) {
        const uint32_t b = kRscTcsBlock + t * kRscTcsStride;
        if (st.stuck[t] || ops.rd(kRscDrv2Base + b + l.control) || ops.rd(kRscDrv2Base + b + l.enable) ||
            ops.rd(kRscDrv2Base + b + l.wait) || (ops.rd(kRscDrv2Base + kIrqStatus) & (1u << t)) ||
            ops.rd(kRscDrv2Base + b + l.status) != 1u) {
            continue;
        }
        slot = t;
        break;
    }
    if (slot == kRscActiveTcs) {
        ops.hw.drv2Give();
        return kErrRpmh;
    }
    st.lastTcs = slot;
    const uint32_t base = kRscTcsBlock + slot * kRscTcsStride;
    const uint32_t bit = 1u << slot;
    const uint32_t all = (1u << n) - 1u;
    const uint32_t irq = ops.rd(kRscDrv2Base + kIrqEnable);
    bool ok = wrChecked(ops, kIrqEnable, irq & ~bit);
    for (unsigned i = 0; ok && i < n; ++i) {
        const uint32_t at = base + l.msgid + i * l.stride;
        ok = wrChecked(ops, at, kMsgIdWrite) && wrChecked(ops, at + 4u, cmds[i].addr) &&
             wrChecked(ops, at + 8u, cmds[i].data);
    }
    ok = ok && wrChecked(ops, base + l.wait, all) && wrChecked(ops, base + l.enable, all) &&
         wrChecked(ops, base + l.control, kAmcEnable);
    int rc = ok ? kOk : kErrRpmh;
    if (ok) {
        ops.wr(kRscDrv2Base + base + l.control, kAmcEnable | kAmcTrigger);
        rc = kErrRpmh;
        for (unsigned p = 0; p < kCompletePolls; ++p) {
            ops.hw.sleepMs(1);
            st.lastPolls = p + 1u;
            bool done = (ops.rd(kRscDrv2Base + base + l.status) == 1u);
            for (unsigned i = 0; i < n; ++i) {
                const uint32_t cs = ops.rd(kRscDrv2Base + base + l.msgid + 12u + i * l.stride);
                done = done && cs != 0xffffffffu && (cs & kCmdComplete) == kCmdComplete;
            }
            if (done) {
                rc = kOk;
                break;
            }
        }
        if (rc != kOk) {
            st.stuck[slot] = true;
            ops.hw.drv2Give();
            return rc;
        }
    }
    if (!wrChecked(ops, base + l.control, kAmcEnable) || !wrChecked(ops, base + l.control, 0u) ||
        !wrChecked(ops, base + l.enable, 0u) || !wrChecked(ops, base + l.wait, 0u)) {
        ops.hw.drv2Give();
        return kErrRpmh;
    }
    ops.wr(kRscDrv2Base + kIrqClear, bit);
    const uint32_t nowIrq = ops.rd(kRscDrv2Base + kIrqEnable);
    if (!wrChecked(ops, kIrqEnable, (nowIrq & ~bit) | (irq & bit))) {
        ops.hw.drv2Give();
        return kErrRpmh;
    }
    ++st.requests;
    ops.hw.drv2Give();
    return rc;
}

template <class O>
int railsUp(O &ops, const Resources &res, State &st) {
    if (res.error) return kErrRpmh;
    uint32_t mxcH = 0u, mmcxH = 0u;
    if (!arcLevel(res.mxc, kMxcNeed, &mxcH) || !arcLevel(res.mmcx, kMmcxDisplayFloor, &mmcxH)) return kErrRpmh;
    const Cmd cmds[2] = {{res.mxc.addr, mxcH}, {res.mmcx.addr, mmcxH}};
    const int rc = send(ops, cmds, 2u, st);
    if (rc == kOk) {
        st.railsVoted = true;
        st.mxcHlvl = mxcH;
        st.mmcxHlvl = mmcxH;
    }
    return rc;
}

template <class O>
int railsDown(O &ops, const Resources &res, State &st) {
    if (!st.railsVoted || res.error) return kOk;
    // Release MXC to 0; keep MMCX at >= NOM_L1 display floor (never lower boot display rail).
    const Cmd cmd = {res.mxc.addr, 0u};
    const int rc = send(ops, &cmd, 1u, st);
    if (rc == kOk) {
        st.railsVoted = false;
        st.mxcHlvl = 0u;
    }
    return rc;
}

template <class O>
int busVote(O &ops, const Resources &res, State &st, bool on) {
    if (res.error) return kErrRpmh;
    if (!on && !st.mm1Voted) return kOk;
    const Cmd cmd = {res.mm1, on ? kBcmMm1On : kBcmMm1Off};
    const int rc = send(ops, &cmd, 1u, st);
    if (rc == kOk) st.mm1Voted = on;
    return rc;
}

} // namespace rpmh

// ---------------------------------------------------------------------------
// Power sequencing (SM8750 Iris VPU 3.5 @ 240 MHz OPP)
// ---------------------------------------------------------------------------
struct PowerState {
    bool ccConfigured = false;
    bool railsUp = false, busOn = false;
    bool ctrlGdsc = false, axi1 = false, pll = false, rcg = false, ctrlFreerun = false, ctrlClk = false;
    bool codecGdsc = false, axi0 = false, codecFreerun = false, codecClk = false, hwMode = false;
    bool on = false;
    uint32_t offWarnings = 0u;
    uint32_t lastValue = 0u;
    const char *failDetail = nullptr;
};

template <class O>
struct PowerCtrl {
    O &ops;
    const rpmh::Resources &res;
    rpmh::State &rpmhSt;
    PowerState &st;

    enum Halt : uint8_t { kHaltSkip, kHalt, kHaltVoted };

    bool ccReadable() const { return st.ccConfigured && st.railsUp; }
    bool controllerReadable() const { return st.ctrlGdsc && st.axi1 && st.ctrlFreerun && st.ctrlClk; }
    bool codecReadable() const { return controllerReadable() && st.codecGdsc && st.axi0 && st.codecFreerun && st.codecClk; }
    bool requestedOn(uint32_t gdscr) { return ccReadable() && !(ops.rd(kVideoCcBase + gdscr) & kGdscCollapse); }

    bool branchEnable(uint64_t pa, Halt halt, bool hwcg, uint32_t *last) {
        ops.set(pa, kCbcrEnable);
        const uint32_t after = ops.rd(pa);
        if (halt == kHaltSkip || (hwcg && (after & kCbcrHwcg))) {
            if (last) *last = after;
            return true;
        }
        return ops.pollFor(
            pa, [](uint32_t v) { return !(v & kCbcrOff) || ((v >> kCbcrNocFsmShift) & 7u) == kCbcrNocFsmOn; },
            kBranchHaltUs, 1u, last);
    }
    void branchDisable(uint64_t pa, Halt halt, bool hwcg) {
        ops.clear(pa, kCbcrEnable);
        if (halt == kHaltSkip || (hwcg && (ops.rd(pa) & kCbcrHwcg))) return;
        if (halt == kHaltVoted) {
            ops.hw.delayUs(kBranchVotedOffUs);
            return;
        }
        if (!ops.poll(pa, kCbcrOff, kCbcrOff, kBranchHaltUs, 1u)) ++st.offWarnings;
    }
    bool gdscEnable(uint32_t off, uint32_t *last) {
        ops.clear(kVideoCcBase + off, kGdscCollapse);
        if (!ops.poll(kVideoCcBase + off + 4u, kGdscPowerUpComplete, kGdscPowerUpComplete, kGdscPollUs, 1u, last)) {
            return false;
        }
        ops.hw.delayUs(1);
        ops.set(kVideoCcBase + off, kGdscRetainFf);
        return true;
    }
    void gdscDisable(uint32_t off) {
        ops.set(kVideoCcBase + off, kGdscCollapse);
        if (!ops.poll(kVideoCcBase + off + 4u, kGdscPowerDownComplete, kGdscPowerDownComplete, kGdscPollUs, 1u)) {
            ++st.offWarnings;
        }
    }
    void pulseReset(uint64_t pa) {
        ops.set(pa, kCbcrAres);
        ops.hw.delayUs(1);
        ops.clear(pa, kCbcrAres);
    }
    bool pllRunning() {
        return (ops.rd(kVideoCcBase + kCcPll0Opmode) & kPllRun) && (ops.rd(kVideoCcBase + kCcPll0Mode) & kPllOutctrl);
    }
    bool pllEnable(uint32_t *last) {
        const uint64_t p = kVideoCcBase + kCcPll0Mode;
        if (ops.rd(p + kPllUserCtl) & kPllEnableVoteRun) {
            return ops.poll(p, kPllLockDet, kPllLockDet, kPllLockUs, 1u, last);
        }
        if (pllRunning()) return true;
        ops.set(p, kPllResetN);
        ops.wr(p + kCcPll0Opmode, kPllRun);
        if (!ops.poll(p, kPllLockDet, kPllLockDet, kPllLockUs, 1u, last)) return false;
        ops.set(p + kPllUserCtl, kPllOutMask);
        ops.set(p, kPllOutctrl);
        return true;
    }
    void pllDisable() {
        const uint64_t p = kVideoCcBase + kCcPll0Mode;
        if (ops.rd(p + kPllUserCtl) & kPllEnableVoteRun) return;
        ops.clear(p, kPllOutctrl);
        ops.clear(p + kPllUserCtl, kPllOutMask);
        ops.wr(p + kCcPll0Opmode, kPllStandby);
    }
    bool rcgSet(uint32_t cfg, uint32_t *last) {
        const uint64_t r = kVideoCcBase + kCcMvs0RcgCmd;
        ops.set(r, kRcgRootEn);
        bool ok = ops.poll(r, kRcgRootOff, 0u, kRcgUpdateUs, 1u, last);
        if (ok) {
            const uint32_t old = ops.rd(r + 4u);
            ops.wr(r + 4u, cfg == kRcgCfgXo ? kRcgCfgXo : ((old & ~kRcgCfgMask) | cfg));
            ops.set(r, kRcgUpdate);
            ok = ops.poll(r, kRcgUpdate, 0u, kRcgUpdateUs, 1u, last);
        }
        ops.clear(r, kRcgRootEn);
        return ok;
    }
    void hardwareMode() {
        ops.set(kVideoCcBase + kCcMvs0Gdsc, kGdscHwControl);
        ops.hw.delayUs(1);
        st.hwMode = true;
    }

    int on() {
        uint32_t last = 0u;
        if (!st.railsUp) {
            if (rpmh::railsUp(ops, res, rpmhSt) != kOk) { st.failDetail = "rpmh_rails"; return kErrRpmh; }
            st.railsUp = true;
        }
        if (!st.busOn) {
            if (rpmh::busVote(ops, res, rpmhSt, true) != kOk) { st.failDetail = "rpmh_mm1"; off(); return kErrRpmh; }
            st.busOn = true;
        }
        const uint64_t gccCrit[2] = {kGccVideoAhbPa, kGccVideoXoPa};
        for (uint64_t pa : gccCrit) {
            const uint32_t v = ops.rd(pa);
            if (branchOn(v) && (v & kCbcrEnable)) continue;
            if (!branchEnable(pa, kHaltSkip, false, &last)) {
                st.lastValue = last; st.failDetail = "gcc_ahb_xo"; off(); return kErrGcc;
            }
        }
        if (!st.ccConfigured) {
            const uint64_t p = kVideoCcBase + kCcPll0Mode;
            if (!pllRunning()) {
                ops.wr(p + kCcPll0L, kPllConfigL | kPllCalL);
                ops.wr(p + kCcPll0Alpha, kPllConfigAlpha);
                ops.wr(p + kPllConfigCtl, kPll0ConfigCtl);
                ops.wr(p + kPllConfigCtlU, kPll0ConfigCtlU);
                ops.wr(p + kPllConfigCtlU1, kPll0ConfigCtlU1);
                ops.wr(p + kPllUserCtlU, kPll0UserCtlU);
                ops.clear(p, kPllOutctrl);
                ops.wr(p + kCcPll0Opmode, kPllStandby);
                ops.set(p, kPllResetN);
            }
            const uint32_t crit[3] = {kCcAhbClk, kCcSleepClk, kCcXoClk};
            for (uint32_t o : crit) ops.set(kVideoCcBase + o, kCbcrEnable);
            ops.set(kVideoCcBase + kCcShifterDoneMvs0, kCcShifterDoneBits);
            ops.set(kVideoCcBase + kCcShifterDoneMvs0c, kCcShifterDoneBits);
            ops.set(kVideoCcBase + kCcSpare9f24, 1u);
            const uint32_t gdscs[2] = {kCcMvs0cGdsc, kCcMvs0Gdsc};
            for (uint32_t g : gdscs) {
                ops.update(kVideoCcBase + g, kGdscHwControl | kGdscSwOverride | kGdscWaitMask, kGdscWaits);
                if (gdscOn(ops.rd(kVideoCcBase + g))) ops.set(kVideoCcBase + g, kGdscRetainFf);
            }
            st.ccConfigured = true;
        }
        if (!st.ctrlGdsc) {
            st.ctrlGdsc = true;
            if (!gdscEnable(kCcMvs0cGdsc, &last)) {
                st.lastValue = last; st.failDetail = "mvs0c_gdsc"; off(); return kErrGdsc;
            }
        }
        if (!st.axi1) {
            branchEnable(kGccVideoAxi1Pa, kHaltSkip, true, &last);
            st.axi1 = true;
        }
        if (!st.pll) {
            st.pll = true;
            const uint64_t p = kVideoCcBase + kCcPll0Mode;
            if (ops.rd(p) & kPllPcalNotDone) {
                if (!pllEnable(&last)) { st.lastValue = last; st.failDetail = "pll0_cal"; off(); return kErrPll; }
                pllDisable();
            }
            if (!pllEnable(&last)) { st.lastValue = last; st.failDetail = "pll0_lock"; off(); return kErrPll; }
            const uint32_t l = ops.rd(p + kCcPll0L) & 0xffffu;
            const uint32_t a = ops.rd(p + kCcPll0Alpha) & 0xffffu;
            if (l != kPllConfigL || a != kPllConfigAlpha) {
                st.lastValue = l; st.failDetail = "pll0_rate"; off(); return kErrPll;
            }
        }
        if (!st.rcg) {
            st.rcg = true;
            if (!rcgSet(kMvs0Cfg720, &last)) { st.lastValue = last; st.failDetail = "mvs0_rcg"; off(); return kErrRcg; }
        }
        const uint32_t div = ops.rd(kVideoCcBase + kCcMvs0Div) & 0xfu;
        if (div != kMvs0DivFor240) {
            st.lastValue = div; st.failDetail = "mvs0_div"; off(); return kErrDivider;
        }
        if (!st.ctrlFreerun) {
            st.ctrlFreerun = true;
            if (!branchEnable(kVideoCcBase + kCcMvs0cFreerun, kHalt, false, &last)) {
                st.lastValue = last; st.failDetail = "mvs0c_freerun"; off(); return kErrBranch;
            }
        }
        if (!st.ctrlClk) {
            st.ctrlClk = true;
            if (!branchEnable(kVideoCcBase + kCcMvs0cClk, kHalt, false, &last)) {
                st.lastValue = last; st.failDetail = "mvs0c_clk"; off(); return kErrBranch;
            }
        }
        if (!st.codecGdsc) {
            st.codecGdsc = true;
            if (!gdscEnable(kCcMvs0Gdsc, &last)) {
                st.lastValue = last; st.failDetail = "mvs0_gdsc"; off(); return kErrGdsc;
            }
        }
        if (!st.axi0) {
            branchEnable(kGccVideoAxi0Pa, kHaltSkip, true, &last);
            st.axi0 = true;
        }
        if (!st.codecFreerun) {
            st.codecFreerun = true;
            ops.clear(kVideoCcBase + kCcMvs0FreerunMem, kMemEnable);
            if (!ops.pollFor(kVideoCcBase + kCcMvs0FreerunMem, [](uint32_t v) { return (v & kMemAck) != 0u; },
                             kBranchHaltUs, 1u, &last)) {
                st.lastValue = last; st.failDetail = "mvs0_mem"; off(); return kErrBranch;
            }
            if (!branchEnable(kVideoCcBase + kCcMvs0Freerun, kHalt, false, &last)) {
                st.lastValue = last; st.failDetail = "mvs0_freerun"; off(); return kErrBranch;
            }
        }
        if (!st.codecClk) {
            st.codecClk = true;
            if (!branchEnable(kVideoCcBase + kCcMvs0Clk, kHaltVoted, true, &last)) {
                st.lastValue = last; st.failDetail = "mvs0_clk"; off(); return kErrBranch;
            }
        }
        ops.wr(kIrisBase + kCoreClockConfig, 0u);
        st.on = true;
        return kOk;
    }

    int off() {
        st.on = false;
        // 1. Codec power-off
        if (codecReadable() && (ops.rd(kIrisBase + kCorePowerStatus) & kCorePowered)) {
            do {
                if (ops.rd(kIrisBase + kCoreClockConfig)) ops.wr(kIrisBase + kCoreClockConfig, 0u);
                bool idle = true;
                for (unsigned i = 0; i < kVppPipes && idle; ++i) {
                    idle = ops.poll(kIrisBase + kVcodecIdleStatus + 4u * i, kVcodecIdle, kVcodecIdle, kIdlePollUs, kIdleStepUs);
                }
                if (!idle) { ++st.offWarnings; break; }
                bool done = false, busy = false;
                for (unsigned n = 0; n < kLpiRetries; ++n) {
                    ops.wr(kIrisBase + kAonNocLpiCtl, kLpiReq);
                    ops.hw.delayUs(kLpiRetryUsCodec);
                    const uint32_t v = ops.rd(kIrisBase + kAonNocLpiStatus);
                    done = (v & kLpiDone) != 0u;
                    busy = (v & (kLpiDeny | kLpiActive)) != 0u;
                    if (done || !busy) break;
                    ops.wr(kIrisBase + kAonNocLpiCtl, 0u);
                    ops.hw.delayUs(kLpiRetryUsCodec);
                }
                if (!done && busy) ++st.offWarnings;
                if (!ops.poll(kIrisBase + kAonNocLpiStatus, kLpiDone, kLpiDone, kLpiPollUs, kLpiStepUs)) {
                    ++st.offWarnings;
                    ops.wr(kIrisBase + kAonNocLpiCtl, 0u);
                    break;
                }
                ops.wr(kIrisBase + kAonNocLpiCtl, 0u);
                ops.wr(kIrisBase + kAhbBridgeSyncReset, kBridgeSwReset | kBridgeHwResetDisable);
                ops.wr(kIrisBase + kAhbBridgeSyncReset, kBridgeHwResetDisable);
                ops.wr(kIrisBase + kAhbBridgeSyncReset, 0u);
            } while (false);
        }
        if (st.hwMode) {
            ops.clear(kVideoCcBase + kCcMvs0Gdsc, kGdscHwControl);
            ops.hw.delayUs(1);
            if (!ops.poll(kVideoCcBase + kCcMvs0Gdsc + 4u, kGdscPowerUpComplete, kGdscPowerUpComplete, kGdscPollUs, 1u)) {
                ++st.offWarnings;
            }
            st.hwMode = false;
        }
        if (st.codecGdsc || requestedOn(kCcMvs0Gdsc)) {
            gdscDisable(kCcMvs0Gdsc);
            st.codecGdsc = false;
        }
        if (st.codecClk) {
            branchDisable(kVideoCcBase + kCcMvs0Clk, kHaltVoted, true);
            st.codecClk = false;
        }
        if (st.codecFreerun) {
            ops.set(kVideoCcBase + kCcMvs0FreerunMem, kMemEnable);
            branchDisable(kVideoCcBase + kCcMvs0Freerun, kHalt, false);
            st.codecFreerun = false;
        }
        if (st.axi0) {
            branchDisable(kGccVideoAxi0Pa, kHaltSkip, true);
            st.axi0 = false;
        }
        // 2. Controller power-off
        if (controllerReadable()) {
            do {
                ops.wr(kIrisBase + kX2Rpmh, kX2RpmhMaskAll);
                ops.wr(kIrisBase + kCpuNocLpiCtl, kLpiReq);
                if (!ops.poll(kIrisBase + kCpuNocLpiStatus, kLpiDone, kLpiDone, kLpiPollUs, kLpiStepUs)) {
                    ++st.offWarnings;
                    ops.wr(kIrisBase + kCpuNocLpiCtl, 0u);
                    break;
                }
                ops.wr(kIrisBase + kCpuNocLpiCtl, 0u);
                bool done = false, busy = false;
                for (unsigned n = 0; n < kLpiRetries; ++n) {
                    ops.wr(kIrisBase + kAonVideoCtlNocLpiCtl, kLpiReq);
                    ops.hw.delayUs(kLpiRetryUsCtl);
                    const uint32_t v = ops.rd(kIrisBase + kAonVideoCtlNocLpiStatus);
                    done = (v & kLpiDone) != 0u;
                    busy = (v & (kLpiDeny | kLpiActive)) != 0u;
                    if (done || !busy) break;
                    ops.wr(kIrisBase + kAonVideoCtlNocLpiCtl, 0u);
                    ops.hw.delayUs(kLpiRetryUsCtl);
                }
                if (!done && busy) ++st.offWarnings;
                if (!ops.poll(kIrisBase + kAonVideoCtlNocLpiStatus, kLpiDone, kLpiDone, kLpiPollUs, kLpiStepUs)) {
                    ++st.offWarnings;
                    ops.wr(kIrisBase + kAonVideoCtlNocLpiCtl, 0u);
                    break;
                }
                ops.wr(kIrisBase + kAonVideoCtlNocLpiCtl, 0u);
                ops.wr(kIrisBase + kDebugBridgeLpiCtl, 0u);
                (void)ops.poll(kIrisBase + kDebugBridgeLpiStatus, ~0u, 0u, kLpiPollUs, kLpiStepUs);
            } while (false);
        }
        if (st.ctrlClk) {
            branchDisable(kVideoCcBase + kCcMvs0cClk, kHalt, false);
            st.ctrlClk = false;
        }
        if (st.ctrlFreerun) {
            branchDisable(kVideoCcBase + kCcMvs0cFreerun, kHalt, false);
            st.ctrlFreerun = false;
        }
        if (st.rcg) {
            if (!rcgSet(kRcgCfgXo, nullptr)) ++st.offWarnings;
            st.rcg = false;
        }
        if (st.pll) {
            pllDisable();
            st.pll = false;
        }
        if (st.axi1) {
            branchDisable(kGccVideoAxi1Pa, kHaltSkip, true);
            st.axi1 = false;
        }
        if (st.ctrlGdsc || requestedOn(kCcMvs0cGdsc)) {
            gdscDisable(kCcMvs0cGdsc);
            st.ctrlGdsc = false;
            pulseReset(kGccVideoAxi0Pa);
            pulseReset(kGccVideoAxi1Pa);
            pulseReset(kVideoCcBase + kCcMvs0cFreerun);
            pulseReset(kVideoCcBase + kCcMvs0Freerun);
        }
        int rc = kOk;
        if (st.ccConfigured && st.railsUp && branchOn(ops.rd(kGccVideoAhbPa))) {
            const uint32_t c = ops.rd(kVideoCcBase + kCcMvs0cGdsc);
            const uint32_t d = ops.rd(kVideoCcBase + kCcMvs0Gdsc);
            if (gdscOn(c) || gdscOn(d)) rc = kErrOffCheck;
        }
        if (st.busOn && rpmh::busVote(ops, res, rpmhSt, false) == kOk) st.busOn = false;
        if (st.railsUp) {
            if (rpmh::railsDown(ops, res, rpmhSt) == kOk) st.railsUp = false;
            else if (rc == kOk) rc = kErrRpmh;
        }
        if (st.busOn && rc == kOk) rc = kErrRpmh;
        return rc;
    }
};

// ---------------------------------------------------------------------------
// Apps SMMU Stage-1 bank & 0x1940/0x1947 stream routing
// ---------------------------------------------------------------------------
namespace vsmmu {

constexpr uint32_t kScr0 = 0x000u, kIdr0 = 0x020u, kIdr1 = 0x024u, kIdr2 = 0x028u;
constexpr uint32_t kTlbiAllNsnh = 0x068u, kTlbGsync = 0x070u, kTlbGstatus = 0x074u;
constexpr uint32_t kScr0ExidEnable = 1u << 3, kIdr0S1ts = 1u << 30, kIdr2Ptfs4k = 1u << 12;
constexpr uint32_t smrOff(unsigned n) { return 0x800u + 4u * n; }
constexpr uint32_t s2crOff(unsigned n) { return 0xc00u + 4u * n; }
constexpr uint32_t cbarOff(unsigned n) { return 0x1000u + 4u * n; }
constexpr uint32_t cba2rOff(unsigned n) { return 0x1800u + 4u * n; }

constexpr uint32_t kSctlr = 0x000u, kResume = 0x008u, kTcr2 = 0x010u;
constexpr uint32_t kTtbr0Lo = 0x020u, kTtbr0Hi = 0x024u, kTtbr1Lo = 0x028u, kTtbr1Hi = 0x02cu;
constexpr uint32_t kTcr = 0x030u, kContextIdr = 0x034u, kMair0 = 0x038u, kMair1 = 0x03cu;
constexpr uint32_t kFsr = 0x058u, kFarLo = 0x060u, kFarHi = 0x064u, kFsynr0 = 0x068u;
constexpr uint32_t kTlbiAll = 0x618u, kTlbSync = 0x7f0u, kTlbStatus = 0x7f4u;

constexpr uint32_t kSctlrM = 1u << 0;
constexpr uint32_t kSctlrVideo = (1u << 0) | (1u << 1) | (1u << 2) | (1u << 5) | (1u << 12);
constexpr uint32_t kSctlrRequired = kSctlrVideo & ~(1u << 12);
constexpr uint32_t kTcr2Fields = 0x0003801fu;
constexpr uint32_t kS2crFault = 2u << 16;
constexpr uint32_t kS2crFields = 0x300ffu;
constexpr uint32_t kCbarStage1 = (1u << 16) | (0xfu << 12) | (3u << 8);
constexpr uint32_t kCba2rVa64 = 1u;
constexpr uint32_t kTcrVideo = 32u | (1u << 23);
constexpr uint32_t kMair0Video = 0x44u;
constexpr uint32_t kFsrFaults = 0xc00001feu, kFsrSs = 1u << 30;
constexpr unsigned kPaBits[6] = {32u, 36u, 40u, 42u, 44u, 48u};
constexpr uint16_t kStreams[2] = {kStreamNs, kStreamNsPxl};
constexpr unsigned kSyncPolls = 100000u;

constexpr unsigned kTablePages = 4u;
constexpr unsigned kArenaL3Pages = 16u;                    // 16 x 2 MiB = 32 MiB session arena
constexpr unsigned kSessionTablePages = kTablePages + kArenaL3Pages; // 20 pages = 80 KiB
constexpr unsigned kWindowPages = kUcRegionBytes / 4096u; // 1024
constexpr unsigned kUcPages = kUcBytes / 4096u;           // 770
constexpr uint64_t kOutMask = 0x0000fffffffff000ull;
constexpr uint64_t kDescTable = 3ull, kDescPage = 3ull, kAf = 1ull << 10, kShOuter = 2ull << 8, kApRw = 1ull << 6;

constexpr uint32_t ttbrHi(uint64_t pa, unsigned asid) {
    return static_cast<uint32_t>(pa >> 32) | ((asid & 0xffu) << 16);
}
constexpr uint32_t tcr2For(unsigned pasize) { return static_cast<uint32_t>(pasize) | (7u << 15); }
constexpr uint64_t tableDesc(uint64_t pa) { return (pa & kOutMask) | kDescTable; }
constexpr uint64_t pageDesc(uint64_t pa) { return (pa & kOutMask) | kAf | kShOuter | kApRw | kDescPage; }

struct Plan {
    uint32_t scr0 = 0u, idr0 = 0u, idr1 = 0u, idr2 = 0u;
    unsigned groups = 0u, banks = 0u, pages = 0u, freeGroups = 0u, pasize = 0u;
    unsigned group[2] = {~0u, ~0u}, bank = ~0u, asid = 0u;
    uint32_t smrFound[2] = {}, s2crFound[2] = {}, sctlrFound = 0u, cbarFound = 0u, cba2rFound = 0u;
    const char *error = nullptr;
    uint32_t cb() const { return (pages + bank) * 4096u; }
};

struct Routed {
    bool bank = false;
    bool group[2] = {};
};

struct Tables {
    uint64_t *cpu = nullptr;
    uint64_t pa = 0u;
    unsigned pageCount = kTablePages;
};

struct Fault {
    uint32_t fsr = 0u, farLo = 0u, farHi = 0u, fsynr0 = 0u;
};

inline bool covers(uint32_t smr, uint16_t sid) {
    const uint32_t mask = (smr >> 16) & 0x7fffu;
    return (((smr ^ sid) & 0x7fffu) & ~mask) == 0u;
}

template <class Read>
Plan planSmmu(Read rd) {
    Plan p{};
    p.scr0 = rd(kScr0);
    p.idr0 = rd(kIdr0);
    p.idr1 = rd(kIdr1);
    p.idr2 = rd(kIdr2);
    if (!(p.idr0 & kIdr0S1ts) || !(p.idr2 & kIdr2Ptfs4k)) {
        p.error = "no_s1_4k";
        return p;
    }
    if (p.scr0 & kScr0ExidEnable) {
        p.error = "exid_enabled";
        return p;
    }
    p.groups = p.idr0 & 0xffu;
    if (p.groups > 128u) p.groups = 128u;
    p.banks = p.idr1 & 0xffu;
    p.pages = 1u << (((p.idr1 >> 28) & 7u) + 1u);
    if ((p.idr1 >> 31) || p.groups < 2u || p.banks < 2u || p.banks > 128u || p.pages > 128u ||
        static_cast<uint64_t>(p.pages + p.banks) * 4096u > kSmmuBytes) {
        p.error = "bad_geometry";
        return p;
    }
    const unsigned oas = (p.idr2 >> 4) & 0xfu;
    p.pasize = oas > 5u ? 5u : oas;
    if ((kXnuDramEnd - 1u) >> kPaBits[p.pasize]) {
        p.error = "oas_too_small";
        return p;
    }
    uint32_t used[4] = {};
    for (unsigned i = 0; i < p.groups; ++i) {
        const uint32_t smr = rd(smrOff(i));
        if (!(smr & 0x80000000u)) {
            ++p.freeGroups;
            continue;
        }
        if (covers(smr, kStreamNs) || covers(smr, kStreamNsPxl)) {
            p.error = "video_stream_already_routed";
            return p;
        }
        const uint32_t s2cr = rd(s2crOff(i));
        if (((s2cr >> 16) & 3u) == 0u && (s2cr & 0xffu) < p.banks) {
            used[(s2cr & 0x7fu) / 32u] |= 1u << ((s2cr & 0x7fu) % 32u);
        }
    }
    unsigned taken = 0u;
    for (unsigned i = p.groups; i-- > 0u && taken < 2u;) {
        if (rd(smrOff(i)) & 0x80000000u) continue;
        p.group[taken++] = i;
    }
    if (taken < 2u) {
        p.error = "no_free_groups";
        return p;
    }
    for (unsigned b = p.banks - 1u; b-- > 0u;) {
        if ((used[b / 32u] >> (b % 32u)) & 1u) continue;
        if (rd((p.pages + b) * 4096u + kSctlr) & kSctlrM) continue;
        p.bank = b;
        break;
    }
    if (p.bank == ~0u) {
        p.error = "no_free_bank";
        return p;
    }
    p.asid = p.bank;
    for (unsigned k = 0; k < 2u; ++k) {
        p.smrFound[k] = rd(smrOff(p.group[k]));
        p.s2crFound[k] = rd(s2crOff(p.group[k]));
    }
    p.sctlrFound = rd(p.cb() + kSctlr);
    p.cbarFound = rd(cbarOff(p.bank));
    p.cba2rFound = rd(cba2rOff(p.bank));
    return p;
}

inline bool buildTables(Tables &t, const uint64_t *pages, unsigned count, uint64_t scratch) {
    if (!t.cpu || t.pageCount < kTablePages || t.pageCount > kSessionTablePages ||
        (t.pa & 0xfffu) || t.pa < kXnuDramBase || t.pa >= kXnuDramEnd ||
        static_cast<uint64_t>(t.pageCount) * 4096u > kXnuDramEnd - t.pa ||
        !pages || count != kUcPages) {
        return false;
    }
    if ((scratch & 0xfffu) || scratch < kXnuDramBase || scratch >= kXnuDramEnd) return false;
    for (unsigned i = 0; i < count; ++i) {
        if ((pages[i] & 0xfffu) || pages[i] < kXnuDramBase || pages[i] >= kXnuDramEnd) return false;
    }
    for (unsigned i = 0; i < t.pageCount * 512u; ++i) t.cpu[i] = 0u;
    uint64_t *l1 = t.cpu;
    uint64_t *l2 = t.cpu + 512u;
    uint64_t *l3 = t.cpu + 1024u;
    l1[kIovaBase >> 30] = tableDesc(t.pa + 4096u);
    const unsigned l2i = (kIovaBase >> 21) & 511u;
    l2[l2i] = tableDesc(t.pa + 2u * 4096u);
    l2[l2i + 1u] = tableDesc(t.pa + 3u * 4096u);
    for (unsigned i = 0; i < kWindowPages; ++i) {
        l3[i] = pageDesc(i < count ? pages[i] : scratch);
    }
    return true;
}

inline uint64_t walk(const Tables &t, uint32_t iova) {
    auto at = [&](uint64_t pa) -> uint64_t {
        if (pa < t.pa || pa >= t.pa + static_cast<uint64_t>(t.pageCount) * 4096u) return 0u;
        return t.cpu[(pa - t.pa) / 8u];
    };
    uint64_t d = at(t.pa + 8u * (iova >> 30));
    if ((d & 3u) != kDescTable) return 0u;
    d = at((d & kOutMask) + 8u * ((iova >> 21) & 511u));
    if ((d & 3u) != kDescTable) return 0u;
    d = at((d & kOutMask) + 8u * ((iova >> 12) & 511u));
    if ((d & 3u) != kDescPage || !(d & kAf)) return 0u;
    return (d & kOutMask) | (iova & 0xfffu);
}

template <class O>
bool tlbSync(O &ops, uint32_t cb) {
    ops.wr(kSmmuBase + cb + kTlbiAll, 0xffffffffu);
    ops.wr(kSmmuBase + cb + kTlbSync, 0xffffffffu);
    return ops.poll(kSmmuBase + cb + kTlbStatus, 1u, 0u, kSyncPolls, 1u);
}

template <class O>
bool globalSync(O &ops) {
    ops.wr(kSmmuBase + kTlbiAllNsnh, 0xffffffffu);
    ops.wr(kSmmuBase + kTlbGsync, 0xffffffffu);
    return ops.poll(kSmmuBase + kTlbGstatus, 1u, 0u, kSyncPolls, 1u);
}

inline bool s2crRestorable(uint32_t v, unsigned banks) {
    const unsigned type = (v >> 16) & 3u;
    return type == 1u || type == 2u || (type == 0u && (v & 0xffu) < banks);
}
inline bool cbarRestorable(uint32_t v, uint32_t idr0) {
    const unsigned type = (v >> 16) & 3u;
    if (type == 1u) return (idr0 & kIdr0S1ts) != 0u;
    if (type == 3u) return (idr0 & (1u << 28)) && (idr0 & kIdr0S1ts) && (idr0 & (1u << 29));
    return (idr0 & (1u << 29)) != 0u;
}

template <class O>
const char *apply(const Plan &p, uint64_t tablePa, O &ops, Routed &done, unsigned tablePages = kTablePages) {
    if (p.error) return p.error;
    if (!tablePa || (tablePa & 0xfffu) || tablePages < kTablePages || tablePages > kSessionTablePages ||
        ((tablePa + static_cast<uint64_t>(tablePages) * 4096u - 1u) >> kPaBits[p.pasize])) {
        return "table_pa_invalid";
    }
    // Check no active S1 bank holds our ASID
    for (unsigned b = 0; b < p.banks; ++b) {
        if (b == p.bank) continue;
        const uint64_t ocb = kSmmuBase + (p.pages + b) * 4096u;
        if (!(ops.rd(ocb + kSctlr) & kSctlrM)) continue;
        const uint32_t cbar = ops.rd(kSmmuBase + cbarOff(b));
        if (((cbar >> 16) & 3u) == 0u) continue;
        const uint32_t t0 = ops.rd(ocb + kTtbr0Hi);
        const uint32_t t1 = ops.rd(ocb + kTtbr1Hi);
        if (((t0 >> 16) & 0xffffu) == p.asid || ((t1 >> 16) & 0xffffu) == p.asid) return "asid_conflict";
    }
    const uint32_t cb = p.cb();
    done.bank = true;
    ops.wr(kSmmuBase + cb + kSctlr, 0u);
    if (ops.rd(kSmmuBase + cb + kSctlr) & kSctlrM) return "sctlr_off_fail";
    ops.wr(kSmmuBase + cba2rOff(p.bank), kCba2rVa64);
    ops.wr(kSmmuBase + cbarOff(p.bank), kCbarStage1);
    ops.wr(kSmmuBase + cb + kTcr2, tcr2For(p.pasize));
    ops.wr(kSmmuBase + cb + kTcr, kTcrVideo);
    ops.wr(kSmmuBase + cb + kTtbr0Lo, static_cast<uint32_t>(tablePa));
    ops.wr(kSmmuBase + cb + kTtbr0Hi, ttbrHi(tablePa, p.asid));
    ops.wr(kSmmuBase + cb + kTtbr1Lo, 0u);
    ops.wr(kSmmuBase + cb + kTtbr1Hi, ttbrHi(0u, p.asid));
    ops.wr(kSmmuBase + cb + kContextIdr, 0u);
    ops.wr(kSmmuBase + cb + kMair0, kMair0Video);
    ops.wr(kSmmuBase + cb + kMair1, 0u);
    const uint32_t fsr = ops.rd(kSmmuBase + cb + kFsr);
    if (fsr & kFsrSs) ops.wr(kSmmuBase + cb + kResume, 1u);
    if (fsr & kFsrFaults) ops.wr(kSmmuBase + cb + kFsr, fsr & kFsrFaults);
    if (!tlbSync(ops, cb)) return "bank_tlbsync_timeout";
    ops.wr(kSmmuBase + cb + kSctlr, kSctlrVideo);
    if ((ops.rd(kSmmuBase + cb + kSctlr) & kSctlrRequired) != kSctlrRequired) return "sctlr_verify_fail";
    if ((ops.rd(kSmmuBase + cb + kTcr2) & kTcr2Fields) != tcr2For(p.pasize)) return "tcr2_verify_fail";
    if (ops.rd(kSmmuBase + cb + kTtbr0Lo) != static_cast<uint32_t>(tablePa)) return "ttbr0_verify_fail";
    for (unsigned k = 0; k < 2u; ++k) {
        const unsigned g = p.group[k];
        done.group[k] = true;
        ops.wr(kSmmuBase + s2crOff(g), p.bank);
        if ((ops.rd(kSmmuBase + s2crOff(g)) & kS2crFields) != p.bank) return "s2cr_verify_fail";
    }
    for (unsigned k = 0; k < 2u; ++k) {
        const unsigned g = p.group[k];
        const uint32_t wantSmr = 0x80000000u | kStreams[k];
        ops.wr(kSmmuBase + smrOff(g), wantSmr);
        if (ops.rd(kSmmuBase + smrOff(g)) != wantSmr) return "smr_verify_fail";
    }
    if (!globalSync(ops)) return "global_tlbsync_timeout";
    return nullptr;
}

template <class O>
bool teardown(const Plan &p, O &ops, Routed &done) {
    if (!done.bank && !done.group[0] && !done.group[1]) return true;
    for (unsigned k = 0; k < 2u; ++k) {
        if (!done.group[k]) continue;
        const uint32_t inv = p.smrFound[k] & ~0x80000000u;
        ops.wr(kSmmuBase + smrOff(p.group[k]), inv);
        if (ops.rd(kSmmuBase + smrOff(p.group[k])) != inv) return false;
    }
    for (unsigned k = 0; k < 2u; ++k) {
        if (!done.group[k]) continue;
        const unsigned g = p.group[k];
        const bool restore = s2crRestorable(p.s2crFound[k], p.banks);
        const uint32_t want = restore ? p.s2crFound[k] : kS2crFault;
        ops.wr(kSmmuBase + s2crOff(g), want);
        const uint32_t got = ops.rd(kSmmuBase + s2crOff(g));
        const bool fallback = !restore && ((got & kS2crFields) == p.bank);
        if (got != want && !fallback) return false;
    }
    if (done.bank) {
        const uint32_t cb = p.cb();
        ops.wr(kSmmuBase + cb + kSctlr, 0u);
        if (ops.rd(kSmmuBase + cb + kSctlr) & kSctlrM) return false;
        if (!tlbSync(ops, cb)) return false;
        const bool restore = cbarRestorable(p.cbarFound, p.idr0) && p.cba2rFound == kCba2rVa64;
        if (restore) {
            ops.wr(kSmmuBase + cbarOff(p.bank), p.cbarFound);
            ops.wr(kSmmuBase + cba2rOff(p.bank), p.cba2rFound);
        }
    }
    if (!globalSync(ops)) return false;
    done.bank = false;
    done.group[0] = false;
    done.group[1] = false;
    return true;
}

template <class O>
Fault readFault(const Plan &p, O &ops) {
    Fault f{};
    if (p.bank == ~0u) return f;
    const uint32_t cb = p.cb();
    f.fsr = ops.rd(kSmmuBase + cb + kFsr);
    f.farLo = ops.rd(kSmmuBase + cb + kFarLo);
    f.farHi = ops.rd(kSmmuBase + cb + kFarHi);
    f.fsynr0 = ops.rd(kSmmuBase + cb + kFsynr0);
    return f;
}

} // namespace vsmmu

// ---------------------------------------------------------------------------
// HFI Gen2 queues, packets & responses
// ---------------------------------------------------------------------------
namespace hfi {

constexpr uint32_t kTblVersion = 0u, kTblSize = 4u, kTblQhdr0Offset = 8u, kTblQhdrSize = 12u;
constexpr uint32_t kTblNumQ = 16u, kTblNumActiveQ = 20u, kTblDeviceAddr = 24u, kTblName = 32u;
constexpr uint32_t kTblQhdr = 288u, kQhdrBytes = 56u, kNumQ = 3u;
static_assert(kTblQhdr + kNumQ * kQhdrBytes == kQueueTableBytes, "queue table 456 B");

constexpr uint32_t kQStatus = 0u, kQStart = 4u, kQType = 8u, kQSize = 12u, kQPktSize = 16u;
constexpr uint32_t kQDrop = 20u, kQRxWm = 24u, kQTxWm = 28u, kQRxReq = 32u, kQTxReq = 36u;
constexpr uint32_t kQRxIrq = 40u, kQTxIrq = 44u, kQRead = 48u, kQWrite = 52u;
enum Queue : unsigned { kCmdq = 0u, kMsgq = 1u, kDbgq = 2u };
constexpr uint32_t qhdr(unsigned q) { return kTblQhdr + kQhdrBytes * q; }
constexpr uint32_t qbase(unsigned q) { return kQueueTableBytes + q * kHfiQueueBytes; }
static_assert(qbase(3u) <= kSfrOffset, "SFR after 3 rings");

struct Mem {
    volatile uint32_t *uc = nullptr;
    uint32_t iova = kIovaBase;
    uint32_t ld(uint32_t off) const { return uc[off / 4u]; }
    void st(uint32_t off, uint32_t v) { uc[off / 4u] = v; }
};

inline void initQueues(Mem &m) {
    m.st(kTblVersion, 0u);
    m.st(kTblSize, kQueueTableBytes);
    m.st(kTblQhdr0Offset, kTblQhdr);
    m.st(kTblQhdrSize, kQhdrBytes);
    m.st(kTblNumQ, kNumQ);
    m.st(kTblNumActiveQ, kNumQ);
    m.st(kTblDeviceAddr, 0u);
    m.st(kTblDeviceAddr + 4u, 0u);
    const char name[] = "iris-hfi-queues";
    for (uint32_t i = 0; i < 256u; i += 4u) {
        uint32_t w = 0u;
        for (uint32_t b = 0; b < 4u; ++b) {
            w |= static_cast<uint32_t>(i + b < sizeof(name) ? static_cast<uint8_t>(name[i + b]) : 0u) << (8u * b);
        }
        m.st(kTblName + i, w);
    }
    for (unsigned q = 0; q < kNumQ; ++q) {
        const uint32_t h = qhdr(q);
        m.st(h + kQStatus, 1u);
        m.st(h + kQStart, m.iova + qbase(q));
        m.st(h + kQType, q | (kIfaceqDefaultHeader << 16));
        m.st(h + kQSize, kHfiQueueBytes / 4u);
        m.st(h + kQPktSize, 0u);
        m.st(h + kQDrop, 0u);
        m.st(h + kQRxWm, 1u);
        m.st(h + kQTxWm, 1u);
        m.st(h + kQRxReq, q == kDbgq ? 0u : 1u);
        m.st(h + kQTxReq, 0u);
        m.st(h + kQRxIrq, 0u);
        m.st(h + kQTxIrq, 0u);
        m.st(h + kQRead, 0u);
        m.st(h + kQWrite, 0u);
    }
    m.st(kSfrOffset, kSfrBytes);
}

template <class Barrier>
int writePacket(Mem &m, unsigned q, const uint32_t *pkt, uint32_t bytes, Barrier barrier) {
    const uint32_t h = qhdr(q);
    const uint32_t writeWords = m.ld(h + kQWrite);
    const uint32_t readWords = m.ld(h + kQRead);
    if ((bytes & 3u) || !bytes || writeWords >= kHfiQueueBytes / 4u || readWords >= kHfiQueueBytes / 4u) return -2;
    const uint32_t w = writeWords * 4u, r = readWords * 4u;
    const uint32_t room = w < r ? (r - w) : (kHfiQueueBytes - (w - r));
    if (room <= bytes) return -1;
    m.st(h + kQTxReq, 0u);
    uint32_t at = w;
    for (uint32_t i = 0; i < bytes / 4u; ++i) {
        m.st(qbase(q) + at, pkt[i]);
        at = (at + 4u) % kHfiQueueBytes;
    }
    barrier();
    m.st(h + kQWrite, at / 4u);
    barrier();
    return 0;
}

template <class Barrier>
int readPacket(Mem &m, unsigned q, uint32_t *out, uint32_t cap, uint32_t *bytes, Barrier barrier) {
    const uint32_t h = qhdr(q);
    const uint32_t writeWords = m.ld(h + kQWrite);
    const uint32_t readWords = m.ld(h + kQRead);
    const uint32_t rxReq = (q == kMsgq) ? 1u : 0u;
    *bytes = 0u;
    if (writeWords >= kHfiQueueBytes / 4u || readWords >= kHfiQueueBytes / 4u) return -3;
    const uint32_t w = writeWords * 4u, r = readWords * 4u;
    if (r == w) {
        m.st(h + kQRxReq, rxReq);
        barrier();
        return 1;
    }
    barrier();
    const uint32_t sz = m.ld(qbase(q) + r);
    if (!sz) return -1;
    const uint32_t avail = w >= r ? (w - r) : (kHfiQueueBytes - r + w);
    int rc = 0;
    uint32_t next = w;
    if (sz <= kHfiCorePacketBytes && sz <= cap && sz <= avail && !(sz & 3u)) {
        uint32_t at = r;
        for (uint32_t i = 0; i < sz / 4u; ++i) {
            out[i] = m.ld(qbase(q) + at);
            at = (at + 4u) % kHfiQueueBytes;
        }
        next = at;
        *bytes = sz;
    } else {
        rc = -2;
    }
    m.st(h + kQRxReq, rxReq);
    m.st(h + kQRead, next / 4u);
    barrier();
    return rc;
}

struct Ids {
    uint32_t header = 0u, packet = 0u;
};
constexpr uint32_t kBufferWords = kHfiCorePacketBytes / 4u;

inline uint32_t beginHeader(uint32_t *buf, uint32_t session, Ids &ids) {
    for (unsigned i = 0; i < 8u; ++i) buf[i] = 0u;
    buf[0] = kHfiHeaderBytes;
    buf[1] = session;
    buf[2] = ids.header++;
    return kHfiHeaderBytes;
}

inline void addPacket(uint32_t *buf, uint32_t type, uint32_t flags, uint32_t payloadInfo,
                      const uint32_t *payload, uint32_t words, Ids &ids, uint32_t port = kHfiPortNone) {
    uint32_t *p = buf + buf[0] / 4u;
    const uint32_t sz = kHfiPacketBytes + 4u * words;
    p[0] = sz;
    p[1] = type;
    p[2] = flags;
    p[3] = payloadInfo;
    p[4] = port;
    p[5] = ids.packet++;
    p[6] = 0u;
    p[7] = 0u;
    for (uint32_t i = 0; i < words; ++i) p[8u + i] = payload[i];
    buf[0] += sz;
    buf[7] += 1u;
}

inline uint32_t buildSysInit(uint32_t *buf, Ids &ids) {
    beginHeader(buf, 0u, ids);
    const uint32_t arch = kHfiArchLx;
    addPacket(buf, kHfiCmdInit, kHfiHostResponse | kHfiHostIntr | kHfiHostNonDiscardable, kHfiPayloadU32, &arch, 1u, ids);
    const struct { uint32_t t, v; } props[7] = {
        {kHfiPropUbwcMaxChannels, kUbwcMaxChannels},
        {kHfiPropUbwcMalLength, kUbwcMalLength},
        {kHfiPropUbwcHbb, kUbwcHbb},
        {kHfiPropUbwcSwzl1, kUbwcSwzl1},
        {kHfiPropUbwcSwzl2, kUbwcSwzl2},
        {kHfiPropUbwcSwzl3, kUbwcSwzl3},
        {kHfiPropUbwcBankSpreading, kUbwcBankSpreading},
    };
    for (const auto &pr : props) addPacket(buf, pr.t, 0u, kHfiPayloadU32, &pr.v, 1u, ids);
    return buf[0];
}

inline uint32_t buildImageVersion(uint32_t *buf, Ids &ids) {
    beginHeader(buf, 0u, ids);
    addPacket(buf, kHfiPropImageVersion, kHfiHostResponse | kHfiHostIntr | kHfiHostGetProperty,
              kHfiPayloadNone, nullptr, 0u, ids);
    return buf[0];
}

inline uint32_t buildIntraFramePc(uint32_t *buf, Ids &ids) {
    beginHeader(buf, 0u, ids);
    const uint32_t on = 1u;
    addPacket(buf, kHfiPropIntraFramePc, 0u, kHfiPayloadU32, &on, 1u, ids);
    return buf[0];
}

struct Reply {
    unsigned headers = 0u, packets = 0u, malformed = 0u;
    bool initDone = false, initFailed = false, version = false, sysError = false;
    uint32_t errorType = 0u, errorFlags = 0u;
    char text[kHfiVersionChars] = {};
};

inline bool validFraming(const uint32_t *buf, uint32_t bytes) {
    if (!buf || bytes < kHfiHeaderBytes + kHfiPacketBytes || bytes > kHfiCorePacketBytes ||
        (bytes & 3u) || buf[0] != bytes) {
        return false;
    }
    const uint32_t count = buf[7];
    if (!count || count > (bytes - kHfiHeaderBytes) / kHfiPacketBytes) return false;
    uint32_t at = kHfiHeaderBytes;
    for (uint32_t i = 0; i < count; ++i) {
        if (bytes - at < kHfiPacketBytes) return false;
        const uint32_t sz = buf[at / 4u];
        if (sz < kHfiPacketBytes || (sz & 3u) || sz > bytes - at) return false;
        at += sz;
    }
    return at == bytes;
}

inline bool parseResponse(const uint32_t *buf, uint32_t bytes, Reply &r) {
    ++r.headers;
    if (!validFraming(buf, bytes)) {
        ++r.malformed;
        return false;
    }
    if (buf[1] != 0u) return true;
    for (uint32_t at = kHfiHeaderBytes; at < bytes;) {
        const uint32_t *p = buf + at / 4u;
        const uint32_t sz = p[0], type = p[1], flags = p[2];
        ++r.packets;
        if ((flags & kHfiFwSystemError) || (type > kHfiSysErrorBegin && type < kHfiSysErrorEnd)) {
            r.sysError = true;
            r.errorType = type;
            r.errorFlags = flags;
            return true;
        }
        if (type == kHfiPropImageVersion) {
            const uint8_t *s = reinterpret_cast<const uint8_t *>(p + 8);
            const uint32_t have = sz - kHfiPacketBytes;
            if (have >= kHfiVersionChars - 1u) {
                for (uint32_t c = 0; c < kHfiVersionChars - 1u; ++c) r.text[c] = s[c] ? static_cast<char>(s[c]) : ' ';
                r.text[kHfiVersionChars - 1u] = '\0';
                uint32_t n = kHfiVersionChars - 1u;
                while (n && r.text[n - 1u] == ' ') --n;
                r.text[n] = '\0';
                r.version = true;
            } else {
                ++r.malformed;
            }
        } else if (type == kHfiCmdInit) {
            if (flags & kHfiFwSuccess) r.initDone = true;
            else r.initFailed = true;
        }
        at += sz;
    }
    return true;
}

inline void sfrText(const Mem &m, char *line, uint32_t cap) {
    uint32_t n = 0u;
    for (uint32_t i = 4u; i < kSfrBytes && n + 1u < cap; ++i) {
        const uint8_t c = static_cast<uint8_t>(m.ld(kSfrOffset + (i & ~3u)) >> (8u * (i & 3u)));
        if (!c) break;
        line[n++] = (c >= 0x20u && c < 0x7fu) ? static_cast<char>(c) : '?';
    }
    if (cap) line[n] = '\0';
}

} // namespace hfi

// ---------------------------------------------------------------------------
// Write-combined 8-byte store helpers for carveout segment loading
// ---------------------------------------------------------------------------
inline void storeOutWc(volatile uint8_t *to, const uint8_t *from, uint64_t n) {
    while (n && (reinterpret_cast<uintptr_t>(to) & 7u)) {
        *to++ = *from++;
        --n;
    }
    for (; n >= 8u; n -= 8u, to += 8, from += 8) {
        uint64_t v = 0u;
        for (unsigned i = 0; i < 8u; ++i) v |= static_cast<uint64_t>(from[i]) << (8u * i);
        *reinterpret_cast<volatile uint64_t *>(to) = v;
    }
    while (n--) *to++ = *from++;
}

inline void zeroOutWc(volatile uint8_t *to, uint64_t n) {
    while (n && (reinterpret_cast<uintptr_t>(to) & 7u)) {
        *to++ = 0u;
        --n;
    }
    for (; n >= 8u; n -= 8u, to += 8) {
        *reinterpret_cast<volatile uint64_t *>(to) = 0u;
    }
    while (n--) *to++ = 0u;
}

// ---------------------------------------------------------------------------
// DMA bundle & V2 bringup / teardown state machine
// ---------------------------------------------------------------------------
struct DmaBundle {
    volatile uint32_t *uc = nullptr;
    uint64_t pages[vsmmu::kUcPages] = {};
    uint64_t scratch = 0u;
    uint64_t *tables = nullptr;
    uint64_t tablesPa = 0u;
    unsigned tablePages = vsmmu::kTablePages;
};

struct ScmCallResult {
    int rc = -1;
    int64_t x0 = 0;
    uint64_t x1 = 0;
    uint32_t calls = 0u;
};

struct Report {
    int rc = kOk;
    const char *failedStage = "none";
    uint32_t mdtPhdrs = 0u, mdtLoadable = 0u;
    uint64_t mdtSpan = 0u, mdtMetaBytes = 0u, mdtStoredBytes = 0u;
    uint32_t smmuBank = ~0u, smmuGrp0 = ~0u, smmuGrp1 = ~0u;
    uint32_t gdscMvs0c = 0u, gdscMvs0 = 0u, pllMode = 0u, hwVer = 0u;
    ScmCallResult pasInit{}, pasMemSetup{}, pasAuth{}, mpVideoVar{}, pasShutdown{};
    uint32_t ctrlStatus = 0u;
    bool hfiBootOk = false, sysInitDone = false, versionOk = false;
    uint32_t hfiHeaders = 0u, hfiPackets = 0u, smmuFsr = 0u, watchdog = 0u;
    uint64_t handshakeUs = 0u;
    char fwVersion[kHfiVersionChars] = {};
    char sfr[128] = {};
    int teardownRc = kOk;
    bool smmuDetached = false, powerOffOk = false, dmaFreed = false;
};

template <class Hw>
class BringupV2 {
public:
    explicit BringupV2(Hw &h) : hw(h), ops{h, 0u}, power{ops, res, rpmhSt, pst} {}

    Hw &hw;
    Ops<Hw> ops;
    rpmh::Resources res{};
    rpmh::State rpmhSt{};
    PowerState pst{};
    PowerCtrl<Ops<Hw>> power;
    vsmmu::Plan plan{};
    vsmmu::Routed routed{};
    vsmmu::Tables tables{};
    DmaBundle dma{};
    hfi::Mem mem{};
    hfi::Ids ids{};
    uint32_t tx[hfi::kBufferWords] = {};
    uint32_t rx[hfi::kBufferWords] = {};
    bool dmaHeld = false;
    bool pasInitDone = false;
    bool pasLoaded = false;
    bool tornDown = false;
    Report rep{};

    bool domainPowerReady() const {
        return pst.on && pst.railsUp && pst.busOn && pst.axi0 && power.codecReadable();
    }

    int run(const uint8_t *fwBytes, uint64_t fwSize) {
        rep = Report{};
        // 1. Parse & validate ELF32 MDT against 0x9c300000..0x9cb00000
        mdt::Image img{};
        if (mdt::parse(fwBytes, fwSize, &img) != mdt::kOk ||
            mdt::validateCarveout(img, kCarveoutBase, kCarveoutBytes) != mdt::kOk) {
            return fail("mdt_validate", kErrFwImage);
        }
        rep.mdtPhdrs = img.count;
        rep.mdtLoadable = img.loadableCount;
        rep.mdtSpan = mdt::spanBytes(img);
        rep.mdtMetaBytes = mdt::metadataSize(img);

        // 2. Parse cmd-db for MXC / MMCX / MM1
        uint32_t dbBytes = 0u;
        const uint8_t *db = hw.cmdDb(&dbBytes);
        res = rpmh::parseResources(db, dbBytes);
        if (res.error != 0) return fail("cmd_db", kErrRpmh);

        // 3. Plan SMMU & prepare UC + page tables
        plan = vsmmu::planSmmu([this](uint32_t off) { return ops.rd(kSmmuBase + off); });
        if (plan.error) return fail("smmu_plan", kErrSmmu);
        rep.smmuBank = plan.bank;
        rep.smmuGrp0 = plan.group[0];
        rep.smmuGrp1 = plan.group[1];

        if (!hw.dmaAlloc(dma)) return fail("dma_alloc", kErrNoMemory);
        dmaHeld = true;
        tables.cpu = dma.tables;
        tables.pa = dma.tablesPa;
        tables.pageCount = dma.tablePages ? dma.tablePages : vsmmu::kTablePages;
        if (!vsmmu::buildTables(tables, dma.pages, vsmmu::kUcPages, dma.scratch)) {
            return failAndTeardown("smmu_tables", kErrSmmu);
        }
        hw.cleanToPoc(tables.cpu, static_cast<uint64_t>(tables.pageCount) * 4096u);
        for (unsigned i = 0; i < vsmmu::kWindowPages; ++i) {
            const uint64_t want = i < vsmmu::kUcPages ? dma.pages[i] : dma.scratch;
            if (vsmmu::walk(tables, kIovaBase + 4096u * i + 0x10u) != want + 0x10u) {
                return failAndTeardown("smmu_walk", kErrSmmu);
            }
        }
        mem.uc = dma.uc;
        mem.iova = kIovaBase;
        hfi::initQueues(mem);
        hw.barrier();

        // 4. Power on (RPMh -> GCC -> VIDEO_CC -> MVS0C -> PLL0/RCG -> MVS0)
        int rc = power.on();
        if (rc != kOk) return failAndTeardown(pst.failDetail ? pst.failDetail : "power_on", rc);
        rep.gdscMvs0c = ops.rd(kVideoCcBase + kCcMvs0cGdsc);
        rep.gdscMvs0 = ops.rd(kVideoCcBase + kCcMvs0Gdsc);
        rep.pllMode = ops.rd(kVideoCcBase + kCcPll0Mode);
        rep.hwVer = ops.rd(kIrisBase + kWrapperHwVersion);

        // 5. Apply Apps SMMU bank & 0x1940/0x1947 routes
        if (const char *why = vsmmu::apply(plan, tables.pa, ops, routed, tables.pageCount)) {
            (void)why;
            return failAndTeardown("smmu_apply", kErrSmmu);
        }

        // 6. PAS ID 9 load + authenticate + MP_VIDEO_VAR
        uint64_t metaPa = 0u;
        uint8_t *metaBuf = hw.fwMetadataAlloc(rep.mdtMetaBytes, &metaPa);
        if (!metaBuf || !metaPa || (metaPa & 0xfffu)) {
            return failAndTeardown("fw_meta_alloc", kErrNoMemory);
        }
        if (mdt::extractMetadata(img, fwBytes, fwSize, metaBuf, rep.mdtMetaBytes) != mdt::kOk) {
            hw.fwMetadataFree();
            return failAndTeardown("fw_meta_extract", kErrFwImage);
        }
        hw.cleanToPoc(metaBuf, rep.mdtMetaBytes);

        rep.pasInit = hw.scmPasInit(metaPa);
        if (rep.pasInit.rc != 0) {
            hw.fwMetadataFree();
            return failAndTeardown("pas_init_image", kErrScm);
        }
        pasInitDone = true;

        uint64_t region = kCarveoutBytes;
        if (img.relocatable) {
            rep.pasMemSetup = hw.scmPasMemSetup(kCarveoutBase, rep.mdtSpan);
            if (rep.pasMemSetup.rc != 0) {
                hw.fwMetadataFree();
                return failAndTeardown("pas_mem_setup", kErrScm);
            }
            region = rep.mdtSpan;
        }

        volatile uint8_t *carve = hw.carveoutMap(kCarveoutBase, region);
        if (!carve) {
            hw.fwMetadataFree();
            return failAndTeardown("carveout_map", kErrNoMemory);
        }
        uint64_t stored = 0u;
        for (unsigned i = 0; i < img.count; ++i) {
            const mdt::Segment &s = img.segments[i];
            uint64_t at = 0u;
            if (!s.load || mdt::place(img, i, kCarveoutBase, region, &at) != mdt::kOk) continue;
            if (s.fileSize) storeOutWc(carve + at, fwBytes + s.fileOffset, s.fileSize);
            if (s.memSize > s.fileSize) zeroOutWc(carve + at + s.fileSize, s.memSize - s.fileSize);
            stored += s.fileSize;
        }
        hw.barrier();
        hw.carveoutUnmap();
        rep.mdtStoredBytes = stored;

        rep.pasAuth = hw.scmPasAuth();
        hw.fwMetadataFree();
        if (rep.pasAuth.rc != 0) {
            return failAndTeardown("pas_auth_and_reset", kErrScm);
        }
        pasLoaded = true;

        rep.mpVideoVar = hw.scmMpVideoVar(kCpStart, kCpSize, kCpNonPixelStart, kCpNonPixelSize);
        if (rep.mpVideoVar.rc != 0) {
            return failAndTeardown("mp_video_var", kErrScm);
        }

        // 7. HFI boot registers & CTRL_STATUS poll
        ops.wr(kIrisBase + kUcRegionAddr, kIovaBase);
        ops.wr(kIrisBase + kUcRegionSize, kUcRegionBytes);
        ops.wr(kIrisBase + kQtblAddr, kIovaBase);
        ops.wr(kIrisBase + kQtblInfo, 1u);
        ops.wr(kIrisBase + kSfrAddr, kIovaBase + kSfrOffset + kSfrCoreArch);
        ops.wr(kIrisBase + kWrapperSpare0, 1u);
        ops.wr(kIrisBase + kCtrlInit, 1u);
        ops.wr(kIrisBase + kSciaCmdArg3, 1u);

        uint32_t ctrlSt = 0u;
        const bool bootAns = ops.pollFor(
            kIrisBase + kCtrlStatus, [](uint32_t s) { return s != 0u; },
            kBootPolls * kBootPollUs, kBootPollUs, &ctrlSt);
        rep.ctrlStatus = ctrlSt;
        if (!bootAns || (ctrlSt & kCtrlStatusErrorMask) || !(ctrlSt & kCtrlStatusInitDone)) {
            captureFaultAndSfr();
            return failAndTeardown("hfi_ctrl_status", kErrBoot);
        }
        rep.hfiBootOk = true;
        ops.wr(kIrisBase + kH2xSoftIntEn, kH2xEnable);
        ops.wr(kIrisBase + kX2Rpmh, 0u);
        power.hardwareMode();

        // 8. HFI Gen2 SYS_INIT + IMAGE_VERSION + INTRA_FRAME_POWER_COLLAPSE
        const uint64_t t0 = hw.nowUs();
        if (sendHfi(hfi::buildSysInit(tx, ids)) != kOk ||
            sendHfi(hfi::buildImageVersion(tx, ids)) != kOk ||
            sendHfi(hfi::buildIntraFramePc(tx, ids)) != kOk) {
            captureFaultAndSfr();
            return failAndTeardown("hfi_send", kErrHfi);
        }
        hfi::Reply r{};
        const int wrc = waitHfi(r, kHfiResponseMs);
        rep.handshakeUs = hw.nowUs() - t0;
        rep.hfiHeaders = r.headers;
        rep.hfiPackets = r.packets;
        rep.sysInitDone = r.initDone;
        rep.versionOk = r.version;
        for (unsigned i = 0; i < kHfiVersionChars; ++i) rep.fwVersion[i] = r.text[i];
        captureFaultAndSfr();
        if (wrc != kOk) return failAndTeardown("hfi_wait", wrc);
        if (rep.smmuFsr != 0u) return failAndTeardown("smmu_fault", kErrFault);
        if (rep.watchdog != 0u) return failAndTeardown("watchdog", kErrWatchdog);
        rep.rc = kOk;
        rep.failedStage = "none";
        return kOk;
    }

    int teardown() {
        if (tornDown) return rep.teardownRc;
        tornDown = true;
        int un = kOk;
        const bool hadPas = pasLoaded || pasInitDone;
        if (hadPas) {
            if (domainPowerReady()) {
                rep.pasShutdown = hw.scmPasShutdown();
                if (rep.pasShutdown.rc == 0) {
                    pasLoaded = false;
                    pasInitDone = false;
                } else {
                    un = kErrScm;
                }
            } else {
                un = kErrScm;
            }
        }
        const bool touchedSmmu = routed.bank || routed.group[0] || routed.group[1];
        bool detached = !touchedSmmu;
        if (un == kOk && touchedSmmu && domainPowerReady()) {
            detached = vsmmu::teardown(plan, ops, routed);
        }
        rep.smmuDetached = detached;
        int offRc = kOk;
        if (un == kOk && detached) {
            offRc = power.off();
            rep.powerOffOk = (offRc == kOk);
            if (offRc == kOk && dmaHeld) {
                hw.dmaFree(dma);
                dmaHeld = false;
                mem.uc = nullptr;
                rep.dmaFreed = true;
            }
        }
        rep.teardownRc = un ? un : (!detached ? kErrSmmu : offRc);
        return rep.teardownRc;
    }

    int sendHfi(uint32_t bytes) {
        if (hfi::writePacket(mem, hfi::kCmdq, tx, bytes, [this] { hw.barrier(); }) != 0) return kErrHfi;
        ops.wr(kIrisBase + kForbiddenCpuIcSoftInt, kSoftIntH2a);
        return kOk;
    }
    void drainDebug() {
        for (unsigned n = 0; n < 32u; ++n) {
            uint32_t dbytes = 0u;
            if (hfi::readPacket(mem, hfi::kDbgq, rx, sizeof(rx), &dbytes, [this] { hw.barrier(); }) == 1) break;
        }
    }

private:
    int fail(const char *stage, int rc) {
        rep.rc = rc;
        rep.failedStage = stage;
        return rc;
    }
    int failAndTeardown(const char *stage, int rc) {
        rep.rc = rc;
        rep.failedStage = stage;
        (void)teardown();
        return rc;
    }
    int waitHfi(hfi::Reply &r, uint32_t timeoutMs) {
        const uint64_t start = hw.nowUs();
        const uint32_t target = mem.ld(hfi::qhdr(hfi::kCmdq) + hfi::kQWrite);
        for (;;) {
            uint32_t bytes = 0u;
            for (unsigned n = 0; n < 64u; ++n) {
                const int rc = hfi::readPacket(mem, hfi::kMsgq, rx, sizeof(rx), &bytes, [this] { hw.barrier(); });
                if (rc == 1) break;
                if (rc == -2) continue;
                if (rc != 0 || !hfi::parseResponse(rx, bytes, r)) return kErrHfi;
            }
            drainDebug();
            if (power.controllerReadable()) {
                const uint32_t irq = ops.rd(kIrisBase + kWrapperIntrStatus);
                if (irq & (1u << 3)) {
                    rep.watchdog = 1u;
                    return kErrWatchdog;
                }
            }
            if (r.sysError) return kErrSysError;
            if (r.initFailed || r.malformed) return kErrHfi;
            const bool consumed = (mem.ld(hfi::qhdr(hfi::kCmdq) + hfi::kQRead) == target);
            if (r.initDone && r.version && consumed) return kOk;
            if (hw.nowUs() - start >= static_cast<uint64_t>(timeoutMs) * 1000u) return kErrHfiTimeout;
            hw.sleepMs(1);
        }
    }
    void captureFaultAndSfr() {
        if (routed.bank) {
            const vsmmu::Fault f = vsmmu::readFault(plan, ops);
            rep.smmuFsr = f.fsr & vsmmu::kFsrFaults;
        }
        if (mem.uc) {
            hw.barrier();
            hfi::sfrText(mem, rep.sfr, sizeof(rep.sfr));
        }
    }
};

} // namespace v2
} // namespace eldenvideo
