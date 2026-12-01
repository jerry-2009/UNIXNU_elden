// SPDX-License-Identifier: BSD-2-Clause-Patent
// EldenVideo V1: TB322FC (SM8750 Iris VPU 3.5) verified hardware addresses and
// strictly read-only register whitelist for safe boot-time survey.
//
// Sources:
//   - TB322FC stock DTS (video_region@9c300000, video-codec@aa00000, videocc@aaf0000, apps_smmu@15000000)
//   - SM8750 GCC / VIDEO_CC / Iris VPU 3.5 hardware register maps (cf. PianoVideo/VideoHw.h)
//
// V1 Hard Redline: ZERO firmware writes, ZERO HFI, ZERO PAS 9 power-on,
// ZERO clock/GDSC/SMMU writes, and NEVER read CPU_CS_A2HSOFTINTCLR (+0xa001c)
// or CPU_IC_SOFTINT (+0xa0150).
#pragma once

#include <stdint.h>

namespace eldenvideo {

// ---------------------------------------------------------------------------
// MMIO blocks & TB322FC DTS constants
// ---------------------------------------------------------------------------
constexpr uint64_t kGccBase = 0x00100000ull;
constexpr uint64_t kVideoCcBase = 0x0aaf0000ull;
constexpr uint32_t kVideoCcBytes = 0x10000u;
constexpr uint64_t kIrisBase = 0x0aa00000ull;
constexpr uint32_t kIrisBytes = 0xf0000u;
constexpr uint64_t kSmmuBase = 0x15000000ull;
constexpr uint32_t kSmmuBytes = 0x100000u;

// TB322FC reserved-memory video_region@9c300000 (8 MiB, no-map, outside XNU DRAM window)
constexpr uint64_t kCarveoutBase = 0x9c300000ull;
constexpr uint32_t kCarveoutBytes = 0x800000u;
static_assert(kCarveoutBase == 0x9c300000ull && kCarveoutBytes == 0x800000u,
              "TB322FC video carveout contract mismatch");

// GIC SPI 174 (0xae) level-high = INTID 206; PAS ID 9 (never invoked in V1)
constexpr unsigned kIrisSpi = 174u;
constexpr unsigned kIrisIntid = 206u;
constexpr uint32_t kPasId = 9u;
static_assert(kPasId == 9u && kPasId != 1u && kPasId != 13u && kPasId != 36u,
              "EldenVideo must reference PAS 9 only");

// Apps SMMU non-secure streams (cb-ns = 0x1940, cb-ns-pxl = 0x1947); scan 0x1940..0x194f
constexpr uint16_t kStreamNs = 0x1940u;
constexpr uint16_t kStreamNsPxl = 0x1947u;
constexpr uint16_t kStreamScanFirst = 0x1940u;
constexpr uint16_t kStreamScanLast = 0x194fu;

// ---------------------------------------------------------------------------
// GCC video clock branches (absolute: 0x00132004, 0x00132018, 0x00132028, 0x00132038)
// ---------------------------------------------------------------------------
constexpr uint32_t kGccVideoAhbOff = 0x32004u;
constexpr uint32_t kGccVideoAxi0Off = 0x32018u;
constexpr uint32_t kGccVideoAxi1Off = 0x32028u;
constexpr uint32_t kGccVideoXoOff = 0x32038u;

constexpr uint64_t kGccVideoAhbPa = kGccBase + kGccVideoAhbOff;   // 0x00132004
constexpr uint64_t kGccVideoAxi0Pa = kGccBase + kGccVideoAxi0Off; // 0x00132018
constexpr uint64_t kGccVideoAxi1Pa = kGccBase + kGccVideoAxi1Off; // 0x00132028
constexpr uint64_t kGccVideoXoPa = kGccBase + kGccVideoXoOff;     // 0x00132038

static_assert(kGccVideoAhbPa == 0x00132004ull, "GCC VIDEO_AHB PA mismatch");
static_assert(kGccVideoAxi0Pa == 0x00132018ull, "GCC VIDEO_AXI0 PA mismatch");
static_assert(kGccVideoAxi1Pa == 0x00132028ull, "GCC VIDEO_AXI1 PA mismatch");
static_assert(kGccVideoXoPa == 0x00132038ull, "GCC VIDEO_XO PA mismatch");

// CBCR bits
constexpr uint32_t kCbcrEnable = 1u << 0;
constexpr uint32_t kCbcrHwcg = 1u << 1;
constexpr uint32_t kCbcrOff = 1u << 31;

// ---------------------------------------------------------------------------
// VIDEO_CC (0x0aaf0000) read-only offsets
// ---------------------------------------------------------------------------
constexpr uint32_t kCcPll0Mode = 0x0000u;
constexpr uint32_t kCcPll0Opmode = 0x0004u;
constexpr uint32_t kCcPll0State = 0x0008u;
constexpr uint32_t kCcPll0L = 0x0010u;
constexpr uint32_t kCcPll0Alpha = 0x0014u;
constexpr uint32_t kCcMvs0RcgCmd = 0x8000u;
constexpr uint32_t kCcMvs0RcgCfg = 0x8004u;
constexpr uint32_t kCcAhbRcgCmd = 0x8018u;
constexpr uint32_t kCcAhbRcgCfg = 0x801cu;
constexpr uint32_t kCcMvs0cGdsc = 0x8034u;
constexpr uint32_t kCcMvs0cGdscCfg = 0x8038u;
constexpr uint32_t kCcMvs0cClk = 0x804cu;
constexpr uint32_t kCcMvs0cFreerun = 0x805cu;
constexpr uint32_t kCcMvs0cDiv2 = 0x8060u;
constexpr uint32_t kCcMvs0Gdsc = 0x8068u;
constexpr uint32_t kCcMvs0GdscCfg = 0x806cu;
constexpr uint32_t kCcMvs0Clk = 0x807cu;
constexpr uint32_t kCcMvs0Freerun = 0x808cu;
constexpr uint32_t kCcMvs0FreerunMem = 0x8090u;
constexpr uint32_t kCcMvs0Div = 0x809cu;
constexpr uint32_t kCcAhbClk = 0x80a4u;
constexpr uint32_t kCcXoClk = 0x80d4u;
constexpr uint32_t kCcMvs0Shift = 0x80d8u;
constexpr uint32_t kCcMvs0cShift = 0x80dcu;
constexpr uint32_t kCcSleepClk = 0x80f8u;

constexpr uint64_t kXoHz = 19200000ull;
constexpr uint32_t kOppMHz[7] = {240u, 338u, 420u, 444u, 533u, 570u, 630u};

// ---------------------------------------------------------------------------
// Iris VPU 3.5 core (0x0aa00000) read-only offsets & FORBIDDEN offsets
// ---------------------------------------------------------------------------
constexpr uint32_t kVcodecIdleStatus = 0x00070u; // 4 VPP pipes (+0x70..+0x7c), bit 22 idle
constexpr unsigned kVppPipes = 4u;

// FORBIDDEN registers: write-to-clear / doorbell side-effects — NEVER read or write in V1
constexpr uint32_t kForbiddenCpuCsA2hSoftIntClr = 0xa001cu;
constexpr uint32_t kForbiddenCpuIcSoftInt = 0xa0150u;

constexpr uint32_t kCtrlInit = 0xa0048u;
constexpr uint32_t kCtrlStatus = 0xa004cu;
constexpr uint32_t kQtblInfo = 0xa0050u;
constexpr uint32_t kQtblAddr = 0xa0054u;
constexpr uint32_t kSciaCmdArg3 = 0xa0058u;
constexpr uint32_t kSfrAddr = 0xa005cu;
constexpr uint32_t kUcRegionAddr = 0xa0064u;
constexpr uint32_t kUcRegionSize = 0xa0068u;
constexpr uint32_t kH2xSoftIntEn = 0xa0148u;
constexpr uint32_t kAhbBridgeSyncReset = 0xa0160u;
constexpr uint32_t kX2Rpmh = 0xa0168u;

constexpr uint32_t kWrapperHwVersion = 0xb0000u;
constexpr uint32_t kWrapperIntrStatus = 0xb000cu;
constexpr uint32_t kWrapperIntrMask = 0xb0010u;
constexpr uint32_t kDebugBridgeLpiCtl = 0xb0054u;
constexpr uint32_t kDebugBridgeLpiStatus = 0xb0058u;
constexpr uint32_t kCpuNocLpiCtl = 0xb005cu;
constexpr uint32_t kCpuNocLpiStatus = 0xb0060u;
constexpr uint32_t kWrapperSpare0 = 0xb0078u;
constexpr uint32_t kCorePowerStatus = 0xb0080u;
constexpr uint32_t kCoreClockConfig = 0xb0088u;

constexpr uint32_t kTzCpuStatus = 0xc0010u;
constexpr uint32_t kTzAxiClockConfig = 0xc0014u;
constexpr uint32_t kTzQns4pdxFifoReset = 0xc0018u;

constexpr uint32_t kAonNocLpiCtl = 0xe0000u;
constexpr uint32_t kAonNocLpiStatus = 0xe0004u;
constexpr uint32_t kAonNocCoreSwReset = 0xe0018u;
constexpr uint32_t kAonNocCoreClkCtl = 0xe0020u;
constexpr uint32_t kAonSpare = 0xe0028u;
constexpr uint32_t kAonVideoCtlNocLpiCtl = 0xe002cu;
constexpr uint32_t kAonVideoCtlNocLpiStatus = 0xe0030u;

// Compile-time & runtime read-only whitelist for Iris offsets
constexpr bool isAllowedIrisReadOffset(uint32_t off) {
    if (off == kForbiddenCpuCsA2hSoftIntClr || off == kForbiddenCpuIcSoftInt) {
        return false;
    }
    switch (off) {
    case kVcodecIdleStatus:
    case kVcodecIdleStatus + 4u:
    case kVcodecIdleStatus + 8u:
    case kVcodecIdleStatus + 12u:
    case kCtrlInit:
    case kCtrlStatus:
    case kQtblInfo:
    case kQtblAddr:
    case kSciaCmdArg3:
    case kSfrAddr:
    case kUcRegionAddr:
    case kUcRegionSize:
    case kH2xSoftIntEn:
    case kAhbBridgeSyncReset:
    case kX2Rpmh:
    case kWrapperHwVersion:
    case kWrapperIntrStatus:
    case kWrapperIntrMask:
    case kDebugBridgeLpiCtl:
    case kDebugBridgeLpiStatus:
    case kCpuNocLpiCtl:
    case kCpuNocLpiStatus:
    case kWrapperSpare0:
    case kCorePowerStatus:
    case kCoreClockConfig:
    case kTzCpuStatus:
    case kTzAxiClockConfig:
    case kTzQns4pdxFifoReset:
    case kAonNocLpiCtl:
    case kAonNocLpiStatus:
    case kAonNocCoreSwReset:
    case kAonNocCoreClkCtl:
    case kAonSpare:
    case kAonVideoCtlNocLpiCtl:
    case kAonVideoCtlNocLpiStatus:
        return true;
    default:
        return false;
    }
}

static_assert(!isAllowedIrisReadOffset(kForbiddenCpuCsA2hSoftIntClr),
              "CPU_CS_A2HSOFTINTCLR must never be whitelisted");
static_assert(!isAllowedIrisReadOffset(kForbiddenCpuIcSoftInt),
              "CPU_IC_SOFTINT must never be whitelisted");

} // namespace eldenvideo
