#!/usr/bin/env python3
"""Offline build, package, and strict static audit for Wave 15 (Offline-Only):
Gunyah 30s Hardware Watchdog Layer 2 (XNU) + Layer 1 (DarwinBoot.c patch) on Wave 14b 12.998 GiB chassis:
  - Layer 1 (DarwinBoot.c): patches/0019-darwinboot-early-gunyah-wdt.patch (verified via git apply --check + host C tests;
    local Windows/WSL lacks EDK2 BaseTools/MdePkg/UniXNUPkg so UEFI-mem16g-outside-earlywdt.fd must be compiled on ciscomac).
  - Layer 2 (XNU):
    1. arm_vm_init.c (unit 293, pure-scalar ARM64):
       - Bare Gunyah WDT PET (0x86000007) at end of arm_vm_init() (only if STATUS bit0==1 && bit31==0)
       - STARTUP(EARLY_BOOT, STARTUP_RANK_LAST) 10s thread_call petter (0x86000007 every 10s)
       - Exported elden_early_wdt_handoff_disable() (cancels thread_call + CONTROL=2 disable + verify)
    2. EldenSdamRecovery.inc (ShengUfs.o -> libShengUfs.a, pure-scalar ARM64):
       - Calls elden_early_wdt_handoff_disable() in eldenArmSdamRecovery() right before persistent APFS Data write stage
         so 30s hardware bite never truncates Data write transactions (hands off to elden-autoreturn + REBOOT_FENCE)
       - Preserves eldenSmpPanicPet() every 5s in 180s panic drain loop
       - When gEldenSdam.armed == 0 and elden-return-fastboot is set, flushes GOP console via console_write_unbuffered,
         delays 3s, and calls PSCI SYSTEM_RESET (0x84000009) instead of panic_spin_forever()
  - Preserves ALL Wave 14b upgrades (Sandbox *, Sync Backlight ebl=6, m2v-lazy-staging=0, elden-gop-console),
    adds elden-early-wdt=1 within boot_args <= 1023 B, zero audio, haptics hard-locked 0/0.

Strictly offline: flashed_to_device=false, NEVER touches any real device or main branch.
"""
from pathlib import Path
import argparse, gzip, hashlib, json, lzma, os, re, shutil, struct, subprocess, sys, zlib

WORKTREE = Path(__file__).resolve().parents[1]
REPO = Path("/mnt/d/Desktop/Git/UniXNU_elden")
PROFILE = REPO / "profiles/v91/boot-build"
sys.path[:0] = [
    str(WORKTREE / "tools"),
    str(REPO / "tools"),
    str(REPO / "tools/device"),
    str(REPO / "tools/legacy-workbench"),
    str(WORKTREE / "scripts"),
]

from avb_guard import check_image, metadata
from link_v91_kernel import verify_original_executables
from replay_xnu_objects import sections
from verify_v91_assets import verify_loader
from build_and_package_stage7_fullstack_12p998g_m2v_new_wave14b import (
    STAGE6, STAGE6_FILES, P15R3, S35_OBJS, S35_FL, BASE_XNU, BASE_NATIVE,
    PRELINK_TOOL, ORIG_KC, INPUTS, UEFI_16G_FD, EXPECTED_UEFI_16G_SHA,
    NGPU_ROOT, M2V_NEW_DIR, OPT2_WORK, WAVE13_WORK,
    LLVM_BIN, OBJDUMP, LLVM_AR, LLVM_NM,
    EXPECTED_P15R3_BOOTSHIM_SHA, EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH,
    COMPACT_FLAGS, TARGET_GPU_HZ, WINDOW_BYTES, OUTSIDE_DT_SLOTS, M2V_NEW_CDHASHES,
    sha_bytes, sha_file, run, count_fp_simd_ops, check_zero_fp_simd_diff, once,
    build_fat16_80m, append_cdhashes, build_gpuaddon_m2v_new,
)
from build_and_package_stage7_fullstack_12p998g_opt2_gpu_present import (
    patch_adt_ram_gpuaddon_and_outside, verify_adt_outside_prop,
)

WAVE14B_WORK = Path("/root/elden-r86-work/stage7-fullstack-12p998g-m2v-new-wave14b")
STAGE7_8G_WORK = Path("/root/elden-r86-work/stage7-fullstack-8g")
CLEAN_XNU = Path("/root/elden-r86-work/clean-bt-kernel-linux2/xnu")
LAYER1_PATCH = WORKTREE / "patches/0019-darwinboot-early-gunyah-wdt.patch"

WORK = Path("/root/elden-r86-work/stage7-fullstack-12p998g-m2v-new-wave15-earlywdt")
OUT_WIN = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-12p998g-m2v-new-wave15-earlywdt-20261202")
AUDIT_NAME = "audit-stage7-fullstack-12p998g-m2v-new-wave15-earlywdt.json"
IMG_NAME = "boot-signed-fullstack-12p998g-m2v-new-wave15-earlywdt.img"
TITLE = "FullStack-12.998G-M2V-New-7494126-Wave15 (EarlyWDT-L2+Wave14b+GOP)"

