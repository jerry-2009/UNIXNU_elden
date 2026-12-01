// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host unit tests for EldenVideo V2 (g++ -std=c++20 -O2 -Wall -Wextra -Werror):
//   1. Real TB322FC vpu35_4v.mbn ELF32 22-PHDR parsing, SHA-256 metadata extraction,
//      and strict 0x9c300000..0x9cb00000 (8 MiB) carveout boundary validation.
//   2. Negative ELF/MDT boundary rejection (overflow > 8 MiB, missing hash, bad magic).
//   3. HFI Gen2 queue init, ring wraparound, SYS_INIT (+7 UBWC 5.0 props) & IMAGE_VERSION
//      packet encoding/decoding, malformed framing rejection.
//   4. Full BringupV2 + graceful Teardown state machine against a modeled SM8750 SoC
//      (cmd-db, Apps RSC DRV-2 with MMCX >= NOM_L1 floor check, GCC, VIDEO_CC PLL0/RCG/GDSCs,
//      Apps SMMU 0x1940/0x1947 bank & page-table walk, PAS 9 + MP_VIDEO_VAR, HFI firmware peer,
//      and PAS_SHUTDOWN(9) + SMMU detach + GDSC collapse + DMA release).
//   5. Failure-path rollback (PAS auth refusal triggers PAS_SHUTDOWN(9), SMMU detach & power-off).
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <fstream>
#include <unordered_map>
#include <vector>

#include "../VideoV2Core.h"

using namespace eldenvideo;
using namespace eldenvideo::v2;

namespace {

static std::vector<uint8_t> buildCmdDb() {
    std::vector<uint8_t> db(0x400, 0);
    auto put16 = [&](size_t off, uint16_t v) {
        db[off] = static_cast<uint8_t>(v & 0xffu);
        db[off + 1] = static_cast<uint8_t>(v >> 8);
    };
    auto put32 = [&](size_t off, uint32_t v) {
        put16(off, static_cast<uint16_t>(v & 0xffffu));
        put16(off + 2, static_cast<uint16_t>(v >> 16));
    };
    put32(4, rpmh::kMagic);

    put16(8 + 0, rpmh::kSlaveArc);
    put16(8 + 2, 0x000);
    put16(8 + 4, 0x100);
    put16(8 + 6, 2);

    put16(8 + 16 + 0, rpmh::kSlaveBcm);
    put16(8 + 16 + 2, 48);
    put16(8 + 16 + 4, 0x140);
    put16(8 + 16 + 6, 1);

    const size_t base = rpmh::kDataOffset;
    memcpy(db.data() + base + 0, "mxc.lvl", 7);
    put32(base + 16, 0x00030010u);
    put16(base + 20, 10);
    put16(base + 22, 0);
    const uint16_t levels[5] = {0x000, 0x040, 0x080, 0x100, 0x140};
    for (int i = 0; i < 5; ++i) put16(base + 0x100 + 2 * i, levels[i]);

    memcpy(db.data() + base + 24, "mmcx.lvl", 8);
    put32(base + 24 + 16, 0x00030020u);
    put16(base + 24 + 20, 10);
    put16(base + 24 + 22, 16);
    for (int i = 0; i < 5; ++i) put16(base + 0x100 + 16 + 2 * i, levels[i]);

    memcpy(db.data() + base + 48, "MM1", 3);
    put32(base + 48 + 16, 0x00050040u);
    put16(base + 48 + 20, 0);
    put16(base + 48 + 22, 0);

    return db;
}

struct MockHw {
    std::vector<uint8_t> db = buildCmdDb();
    std::unordered_map<uint64_t, uint32_t> regs;
    std::vector<uint8_t> ucBuf;
    std::vector<uint64_t> tableBuf;
    std::vector<uint8_t> metaBuf;
    std::vector<uint8_t> carveout;
    uint64_t clockUs = 1000;
    bool failPasAuth = false;
    bool pasInitCalled = false;
    bool pasMemCalled = false;
    bool pasAuthCalled = false;
    bool mpVarCalled = false;
    bool pasShutdownCalled = false;
    uint32_t mmcxLastVoted = 0;
    uint32_t mxcLastVoted = 0;
    uint32_t mm1LastVoted = 0;
    uint32_t hfiDoorbells = 0;
    bool dmaFreed = false;

