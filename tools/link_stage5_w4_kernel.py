"""Build & link Stage 5 Window 4 Phase 0 (default-off EldenHaptics AW86937 zero-output probe:
ELDEN_HAPTICS_HAS_LIMITS=0 / max_gain=0, chip ID 0x9370 + SRAM verify + thermal_ready binding,
elden_haptics_stop_for_reboot at front of shutdown chain) over Stage 5 W3 (r4c/r5) on WSL Ubuntu-22.04.
Strict redlines: zero audio/speaker/PlugIn.c, zero uncalibrated motor output, zero GPU."""
from pathlib import Path
import argparse, hashlib, importlib.util, json, re, shutil, subprocess, sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from link_v91_kernel import verify_original_executables
from replay_xnu_objects import sections

EXPECTED_FW_BYTES = 1436
EXPECTED_FW_SHA256 = '84598d2a5130f7fe6bccba5cfbcafa1341d2d5bfe2f7d1361142cb78783ce79d'


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run(cmd, out: Path, name: str, cwd=None):
    r = subprocess.run(list(map(str, cmd)), cwd=cwd, capture_output=True)
    (out / (name + '.log')).write_bytes(r.stdout + r.stderr)
    if r.returncode:
        raise RuntimeError(f'{name} failed (rc={r.returncode}):\n' + (r.stdout + r.stderr).decode(errors='ignore')[-2000:])
    return r.stdout.decode(errors='ignore')


def load_mod(path: Path, name: str):
    if str(path.parent) not in sys.path:
        sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def verify_scalar_no_init(llvm: Path, obj: Path, out: Path, label: str):
    dis = run([llvm / 'llvm-objdump', '--disassemble', '--no-show-raw-insn', obj], out, label + '-asm')
    ops = re.findall(r'^\s*[0-9a-fA-F]+:\s+(.+)$', dis, re.M)
    if not ops or any(re.search(r'\b[vsdqhb][0-9]+(?:\b|\.)', s) for s in ops):
        raise RuntimeError(f'Non-scalar FP/SIMD instruction in {label}: {obj}')
    if any(k.endswith('/__mod_init_func') for k in sections(obj)):
        raise RuntimeError(f'Forbidden __mod_init_func in {label}: {obj}')


