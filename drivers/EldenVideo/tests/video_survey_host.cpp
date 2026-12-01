// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host unit tests for EldenVideo V1 read-only survey logic.
// Build: g++ -std=c++20 -O2 -Wall -Wextra -Werror -I.. video_survey_host.cpp -o video_survey_host
#include <cassert>
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <map>
#include <vector>

#include "VideoSurvey.h"

using namespace eldenvideo;

namespace {

struct MockBus {
    std::map<uint64_t, uint32_t> regs;
    std::vector<uint64_t> reads;

    uint32_t load(uint64_t pa) {
        // Hard redline: forbidden Iris side-effect registers must NEVER be touched.
        assert(pa != kIrisBase + kForbiddenCpuCsA2hSoftIntClr);
        assert(pa != kIrisBase + kForbiddenCpuIcSoftInt);
        reads.push_back(pa);
        auto it = regs.find(pa);
        return it != regs.end() ? it->second : 0u;
    }

    bool touchedRange(uint64_t base, uint64_t size) const {
        for (uint64_t pa : reads) {
            if (pa >= base && pa < base + size) return true;
        }
        return false;
    }
};

void testWhitelistGuards() {
    assert(!isAllowedIrisReadOffset(kForbiddenCpuCsA2hSoftIntClr));
    assert(!isAllowedIrisReadOffset(kForbiddenCpuIcSoftInt));
    assert(!isAllowedIrisReadOffset(0xdeadbeefu));
    assert(isAllowedIrisReadOffset(kWrapperHwVersion));
    assert(isAllowedIrisReadOffset(kCtrlStatus));
    assert(isAllowedIrisReadOffset(kVcodecIdleStatus));
    assert(isAllowedIrisReadOffset(kVcodecIdleStatus + 12u));
    assert(!isAllowedIrisReadOffset(kVcodecIdleStatus + 16u));
}

void testColdGccAhbOffSkipsVideoCcAndIris() {
    MockBus bus;
    // VIDEO_AHB CLK_OFF=1 (cold)
    bus.regs[kGccVideoAhbPa] = kCbcrOff;
    bus.regs[kGccVideoXoPa] = kCbcrOff;
    bus.regs[kGccVideoAxi0Pa] = kCbcrOff;
    bus.regs[kGccVideoAxi1Pa] = kCbcrOff;

    unsigned loads = 0u;
    const Clocks c = surveyClocks([&](uint64_t pa) { return bus.load(pa); }, true, &loads);
    const Core core = surveyCore(c, [&](uint64_t pa) { return bus.load(pa); }, &loads);

    assert(loads == 4u);
    assert(!c.ccRead);
    assert(!c.controllerGateOpen);
    assert(!c.codecGateOpen);
    assert(!core.controllerRead);
    assert(!core.codecRead);
    assert(!bus.touchedRange(kVideoCcBase, kVideoCcBytes));
    assert(!bus.touchedRange(kIrisBase, kIrisBytes));
    assert(classifyCore(c, core) == CoreState::Cold);
    assert(std::strcmp(c.why, "gcc_video_ahb_off") == 0);
}

void testGccAhbOnButMvs0cGdscCollapsedSkipsIris() {
    MockBus bus;
    bus.regs[kGccVideoAhbPa] = kCbcrEnable; // CLK_ENABLE=1, CLK_OFF=0
    bus.regs[kGccVideoXoPa] = kCbcrEnable;
    bus.regs[kGccVideoAxi0Pa] = kCbcrOff;
    bus.regs[kGccVideoAxi1Pa] = kCbcrOff;
    bus.regs[kVideoCcBase + kCcMvs0cGdsc] = 1u; // collapsed (bit 0 = 1, bit 31 = 0)
    bus.regs[kVideoCcBase + kCcMvs0Gdsc] = 1u;

    unsigned loads = 0u;
    const Clocks c = surveyClocks([&](uint64_t pa) { return bus.load(pa); }, true, &loads);
    const Core core = surveyCore(c, [&](uint64_t pa) { return bus.load(pa); }, &loads);

    assert(c.ccRead);
    assert(!c.controllerGateOpen);
    assert(!core.controllerRead);
    assert(!core.codecRead);
    assert(bus.touchedRange(kVideoCcBase, kVideoCcBytes));
    assert(!bus.touchedRange(kIrisBase, kIrisBytes));
    assert(classifyCore(c, core) == CoreState::Cold);
    assert(std::strcmp(gdscState(c.mvs0cGdsc), "off-sw") == 0);
}

void testMvs0cGdscOnButClocksOffSkipsIris() {
    MockBus bus;
    bus.regs[kGccVideoAhbPa] = kCbcrEnable;
    bus.regs[kGccVideoAxi1Pa] = kCbcrEnable | kCbcrHwcg;
    bus.regs[kVideoCcBase + kCcMvs0cGdsc] = (1u << 31); // PWR_ON=1
    bus.regs[kVideoCcBase + kCcMvs0cClk] = kCbcrOff;    // clock off!
    bus.regs[kVideoCcBase + kCcMvs0cFreerun] = kCbcrEnable;

    unsigned loads = 0u;
    const Clocks c = surveyClocks([&](uint64_t pa) { return bus.load(pa); }, true, &loads);
    const Core core = surveyCore(c, [&](uint64_t pa) { return bus.load(pa); }, &loads);

    assert(c.ccRead);
    assert(!c.controllerGateOpen);
    assert(!core.controllerRead);
    assert(!bus.touchedRange(kIrisBase, kIrisBytes));
    assert(classifyCore(c, core) == CoreState::Unclocked);
}

void testHotControllerColdCodec() {
    MockBus bus;
    bus.regs[kGccVideoAhbPa] = kCbcrEnable;
    bus.regs[kGccVideoAxi1Pa] = kCbcrEnable | kCbcrHwcg | kCbcrOff; // HWCG+ENABLE => on
    bus.regs[kVideoCcBase + kCcPll0Mode] = (1u << 31);
    bus.regs[kVideoCcBase + kCcPll0Opmode] = 1u;
    bus.regs[kVideoCcBase + kCcPll0L] = 0x25u;
    bus.regs[kVideoCcBase + kCcPll0Alpha] = 0x8000u; // 19.2 * 37.5 = 720 MHz
    bus.regs[kVideoCcBase + kCcMvs0RcgCfg] = (1u << 8) | 1u; // PLL0, div 1 => 720 MHz
    bus.regs[kVideoCcBase + kCcMvs0Div] = 2u; // 720 / 3 = 240 MHz (OPP 0)
    bus.regs[kVideoCcBase + kCcMvs0cGdsc] = (1u << 31);
    bus.regs[kVideoCcBase + kCcMvs0cClk] = kCbcrEnable;
    bus.regs[kVideoCcBase + kCcMvs0cFreerun] = kCbcrEnable;
    bus.regs[kVideoCcBase + kCcMvs0Gdsc] = 1u; // codec collapsed

    bus.regs[kIrisBase + kWrapperHwVersion] = 0x30050001u;
    bus.regs[kIrisBase + kCtrlStatus] = 0u;

    unsigned loads = 0u;
    const Clocks c = surveyClocks([&](uint64_t pa) { return bus.load(pa); }, true, &loads);
    const Core core = surveyCore(c, [&](uint64_t pa) { return bus.load(pa); }, &loads);

    assert(c.ccRead && c.controllerGateOpen && !c.codecGateOpen);
    assert(pllRunning(c));
    assert(pllHz(c.pllL, c.pllAlpha) == 720000000ull);
    assert(mvs0Hz(c) == 240000000ull);
    assert(oppIndex(mvs0Hz(c)) == 0);
    assert(core.controllerRead && !core.codecRead);
    assert(core.hwVersion == 0x30050001u);
    assert(classifyCore(c, core) == CoreState::NoFirmware);
    assert(!bus.touchedRange(kIrisBase + kVcodecIdleStatus, 16u));
}

void testHotControllerAndCodecFirmwareRunning() {
    MockBus bus;
    bus.regs[kGccVideoAhbPa] = kCbcrEnable;
    bus.regs[kGccVideoAxi0Pa] = kCbcrEnable | kCbcrHwcg;
    bus.regs[kGccVideoAxi1Pa] = kCbcrEnable | kCbcrHwcg;
    bus.regs[kVideoCcBase + kCcMvs0cGdsc] = (1u << 31);
    bus.regs[kVideoCcBase + kCcMvs0cClk] = kCbcrEnable;
    bus.regs[kVideoCcBase + kCcMvs0cFreerun] = kCbcrEnable;
    bus.regs[kVideoCcBase + kCcMvs0Gdsc] = (1u << 31) | (1u << 1);
    bus.regs[kVideoCcBase + kCcMvs0Clk] = kCbcrEnable | kCbcrHwcg;
    bus.regs[kVideoCcBase + kCcMvs0Freerun] = kCbcrEnable;

    bus.regs[kIrisBase + kCtrlStatus] = 1u; // init done
    for (unsigned p = 0; p < kVppPipes; ++p) {
        bus.regs[kIrisBase + kVcodecIdleStatus + 4u * p] = (1u << 22) | p;
    }

    unsigned loads = 0u;
    const Clocks c = surveyClocks([&](uint64_t pa) { return bus.load(pa); }, true, &loads);
    const Core core = surveyCore(c, [&](uint64_t pa) { return bus.load(pa); }, &loads);

    assert(c.controllerGateOpen && c.codecGateOpen);
    assert(core.controllerRead && core.codecRead);
    assert(classifyCore(c, core) == CoreState::FirmwareRunning);
    assert(std::strcmp(gdscState(c.mvs0Gdsc), "on-hw") == 0);
    for (unsigned p = 0; p < kVppPipes; ++p) {
        assert(core.idle[p] == ((1u << 22) | p));
    }
}

void testSmmuDecodeAndFreeBanks() {
    std::map<uint32_t, uint32_t> smmu;
    // 16 groups, 8 banks, pages = 1 << (3 + 1) = 16, CTTW=1
    smmu[0x00u] = 0x00200001u;
    smmu[0x20u] = (1u << 14) | 16u;
    smmu[0x24u] = (3u << 28) | 8u;

    // Group 0: unrelated stream 0x0800 -> translate CB 1
    smmu[0x800u + 4u * 0u] = 0x80000000u | 0x0800u;
    smmu[0xc00u + 4u * 0u] = (0u << 16) | 1u;

    // Group 3: stream 0x1940 -> translate CB 5 (SCTLR M=1)
    smmu[0x800u + 4u * 3u] = 0x80000000u | 0x1940u;
    smmu[0xc00u + 4u * 3u] = (0u << 16) | 5u;
    smmu[0x1000u + 4u * 5u] = (1u << 16); // S1, S2 bypass
    smmu[0x1800u + 4u * 5u] = 1u;         // VA64
    const uint32_t cb5 = (16u + 5u) * 4096u;
    smmu[cb5 + 0x00u] = 1u;               // SCTLR.M = 1
    smmu[cb5 + 0x20u] = 0x12340000u;
    smmu[cb5 + 0x58u] = 0u;

    // Group 7: stream 0x1947 -> bypass
    smmu[0x800u + 4u * 7u] = 0x80000000u | 0x1947u;
    smmu[0xc00u + 4u * 7u] = (1u << 16);

    const SmmuSurvey s = surveySmmu(2u, [&](uint32_t off) -> uint32_t {
        auto it = smmu.find(off);
        return it != smmu.end() ? it->second : 0u;
    });

    assert(s.error == nullptr);
    assert(coherentWalks(s));
    assert(s.groups == 16u);
    assert(s.freeGroups == 13u);
    assert(s.banks == 8u);
    assert(s.banksReferenced == 2u); // CB 1 and CB 5
    assert(s.freeBanks == 6u);       // CB 0, 2, 3, 4, 6, 7
    assert(!s.isBankUsed(0u));
    assert(s.isBankUsed(1u));
    assert(!s.isBankUsed(2u));
    assert(s.isBankUsed(5u));
    assert(!s.isBankUsed(7u));
    assert(s.count == 2u);
    assert(std::strcmp(streamStatusWord(s, kStreamNs), "bank-on") == 0);
    assert(std::strcmp(streamStatusWord(s, kStreamNsPxl), "bypass") == 0);
    assert(std::strcmp(streamStatusWord(s, 0x1944u), "none") == 0);
    const SmmuEntry *e1940 = entryForStream(s, kStreamNs);
    assert(e1940 && e1940->group == 3u && e1940->bank.read && e1940->bank.ttbr0lo == 0x12340000u);
}

void testSmmuRejectsInvalidGeometry() {
    const SmmuSurvey s = surveySmmu(2u, [](uint32_t off) -> uint32_t {
        if (off == 0x20u) return 16u;
        if (off == 0x24u) return (1u << 31) | 8u; // 64 KiB pages unsupported
        return 0u;
    });
    assert(s.error != nullptr);
    assert(std::strcmp(streamStatusWord(s, kStreamNs), "unread") == 0);
}

} // namespace

int main() {
    testWhitelistGuards();
    testColdGccAhbOffSkipsVideoCcAndIris();
    testGccAhbOnButMvs0cGdscCollapsedSkipsIris();
    testMvs0cGdscOnButClocksOffSkipsIris();
    testHotControllerColdCodec();
    testHotControllerAndCodecFirmwareRunning();
    testSmmuDecodeAndFreeBanks();
    testSmmuRejectsInvalidGeometry();
    std::printf("video_survey_host: ALL 8 TESTS PASS\n");
    return 0;
}
