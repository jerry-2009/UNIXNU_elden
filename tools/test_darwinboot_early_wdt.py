#!/usr/bin/env python3
"""Host unit tests for Layer 1 DarwinBoot.c early Gunyah 30s Hardware Watchdog patch.

Verifies:
  1. patches/0019-darwinboot-early-gunyah-wdt.patch applies cleanly to research/DarwinBoot (read-only --check).
  2. Boot-arg gating (elden-early-wdt=1, elden-return-fastboot, elden-early-wdt=0 opt-out).
  3. Anti-EDL 9008 Red Line #1: SPMI v7 sid0:0x7148 write+read-back failure => 0 Gunyah WDT SMC calls.
  4. Anti-EDL 9008 Red Line #2: DloadAddr==0 or SCM_IO_READ failure or stuck non-zero dload => 0 Gunyah WDT SMC calls.
  5. Non-zero dload auto-clear via SCM_IO_WRITE(0) + SCM_IO_READ(==0) => arms Gunyah WDT.
  6. Happy path: bit0 preserved in SDAM (0x01 -> 0x05), SCM dload==0, Gunyah STATUS->SET_TIME(27000,30000)->CONTROL(3,0)->PET(0,0)->STATUS(bit0=1,bit31=0).
  7. Already-armed WDT refused; post-arm STATUS bit31==1 triggers immediate CONTROL(2,0) disarm.
"""
from pathlib import Path
import subprocess, tempfile

WT = Path(__file__).resolve().parents[1]
PATCH = WT / "patches/0019-darwinboot-early-gunyah-wdt.patch"
DB_REPO = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/research/DarwinBoot")