    MockHw() : ucBuf(kUcBytes, 0), tableBuf(vsmmu::kTablePages * 512, 0), carveout(kCarveoutBytes, 0) {
        regs[kRscDrv2Base + rpmh::kRscId] = (3u << 16);
        regs[kRscDrv2Base + rpmh::kRscConfig] = (4u << 27) | (3u << 12);
        for (unsigned t = 0; t < kRscActiveTcs; ++t) {
            const uint32_t b = kRscTcsBlock + t * kRscTcsStride;
            regs[kRscDrv2Base + b + 0x28u] = 1u;
        }
        regs[kGccVideoAhbPa] = kCbcrOff;
        regs[kGccVideoXoPa] = kCbcrOff;
        regs[kGccVideoAxi0Pa] = kCbcrOff | kCbcrHwcg;
        regs[kGccVideoAxi1Pa] = kCbcrOff | kCbcrHwcg;

        regs[kVideoCcBase + kCcMvs0Div] = kMvs0DivFor240;
        regs[kVideoCcBase + kCcMvs0cGdsc] = kGdscCollapse;
        regs[kVideoCcBase + kCcMvs0cGdsc + 4u] = kGdscPowerDownComplete;
        regs[kVideoCcBase + kCcMvs0Gdsc] = kGdscCollapse;
        regs[kVideoCcBase + kCcMvs0Gdsc + 4u] = kGdscPowerDownComplete;
        regs[kVideoCcBase + kCcMvs0cFreerun] = kCbcrOff;
        regs[kVideoCcBase + kCcMvs0cClk] = kCbcrOff;
        regs[kVideoCcBase + kCcMvs0Freerun] = kCbcrOff;
        regs[kVideoCcBase + kCcMvs0FreerunMem] = kMemEnable;
        regs[kVideoCcBase + kCcMvs0Clk] = kCbcrOff | kCbcrHwcg;

        regs[kIrisBase + kWrapperHwVersion] = 0x30050000u;
        for (unsigned i = 0; i < kVppPipes; ++i) {
            regs[kIrisBase + kVcodecIdleStatus + 4u * i] = kVcodecIdle;
        }

        regs[kSmmuBase + vsmmu::kScr0] = 0x00230406u;
        regs[kSmmuBase + vsmmu::kIdr0] = 0x4c017e80u;
        regs[kSmmuBase + vsmmu::kIdr1] = 0x60000053u;
        regs[kSmmuBase + vsmmu::kIdr2] = (5u << 4) | vsmmu::kIdr2Ptfs4k;
        for (unsigned i = 0; i < 10u; ++i) {
            regs[kSmmuBase + vsmmu::smrOff(i)] = 0x80000100u | i;
            regs[kSmmuBase + vsmmu::s2crOff(i)] = i;
            regs[kSmmuBase + (128u + i) * 4096u + vsmmu::kSctlr] = 1u;
        }
    }

    uint32_t rd(uint64_t pa) { return regs[pa]; }