def compile_cxx_cc1(base_native: Path, job_suffix: str, src: Path, obj: Path,
                    extra_includes, out: Path, label: str, extra_defines=None):
    cap = json.loads((base_native / 'capture.json').read_text())
    res = json.loads((base_native / 'build/results.json').read_text())
    job_idx, job = next((i, j) for i, j in enumerate(cap['jobs']) if j['file'].endswith(job_suffix))
    cmd = list(res[str(job_idx)]['command'])
    cmd[cmd.index('-o') + 1] = str(obj)
    if '-x' in cmd:
        cmd[cmd.index('-x') + 2] = str(src)
    else:
        cmd[-1] = str(src)
    if '-ivfsoverlay' in cmd:
        vi = cmd.index('-ivfsoverlay') + 1
        ov = json.loads(Path(cmd[vi]).read_text())
        ov['fallthrough'] = True
        ovp = out / (label + '.overlay.json')
        ovp.write_text(json.dumps(ov))
        cmd[vi] = str(ovp)
    ins = cmd.index('-cc1') + 1
    extra = []
    for d in (extra_defines or []):
        extra += ['-D', d]
    for inc in extra_includes:
        extra += ['-I', str(inc)]
    extra += ['-target-feature', '-neon', '-target-feature', '-fp-armv8']
    cmd = cmd[:ins] + extra + cmd[ins:]
    old = job['file'].split('/research/', 1)[0]
    project = base_native / 'build/project'
    cwd = Path(re.sub(re.escape(old) + r'/(research/)?', lambda m: str(project) + ('/records/' if m[1] else '/'), job['directory']))
    if not cwd.exists():
        cwd = out
    run(cmd, out, label + '-compile', cwd)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--parent', type=Path, required=True)
    p.add_argument('--base-native', type=Path, required=True)
    p.add_argument('--stage3-objs', type=Path, required=True)
    p.add_argument('--firmware', type=Path, required=True)
    p.add_argument('--llvm', type=Path, default=Path('/root/llvm-20/bin'))
    p.add_argument('--prelink-tool', type=Path, required=True)
    p.add_argument('--original-kernelcache', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()

    fw_bytes = a.firmware.read_bytes()
    if len(fw_bytes) != EXPECTED_FW_BYTES or hashlib.sha256(fw_bytes).hexdigest() != EXPECTED_FW_SHA256:
        raise RuntimeError(f'AW86937 firmware mismatch: bytes={len(fw_bytes)} sha={hashlib.sha256(fw_bytes).hexdigest()}')

    out = a.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    resource = run([a.llvm / 'clang', '-print-resource-dir'], out, 'resource').strip()
    fs_inc = out / 'freestanding_inc'
    fs_inc.mkdir(exist_ok=True)
    (fs_inc / 'string.h').write_text(
        '#pragma once\n#include <stddef.h>\n'
        'void *memcpy(void *, const void *, size_t);\n'
        'void *memmove(void *, const void *, size_t);\n'
        'void *memset(void *, int, size_t);\n'
        'int memcmp(const void *, const void *, size_t);\n'
        'size_t strlen(const char *);\n'
        'int strcmp(const char *, const char *);\n'
    )
    cbase = [
        a.llvm / 'clang', '-target', 'arm64-apple-ios17.0', '-std=c11', '-O2',
        '-ffreestanding', '-fno-builtin', '-fno-stack-protector', '-mgeneral-regs-only',
        '-nostdinc', '-isystem', Path(resource) / 'include', '-isystem', fs_inc,
        '-Wall', '-Wextra', '-Werror', '-c',
    ]

    def compile_c(src: Path, obj: Path, includes, label: str, extra_defines=None):
        cmd = list(cbase)
        for d in (extra_defines or []):
            cmd += ['-D' + d]
        for inc in includes:
            cmd += ['-I', str(inc)]
        cmd += [src, '-o', obj]
        run(cmd, out, label + '-compile')
        verify_scalar_no_init(a.llvm, obj, out, label)
        return obj

    hap_dir = ROOT / 'drivers/EldenHaptics'
    if (hap_dir / 'actuator/PlugIn.c').exists() or (hap_dir / 'actuator/upstream/PaganiAudioPlugIn.c').exists():
        raise RuntimeError('Redline violation: audio PlugIn.c must not exist in drivers/EldenHaptics')

    gen = out / 'gen'
    gen.mkdir(exist_ok=True)

    # ---- 1. Generate Phase 0 zero-output EldenHaptics headers & derived sources ----
    (gen / 'AwChip.c').write_bytes(load_mod(hap_dir / 'AwSource.py', 'hap_aw_source').derive())
    for fname, content in load_mod(hap_dir / 'GeniSource.py', 'hap_geni_source').sources().items():
        (gen / fname).write_bytes(content)

    for original, dest in [
        ('Abi.h', 'Abi.h'),
        ('Ring.c', 'ActuatorRing.c'),
        ('Live.h', 'ActuatorLive.h'),
        ('Live.c', 'ActuatorLive.c'),
        ('Profile.cpp', 'ActuatorProfile.cpp'),
        ('NativeActuator.inc', 'NativeActuator.inc'),
    ]:
        shutil.copyfile(hap_dir / 'actuator' / original, gen / dest)
    (gen / 'ActuatorLive.c').write_text(
        (gen / 'ActuatorLive.c').read_text().replace('#include "Live.h"', '#include "ActuatorLive.h"')
    )
    shutil.copyfile(hap_dir / 'Native.cpp', gen / 'EldenHapticsNative.cpp')

    (gen / 'EldenHapticsFirmware.h').write_text(
        '#pragma once\nstatic const unsigned char elden_haptics_firmware[]={'
        + ','.join(hex(v) for v in fw_bytes) + '};\n'
    )
    # Phase 0 HARD LOCK: ELDEN_HAPTICS_HAS_LIMITS=0, max_gain={0,0}, zero physical actuation
    (gen / 'EldenHapticsCalibration.h').write_text(
        '#pragma once\n#include "Queue.h"\n#include "Budget.h"\n'
        '#define ELDEN_HAPTICS_HAS_LIMITS 0\n'
        '#define ELDEN_HAPTICS_BUS_HZ 400000\n'
        '#define ELDEN_HAPTICS_MIN_TEMP_CENTI 0\n'
        '#define ELDEN_HAPTICS_MAX_TEMP_CENTI 0\n'
        'static const uint8_t elden_haptics_max_gain[2]={0,0};\n'
        'static const EldenHapticsQueueLimits elden_haptics_limits={};\n'
        'static const EldenSharedBudgetLimits elden_haptics_shared_limits={};\n'
    )
    (gen / 'EldenHapticsCatalog.h').write_text(
        '#pragma once\n#include "Catalog.h"\n'
        '#define ELDEN_HAPTICS_HAS_CATALOG 0\n'
        '#define ELDEN_HAPTICS_EFFECT_COUNT 0\n'
        'static const EldenHapticsEffect *const elden_haptics_effects=nullptr;\n'
        'static const EldenRtpLimits elden_haptics_rtp_limits={};\n'
    )
    (gen / 'EldenActuatorCalibration.h').write_text(
        '#pragma once\n#include "ActuatorLive.h"\n'
        '#define ELDEN_HAPTICS_HAS_ACTUATOR 0\n'
        'static const EldenActuatorLimits elden_actuator_limits={};\n'
    )

    hap_incs = [gen, hap_dir, ROOT / 'soc/sm8750/include']

    # ---- 2. Compile EldenHaptics C & C++ units ----
    hap_objs = []
    for c_src in [
        gen / 'AwChip.c',
        gen / 'GeniCore.c',
        hap_dir / 'Bus.c',
        hap_dir / 'Platform.c',
        hap_dir / 'Queue.c',
        hap_dir / 'Mailbox.c',
        hap_dir / 'RtpStream.c',
        hap_dir / 'Budget.c',
        hap_dir / 'Catalog.c',
        hap_dir / 'Broker.c',
        hap_dir / 'SampleMap.c',
        hap_dir / 'WaveCompiler.c',
        hap_dir / 'WaveFeed.c',
        gen / 'ActuatorRing.c',
        gen / 'ActuatorLive.c',
    ]:
        o = out / ('hap_' + c_src.stem + '.o')
        hap_objs.append(compile_c(c_src, o, hap_incs, 'hap-' + c_src.stem))

    prof_o = out / 'hap_ActuatorProfile.o'
    compile_cxx_cc1(a.base_native, '/NativeHidInput.cpp', gen / 'ActuatorProfile.cpp', prof_o, hap_incs, out, 'hap-ActuatorProfile')
    verify_scalar_no_init(a.llvm, prof_o, out, 'hap-ActuatorProfile')
    hap_objs.append(prof_o)

    nat_raw_o = out / 'hap_EldenHapticsNative.raw.o'
    nat_o = out / 'hap_EldenHapticsNative.late.o'
    compile_cxx_cc1(a.base_native, '/NativeUfs.cpp', gen / 'EldenHapticsNative.cpp', nat_raw_o, hap_incs, out, 'hap-Native')
    run([
        a.llvm / 'llvm-objcopy',
        '--remove-section=__DATA,__mod_init_func',
        '--globalize-symbol=__GLOBAL__sub_I_EldenHapticsNative.cpp',
        nat_raw_o, nat_o,
    ], out, 'hap-Native-late')
    verify_scalar_no_init(a.llvm, nat_o, out, 'hap-Native')
    hap_objs.append(nat_o)

    hap_ar = out / 'libEldenHaptics.a'
    if hap_ar.exists():
        hap_ar.unlink()
    run(['ar', 'rcs', hap_ar, *hap_objs], out, 'hap-ar')
    print('libEldenHaptics.a OK:', sha(hap_ar), 'objs:', len(hap_objs))

    # ---- 3. Recompile ShengUfs.o with elden_haptics_stop_for_reboot() AT VERY FRONT of shutdown chain ----
    sdam_candidates = list((a.stage3_objs / 'ufs_src').glob('guard-*EldenSdamRecovery.inc'))
    if len(sdam_candidates) != 1:
        raise RuntimeError(f'Expected 1 Stage 3 EldenSdamRecovery.inc, found {sdam_candidates}')
    sdam_src = sdam_candidates[0].read_text()
    old_rb = (
        '  int rebootFlags=RB_QUICK;\n'
        '#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE\n'
        '  if(storeMode()==2)rebootFlags=0; // process shutdown and both VFS unmount stages\n'
        '#endif'
    )
    new_rb = (
        '  int rebootFlags=RB_QUICK;\n'
        '#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE\n'
        '  if(storeMode()==2)eldenShutdownPersistentData();\n'
        '#endif'
    )
    if 'eldenShutdownPersistentData' not in sdam_src:
        shutdown_anchor = 'static void eldenRecoveryShutdown(void){'
        if sdam_src.count(shutdown_anchor) != 1 or sdam_src.count(old_rb) != 1:
            raise RuntimeError('Unable to apply Stage 3 eldenShutdownPersistentData() fix to EldenSdamRecovery.inc')
        persist_helper = (
            '#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE\n'
            '#pragma pack(4)\n'
            'struct elden_vfsstatfs {\n'
            '  uint32_t f_bsize; size_t f_iosize;\n'
            '  uint64_t f_blocks,f_bfree,f_bavail,f_bused,f_files,f_ffree;\n'
            '  struct { int32_t val[2]; } f_fsid;\n'
            '  uint32_t f_owner; uint64_t f_flags;\n'
            '  char f_fstypename[16]; char f_mntonname[1024]; char f_mntfromname[1024];\n'
            '  uint32_t f_fssubtype; void *f_reserved[2];\n'
            '};\n'
            '#pragma pack()\n'
            'extern "C" {\n'
            '  int elden_data_reboot_fence(void);\n'
            '  void *vfs_context_kernel(void);\n'
            '  int vnode_lookup(const char *,int,void **,void *);\n'
            '  void *vnode_mount(void *);\n'
            '  int vnode_put(void *);\n'
            '  struct elden_vfsstatfs *vfs_statfs(void *);\n'
            '  int vfs_unmountbyfsid(void *,int,void *);\n'
            '}\n'
            'static int eldenUnmountMountPath(const char *path,const char *expectFs,bool writableOnly){\n'
            '  void *ctx=vfs_context_kernel();if(!ctx)return 22;\n'
            '  int lastErr=0;\n'
            '  for(unsigned iter=0;iter<4;iter++){\n'
            '    void *vp=nullptr;int err=vnode_lookup(path,0x01,&vp,ctx);\n'
            '    if(err||!vp)return iter?0:err;\n'
            '    void *mp=vnode_mount(vp);struct elden_vfsstatfs *sf=mp?vfs_statfs(mp):nullptr;\n'
            '    bool match=sf&&!strcmp(sf->f_fstypename,expectFs)&&(!writableOnly||!(sf->f_flags&1ULL));\n'
            '    struct { int32_t val[2]; } fsid={{0,0}};if(match){fsid.val[0]=sf->f_fsid.val[0];fsid.val[1]=sf->f_fsid.val[1];}\n'
            '    vnode_put(vp);\n'
            '    if(!match)return lastErr;\n'
            '    lastErr=vfs_unmountbyfsid(&fsid,0x00080000,ctx);\n'
            '    char line[160];snprintf(line,sizeof(line),"\\nELDEN_DATA UNMOUNT path=%s fs=%s err=%d\\n",path,expectFs,lastErr);eldenSdamLog(line);\n'
            '    if(lastErr||writableOnly)return lastErr;\n'
            '  }\n'
            '  return lastErr;\n'
            '}\n'
            'static void eldenShutdownPersistentData(void){\n'
            '  static const char *const overlays[]={"/System/Library/xpc","/usr/libexec","/usr/sbin","/System/Library/CoreServices"};\n'
            '  for(unsigned i=0;i<sizeof(overlays)/sizeof(overlays[0]);i++)(void)eldenUnmountMountPath(overlays[i],"bindfs",false);\n'
            '  int derr=eldenUnmountMountPath("/private/var","apfs",true);\n'
            '  if(derr){char line[128];snprintf(line,sizeof(line),"\\nELDEN_DATA UNMOUNT_WARN path=/private/var err=%d\\n",derr);eldenSdamLog(line);}\n'
            '  (void)elden_data_reboot_fence();\n'
            '}\n'
            '#endif\n'
        )
        sdam_src = sdam_src.replace(shutdown_anchor, persist_helper + shutdown_anchor, 1)
        sdam_src = sdam_src.replace(old_rb, new_rb, 1)
    if 'eldenShutdownPersistentData()' not in sdam_src or 'rebootFlags=0' in sdam_src:
        raise RuntimeError('EldenSdamRecovery.inc must use eldenShutdownPersistentData() + RB_QUICK (never rebootFlags=0)')
    anchor = '  (void)elden_ufs_idle_stop();'
    if sdam_src.count(anchor) != 1:
        anchor = '  elden_ufs_wait_shutdown();'
    new_sdam = out / 'EldenSdamRecovery.inc'
    new_sdam.write_text(
        'extern "C" int elden_haptics_stop_for_reboot(void);\n'
        'extern "C" int elden_wake_stop_for_reboot(void);\n'
        'extern "C" int elden_camera_stop_for_reboot(void);\n'
        'extern "C" int elden_motion_stop_for_reboot(void);\n'
        'extern "C" int elden_rtc_stop_for_reboot(void);\n'
        + sdam_src.replace(
            anchor,
            '  (void)elden_haptics_stop_for_reboot();\n'
            '  (void)elden_wake_stop_for_reboot();\n'
            '  (void)elden_camera_stop_for_reboot();\n'
            '  (void)elden_motion_stop_for_reboot();\n'
            '  int rtcStop=elden_rtc_stop_for_reboot();\n'
            '  eldenSdamLog(rtcStop?"\\nELDEN_RTC stop unconfirmed; maps retained to reset\\n":"\\nELDEN_RTC stopped; maps retained\\n");\n'
            + anchor,
        )
    )

    pwr_src = (ROOT / 'scripts/driver-patches/EldenPowerStartup.inc').read_text()
    pwr_anchor = '        sheng_adsp_probe();'
    if pwr_src.count(pwr_anchor) != 1:
        raise RuntimeError('Expected unique sheng_adsp_probe() in EldenPowerStartup.inc')
    new_pwr = out / 'EldenPowerStartup.inc'
    new_pwr.write_text(
        'extern "C" void elden_motion_w2_prepare(void);\n'
        'extern "C" void elden_motion_w2_start(void);\n'
        'extern "C" void elden_camera_w3_start(void);\n'
        'extern "C" void elden_wake_w3_start(void);\n'
        'extern "C" void elden_haptics_native_start(void);\n'
        + pwr_src.replace(
            pwr_anchor,
            '        elden_motion_w2_prepare();\n'
            '        sheng_adsp_probe();\n'
            '        elden_motion_w2_start();\n'
            '        elden_camera_w3_start();\n'
            '        elden_wake_w3_start();\n'
            '        elden_haptics_native_start();',
        )
    )

    ov = json.loads((a.stage3_objs / 'ShengUfs.overlay.json').read_text())
    def patch_ufs_ov(nodes):
        for n in nodes:
            if n.get('type') == 'file':
                if n.get('name', '').endswith('/EldenSdamRecovery.inc'):
                    n['external-contents'] = str(new_sdam)
                elif n.get('name', '').endswith('/EldenPowerStartup.inc'):
                    n['external-contents'] = str(new_pwr)
            if 'contents' in n:
                patch_ufs_ov(n['contents'])
    patch_ufs_ov(ov['roots'])
    ov['fallthrough'] = True
    ov_p = out / 'ShengUfs.overlay.json'
    ov_p.write_text(json.dumps(ov))

    res = json.loads((a.base_native / 'build/results.json').read_text())
    cap = json.loads((a.base_native / 'capture.json').read_text())
    ufs_idx = next(i for i, j in enumerate(cap['jobs']) if j['file'].endswith('/NativeUfs.cpp'))
    ucmd = list(res[str(ufs_idx)]['command'])
    ucmd[ucmd.index('-ivfsoverlay') + 1] = str(ov_p)
    new_ufs = out / 'ShengUfs.o'
    ucmd[ucmd.index('-o') + 1] = str(new_ufs)
    ins = ucmd.index('-cc1') + 1
    ucmd = (
        ucmd[:ins]
        + ['-D', 'ELDEN_DATA_STORE=1', '-I', str(out), '-I', str(ROOT / 'scripts/driver-patches'), '-I', str(ROOT / 'drivers'), '-I', str(ROOT / 'package')]
        + ucmd[ins:]
    )
    ufs_cwd = Path('/root/elden-r86-work/clean-bt-kernel-linux2/units/working/ShengUfs')
    if not ufs_cwd.exists():
        ufs_cwd = out
    run(ucmd, out, 'shengufs-compile', ufs_cwd)
    print('ShengUfs.o OK:', sha(new_ufs))

    # ---- 4. Patch libShengUfs.a & link native.macho over W3 parent kernel ----
    lcmd = json.loads((a.parent / 'link-command.json').read_text())

    def replace_ar(suffix, repl, label):
        args = [s for s in lcmd if s.startswith('-Wl,-force_load,') and s.endswith('/' + suffix)]
        if len(args) != 1:
            raise RuntimeError(f'Expected unique archive {suffix}, got {args}')
        old = Path(args[0].split(',', 2)[2])
        names = [n for n in subprocess.check_output(['ar', 't', str(old)], text=True).splitlines() if not n.startswith('__.SYMDEF')]
        d = out / label
        d.mkdir(exist_ok=True)
        for n in names:
            data = repl[n].read_bytes() if n in repl else subprocess.check_output(['ar', 'p', str(old), n])
            (d / n).write_bytes(data)
        ar = d / suffix
        if ar.exists():
            ar.unlink()
        run(['ar', 'rcs', ar, *names], out, label + '-ar', d)
        lcmd[lcmd.index(args[0])] = '-Wl,-force_load,' + str(ar)

    replace_ar('libShengUfs.a', {'ShengUfs.o': new_ufs}, 'ufs')

    lcmd[lcmd.index('-o') + 1] = str(out / 'native.macho')
    lcmd += ['-Wl,-force_load,' + str(hap_ar)]
    (out / 'link-command.json').write_text(json.dumps(lcmd, indent=2) + '\n')
    run(lcmd, out, 'native-link', out)
    print('native.macho OK:', sha(out / 'native.macho'))

    orig_meta = json.loads((a.parent / 'kernel.json').read_text())
    plan = json.loads((ROOT / 'profiles/v91/image-build/plan.json').read_text())['prelink']
    pre = [
        sys.executable, a.prelink_tool / 'emit_prelink.py',
        '--kernel', out / 'native.macho',
        '--prelinked', a.original_kernelcache,
        '--slide=' + str(orig_meta['slide']),
        '--output', out / 'kernel.macho',
    ]
    for n in plan['roots']:
        pre += ['--root', n]
    for n in plan['early_security_initializers']:
        pre += ['--early-security-init', n]
    run(pre, out, 'prelink', out)
    meta = json.loads((out / 'kernel.json').read_text())
    cnt = verify_original_executables(out / 'kernel.macho', meta, orig_meta['original_executable_sha256'])
    print('kernel.macho OK:', sha(out / 'kernel.macho'), 'apple_regions:', cnt)
    (out / 'result.json').write_text(json.dumps({
        'passed': True,
        'native_sha256': sha(out / 'native.macho'),
        'kernel_sha256': sha(out / 'kernel.macho'),
        'original_regions_preserved': cnt,
        'parent_kernel_sha256': orig_meta.get('candidate_sha256'),
        'haptics_archive_sha256': sha(hap_ar),
        'sheng_ufs_sha256': sha(new_ufs),
        'firmware_sha256': EXPECTED_FW_SHA256,
        'elden_haptics_has_limits': 0,
        'max_gain': [0, 0],
        'zero_audio_speaker_plugin_gpu': True,
        'full_asset_source_closure': False,
    }, indent=2) + '\n')


if __name__ == '__main__':
    main()