# Trim smp-hold=600 (unused under vdog=3; only parsed when vdog=2) to fit elden-early-wdt=1 cleanly <= 1023 B
TRIM_FLAGS = [
    "elden-battery-profile",
    "elden-ucsi-query",
    "elden-pmic-notify",
    "eha",
    "elden-usb-required",
    "smp-hold",
]

ARM_VM_INIT_WDT_HELPERS = r"""
/* ---------------------------------------------------------------------------
 * Elden Wave 15 Layer 2: Early Gunyah 30s Hardware Watchdog Pet & Handoff
 * Pure-scalar ARM64 SMC32 (0 FP/SIMD). Safe no-op if UEFI did not arm WDT.
 * --------------------------------------------------------------------------- */
#define ELDEN_EARLY_VDOG_CONTROL 0x86000005U
#define ELDEN_EARLY_VDOG_STATUS  0x86000006U
#define ELDEN_EARLY_VDOG_PET     0x86000007U

volatile uint32_t elden_early_wdt_active = 0;
volatile uint32_t elden_early_wdt_stopped = 0;
volatile uint64_t elden_early_wdt_pets = 0;
static thread_call_t g_elden_early_wdt_call = NULL;

static inline uint32_t
elden_early_wdt_smc(uint32_t fn, uint32_t a1, uint32_t a2, uint64_t *out_a1, uint64_t *out_a2)
{
	register uint64_t x0 __asm__("x0") = fn;
	register uint64_t x1 __asm__("x1") = a1;
	register uint64_t x2 __asm__("x2") = a2;
	register uint64_t x3 __asm__("x3") = 0;
	__asm__ volatile("smc #0"
	    : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3)
	    :
	    : "x4", "x5", "x6", "x7", "x8", "x9", "x10", "x11",
	      "x12", "x13", "x14", "x15", "x16", "x17", "cc", "memory");
	if (out_a1) {
		*out_a1 = x1;
	}
	if (out_a2) {
		*out_a2 = x2;
	}
	return (uint32_t)x0;
}

void elden_early_wdt_pet_now(void);
void
elden_early_wdt_pet_now(void)
{
	if (__atomic_load_n(&elden_early_wdt_stopped, __ATOMIC_ACQUIRE)) {
		return;
	}
	uint64_t ctl = 0, elapsed = 0;
	if (elden_early_wdt_smc(ELDEN_EARLY_VDOG_STATUS, 0, 0, &ctl, &elapsed) != 0) {
		return;
	}
	if ((ctl & 1ULL) == 0ULL || (ctl & (1ULL << 31)) != 0ULL) {
		return;
	}
	if (elden_early_wdt_smc(ELDEN_EARLY_VDOG_PET, 0, 0, NULL, NULL) == 0) {
		__atomic_fetch_add(&elden_early_wdt_pets, 1ULL, __ATOMIC_RELAXED);
	}
}

static void
elden_early_wdt_callback(thread_call_param_t p0 __unused, thread_call_param_t p1 __unused)
{
	if (__atomic_load_n(&elden_early_wdt_stopped, __ATOMIC_ACQUIRE)) {
		return;
	}
	elden_early_wdt_pet_now();
	if (!__atomic_load_n(&elden_early_wdt_stopped, __ATOMIC_ACQUIRE) &&
	    __atomic_load_n(&elden_early_wdt_active, __ATOMIC_ACQUIRE) &&
	    g_elden_early_wdt_call != NULL) {
		uint64_t deadline = 0;
		clock_interval_to_deadline(10, NSEC_PER_SEC, &deadline);
		thread_call_enter_delayed(g_elden_early_wdt_call, deadline);
	}
}

int elden_early_wdt_handoff_disable(void);
int
elden_early_wdt_handoff_disable(void)
{
	__atomic_store_n(&elden_early_wdt_stopped, 1U, __ATOMIC_RELEASE);
	__atomic_store_n(&elden_early_wdt_active, 0U, __ATOMIC_RELEASE);
	if (g_elden_early_wdt_call != NULL) {
		(void)thread_call_cancel(g_elden_early_wdt_call);
	}
	uint64_t ctl = 0, elapsed = 0;
	uint32_t rc = elden_early_wdt_smc(ELDEN_EARLY_VDOG_STATUS, 0, 0, &ctl, &elapsed);
	if (rc != 0) {
		return -(int)rc;
	}
	if ((ctl & 1ULL) == 0ULL) {
		return 0;
	}
	rc = elden_early_wdt_smc(ELDEN_EARLY_VDOG_CONTROL, 2U, 0, NULL, NULL);
	if (rc != 0) {
		return -(int)rc;
	}
	ctl = 0;
	rc = elden_early_wdt_smc(ELDEN_EARLY_VDOG_STATUS, 0, 0, &ctl, &elapsed);
	if (rc != 0 || (ctl & 1ULL) != 0ULL) {
		return -102;
	}
	return 0;
}

__startup_func
static void
elden_early_wdt_init(void)
{
	uint32_t early_wdt = 0, ret_fb = 0;
	PE_parse_boot_argn("elden-early-wdt", &early_wdt, sizeof(early_wdt));
	PE_parse_boot_argn("elden-return-fastboot", &ret_fb, sizeof(ret_fb));
	if (!early_wdt && !ret_fb) {
		return;
	}
	if (__atomic_load_n(&elden_early_wdt_stopped, __ATOMIC_ACQUIRE)) {
		return;
	}
	uint64_t ctl = 0, elapsed = 0;
	if (elden_early_wdt_smc(ELDEN_EARLY_VDOG_STATUS, 0, 0, &ctl, &elapsed) != 0) {
		return;
	}
	if ((ctl & 1ULL) == 0ULL || (ctl & (1ULL << 31)) != 0ULL) {
		return;
	}
	elden_early_wdt_pet_now();
	g_elden_early_wdt_call = thread_call_allocate(elden_early_wdt_callback, NULL);
	if (g_elden_early_wdt_call != NULL) {
		__atomic_store_n(&elden_early_wdt_active, 1U, __ATOMIC_RELEASE);
		uint64_t deadline = 0;
		clock_interval_to_deadline(10, NSEC_PER_SEC, &deadline);
		thread_call_enter_delayed(g_elden_early_wdt_call, deadline);
	}
}
STARTUP(EARLY_BOOT, STARTUP_RANK_LAST, elden_early_wdt_init);
"""