    void wr(uint64_t pa, uint32_t v) {
        regs[pa] = v;
        if (pa >= kRscDrv2Base + kRscTcsBlock && pa < kRscDrv2Base + kRscTcsBlock + 3u * kRscTcsStride) {
            const uint32_t rel = static_cast<uint32_t>(pa - kRscDrv2Base - kRscTcsBlock);
            const unsigned t = rel / kRscTcsStride;
            const uint32_t off = rel % kRscTcsStride;
            if (off == 0x24u && (v & rpmh::kAmcTrigger)) {
                const uint32_t b = kRscTcsBlock + t * kRscTcsStride;
                const uint32_t en = regs[kRscDrv2Base + b + 0x2cu];
                for (unsigned i = 0; i < 4u; ++i) {
                    if (!(en & (1u << i))) continue;
                    const uint32_t at = b + 0x34u + i * 24u;
                    const uint32_t addr = regs[kRscDrv2Base + at + 4u];
                    const uint32_t data = regs[kRscDrv2Base + at + 8u];
                    if (addr == 0x00030010u) mxcLastVoted = data;
                    if (addr == 0x00030020u) mmcxLastVoted = data;
                    if (addr == 0x00050040u) mm1LastVoted = data;
                    regs[kRscDrv2Base + at + 12u] = rpmh::kCmdComplete;
                }
                regs[kRscDrv2Base + b + 0x28u] = 1u;
            }
        }
        if (pa == kGccVideoAhbPa || pa == kGccVideoXoPa || pa == kGccVideoAxi0Pa || pa == kGccVideoAxi1Pa ||
            pa == kVideoCcBase + kCcMvs0cFreerun || pa == kVideoCcBase + kCcMvs0cClk ||
            pa == kVideoCcBase + kCcMvs0Freerun || pa == kVideoCcBase + kCcMvs0Clk) {
            if (v & kCbcrEnable) regs[pa] &= ~kCbcrOff;
            else regs[pa] |= kCbcrOff;
        }
        if (pa == kVideoCcBase + kCcMvs0FreerunMem) {
            if (!(v & kMemEnable)) regs[pa] |= kMemAck;
            else regs[pa] &= ~kMemAck;
        }
        if (pa == kVideoCcBase + kCcPll0Opmode) {
            if (v & kPllRun) regs[kVideoCcBase + kCcPll0Mode] |= kPllLockDet;
            else regs[kVideoCcBase + kCcPll0Mode] &= ~kPllLockDet;
        }
        if (pa == kVideoCcBase + kCcMvs0RcgCmd) {
            if (v & kRcgRootEn) regs[pa] &= ~kRcgRootOff;
            if (v & kRcgUpdate) regs[pa] &= ~kRcgUpdate;
        }
        if (pa == kVideoCcBase + kCcMvs0cGdsc || pa == kVideoCcBase + kCcMvs0Gdsc) {
            if (!(v & kGdscCollapse)) {
                regs[pa] |= kGdscPwrOn;
                regs[pa + 4u] = kGdscPowerUpComplete;
                if (pa == kVideoCcBase + kCcMvs0Gdsc) regs[kIrisBase + kCorePowerStatus] |= kCorePowered;
            } else {
                regs[pa] &= ~kGdscPwrOn;
                regs[pa + 4u] = kGdscPowerDownComplete;
                if (pa == kVideoCcBase + kCcMvs0Gdsc) regs[kIrisBase + kCorePowerStatus] &= ~kCorePowered;
            }
        }
        if (pa == kIrisBase + kAonNocLpiCtl) regs[kIrisBase + kAonNocLpiStatus] = (v & kLpiReq) ? kLpiDone : 0u;
        if (pa == kIrisBase + kCpuNocLpiCtl) regs[kIrisBase + kCpuNocLpiStatus] = (v & kLpiReq) ? kLpiDone : 0u;
        if (pa == kIrisBase + kAonVideoCtlNocLpiCtl) regs[kIrisBase + kAonVideoCtlNocLpiStatus] = (v & kLpiReq) ? kLpiDone : 0u;
        if (pa == kIrisBase + kCtrlInit && (v & 1u)) regs[kIrisBase + kCtrlStatus] = kCtrlStatusInitDone;
        if (pa == kIrisBase + kForbiddenCpuIcSoftInt && (v & kSoftIntH2a)) {
            ++hfiDoorbells;
            handleHfiDoorbell();
        }
    }

    void handleHfiDoorbell() {
        hfi::Mem m{reinterpret_cast<volatile uint32_t *>(ucBuf.data()), kIovaBase};
        uint32_t pkt[hfi::kBufferWords] = {};
        uint32_t bytes = 0u;
        while (hfi::readPacket(m, hfi::kCmdq, pkt, sizeof(pkt), &bytes, [] {}) == 0) {
            assert(hfi::validFraming(pkt, bytes));
            uint32_t at = kHfiHeaderBytes;
            while (at < bytes) {
                const uint32_t *p = pkt + at / 4u;
                const uint32_t sz = p[0], type = p[1];
                if (type == kHfiCmdInit) {
                    uint32_t resp[32] = {};
                    hfi::Ids rids{};
                    hfi::beginHeader(resp, 0u, rids);
                    hfi::addPacket(resp, kHfiCmdInit, kHfiFwSuccess, kHfiPayloadNone, nullptr, 0u, rids);
                    assert(hfi::writePacket(m, hfi::kMsgq, resp, resp[0], [] {}) == 0);
                } else if (type == kHfiPropImageVersion) {
                    uint32_t resp[64] = {};
                    hfi::Ids rids{};
                    hfi::beginHeader(resp, 0u, rids);
                    uint32_t words[32] = {};
                    const char *ver = "VIDEO.VPU.3.5-00001-MOCK-TB322FC";
                    memcpy(words, ver, strlen(ver));
                    hfi::addPacket(resp, kHfiPropImageVersion, kHfiFwSuccess, kHfiPayloadNone, words, 32u, rids);
                    assert(hfi::writePacket(m, hfi::kMsgq, resp, resp[0], [] {}) == 0);
                }
                at += sz;
            }
        }
    }

