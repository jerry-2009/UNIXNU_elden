"""Build & link Stage 5 Window 3 (default-off EldenCamera with ELDEN_SMMU_WITH_CAMERA=1
and SharedI2c10 + default-off EldenWake 0x50:13/11 & PowerOwner) over Stage 5 W2 (r3) on WSL Ubuntu-22.04.
Strict redlines: zero audio/speaker, zero haptics/motor, zero GPU."""
from pathlib import Path
import argparse, hashlib, importlib.util, json, re, subprocess, sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from link_v91_kernel import verify_original_executables
from replay_xnu_objects import sections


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


def verify_scalar_no_init(llvm: Path, obj: Path, out: Path, label: str, allow_manual_init=False):
    dis = run([llvm / 'llvm-objdump', '--disassemble', '--no-show-raw-insn', obj], out, label + '-asm')
    ops = re.findall(r'^\s*[0-9a-fA-F]+:\s+(.+)$', dis, re.M)
    if not ops or any(re.search(r'\b[vsdqhb][0-9]+(?:\b|\.)', s) for s in ops):
        raise RuntimeError(f'Non-scalar FP/SIMD instruction in {label}: {obj}')
    if not allow_manual_init and any(k.endswith('/__mod_init_func') for k in sections(obj)):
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
    p.add_argument('--llvm', type=Path, default=Path('/root/llvm-20/bin'))
    p.add_argument('--prelink-tool', type=Path, required=True)
    p.add_argument('--original-kernelcache', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()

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

    cam_dir = ROOT / 'drivers/EldenCamera'
    wake_dir = ROOT / 'drivers/EldenWake'
    smmu_dir = ROOT / 'drivers/EldenSmmu'
    motion_dir = ROOT / 'drivers/EldenMotion'
    wifi_dir = ROOT / 'drivers/EldenWifi'
    nvt_dir = ROOT / 'drivers/EldenNvt36536'
    bl_dir = ROOT / 'drivers/EldenBacklight'

    gen = out / 'gen'
    gen.mkdir(exist_ok=True)

    # ---- 1. Derive all EldenCamera generated sources/headers ----
    def srgb_byte(i: int) -> int:
        q = i / 255.0
        v = 12.92 * q if q <= 0.0031308 else 1.055 * (q ** (1.0 / 2.4)) - 0.055
        return int(v * 255.0 + 0.5)
    lut_vals = ','.join(str(srgb_byte(i)) for i in range(256))
    (gen / 'Raw10Srgb.inc').write_text(
        f'static const uint8_t elden_raw10_srgb[256]={{{lut_vals}}};\n', encoding='utf-8'
    )
    core_bytes, _ = load_mod(cam_dir / 'Source.py', 'cam_source').sources()
    (gen / 'Core.c').write_bytes(core_bytes)
    pwr_bytes, _ = load_mod(cam_dir / 'PowerSource.py', 'cam_power_source').derive()
    (gen / 'PowerRegulator.inc').write_bytes(pwr_bytes)
    for mod_name, fn_name in [
        ('CciSource.py', 'sources'),
        ('ClockSource.py', 'derive'),
        ('DmaSource.py', 'derive'),
        ('PipelineSource.py', 'derive'),
    ]:
        res = getattr(load_mod(cam_dir / mod_name, mod_name[:-3]), fn_name)()
        for fname, content in res[0].items():
            (gen / fname).write_bytes(content if isinstance(content, bytes) else content.encode())

    cam_incs = [gen, cam_dir, smmu_dir, smmu_dir / 'upstream', motion_dir, wifi_dir, ROOT / 'soc/sm8750/include']

    # ---- 2. Compile EldenCamera C & C++ units ----
    cam_objs = []
    for c_src in [
        gen / 'Core.c',
        cam_dir / 'Board.c',
        cam_dir / 'CaptureBinding.c',
        cam_dir / 'CaptureSession.c',
        cam_dir / 'Cci.c',
        cam_dir / 'Clock.c',
        cam_dir / 'DmaBinding.c',
        cam_dir / 'Pipeline.c',
        cam_dir / 'Power.c',
        cam_dir / 'PowerBinding.c',
        cam_dir / 'PowerBus.c',
        cam_dir / 'Raw10.c',
        cam_dir / 'SensorBinding.c',
    ]:
        o = out / ('cam_' + c_src.stem + '.o')
        cam_objs.append(compile_c(c_src, o, cam_incs, 'cam-' + c_src.stem))

    for cpp_name in ['FrameOutput.cpp', 'NativeCci.cpp', 'NativeClocks.cpp', 'NativeDma.cpp', 'NativePipeline.cpp', 'Service.cpp', 'W3CameraProbe.cpp']:
        o = out / ('cam_' + Path(cpp_name).stem + '.o')
        if cpp_name == 'Service.cpp':
            raw_o = out / 'cam_Service.raw.o'
            compile_cxx_cc1(a.base_native, '/NativeHidInput.cpp', cam_dir / cpp_name, raw_o, cam_incs, out, 'cam-Service')
            run([
                a.llvm / 'llvm-objcopy',
                '--remove-section=__DATA,__mod_init_func',
                '--globalize-symbol=__GLOBAL__sub_I_Service.cpp',
                raw_o, o,
            ], out, 'cam-Service-late')
        else:
            compile_cxx_cc1(a.base_native, '/NativeHidInput.cpp', cam_dir / cpp_name, o, cam_incs, out, 'cam-' + Path(cpp_name).stem)
        verify_scalar_no_init(a.llvm, o, out, 'cam-' + Path(cpp_name).stem)
        cam_objs.append(o)

    cam_ar = out / 'libEldenCamera.a'
    if cam_ar.exists():
        cam_ar.unlink()
    run(['ar', 'rcs', cam_ar, *cam_objs], out, 'cam-ar')
    print('libEldenCamera.a OK:', sha(cam_ar), 'objs:', len(cam_objs))

    # ---- 3. Compile EldenWake C & C++ units (default-off, zero sync self-ack) ----
    wake_incs = [wake_dir, nvt_dir, ROOT / 'soc/sm8750/include']
    wake_objs = []
    for c_name in ['Flow.c', 'Gesture.c', 'Irq.c', 'PowerOwner.c']:
        o = out / ('wake_' + Path(c_name).stem + '.o')
        wake_objs.append(compile_c(wake_dir / c_name, o, wake_incs, 'wake-' + Path(c_name).stem))
    nat_irq_o = out / 'wake_NativeIrq.o'
    compile_cxx_cc1(a.base_native, '/NativeHidInput.cpp', wake_dir / 'NativeIrq.cpp', nat_irq_o, wake_incs, out, 'wake-NativeIrq')
    verify_scalar_no_init(a.llvm, nat_irq_o, out, 'wake-NativeIrq')
    wake_objs.append(nat_irq_o)
    w3_wake_o = out / 'wake_W3WakeProbe.o'
    compile_cxx_cc1(a.base_native, '/NativeHidInput.cpp', wake_dir / 'W3WakeProbe.cpp', w3_wake_o, wake_incs, out, 'wake-W3WakeProbe')
    verify_scalar_no_init(a.llvm, w3_wake_o, out, 'wake-W3WakeProbe')
    wake_objs.append(w3_wake_o)

    wake_ar = out / 'libEldenWake.a'
    if wake_ar.exists():
        wake_ar.unlink()
    run(['ar', 'rcs', wake_ar, *wake_objs], out, 'wake-ar')
    print('libEldenWake.a OK:', sha(wake_ar), 'objs:', len(wake_objs))

    # ---- 4. Derive & compile SharedI2c10 backlight/SE2 objects (variant='pd-power') ----
    bl_gen = gen / 'backlight'
    bl_gen.mkdir(exist_ok=True)
    sbus_data, _ = load_mod(cam_dir / 'SharedBusSource.py', 'cam_shared_bus').derive('pd-power')
    for fname, content in sbus_data.items():
        (bl_gen / fname).write_text(content, encoding='utf-8')
    bl_incs = [bl_gen, bl_dir, ROOT / 'profiles/v91/sources/backlight', ROOT / 'profiles/v91/sources/backlight-generated', ROOT / 'drivers/EldenPmicGlink', cam_dir, ROOT / 'package', ROOT / 'soc/sm8750/include']
    bl_plat_o = compile_c(bl_gen / 'Platform.c', out / 'bl_Platform.o', bl_incs, 'bl-Platform')
    bl_rt_raw_o = out / 'bl_BacklightRuntime.raw.o'
    bl_rt_o = out / 'bl_BacklightRuntime.late.o'
    compile_cxx_cc1(a.base_native, '/NativeHidInput.cpp', bl_gen / 'BacklightRuntime.cpp', bl_rt_raw_o, bl_incs, out, 'bl-BacklightRuntime')
    run([
        a.llvm / 'llvm-objcopy',
        '--remove-section=__DATA,__mod_init_func',
        '--globalize-symbol=__GLOBAL__sub_I_BacklightRuntime.cpp',
        bl_rt_raw_o, bl_rt_o,
    ], out, 'bl-BacklightRuntime-late')
    verify_scalar_no_init(a.llvm, bl_rt_o, out, 'bl-BacklightRuntime')
    print('SharedI2c10 backlight OK:', sha(bl_plat_o), sha(bl_rt_o))

    # ---- 5. Recompile SmmuNativeBinding.o with ELDEN_SMMU_WITH_CAMERA=1 ----
    smmu_incs = [gen, smmu_dir, smmu_dir / 'upstream', cam_dir, motion_dir, wifi_dir, ROOT / 'package', ROOT / 'soc/sm8750/include']
    smmu_objs = []
    for name, src, defs in [
        ('BootRoute', smmu_dir / 'BootRoute.c', None),
        ('Select', smmu_dir / 'Select.c', None),
        ('Domain', smmu_dir / 'Domain.c', None),
        ('DmaTables', smmu_dir / 'DmaTables.c', None),
        ('Shared', smmu_dir / 'Shared.c', None),
        ('Peripheral', smmu_dir / 'Peripheral.c', ['ELDEN_SMMU_WITH_CAMERA=1']),
        ('DmaArena', wifi_dir / 'DmaArena.c', None),
        ('Smmu4K', smmu_dir / 'upstream/EldenWifiSmmu4K.c', None),
        ('Smmu4KAudit', smmu_dir / 'upstream/EldenWifiSmmu4KAudit.c', None),
        ('Smmu4KContext', smmu_dir / 'upstream/EldenWifiSmmu4KContext.c', None),
        ('Smmu4KProgram', smmu_dir / 'upstream/EldenWifiSmmu4KProgram.c', None),
        ('Smmu4KTableMemory', smmu_dir / 'upstream/EldenWifiSmmu4KTableMemory.c', None),
    ]:
        smmu_objs.append(compile_c(src, out / ('smmu_' + name + '.o'), smmu_incs, 'smmu-' + name, extra_defines=defs))
    dmamem_cpp = gen / 'DmaMemory.cpp'
    dmamem_cpp.write_bytes(load_mod(smmu_dir / 'PrefaultSource.py', 'prefault_source').source())
    dmamem_o = out / 'smmu_DmaMemory.o'
    compile_cxx_cc1(a.base_native, '/NativeHidInput.cpp', dmamem_cpp, dmamem_o, smmu_incs, out, 'smmu-DmaMemory')
    verify_scalar_no_init(a.llvm, dmamem_o, out, 'smmu-DmaMemory')
    smmu_objs.append(dmamem_o)
    shnat_o = out / 'smmu_SharedNative.o'
    compile_cxx_cc1(a.base_native, '/NativeHidInput.cpp', smmu_dir / 'SharedNative.cpp', shnat_o, smmu_incs, out, 'smmu-SharedNative')
    verify_scalar_no_init(a.llvm, shnat_o, out, 'smmu-SharedNative')
    smmu_objs.append(shnat_o)
    (gen / 'EldenWifiDmaArena.h').write_bytes((wifi_dir / 'DmaArena.h').read_bytes())
    native_cpp = gen / 'Native.cpp'
    native_cpp.write_bytes(load_mod(smmu_dir / 'DmaNativeSource.py', 'dma_native_source').source())
    native_o = out / 'smmu_Native.o'
    compile_cxx_cc1(a.base_native, '/NativeHidInput.cpp', native_cpp, native_o, smmu_incs, out, 'smmu-Native',
                    extra_defines=['ELDEN_SMMU_WITH_CAMERA=1'])
    verify_scalar_no_init(a.llvm, native_o, out, 'smmu-Native')
    smmu_objs.append(native_o)
    smmu_binding_o = out / 'SmmuNativeBinding.o'
    run(['ld', '-r', '-arch', 'arm64', '-platform_version', 'ios', '17.0', '17.0', '-o', smmu_binding_o, *smmu_objs], out, 'smmu-reloc-link')
    print('SmmuNativeBinding.o (with camera 0x1c00) OK:', sha(smmu_binding_o))

    # ---- 6. Compile updated EldenNvt36536 Platform.c + Protocol.c (0x50:13/11) ----
    nvt_incs = [nvt_dir, smmu_dir, ROOT / 'profiles/v91/reconstruction/cores/QcomGeniSpi', ROOT / 'package', ROOT / 'soc/sm8750/include']
    nvt_plat_o = compile_c(nvt_dir / 'Platform.c', out / 'nvt_Platform.o', nvt_incs, 'nvt-Platform')
    nvt_prot_o = compile_c(nvt_dir / 'Protocol.c', out / 'nvt_Protocol.o', nvt_incs, 'nvt-Protocol')
    print('nvt Platform/Protocol OK:', sha(nvt_plat_o), sha(nvt_prot_o))

    # ---- 7. Recompile ShengUfs.o with W3 startup + strict shutdown order ----
    sdam_candidates = list((a.stage3_objs / 'ufs_src').glob('guard-*EldenSdamRecovery.inc'))
    if len(sdam_candidates) != 1:
        raise RuntimeError(f'Expected 1 Stage 3 EldenSdamRecovery.inc, found {sdam_candidates}')
    sdam_src = sdam_candidates[0].read_text()
    anchor = '  (void)elden_ufs_idle_stop();'
    if sdam_src.count(anchor) != 1:
        anchor = '  elden_ufs_wait_shutdown();'
    new_sdam = out / 'EldenSdamRecovery.inc'
    new_sdam.write_text(
        'extern "C" int elden_wake_stop_for_reboot(void);\n'
        'extern "C" int elden_camera_stop_for_reboot(void);\n'
        'extern "C" int elden_motion_stop_for_reboot(void);\n'
        'extern "C" int elden_rtc_stop_for_reboot(void);\n'
        + sdam_src.replace(
            anchor,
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
        + pwr_src.replace(
            pwr_anchor,
            '        elden_motion_w2_prepare();\n'
            '        sheng_adsp_probe();\n'
            '        elden_motion_w2_start();\n'
            '        elden_camera_w3_start();\n'
            '        elden_wake_w3_start();',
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

    # ---- 8. Patch archives & link over Stage 5 W2 (r3) parent kernel ----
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
    replace_ar('libEldenBacklight.a', {'Platform.o': bl_plat_o, 'BacklightRuntime.late.o': bl_rt_o}, 'backlight')
    replace_ar('libEldenPcie.a', {'SmmuNativeBinding.o': smmu_binding_o}, 'pcie')
    replace_ar('libNativeLegacyDisplay.late.a', {'EldenNvtPlatform.o': nvt_plat_o, 'EldenNvtProtocol.o': nvt_prot_o}, 'display')

    lcmd[lcmd.index('-o') + 1] = str(out / 'native.macho')
    lcmd += ['-Wl,-force_load,' + str(cam_ar), '-Wl,-force_load,' + str(wake_ar)]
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
        'camera_archive_sha256': sha(cam_ar),
        'wake_archive_sha256': sha(wake_ar),
        'smmu_binding_cam_sha256': sha(smmu_binding_o),
        'backlight_shared_rt_sha256': sha(bl_rt_o),
        'nvt_platform_sha256': sha(nvt_plat_o),
        'nvt_protocol_sha256': sha(nvt_prot_o),
        'sheng_ufs_sha256': sha(new_ufs),
        'zero_audio_haptics_gpu': True,
        'full_asset_source_closure': False,
    }, indent=2) + '\n')


if __name__ == '__main__':
    main()
