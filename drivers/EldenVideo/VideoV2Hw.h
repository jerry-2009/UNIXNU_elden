// SPDX-License-Identifier: BSD-2-Clause-Patent
// EldenVideo V2: SM8750 Iris VPU 3.5 hardware register definitions, RPMh/SCM/SMMU/HFI Gen2
// protocol constants for TB322FC (Lenovo Y700 Elden).
//
// Cross-checked against TB322FC stock DTS, W13 live hardware survey (10c6175),
// and SM8750 Iris VPU 3.5 reference (PianoVideo/VideoHw.h).
#pragma once

#include <stdint.h>
#include "VideoHw.h"

namespace eldenvideo {
namespace v2 {

// ---------------------------------------------------------------------------
// Error codes & bringup stages
// ---------------------------------------------------------------------------
enum Error : int {
    kOk = 0,
    kErrArgument = -1,
    kErrRpmh = -2,
    kErrGcc = -3,
    kErrGdsc = -4,
    kErrPll = -5,
    kErrRcg = -6,
    kErrDivider = -7,
    kErrBranch = -8,
    kErrSmmu = -9,
    kErrNoMemory = -10,
    kErrFwPin = -11,
    kErrFwImage = -12,
    kErrScm = -13,
    kErrBoot = -14,
    kErrHfi = -15,
    kErrHfiTimeout = -16,
    kErrSysError = -17,
    kErrFault = -18,
    kErrWatchdog = -19,
    kErrOffCheck = -20,
};

inline const char *errorName(int rc) {
    switch (rc) {
    case kOk: return "ok";
    case kErrArgument: return "argument";
    case kErrRpmh: return "rpmh";
    case kErrGcc: return "gcc";
    case kErrGdsc: return "gdsc";
    case kErrPll: return "pll";
    case kErrRcg: return "rcg";
    case kErrDivider: return "divider";
    case kErrBranch: return "branch";
    case kErrSmmu: return "smmu";
    case kErrNoMemory: return "nomem";
    case kErrFwPin: return "fw_pin";
    case kErrFwImage: return "fw_image";
    case kErrScm: return "scm";
    case kErrBoot: return "boot";
    case kErrHfi: return "hfi";
    case kErrHfiTimeout: return "hfi_timeout";
    case kErrSysError: return "sys_error";
    case kErrFault: return "smmu_fault";
    case kErrWatchdog: return "watchdog";
    case kErrOffCheck: return "off_check";
    default: return "unknown";
    }
}

// ---------------------------------------------------------------------------
// GCC & VIDEO_CC (SM8750 Taycan ELU PLL0 + RCG2 + GDSC + branches)
// ---------------------------------------------------------------------------
constexpr uint32_t kCbcrAres = 1u << 2;
constexpr uint32_t kCbcrNocFsmShift = 28u;
constexpr uint32_t kCbcrNocFsmOn = 2u;
constexpr uint32_t kBranchHaltUs = 200u;
constexpr uint32_t kBranchVotedOffUs = 10u;

constexpr uint32_t kPllStatus = 0x0cu;
constexpr uint32_t kPllUserCtl = 0x18u;
constexpr uint32_t kPllUserCtlU = 0x1cu;
constexpr uint32_t kPllConfigCtl = 0x20u;
constexpr uint32_t kPllConfigCtlU = 0x24u;
constexpr uint32_t kPllConfigCtlU1 = 0x28u;
constexpr uint32_t kPllOutctrl = 1u << 0;
constexpr uint32_t kPllResetN = 1u << 2;
constexpr uint32_t kPllPcalNotDone = 1u << 8;
constexpr uint32_t kPllLockDet = 1u << 31;
constexpr uint32_t kPllStandby = 0u;
constexpr uint32_t kPllRun = 1u;
constexpr uint32_t kPllOutMask = 7u;
constexpr uint32_t kPllEnableVoteRun = 1u << 25;
constexpr uint32_t kPllConfigL = 0x25u;          // 19.2 MHz * 37.5 = 720 MHz
constexpr uint32_t kPllConfigAlpha = 0x8000u;
constexpr uint32_t kPllCalL = 0x44u << 16;
constexpr uint32_t kPll0ConfigCtl = 0x19660387u;
constexpr uint32_t kPll0ConfigCtlU = 0x098060a0u;
constexpr uint32_t kPll0ConfigCtlU1 = 0xb416cb20u;
constexpr uint32_t kPll0UserCtlU = 0x2u;
constexpr uint32_t kPllLockUs = 1500u;

constexpr uint32_t kRcgUpdate = 1u << 0;
constexpr uint32_t kRcgRootEn = 1u << 1;
constexpr uint32_t kRcgRootOff = 1u << 31;
constexpr uint32_t kRcgCfgMask = 0x1fu | (7u << 8) | (3u << 12) | (1u << 20);
constexpr uint32_t kMvs0Cfg720 = (1u << 8) | 1u; // PLL0 / 1 = 720 MHz
constexpr uint32_t kRcgCfgXo = 0u;
constexpr uint32_t kRcgUpdateUs = 500u;
constexpr uint32_t kMvs0DivFor240 = 2u;          // 720 / (2+1) = 240 MHz OPP 0

constexpr uint32_t kMemEnable = 1u << 3;
constexpr uint32_t kMemAck = 3u << 10;

constexpr uint32_t kGdscCollapse = 1u << 0;
constexpr uint32_t kGdscHwControl = 1u << 1;
constexpr uint32_t kGdscSwOverride = 1u << 2;
constexpr uint32_t kGdscRetainFf = 1u << 11;
constexpr uint32_t kGdscPwrOn = 1u << 31;
constexpr uint32_t kGdscWaitMask = (0xfu << 20) | (0xfu << 16) | (0xfu << 12);
constexpr uint32_t kGdscWaits = (2u << 20) | (2u << 16) | (6u << 12);
constexpr uint32_t kGdscPowerUpComplete = 1u << 16;
constexpr uint32_t kGdscPowerDownComplete = 1u << 15;
constexpr uint32_t kGdscPollUs = 2000u;

constexpr uint32_t kCcShifterDoneMvs0c = 0x8040u;
constexpr uint32_t kCcShifterDoneMvs0 = 0x8074u;
constexpr uint32_t kCcShifterDoneBits = 0x1fu << 21;
constexpr uint32_t kCcSpare9f24 = 0x9f24u;

// ---------------------------------------------------------------------------
// Iris VPU 3.5 core control & power-down handshake bits
// ---------------------------------------------------------------------------
constexpr uint32_t kVcodecIdle = 1u << 22;
constexpr uint32_t kIdlePollUs = 20000u;
constexpr uint32_t kIdleStepUs = 2000u;
constexpr uint32_t kLpiReq = 1u << 0;
constexpr uint32_t kLpiDone = 1u << 0;
constexpr uint32_t kLpiDeny = 1u << 1;
constexpr uint32_t kLpiActive = 1u << 2;
constexpr uint32_t kLpiPollUs = 2000u;
constexpr uint32_t kLpiStepUs = 200u;
constexpr unsigned kLpiRetries = 1000u;
constexpr uint32_t kLpiRetryUsCodec = 15u;
constexpr uint32_t kLpiRetryUsCtl = 10u;
constexpr uint32_t kBridgeSwReset = 1u << 0;
constexpr uint32_t kBridgeHwResetDisable = 1u << 1;
constexpr uint32_t kX2RpmhMaskAll = 3u;
constexpr uint32_t kCorePowered = 1u << 1;

constexpr uint32_t kCtrlStatusInitDone = 1u << 0;
constexpr uint32_t kCtrlStatusErrorMask = 0xfeu;
constexpr uint32_t kCtrlStatusPcReady = 0x100u;
constexpr uint32_t kCtrlStatusIdle = 1u << 30;
constexpr unsigned kBootPolls = 1000u;
constexpr uint32_t kBootPollUs = 100u;
constexpr uint32_t kH2xEnable = 1u;
constexpr uint32_t kSoftIntH2a = 1u;
constexpr uint32_t kHfiResponseMs = 1000u;

// ---------------------------------------------------------------------------
// RPMh (cmd-db @ 0x81c60000, apps RSC DRV-2 @ 0x16520000)
// ---------------------------------------------------------------------------
constexpr uint64_t kCmdDbBase = 0x81c60000ull;
constexpr uint32_t kCmdDbBytes = 0x20000u;
constexpr uint64_t kRscDrv2Base = 0x16520000ull;
constexpr uint32_t kRscDrv2Bytes = 0x10000u;
constexpr uint32_t kRscTcsBlock = 0xd00u;
constexpr uint32_t kRscTcsStride = 0x2a0u;
constexpr unsigned kRscActiveTcs = 3u;

constexpr uint32_t kVlvlLowSvs = 0x40u;
constexpr uint32_t kVlvlSvs = 0x80u;
constexpr uint32_t kVlvlNomL1 = 0x140u;          // Boot display floor — NEVER vote MMCX below NOM_L1
constexpr uint32_t kMxcNeed = kVlvlSvs;
constexpr uint32_t kMmcxDisplayFloor = kVlvlNomL1;
constexpr uint32_t kBcmMm1On = 0x60000001u;
constexpr uint32_t kBcmMm1Off = 0x40000000u;

// ---------------------------------------------------------------------------
// SCM / PAS 9 / MP_VIDEO_VAR
// ---------------------------------------------------------------------------
constexpr uint32_t kScmPasInitImage = 0x42000201u;
constexpr uint32_t kScmPasMemSetup = 0x42000202u;
constexpr uint32_t kScmPasAuthAndReset = 0x42000205u;
constexpr uint32_t kScmPasShutdown = 0x42000206u;
constexpr uint32_t kScmMpVideoVar = 0x42000c08u;
constexpr uint32_t kScmWaitqResume = 0x42002402u;
constexpr uint32_t kScmWaitqGetWqCtx = 0xc2002403u;

constexpr uint32_t kCpStart = 0x0u;
constexpr uint32_t kCpSize = 0x25800000u;
constexpr uint32_t kCpNonPixelStart = 0x01000000u;
constexpr uint32_t kCpNonPixelSize = 0x24800000u;

// ---------------------------------------------------------------------------
// Apps SMMU Stage-1 & UC Region (IOVA 0x80000000..0x80400000)
// ---------------------------------------------------------------------------
constexpr uint64_t kXnuDramBase = 0x8c0000000ull;
constexpr uint64_t kXnuDramEnd = 0xc00000000ull;
constexpr uint64_t kIovaLimit = 0xe0000000ull;
constexpr uint32_t kIovaBase = 0x80000000u;
constexpr uint32_t kHfiQueueBytes = 1024u * 64u * 16u; // 1 MiB per ring
constexpr uint32_t kQueueTableBytes = 456u;            // 288 + 3 * 56
constexpr uint32_t kQueueAreaBytes = (kQueueTableBytes + 3u * kHfiQueueBytes + 4095u) & ~4095u; // 0x301000
constexpr uint32_t kSfrOffset = kQueueAreaBytes;
constexpr uint32_t kSfrBytes = 4096u;
constexpr uint32_t kSfrCoreArch = 1u;                  // VIDEO_ARCH_LX
constexpr uint32_t kUcBytes = kQueueAreaBytes + kSfrBytes; // 0x302000
constexpr uint32_t kUcRegionAlign = 1u << 20;
constexpr uint32_t kUcRegionBytes = (kUcBytes + kUcRegionAlign - 1u) & ~(kUcRegionAlign - 1u); // 0x400000
static_assert(kUcRegionBytes == 0x400000u, "UC region must be 4 MiB");
static_assert((kIovaBase % kUcRegionAlign) == 0u && kIovaBase + kUcRegionBytes <= kIovaLimit, "UC IOVA window");

// ---------------------------------------------------------------------------
// HFI Gen2 constants (SM8750 Iris VPU 3.5 + UBWC 5.0)
// ---------------------------------------------------------------------------
constexpr uint32_t kHfiHeaderBytes = 32u;
constexpr uint32_t kHfiPacketBytes = 32u;
constexpr uint32_t kHfiCorePacketBytes = 4096u;
constexpr uint32_t kHfiCmdInit = 0x01000001u;
constexpr uint32_t kHfiPropImageVersion = 0x03000001u;
constexpr uint32_t kHfiPropIntraFramePc = 0x03000002u;
constexpr uint32_t kHfiPropUbwcMaxChannels = 0x03000003u;
constexpr uint32_t kHfiPropUbwcMalLength = 0x03000004u;
constexpr uint32_t kHfiPropUbwcHbb = 0x03000005u;
constexpr uint32_t kHfiPropUbwcSwzl1 = 0x03000006u;
constexpr uint32_t kHfiPropUbwcSwzl2 = 0x03000007u;
constexpr uint32_t kHfiPropUbwcSwzl3 = 0x03000008u;
constexpr uint32_t kHfiPropUbwcBankSpreading = 0x03000009u;
constexpr uint32_t kHfiSysErrorBegin = 0x05000000u;
constexpr uint32_t kHfiSysErrorEnd = 0x05ffffffu;

constexpr uint32_t kHfiHostIntr = 1u;
constexpr uint32_t kHfiHostResponse = 2u;
constexpr uint32_t kHfiHostNonDiscardable = 4u;
constexpr uint32_t kHfiHostGetProperty = 8u;
constexpr uint32_t kHfiFwSuccess = 1u;
constexpr uint32_t kHfiFwSystemError = 8u;
constexpr uint32_t kHfiPayloadNone = 0u;
constexpr uint32_t kHfiPayloadU32 = 1u;
constexpr uint32_t kHfiPortNone = 0u;
constexpr uint32_t kHfiArchLx = 1u;
constexpr uint32_t kHfiVersionChars = 128u;
constexpr uint32_t kIfaceqDefaultHeader = 0x0101u;

constexpr uint32_t kUbwcMaxChannels = 8u;
constexpr uint32_t kUbwcMalLength = 32u;
constexpr uint32_t kUbwcHbb = 16u;
constexpr uint32_t kUbwcSwzl1 = 0u;
constexpr uint32_t kUbwcSwzl2 = 1u;
constexpr uint32_t kUbwcSwzl3 = 1u;
constexpr uint32_t kUbwcBankSpreading = 1u;

} // namespace v2
} // namespace eldenvideo