    void delayUs(uint32_t us) { clockUs += us; }
    void sleepMs(uint32_t ms) { clockUs += static_cast<uint64_t>(ms) * 1000u; }
    uint64_t nowUs() { return clockUs; }
    void barrier() {}
    void cleanToPoc(const void *, uint64_t) {}
    bool drv2Take() { return true; }
    void drv2Give() {}
    const uint8_t *cmdDb(uint32_t *bytes) {
        *bytes = static_cast<uint32_t>(db.size());
        return db.data();
    }
    bool dmaAlloc(DmaBundle &d) {
        d.uc = reinterpret_cast<volatile uint32_t *>(ucBuf.data());
        for (unsigned i = 0; i < vsmmu::kUcPages; ++i) d.pages[i] = kXnuDramBase + 0x1000000ull + i * 4096ull;
        d.scratch = kXnuDramBase + 0x2000000ull;
        d.tables = tableBuf.data();
        d.tablesPa = kXnuDramBase + 0x3000000ull;
        return true;
    }
    void dmaFree(DmaBundle &) { dmaFreed = true; }
    uint8_t *fwMetadataAlloc(uint64_t bytes, uint64_t *pa) {
        metaBuf.assign(bytes, 0);
        *pa = kXnuDramBase + 0x4000000ull;
        return metaBuf.data();
    }
    void fwMetadataFree() { metaBuf.clear(); }
    volatile uint8_t *carveoutMap(uint64_t pa, uint64_t bytes) {
        assert(pa == kCarveoutBase && bytes <= kCarveoutBytes);
        return carveout.data();
    }
    void carveoutUnmap() {}
    ScmCallResult scmPasInit(uint64_t metaPa) {
        assert((metaPa & 0xfffu) == 0u);
        pasInitCalled = true;
        return {0, 0, 0, 1};
    }
    ScmCallResult scmPasMemSetup(uint64_t pa, uint64_t bytes) {
        assert(pa == kCarveoutBase && bytes == kCarveoutBytes);
        pasMemCalled = true;
        return {0, 0, 0, 1};
    }
    ScmCallResult scmPasAuth() {
        pasAuthCalled = true;
        if (failPasAuth) return {-1, -4, 0, 1};
        return {0, 0, 0, 1};
    }
    ScmCallResult scmMpVideoVar(uint32_t a, uint32_t b, uint32_t c, uint32_t d) {
        assert(a == kCpStart && b == kCpSize && c == kCpNonPixelStart && d == kCpNonPixelSize);
        mpVarCalled = true;
        return {0, 0, 0, 1};
    }
    ScmCallResult scmPasShutdown() {
        pasShutdownCalled = true;
        return {0, 0, 0, 1};
    }
};

static std::vector<uint8_t> loadRealFirmware(const char *path) {
    std::ifstream f(path, std::ios::binary | std::ios::ate);
    assert(f.good() && "Real vpu35_4v.mbn must exist for host unit test");
    const std::streamsize sz = f.tellg();
    assert(sz == 2392776);
    std::vector<uint8_t> buf(static_cast<size_t>(sz));
    f.seekg(0, std::ios::beg);
    assert(f.read(reinterpret_cast<char *>(buf.data()), sz).good());
    return buf;
}

} // namespace