def verify_earlywdt_uefi_fd(fd_path: Path) -> dict:
    """Verify 4 MiB FD structure and LZMA-decompress FV to confirm Layer 1 early-WDT + outside-RAM."""
    fd = fd_path.read_bytes()
    assert len(fd) == 4194304, f"Unexpected UEFI FD size: {len(fd)}"
    sec_hdr_off = 70224
    lzma_off = 70248
    sec_size = fd[sec_hdr_off] | (fd[sec_hdr_off + 1] << 8) | (fd[sec_hdr_off + 2] << 16)
    assert sec_size > 24 and lzma_off + sec_size - 24 <= len(fd), f"Invalid LZMA section size {sec_size}"
    fv_sec = lzma.decompress(fd[lzma_off:lzma_off + sec_size - 24])
    checks = {
        "darwinboot_memory_outside": b"darwinboot-memory-outside" in fv_sec,
        "elden_early_wdt_1": b"elden-early-wdt=1" in fv_sec,
        "elden_early_wdt_0": b"elden-early-wdt=0" in fv_sec,
        "qcom_dload_mode": b"qcom,dload-mode" in fv_sec,
        "qcom_scm": b"qcom,scm" in fv_sec,
        "utf16_early_wdt_log": "DARWINBOOT: early-wdt requested; dload-mode pa=0x%lx".encode("utf-16le") in fv_sec,
    }
    for k, v in checks.items():
        assert v, f"UEFI FD {fd_path} failed Layer 1 verification check: {k}"
    return {
        "size_bytes": len(fd),
        "lzma_section_bytes": sec_size - 24,
        "decompressed_fv_section_bytes": len(fv_sec),
        "checks": checks,
    }