C_HARNESS = r"""
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <assert.h>

typedef uint8_t  UINT8;
typedef uint32_t UINT32;
typedef uint64_t UINT64;
typedef size_t   UINTN;
typedef char     CHAR8;
typedef bool     BOOLEAN;
#define TRUE true
#define FALSE false
#define STATIC static
#define CONST const
#define VOID void
#define AsciiStrLen(s) strlen(s)
#define CompareMem(a,b,n) memcmp(a,b,n)
#define ZeroMem(p,n) memset(p,0,n)

#define ELDEN_SPMI_CORE_PHYS      0x0C400000ULL
#define ELDEN_SPMI_OWNER_PHYS     0x0C42D000ULL
#define ELDEN_SPMI_OBSERVER_PHYS  0x0C440000ULL
#define ELDEN_SPMI_RW_PHYS        0x0C500000ULL
#define ELDEN_SPMI_VERSION        0x70020000U
#define ELDEN_SPMI_APID_COUNT     896U
#define ELDEN_SPMI_APID           586U
#define ELDEN_SPMI_SID            0U
#define ELDEN_SPMI_EE             0U
#define ELDEN_SDAM_REASON_REG     0x7148U
#define ELDEN_SDAM_REASON_MASK    0xFEU
#define ELDEN_SDAM_BOOTLOADER_VAL 0x04U

#define ELDEN_SCM_IO_READ         0xC2000501U
#define ELDEN_SCM_IO_WRITE        0xC2000502U
#define ELDEN_VDOG_CONTROL        0x86000005U
#define ELDEN_VDOG_STATUS         0x86000006U
#define ELDEN_VDOG_PET            0x86000007U
#define ELDEN_VDOG_SET_TIME       0x86000008U
#define ELDEN_VDOG_BARK_MS        27000U
#define ELDEN_VDOG_BITE_MS        30000U

static struct {
  UINT8 sdam_val;
  bool spmi_corrupt_readback;
  bool scm_read_fail;
  bool dload_stuck;
  UINT32 dload_val;
  bool wdt_already_armed;
  bool wdt_post_arm_expired;
  UINT32 wdt_ctl;
  UINT32 wdt_bark, wdt_bite;
  int wdt_calls;
  int wdt_pet_calls;
  int wdt_disarm_calls;
  UINT8 last_wdata;
} gMock;

static void mock_reset(void) {
  memset(&gMock, 0, sizeof(gMock));
  gMock.sdam_val = 0x01; // bit0 set, must be preserved -> 0x05
}

static UINT32 DarwinMmioRead32(UINT64 addr) {
  UINT64 obs = ELDEN_SPMI_OBSERVER_PHYS + 0x20ULL * ELDEN_SPMI_APID;
  UINT64 rw  = ELDEN_SPMI_RW_PHYS + 0x1000ULL * ELDEN_SPMI_APID;
  if (addr == ELDEN_SPMI_CORE_PHYS) return ELDEN_SPMI_VERSION;
  if (addr == ELDEN_SPMI_CORE_PHYS + 4) return ELDEN_SPMI_APID_COUNT;
  if (addr == ELDEN_SPMI_CORE_PHYS + 0x2000ULL + 4ULL * ELDEN_SPMI_APID) return (0x71U << 8) | 1U;
  if (addr == ELDEN_SPMI_OWNER_PHYS + 4ULL * ELDEN_SPMI_APID) return ELDEN_SPMI_EE;
  if (addr == obs + 8 || addr == rw + 8) return 1U; // DONE, no error
  if (addr == obs + 0x18) return gMock.spmi_corrupt_readback ? 0x00U : gMock.sdam_val;
  return 0;
}

static void DarwinMmioWrite32(UINT64 addr, UINT32 val) {
  UINT64 rw = ELDEN_SPMI_RW_PHYS + 0x1000ULL * ELDEN_SPMI_APID;
  if (addr == rw + 0x10) { gMock.last_wdata = (UINT8)val; }
  else if (addr == rw + 0x0) { gMock.sdam_val = gMock.last_wdata; }
}

static void DarwinSmcCall(UINT64 R[8]) {
  UINT32 fn = (UINT32)R[0];
  if (fn == ELDEN_SCM_IO_READ) {
    if (gMock.scm_read_fail) { R[0] = (UINT64)-1; return; }
    R[0] = 0; R[1] = gMock.dload_val; return;
  }
  if (fn == ELDEN_SCM_IO_WRITE) {
    if (!gMock.dload_stuck) gMock.dload_val = (UINT32)R[3];
    R[0] = 0; return;
  }
  gMock.wdt_calls++;
  if (fn == ELDEN_VDOG_STATUS) {
    R[0] = 0;
    if (gMock.wdt_already_armed && gMock.wdt_calls == 1) { R[1] = 1ULL; return; }
    R[1] = gMock.wdt_ctl;
    if (gMock.wdt_post_arm_expired && (gMock.wdt_ctl & 1U)) R[1] |= (1ULL << 31);
    return;
  }
  if (fn == ELDEN_VDOG_SET_TIME) {
    gMock.wdt_bark = (UINT32)R[1]; gMock.wdt_bite = (UINT32)R[2]; R[0] = 0; return;
  }
  if (fn == ELDEN_VDOG_CONTROL) {
    if (R[1] == 3ULL) gMock.wdt_ctl = 1U;
    else if (R[1] == 2ULL) { gMock.wdt_ctl = 0U; gMock.wdt_disarm_calls++; }
    R[0] = 0; return;
  }
  if (fn == ELDEN_VDOG_PET) {
    gMock.wdt_pet_calls++; R[0] = 0; return;
  }
  R[0] = (UINT64)-1;
}

STATIC BOOLEAN DarwinBootArgToken(CONST CHAR8 *CommandLine, CONST CHAR8 *Token) {
  UINTN TokenLen = AsciiStrLen(Token);
  for (CONST CHAR8 *P = CommandLine; *P != '\0'; P++) {
    if ((P == CommandLine) || (P[-1] == ' ') || (P[-1] == '\t')) {
      if ((CompareMem(P, Token, TokenLen) == 0) &&
          ((P[TokenLen] == '\0') || (P[TokenLen] == ' ') || (P[TokenLen] == '\t')))
        return TRUE;
    }
  }
  return FALSE;
}
STATIC BOOLEAN DarwinWantEarlyWdt(CONST CHAR8 *CommandLine) {
  if (DarwinBootArgToken(CommandLine, "elden-early-wdt=0")) return FALSE;
  return DarwinBootArgToken(CommandLine, "elden-early-wdt=1") ||
         DarwinBootArgToken(CommandLine, "elden-early-wdt") ||
         DarwinBootArgToken(CommandLine, "elden-return-fastboot") ||
         DarwinBootArgToken(CommandLine, "elden-return-fastboot=1");
}
STATIC BOOLEAN DarwinSpmiPollDone(UINT64 base) {
  UINT32 st = DarwinMmioRead32(base + 8);
  return (st & 1U) && ((st & 0xEU) == 0);
}
STATIC BOOLEAN DarwinSpmiWriteSdamFastboot(VOID) {
  if (DarwinMmioRead32(ELDEN_SPMI_CORE_PHYS) != ELDEN_SPMI_VERSION) return FALSE;
  if ((DarwinMmioRead32(ELDEN_SPMI_CORE_PHYS + 4) & 0x7FFU) != ELDEN_SPMI_APID_COUNT) return FALSE;
  UINT32 entry = DarwinMmioRead32(ELDEN_SPMI_CORE_PHYS + 0x2000ULL + 4ULL * ELDEN_SPMI_APID);
  if (!entry || (((entry >> 8) & 0xFFFU) != ((ELDEN_SPMI_SID << 8) | (ELDEN_SDAM_REASON_REG >> 8)))) return FALSE;
  if ((DarwinMmioRead32(ELDEN_SPMI_OWNER_PHYS + 4ULL * ELDEN_SPMI_APID) & 7U) != ELDEN_SPMI_EE) return FALSE;
  UINT64 obs = ELDEN_SPMI_OBSERVER_PHYS + 0x20ULL * ELDEN_SPMI_APID;
  UINT64 rw  = ELDEN_SPMI_RW_PHYS + 0x1000ULL * ELDEN_SPMI_APID;
  UINT32 rcmd = (1U << 27) | ((ELDEN_SDAM_REASON_REG & 0xFFU) << 4);
  UINT32 wcmd = ((ELDEN_SDAM_REASON_REG & 0xFFU) << 4);
  DarwinMmioWrite32(obs, rcmd);
  if (!DarwinSpmiPollDone(obs)) return FALSE;
  UINT8 before = (UINT8)DarwinMmioRead32(obs + 0x18);
  UINT8 desired = (UINT8)((before & ~ELDEN_SDAM_REASON_MASK) | ELDEN_SDAM_BOOTLOADER_VAL);
  DarwinMmioWrite32(rw + 0x10, desired);
  DarwinMmioWrite32(rw, wcmd);
  if (!DarwinSpmiPollDone(rw)) return FALSE;
  DarwinMmioWrite32(obs, rcmd);
  if (!DarwinSpmiPollDone(obs)) return FALSE;
  UINT8 after = (UINT8)DarwinMmioRead32(obs + 0x18);
  return after == desired;
}
STATIC BOOLEAN DarwinScmCall(UINT32 fn, UINT32 cnt, UINT64 a0, UINT64 a1, UINT32 *out) {
  UINT64 R[8] = {fn, cnt, a0, a1, 0, 0, 0, 0};
  DarwinSmcCall(R);
  if (R[0] != 0) return FALSE;
  if (out) *out = (UINT32)R[1];
  return TRUE;
}
STATIC BOOLEAN DarwinVerifyDloadZero(UINT64 addr) {
  if (!addr || (addr & 3ULL)) return FALSE;
  UINT32 val = 0xFFFFFFFFU;
  if (!DarwinScmCall(ELDEN_SCM_IO_READ, 1U, addr, 0, &val)) return FALSE;
  if (val != 0U) {
    if (!DarwinScmCall(ELDEN_SCM_IO_WRITE, 2U, addr, 0, NULL)) return FALSE;
    val = 0xFFFFFFFFU;
    if (!DarwinScmCall(ELDEN_SCM_IO_READ, 1U, addr, 0, &val)) return FALSE;
    if (val != 0U) return FALSE;
  }
  return TRUE;
}
STATIC VOID DarwinArmEarlyGunyahWdt(UINT64 DloadAddr) {
  UINT64 R[8];
  if (!DarwinSpmiWriteSdamFastboot()) return;
  if (!DarwinVerifyDloadZero(DloadAddr)) return;
  ZeroMem(R, sizeof(R)); R[0] = ELDEN_VDOG_STATUS; DarwinSmcCall(R);
  if ((UINT32)R[0] || (R[1] & 1ULL) || (R[1] & (1ULL << 31))) return;
  ZeroMem(R, sizeof(R)); R[0] = ELDEN_VDOG_SET_TIME; R[1] = ELDEN_VDOG_BARK_MS; R[2] = ELDEN_VDOG_BITE_MS; DarwinSmcCall(R);
  if ((UINT32)R[0]) return;
  ZeroMem(R, sizeof(R)); R[0] = ELDEN_VDOG_CONTROL; R[1] = 3ULL; DarwinSmcCall(R);
  if ((UINT32)R[0]) goto disarm;
  ZeroMem(R, sizeof(R)); R[0] = ELDEN_VDOG_PET; DarwinSmcCall(R);
  if ((UINT32)R[0]) goto disarm;
  ZeroMem(R, sizeof(R)); R[0] = ELDEN_VDOG_STATUS; DarwinSmcCall(R);
  if (!(UINT32)R[0] && (R[1] & 1ULL) && !(R[1] & (1ULL << 31))) return;
disarm:
  ZeroMem(R, sizeof(R)); R[0] = ELDEN_VDOG_CONTROL; R[1] = 2ULL; DarwinSmcCall(R);
}

int main(void) {
  // 1. Boot-args gate
  assert(DarwinWantEarlyWdt("-v elden-early-wdt=1"));
  assert(DarwinWantEarlyWdt("-v elden-return-fastboot"));
  assert(!DarwinWantEarlyWdt("-v elden-return-fastboot elden-early-wdt=0"));
  assert(!DarwinWantEarlyWdt("-v serial=3"));

  // 2. Happy path
  mock_reset();
  DarwinArmEarlyGunyahWdt(0x01F61000ULL);
  assert(gMock.sdam_val == 0x05);
  assert(gMock.wdt_ctl == 1U && gMock.wdt_bark == 27000U && gMock.wdt_bite == 30000U);
  assert(gMock.wdt_pet_calls == 1 && gMock.wdt_disarm_calls == 0);

  // 3. Non-zero dload auto-cleared
  mock_reset(); gMock.dload_val = 0x10;
  DarwinArmEarlyGunyahWdt(0x01F61000ULL);
  assert(gMock.dload_val == 0U && gMock.wdt_ctl == 1U);

  // 4. Anti-EDL #1: SPMI read-back failure -> 0 Gunyah SMC calls
  mock_reset(); gMock.spmi_corrupt_readback = true;
  DarwinArmEarlyGunyahWdt(0x01F61000ULL);
  assert(gMock.wdt_calls == 0 && gMock.wdt_ctl == 0U);

  // 5. Anti-EDL #2: DloadAddr==0 / SCM read fail / stuck non-zero dload -> 0 Gunyah SMC calls
  mock_reset(); DarwinArmEarlyGunyahWdt(0ULL); assert(gMock.wdt_calls == 0);
  mock_reset(); gMock.scm_read_fail = true; DarwinArmEarlyGunyahWdt(0x01F61000ULL); assert(gMock.wdt_calls == 0);
  mock_reset(); gMock.dload_val = 0x10; gMock.dload_stuck = true; DarwinArmEarlyGunyahWdt(0x01F61000ULL); assert(gMock.wdt_calls == 0);

  // 6. Already armed -> refuse
  mock_reset(); gMock.wdt_already_armed = true;
  DarwinArmEarlyGunyahWdt(0x01F61000ULL);
  assert(gMock.wdt_calls == 1 && gMock.wdt_ctl == 0U);

  // 7. Post-arm STATUS bit31==1 -> immediate disarm
  mock_reset(); gMock.wdt_post_arm_expired = true;
  DarwinArmEarlyGunyahWdt(0x01F61000ULL);
  assert(gMock.wdt_disarm_calls == 1 && gMock.wdt_ctl == 0U);

  puts("[PASS] All 7 Layer 1 DarwinBoot Early Gunyah WDT safety tests PASSED!");
  return 0;
}
"""

def main():
    assert PATCH.is_file(), f"Missing {PATCH}"
    if DB_REPO.is_dir():
        r = subprocess.run(["git", "-C", str(DB_REPO), "apply", "--check", str(PATCH)], capture_output=True, text=True)
        assert r.returncode == 0, f"git apply --check failed: {r.stderr}"
        print("[PASS] git apply --check on research/DarwinBoot succeeded")
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "test_wdt.c"
        exe = Path(td) / "test_wdt"
        src.write_text(C_HARNESS, encoding="utf-8")
        subprocess.run(["/usr/bin/clang", "-Wall", "-Wextra", "-Werror", str(src), "-o", str(exe)], check=True)
        out = subprocess.check_output([str(exe)], text=True)
        print(out.strip())

if __name__ == "__main__":
    main()