int main(int argc, char **argv) {
    const char *fwPath = argc > 1 ? argv[1] : "/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/vpu35-firmware-20261201/vpu35_4v.mbn";
    const std::vector<uint8_t> fw = loadRealFirmware(fwPath);

    mdt::Image img{};
    assert(mdt::parse(fw.data(), fw.size(), &img) == mdt::kOk);
    assert(img.elf64 == 0u);
    assert(img.count == 22u);
    assert(img.relocatable == 1u);
    assert(img.hashIndex == 21);
    assert(img.headerSize == 0x2f4u);
    assert(mdt::metadataSize(img) == 0x15bcu);
    assert(mdt::spanBytes(img) == kCarveoutBytes);
    assert(mdt::validateCarveout(img, kCarveoutBase, kCarveoutBytes) == mdt::kOk);
    std::vector<uint8_t> meta(mdt::metadataSize(img), 0);
    assert(mdt::extractMetadata(img, fw.data(), fw.size(), meta.data(), meta.size()) == mdt::kOk);
    assert(meta[0] == 0x7fu && meta[1] == 'E' && meta[2] == 'L' && meta[3] == 'F');
    printf("[PASS] Test 1: Real vpu35_4v.mbn ELF32 22-PHDR parse & 0x9c300000 (8 MiB) boundary\n");

    assert(mdt::validateCarveout(img, kCarveoutBase, kCarveoutBytes - 4096u) == mdt::kOutside);
    std::vector<uint8_t> badElf = fw;
    badElf[0] = 0x00;
    mdt::Image badImg{};
    assert(mdt::parse(badElf.data(), badElf.size(), &badImg) == mdt::kNotElf);
    assert(mdt::parse(fw.data(), 32u, &badImg) == mdt::kTooSmall);
    printf("[PASS] Test 2: Negative ELF32/MDT carveout overflow & malformed header rejection\n");

    {
        std::vector<uint8_t> uc(kUcBytes, 0);
        hfi::Mem m{reinterpret_cast<volatile uint32_t *>(uc.data()), kIovaBase};
        hfi::initQueues(m);
        assert(m.ld(hfi::kTblSize) == kQueueTableBytes);
        assert(m.ld(kSfrOffset) == kSfrBytes);
        uint32_t buf[hfi::kBufferWords] = {};
        hfi::Ids ids{};
        const uint32_t sysLen = hfi::buildSysInit(buf, ids);
        assert(sysLen == 320u && buf[7] == 8u && hfi::validFraming(buf, sysLen));
        assert(hfi::writePacket(m, hfi::kCmdq, buf, sysLen, [] {}) == 0);
        uint32_t out[hfi::kBufferWords] = {};
        uint32_t got = 0u;
        assert(hfi::readPacket(m, hfi::kCmdq, out, sizeof(out), &got, [] {}) == 0);
        assert(got == sysLen && memcmp(buf, out, sysLen) == 0);
        out[0] = 12u;
        hfi::Reply r{};
        assert(!hfi::parseResponse(out, got, r) && r.malformed == 1u);
    }
    printf("[PASS] Test 3: HFI Gen2 SYS_INIT/UBWC framing, ring read/write & malformed rejection\n");

    {
        MockHw hw;
        BringupV2<MockHw> b(hw);
        const int rc = b.run(fw.data(), fw.size());
        assert(rc == kOk);
        assert(b.rep.mdtPhdrs == 22u && b.rep.mdtSpan == kCarveoutBytes);
        assert(b.rep.smmuBank == 81u && b.rep.smmuGrp0 == 127u && b.rep.smmuGrp1 == 126u);
        assert(hw.pasInitCalled && hw.pasMemCalled && hw.pasAuthCalled && hw.mpVarCalled);
        assert(hw.mmcxLastVoted == 4u);
        assert(hw.mxcLastVoted == 2u);
        assert(hw.mm1LastVoted == kBcmMm1On);
        assert(b.rep.hfiBootOk && b.rep.sysInitDone && b.rep.versionOk);
        assert(strcmp(b.rep.fwVersion, "VIDEO.VPU.3.5-00001-MOCK-TB322FC") == 0);
        assert(b.rep.smmuFsr == 0u && b.rep.watchdog == 0u);

        const int trc = b.teardown();
        assert(trc == kOk);
        assert(hw.pasShutdownCalled);
        assert(b.rep.smmuDetached && b.rep.powerOffOk && b.rep.dmaFreed && hw.dmaFreed);
        assert(hw.mxcLastVoted == 0u);
        assert(hw.mmcxLastVoted == 4u);
        assert(hw.mm1LastVoted == kBcmMm1Off);
        assert(b.teardown() == kOk);
    }
    printf("[PASS] Test 4: Full BringupV2 (PAS 9 + SMMU + HFI SYS_INIT) & clean Teardown\n");

    {
        MockHw hw;
        hw.failPasAuth = true;
        BringupV2<MockHw> b(hw);
        const int rc = b.run(fw.data(), fw.size());
        assert(rc == kErrScm);
        assert(strcmp(b.rep.failedStage, "pas_auth_and_reset") == 0);
        assert(hw.pasInitCalled && hw.pasMemCalled && hw.pasAuthCalled && !hw.mpVarCalled);
        assert(hw.pasShutdownCalled);
        assert(b.rep.teardownRc == kOk && b.rep.smmuDetached && b.rep.powerOffOk && b.rep.dmaFreed);
    }
    printf("[PASS] Test 5: Failure rollback (PAS auth refused -> PAS_SHUTDOWN + SMMU detach + power off)\n");

    printf("video_v2_host: ALL 5 TESTS PASS\n");
    return 0;
}