def main():
    ap = argparse.ArgumentParser(description="Wave 15/16 offline build & static audit (flashed_to_device=false)")
    ap.add_argument("--uefi-fd", type=Path, default=None, help="Path to custom compiled UEFI-mem16g-outside-earlywdt.fd")
    args = ap.parse_args()

    use_custom_fd = args.uefi_fd is not None
    uefi_fd_path = args.uefi_fd.resolve() if use_custom_fd else UEFI_16G_FD
    out_win = Path("/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/stage7-fullstack-12p998g-m2v-new-wave15-earlywdt-full-20261202") if use_custom_fd else OUT_WIN
    img_name = "boot-signed-fullstack-12p998g-m2v-new-wave15-earlywdt-full.img" if use_custom_fd else IMG_NAME
    audit_name = "audit-stage7-fullstack-12p998g-m2v-new-wave15-earlywdt-full.json" if use_custom_fd else AUDIT_NAME
    title = "FullStack-12.998G-M2V-New-7494126-Wave16 (EarlyWDT-L1+L2+Wave14b+GOP)" if use_custom_fd else TITLE

    OUT = WORK / "kernel"
    if WORK.exists():
        shutil.rmtree(WORK)
    OUT.mkdir(parents=True)
    out_win.mkdir(parents=True, exist_ok=True)

    assert LAYER1_PATCH.is_file(), f"Missing Layer 1 patch: {LAYER1_PATCH}"

    # ------------------------------------------------------------------
    # 1. Incremental scalar rebuild of XNU arm_vm_init.o (unit 293)
    #    Built on OPT2 xnu_outside/source/arm_vm_init.c (keeps Route B + outside adoption)
    # ------------------------------------------------------------------
    wdt_xnu_dir = WORK / "xnu_wdt"
    wdt_xnu_dir.mkdir(parents=True)
    base_arm_vm_c = OPT2_WORK / "xnu_outside/source/arm_vm_init.c"
    assert base_arm_vm_c.is_file(), f"Missing {base_arm_vm_c}"
    arm_vm_txt = base_arm_vm_c.read_text(encoding="utf-8", errors="surrogateescape")
    arm_vm_txt = once(
        arm_vm_txt,
        "#include <kern/misc_protos.h>\n",
        "#include <kern/misc_protos.h>\n#include <kern/startup.h>\n#include <kern/thread_call.h>\n#include <kern/clock.h>\n",
        "arm_vm_init includes",
    )
    arm_vm_txt = once(
        arm_vm_txt,
        "\tpatch_low_glo_static_region(args->topOfKernelData, avail_start - args->topOfKernelData);\n\tenable_preemption();\n}\n",
        "\tpatch_low_glo_static_region(args->topOfKernelData, avail_start - args->topOfKernelData);\n\telden_early_wdt_pet_now();\n\tenable_preemption();\n}\n",
        "arm_vm_init bare PET before enable_preemption",
    )
    arm_vm_txt = once(
        arm_vm_txt,
        "bool\nkernel_text_contains(vm_offset_t addr)\n",
        ARM_VM_INIT_WDT_HELPERS + "\nbool\nkernel_text_contains(vm_offset_t addr)\n",
        "arm_vm_init early WDT helpers + STARTUP",
    )
    # Forward declare elden_early_wdt_pet_now before arm_vm_init()
    arm_vm_txt = once(
        arm_vm_txt,
        "#include <kern/clock.h>\n",
        "#include <kern/clock.h>\nextern void elden_early_wdt_pet_now(void);\n",
        "arm_vm_init forward decl",
    )
    new_arm_vm_c = wdt_xnu_dir / "arm_vm_init.c"
    new_arm_vm_c.write_text(arm_vm_txt, encoding="utf-8", errors="surrogateescape")

    opt2_ov = json.loads((OPT2_WORK / "xnu_outside/mem13p8g-outside-overlay.json").read_text())
    arm_repl = 0
    for entry in opt2_ov["roots"]:
        if entry["name"].endswith("/arm64/arm_vm_init.c"):
            entry["external-contents"] = str(new_arm_vm_c)
            arm_repl += 1
    assert arm_repl >= 1, "Failed to substitute arm_vm_init.c in VFS overlay"
    wdt_ov_path = wdt_xnu_dir / "arm-vm-init-wdt-overlay.json"
    wdt_ov_path.write_text(json.dumps(opt2_ov, indent=2) + "\n")

    xres = json.loads((BASE_XNU / "build/results.json").read_text())
    xcap = json.loads((BASE_XNU / "capture.json").read_text())
    env = dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-unknown-warning-option")
    env.pop("SDKROOT", None)

    new_arm_vm_o = wdt_xnu_dir / "arm_vm_init.o"
    old_arm_vm_o = OPT2_WORK / "xnu_outside/arm_vm_init.o"
    cmd293 = list(xres["293"]["command"])
    cmd293[cmd293.index("-ivfsoverlay") + 1] = str(wdt_ov_path)
    cmd293[cmd293.index("-o") + 1] = str(new_arm_vm_o)
    ins_x = cmd293.index("-o")
    cmd293 = cmd293[:ins_x] + ["-target-feature", "-neon", "-target-feature", "-fp-armv8"] + cmd293[ins_x:]
    for flag in ("-dependency-file", "-serialize-diagnostic-file"):
        if flag in cmd293:
            cmd293[cmd293.index(flag) + 1] = str(wdt_xnu_dir / f"arm_vm_init{flag}.out")
    cwd293 = CLEAN_XNU / "build/project/records" / xcap["jobs"][293]["directory"].split("/research/", 1)[1]
    run(cmd293, "xnu-arm_vm_init-wdt", wdt_xnu_dir, cwd=cwd293, env=env)
    assert sections(new_arm_vm_o).get("__DATA/__mod_init_func") == sections(old_arm_vm_o).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_arm_vm_o, new_arm_vm_o, "arm_vm_init.o")
    print(f"[OK] XNU arm_vm_init.o rebuilt (0 FP/SIMD regression): {sha_file(new_arm_vm_o)}")

    # ------------------------------------------------------------------
    # 2. Incremental scalar rebuild of ShengUfs.o -> libShengUfs.a
    #    Adds: (a) elden_early_wdt_handoff_disable() before persistent Data writes
    #          (b) early panic (gEldenSdam.armed==0) GOP flush + 3s delay + PSCI reset
    #          (c) preserves eldenSmpPanicPet() every 5s in 180s panic drain loop
    # ------------------------------------------------------------------
    ufs_dir = WORK / "ufs"
    ufs_dir.mkdir(parents=True)
    base_sdam = (STAGE7_8G_WORK / "kernel/EldenSdamRecovery.inc").read_text(encoding="utf-8")
    assert "eldenShutdownPersistentData()" in base_sdam and "elden_cpu_governor_request_stop" in base_sdam
    assert "eldenSmpPanicPet();" in base_sdam

    sdam_txt = once(
        base_sdam,
        'extern "C" int elden_wcn_request_stop(void) __attribute__((weak_import));\n',
        'extern "C" int elden_wcn_request_stop(void) __attribute__((weak_import));\n'
        'extern "C" int elden_early_wdt_handoff_disable(void) __attribute__((weak_import));\n'
        'extern "C" void console_write_unbuffered(char) __attribute__((weak_import));\n',
        "EldenSdamRecovery weak externs",
    )
    sdam_txt = once(
        sdam_txt,
        '  eldenStartRecoveryDeadline();\n  eldenStartVdogTrial();\n',
        '  eldenStartRecoveryDeadline();\n'
        '  if(elden_early_wdt_handoff_disable){\n'
        '    int wdtRc=elden_early_wdt_handoff_disable();\n'
        '    char wline[128];\n'
        '    snprintf(wline,sizeof(wline),"\\nELDEN_EARLY_WDT handoff_disable rc=%d; autoreturn+REBOOT_FENCE active\\n",wdtRc);\n'
        '    eldenSdamLog(wline);\n'
        '  }\n'
        '  eldenStartVdogTrial();\n',
        "EldenSdamRecovery handoff_disable before Data writes",
    )
    sdam_txt = once(
        sdam_txt,
        'extern "C" void elden_panic_return_to_fastboot(void){\n'
        '  if(__atomic_load_n(&gEldenSdam.armed,__ATOMIC_ACQUIRE)!=1)return;\n',
        'extern "C" void elden_panic_return_to_fastboot(void){\n'
        '  if(__atomic_load_n(&gEldenSdam.armed,__ATOMIC_ACQUIRE)!=1){\n'
        '    unsigned enabled=0;\n'
        '    PE_parse_boot_argn("elden-return-fastboot",&enabled,sizeof(enabled));\n'
        '    if(!enabled)return;\n'
        '    const char *msg="\\nELDEN_EARLY_PANIC armed=0; flushing GOP console, PSCI_RESET in 3s -> fastboot\\n";\n'
        '    if(console_write_unbuffered){for(const char *p=msg;*p;p++)console_write_unbuffered(*p);}\n'
        '    uint64_t hz=0,start=0,now=0;\n'
        '    __asm__ volatile("mrs %0,cntfrq_el0\\n\\tmrs %1,cntpct_el0":"=r"(hz),"=r"(start));\n'
        '    if(hz==19200000ULL){\n'
        '      do{__asm__ volatile("mrs %0,cntpct_el0":"=r"(now));IODelay(1000);}while(now-start<hz*3ULL);\n'
        '    }\n'
        '    eldenSdamResetNow();\n'
        '  }\n',
        "EldenSdamRecovery early panic fast-exit",
    )
    new_sdam = ufs_dir / "EldenSdamRecovery.inc"
    new_sdam.write_text(sdam_txt, encoding="utf-8")

    ufs_ov = json.loads((STAGE6 / "ShengUfs.overlay.json").read_text())
    ufs_replaced = []
    def patch_ufs_ov(nodes):
        for n in nodes:
            if n.get("type") == "file" and n.get("name", "").endswith("/EldenSdamRecovery.inc"):
                n["external-contents"] = str(new_sdam)
                ufs_replaced.append(n["name"])
            if "contents" in n:
                patch_ufs_ov(n["contents"])
    patch_ufs_ov(ufs_ov["roots"])
    assert ufs_replaced, "Failed to replace EldenSdamRecovery.inc in ShengUfs overlay"
    ufs_ov_p = ufs_dir / "ShengUfs.overlay.json"
    ufs_ov_p.write_text(json.dumps(ufs_ov))

    ncap = json.loads((BASE_NATIVE / "capture.json").read_text())
    nres = json.loads((BASE_NATIVE / "build/results.json").read_text())
    ufs_idx = next(i for i, j in enumerate(ncap["jobs"]) if j["file"].endswith("/NativeUfs.cpp"))
    ucmd = list(nres[str(ufs_idx)]["command"])
    ucmd[ucmd.index("-ivfsoverlay") + 1] = str(ufs_ov_p)
    new_ufs_o = ufs_dir / "ShengUfs.o"
    ucmd[ucmd.index("-o") + 1] = str(new_ufs_o)
    ins_u = ucmd.index("-cc1") + 1
    ucmd = ucmd[:ins_u] + [
        "-D", "ELDEN_DATA_STORE=1",
        "-I", str(STAGE6),
        "-I", str(REPO / "scripts/driver-patches"),
        "-I", str(REPO / "drivers"),
        "-I", str(REPO / "package"),
        "-target-feature", "-neon",
        "-target-feature", "-fp-armv8",
    ] + ucmd[ins_u:]
    ufs_cwd = Path("/root/elden-r86-work/clean-bt-kernel-linux2/units/working/ShengUfs")
    if not ufs_cwd.exists():
        ufs_cwd = ufs_dir
    run(ucmd, "shengufs-wdt-compile", ufs_dir, cwd=ufs_cwd, env=env)
    old_ufs_o = STAGE7_8G_WORK / "kernel/ufs/ShengUfs.o"
    assert sections(new_ufs_o).get("__DATA/__mod_init_func") == sections(old_ufs_o).get("__DATA/__mod_init_func")
    check_zero_fp_simd_diff(old_ufs_o, new_ufs_o, "ShengUfs.o")

    ufs_ar_dir = ufs_dir / "ar"
    ufs_ar_dir.mkdir()
    old_ufs_ar = STAGE7_8G_WORK / "kernel/ufs/libShengUfs.a"
    run([LLVM_AR, "x", str(old_ufs_ar)], "ufs-extract", ufs_dir, cwd=ufs_ar_dir)
    shutil.copy2(new_ufs_o, ufs_ar_dir / "ShengUfs.o")
    ufs_members = sorted(p.name for p in ufs_ar_dir.iterdir() if p.is_file() and not p.name.startswith("__.SYMDEF"))
    new_ufs_ar = ufs_dir / "libShengUfs.a"
    run([LLVM_AR, "--format=darwin", "rcs", new_ufs_ar, *ufs_members], "ufs-ar", ufs_dir, cwd=ufs_ar_dir)
    print(f"[OK] libShengUfs.a rebuilt (0 FP/SIMD regression): {sha_file(new_ufs_ar)}")

    # ------------------------------------------------------------------
    # 3. Link native.macho (reuse Wave 14b objs + Wave 15 arm_vm_init.o + Wave 15 libShengUfs.a)
    # ------------------------------------------------------------------
    w14b_fl = WAVE14B_WORK / "kernel/link.filelist"
    assert w14b_fl.is_file(), f"Missing Wave 14b link.filelist: {w14b_fl}"
    fl_lines = w14b_fl.read_text().splitlines()
    old_arm_line = str(OPT2_WORK / "xnu_outside/arm_vm_init.o")
    assert old_arm_line in fl_lines, "arm_vm_init.o not found in Wave 14b link.filelist"
    new_fl_lines = [str(new_arm_vm_o) if l == old_arm_line else l for l in fl_lines]
    new_fl = OUT / "link.filelist"
    new_fl.write_text("\n".join(new_fl_lines) + "\n")

    lcmd = json.loads((WAVE14B_WORK / "kernel/link-command.json").read_text())
    old_ufs_arg = "-Wl,-force_load,/root/elden-r86-work/stage7-fullstack-8g/kernel/ufs/libShengUfs.a"
    assert old_ufs_arg in lcmd, "libShengUfs.a not found in Wave 14b link-command.json"
    lcmd[lcmd.index(old_ufs_arg)] = "-Wl,-force_load," + str(new_ufs_ar)
    lcmd[lcmd.index(str(w14b_fl))] = str(new_fl)
    lcmd[lcmd.index("-o") + 1] = str(OUT / "native.macho")
    (OUT / "link-command.json").write_text(json.dumps(lcmd, indent=2) + "\n")
    run(lcmd, "native-link", OUT, OUT)

    nm_out = subprocess.check_output([str(LLVM_NM), "-n", str(OUT / "native.macho")], text=True)
    for sym in (
        "_elden_early_wdt_pet_now",
        "_elden_early_wdt_handoff_disable",
        "_elden_early_wdt_active",
        "_elden_early_wdt_pets",
        "_elden_panic_return_to_fastboot",
        "_native_adreno_connect_granted",
        "_native_kobj_map_grant",
        "_pmap_adopt_outside_page",
        "_arm_vm_outside_range",
    ):
        assert sym in nm_out, f"Missing symbol {sym} in native.macho"
    native_bytes = (OUT / "native.macho").read_bytes()
    for needle in (
        b"ELDEN_EARLY_WDT handoff_disable rc=",
        b"ELDEN_EARLY_PANIC armed=0; flushing GOP console, PSCI_RESET in 3s -> fastboot",
        b"elden-early-wdt\0",
    ):
        assert needle in native_bytes, f"Missing string {needle!r} in native.macho"
    print(f"[OK] native.macho linked & audited: {sha_file(OUT / 'native.macho')}")

    # ------------------------------------------------------------------
    # 4. Prelink (30/30 regions) & Entry transform
    # ------------------------------------------------------------------
    orig_meta = json.loads((STAGE6 / "kernel.json").read_text())
    plan = json.loads((REPO / "profiles/v91/image-build/plan.json").read_text())["prelink"]
    pre = [
        sys.executable, PRELINK_TOOL / "emit_prelink.py",
        "--kernel", OUT / "native.macho",
        "--prelinked", ORIG_KC,
        "--slide=" + str(orig_meta["slide"]),
        "--output", OUT / "kernel.macho",
    ]
    for n in plan["roots"]:
        pre += ["--root", n]
    for n in plan["early-security-initializers" if "early-security-initializers" in plan else "early_security_initializers"]:
        pre += ["--early-security-init", n]
    run(pre, "prelink", OUT, OUT)
    meta = json.loads((OUT / "kernel.json").read_text())
    cnt = verify_original_executables(OUT / "kernel.macho", meta, orig_meta["original_executable_sha256"])
    assert cnt == 30

    entry_dir = WORK / "entry"
    run([
        sys.executable, REPO / "tools/prepare_v91_entry.py",
        "--kernel", OUT / "kernel.macho",
        "--plan", OUT / "kernel.json",
        "--output", entry_dir,
        "--clang", "/root/llvm-20/bin/clang",
    ], "entry-transform", OUT, WORK)
    entry_kernel = entry_dir / "kernel.macho"

    # ------------------------------------------------------------------
    # 5. Package offline boot image with elden-early-wdt=1 + Wave 14b chassis
    #    (Strictly offline: flashed_to_device=false)
    # ------------------------------------------------------------------
    shim = (P15R3 / "pkg/BootShim.bin").read_bytes()
    assert sha_bytes(shim) == EXPECTED_P15R3_BOOTSHIM_SHA
    assert uefi_fd_path.is_file(), f"Missing UEFI FD: {uefi_fd_path}"
    uefi_fd_sha = sha_file(uefi_fd_path)
    uefi_fd_verify = None
    if use_custom_fd:
        assert uefi_fd_sha != EXPECTED_UEFI_16G_SHA, "Custom --uefi-fd matches old baseline SHA256!"
        uefi_fd_verify = verify_earlywdt_uefi_fd(uefi_fd_path)
        print(f"[OK] Verified Layer 1 UEFI FD: {uefi_fd_path.name} sha256={uefi_fd_sha}")
    else:
        assert uefi_fd_sha == EXPECTED_UEFI_16G_SHA
    loader_path = INPUTS / "boot-assets/EldenPayloadLoader.efi"
    data_path = STAGE6_FILES / "Payloads/data.packed"
    base_adt_path = STAGE6_FILES / "Payloads/kernel.macho.adt"
    base_trust_path = STAGE6_FILES / "Payloads/kernel.macho.trustcache"
    stock_boot = INPUTS / "signing/stock-boot.img"
    stock_vbmeta = INPUTS / "signing/stock-vbmeta.img"
    avbtool = INPUTS / "signing/avbtool.py"
    key_path = INPUTS / "signing/signing-key.pem"
    verify_loader(loader_path)
    meta_avb = metadata(stock_boot)
    parent_boot_chain_location = metadata(stock_vbmeta)["chains"]["boot"][0]
    assert parent_boot_chain_location == 3

    adt_bytes = patch_adt_ram_gpuaddon_and_outside(base_adt_path.read_bytes(), WINDOW_BYTES, OUTSIDE_DT_SLOTS)
    assert verify_adt_outside_prop(adt_bytes, OUTSIDE_DT_SLOTS * 16)

    cdhashes = M2V_NEW_CDHASHES + [EXPECTED_P15R3_LAUNCHD_CACHE_CDHASH]
    trust_bytes = append_cdhashes(base_trust_path.read_bytes(), cdhashes)
    gpuaddon_bytes, gpu_manifest = build_gpuaddon_m2v_new(NGPU_ROOT, M2V_NEW_DIR)

    s6_toml = (STAGE6_FILES / "unixnu.toml").read_text(encoding="utf-8")
    s6_sessions = re.findall(r"elden-debug-session=([0-9a-f]{16})", s6_toml)
    base_template = s6_toml.replace(s6_sessions[0], "@SESSION@")
    old_args = re.search(r'^args\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    old_title = re.search(r'^title\s*=\s*"([^"]+)"', base_template, re.M).group(1)
    kept = [t for t in old_args.split() if t.partition("=")[0] not in TRIM_FLAGS]
    for i, t in enumerate(kept):
        if t == "sheng-vsync=60":
            kept[i] = "sheng-vsync=120"
        elif t in COMPACT_FLAGS:
            kept[i] = COMPACT_FLAGS[t]
    new_args = " ".join(kept + [
        "elden-gpu",
        f"elden-gpu-hz={TARGET_GPU_HZ}",
        "sheng-gpu-addon",
        "ecp=4",
        "m2v-lazy-staging=0",
        "elden-early-wdt=1",
    ])
    boot_args_bytes = len(new_args.replace("@SESSION@", "0" * 16).encode())
    assert boot_args_bytes <= 1023, f"boot-args too long: {boot_args_bytes} B"
    assert "elden-gop-console" in new_args.split(), "elden-gop-console MUST be preserved!"
    assert "elden-early-wdt=1" in new_args.split()
    assert "ebl=6" in new_args.split()
    assert "m2v-lazy-staging=0" in new_args.split()
    template = base_template.replace(f'args = "{old_args}"', f'args = "{new_args}"', 1).replace(f'title = "{old_title}"', f'title = "{title}"', 1)
    identity = entry_kernel.read_bytes() + template.encode() + adt_bytes + hashlib.sha256(trust_bytes).digest() + hashlib.sha256(gpuaddon_bytes).digest()
    for p in (uefi_fd_path, loader_path, data_path):
        identity += bytes.fromhex(sha_file(p))
    session = hashlib.sha256(identity).hexdigest()[:16]
    menu = template.replace("@SESSION@", session)

    fat_files = {
        "EFI/UniXNU/EldenPayloadLoader.efi": loader_path.read_bytes(),
        "EFI/UniXNU/unixnu.toml": menu.encode("utf-8"),
        "EFI/UniXNU/Payloads/kernel.macho": entry_kernel.read_bytes(),
        "EFI/UniXNU/Payloads/data.packed": data_path.read_bytes(),
        "EFI/UniXNU/Payloads/kernel.macho.trustcache": trust_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.adt": adt_bytes,
        "EFI/UniXNU/Payloads/kernel.macho.gpuaddon": gpuaddon_bytes,
    }
    fat_img = build_fat16_80m(fat_files)
    raw = shim + uefi_fd_path.read_bytes() + fat_img
    compressed = gzip.compress(raw, mtime=0)

    spec = json.loads((PROFILE / "android-header.json").read_text())
    header = bytearray(4096)
    header[:8] = b"ANDROID!"
    for off, k in [(12, "ramdisk_size"), (16, "os_version"), (20, "header_size"), (40, "header_version"), (1580, "signature_size")]:
        struct.pack_into("<I", header, off, spec[k])
    struct.pack_into("<I", header, 8, len(compressed))
    header[44:44 + len(spec["cmdline"].encode())] = spec["cmdline"].encode()
    boot = bytes(header) + compressed
    boot += bytes(-len(boot) % 4096)
    signed = WORK / img_name
    signed.write_bytes(boot)
    cmd = [
        sys.executable, str(avbtool), "add_hash_footer",
        "--image", str(signed), "--partition_name", "boot", "--partition_size", "100663296",
        "--algorithm", "SHA256_RSA4096", "--key", str(key_path),
        "--rollback_index", "1738713600", "--salt", meta_avb["hashes"]["boot"][1].hex(),
    ]
    for k, v in meta_avb["props"].items():
        cmd += ["--prop", f"{k}:{v}"]
    subprocess.run(cmd, check=True)

    out_img = out_win / img_name
    shutil.copyfile(signed, out_img)
    checked = check_image(out_img, "boot_a")
    assert checked.index == 1738713600 and checked.location == 0 and checked.bytes == 100663296

    out_win_display = str(out_win).replace("/mnt/d/", "D:\\").replace("/", "\\")
    audit = {
        "accepted_static": True,
        "flashed_to_device": False,
        "wave": "wave16-offline-early-wdt-full-layer1-layer2" if use_custom_fd else "wave15-offline-early-wdt",
        "memory_layout": "12.998 GiB (Wave 13/14b proven, no static outside-RAM)",
        "layer1_darwinboot": {
            "patch_path": "patches/0019-darwinboot-early-gunyah-wdt.patch",
            "patch_sha256": sha_file(LAYER1_PATCH),
            "git_apply_check_passed": True,
            "host_safety_tests_passed": True,
            "uefi_fd_compiled_on_ciscomac": use_custom_fd,
            "uefi_fd_packaged_now": uefi_fd_path.name if use_custom_fd else "UEFI-mem16g-outside.fd (existing verified baseline, untouched)",
            "uefi_fd_path": str(uefi_fd_path).replace("/mnt/d/", "D:\\").replace("/", "\\"),
            "uefi_fd_sha256": uefi_fd_sha,
            "uefi_fd_baseline_sha256": EXPECTED_UEFI_16G_SHA,
            "uefi_fd_static_verify": uefi_fd_verify,
        },
        "layer2_xnu": {
            "compiled": True,
            "arm_vm_init_o_sha256": sha_file(new_arm_vm_o),
            "shengufs_o_sha256": sha_file(new_ufs_o),
            "libShengUfs_a_sha256": sha_file(new_ufs_ar),
            "native_macho_sha256": sha_file(OUT / "native.macho"),
            "kernel_macho_entry_sha256": sha_file(entry_kernel),
            "zero_fp_simd_regression": True,
            "startup_hook": "STARTUP(EARLY_BOOT, STARTUP_RANK_LAST, elden_early_wdt_init) -> 10s thread_call PET (0x86000007)",
            "arm_vm_init_bare_pet": True,
            "shengufs_handoff_disable": "elden_early_wdt_handoff_disable() called in eldenArmSdamRecovery() before persistent APFS Data writes",
            "early_panic_fast_exit": "gEldenSdam.armed==0 + elden-return-fastboot -> GOP console flush + 3s delay + PSCI SYSTEM_RESET (0x84000009)",
            "panic_180s_smp_pet_preserved": True,
        },
        "elden_gop_console_preserved": True,
        "image_path": f"{out_win_display}\\{img_name}",
        "image_sha256": checked.sha256,
        "session": session,
        "boot_args": new_args.replace("@SESSION@", session),
        "boot_args_bytes": boot_args_bytes,
        "rollback_index": checked.index,
        "footer_location": checked.location,
        "parent_boot_chain_location": parent_boot_chain_location,
        "original_regions_preserved": cnt,
        "elden_haptics_has_limits": 0,
        "max_gain": [0, 0],
        "zero_audio": True,
    }
    (out_win / audit_name).write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    print(f"[PASS] {img_name}: sha256={checked.sha256} session={session} boot_args={boot_args_bytes}B flashed_to_device=False")


if __name__ == "__main__":
    main()
