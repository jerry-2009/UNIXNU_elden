"""Build & link Stage 5 Window 2 (Shared Early SMMU 0x1401 + ADSP Sensor Session + EldenMotion)
over the Stage 5 Window 1 (r7) parent kernel on WSL Ubuntu-22.04."""
from pathlib import Path
import argparse, hashlib, importlib.util, json, re, shutil, subprocess, sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from link_v91_kernel import verify_original_executables
from replay_xnu_objects import global_symbols, sections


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
                    extra_includes, out: Path, label: str, extra_defines=None, extra_overlay=None):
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
        if extra_overlay:
            def patch_ov(nodes):
                for n in nodes:
                    if n.get('type') == 'file':
                        for suf, target in extra_overlay.items():
                            if n.get('name', '').endswith(suf):
                                n['external-contents'] = str(target)
                    if 'contents' in n:
                        patch_ov(n['contents'])
            patch_ov(ov['roots'])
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

    def compile_c(src: Path, obj: Path, includes, label: str):
        cmd = list(cbase)
        for inc in includes:
            cmd += ['-I', str(inc)]
        cmd += [src, '-o', obj]
        run(cmd, out, label + '-compile')
        verify_scalar_no_init(a.llvm, obj, out, label)
        return obj

    smmu_dir = ROOT / 'drivers/EldenSmmu'
    motion_dir = ROOT / 'drivers/EldenMotion'
    wifi_dir = ROOT / 'drivers/EldenWifi'
    nvt_dir = ROOT / 'drivers/EldenNvt36536'
    pmic_dir = ROOT / 'drivers/EldenPmicGlink'

    # ---- 1. Derive generated sources (TouchRoute, DmaMemory, Native, QRTR, Core/Hid/Ssc) ----
    gen = out / 'gen'
    gen.mkdir(exist_ok=True)

    # 1a. Touch route checker (EldenNvtDmaRoute.c)
    touch_mod = load_mod(smmu_dir / 'TouchSource.py', 'touch_source')
    (gen / 'EldenSmmuBootRoute.h').write_bytes((smmu_dir / 'BootRoute.h').read_bytes())
    touch_c = gen / 'EldenNvtDmaRoute.c'
    touch_c.write_bytes(touch_mod.route())
    nvt_route_o = compile_c(touch_c, out / 'EldenNvtDmaRoute.o', [gen, nvt_dir, smmu_dir, ROOT / 'package', ROOT / 'soc/sm8750/include'], 'nvt-route')
    print('EldenNvtDmaRoute.o OK:', sha(nvt_route_o))

    # 1b. Shared SMMU + legacy Wi-Fi SMMU objects -> SmmuNativeBinding.o
    smmu_objs = []
    for name, src in [
        ('BootRoute', smmu_dir / 'BootRoute.c'),
        ('Select', smmu_dir / 'Select.c'),
        ('Domain', smmu_dir / 'Domain.c'),
        ('DmaTables', smmu_dir / 'DmaTables.c'),
        ('Shared', smmu_dir / 'Shared.c'),
        ('Peripheral', smmu_dir / 'Peripheral.c'),
        ('DmaArena', wifi_dir / 'DmaArena.c'),
        ('Smmu4K', smmu_dir / 'upstream/EldenWifiSmmu4K.c'),
        ('Smmu4KAudit', smmu_dir / 'upstream/EldenWifiSmmu4KAudit.c'),
        ('Smmu4KContext', smmu_dir / 'upstream/EldenWifiSmmu4KContext.c'),
        ('Smmu4KProgram', smmu_dir / 'upstream/EldenWifiSmmu4KProgram.c'),
        ('Smmu4KTableMemory', smmu_dir / 'upstream/EldenWifiSmmu4KTableMemory.c'),
    ]:
        smmu_objs.append(compile_c(src, out / (name + '.o'), [smmu_dir, smmu_dir / 'upstream', motion_dir, wifi_dir, ROOT / 'package', ROOT / 'soc/sm8750/include'], 'smmu-' + name))

    # Prefault DmaMemory.cpp
    prefault_mod = load_mod(smmu_dir / 'PrefaultSource.py', 'prefault_source')
    dmamem_cpp = gen / 'DmaMemory.cpp'
    dmamem_cpp.write_bytes(prefault_mod.source())
    dmamem_o = out / 'DmaMemory.o'
    compile_cxx_cc1(a.base_native, '/NativeHidInput.cpp', dmamem_cpp, dmamem_o, [smmu_dir, smmu_dir / 'upstream'], out, 'smmu-DmaMemory')
    verify_scalar_no_init(a.llvm, dmamem_o, out, 'smmu-DmaMemory')
    smmu_objs.append(dmamem_o)

    # SharedNative.cpp
    shnat_o = out / 'SharedNative.o'
    compile_cxx_cc1(a.base_native, '/NativeHidInput.cpp', smmu_dir / 'SharedNative.cpp', shnat_o, [smmu_dir, smmu_dir / 'upstream'], out, 'smmu-SharedNative')
    verify_scalar_no_init(a.llvm, shnat_o, out, 'smmu-SharedNative')
    smmu_objs.append(shnat_o)

    # Native.cpp (with W2SharedBridge.inc + DmaNative.inc via DmaNativeSource.py)
    dmanat_mod = load_mod(smmu_dir / 'DmaNativeSource.py', 'dma_native_source')
    (gen / 'EldenWifiDmaArena.h').write_bytes((wifi_dir / 'DmaArena.h').read_bytes())
    native_cpp = gen / 'Native.cpp'
    native_cpp.write_bytes(dmanat_mod.source())
    native_o = out / 'Native.o'
    compile_cxx_cc1(a.base_native, '/NativeHidInput.cpp', native_cpp, native_o, [gen, smmu_dir, smmu_dir / 'upstream', motion_dir, wifi_dir], out, 'smmu-Native')
    verify_scalar_no_init(a.llvm, native_o, out, 'smmu-Native')
    smmu_objs.append(native_o)

    smmu_binding_o = out / 'SmmuNativeBinding.o'
    run(['ld', '-r', '-arch', 'arm64', '-platform_version', 'ios', '17.0', '17.0', '-o', smmu_binding_o, *smmu_objs], out, 'smmu-reloc-link')
    print('SmmuNativeBinding.o OK:', sha(smmu_binding_o))

    # ---- 2. QRTR upgrades (ShengQrtr.o + QcomQrtr.o) for sole ADSP IPCRTR router ----
    qrtr_mod = load_mod(motion_dir / 'QrtrSource.py', 'qrtr_source')
    qrtr_data, _ = qrtr_mod.derive()
    qrtr_gen = gen / 'qrtr'
    qrtr_gen.mkdir(exist_ok=True)
    for fname, content in qrtr_data.items():
        (qrtr_gen / fname).write_text(content, encoding='utf-8')
    qcom_qrtr_o = compile_c(qrtr_gen / 'QcomQrtr.c', out / 'QcomQrtr.o', [qrtr_gen, pmic_dir, motion_dir], 'qrtr-QcomQrtr')
    sheng_qrtr_o = compile_c(qrtr_gen / 'ShengQrtr.c', out / 'ShengQrtr.o', [qrtr_gen, pmic_dir, motion_dir], 'qrtr-ShengQrtr')
    print('ShengQrtr.o + QcomQrtr.o OK:', sha(sheng_qrtr_o), sha(qcom_qrtr_o))

    # ---- 3. EldenMotion core + HID + Orientation + NativeMemory + QrtrPorts + W2MotionProbe ----
    mot_gen = gen / 'motion'
    mot_gen.mkdir(exist_ok=True)
    core_mod = load_mod(motion_dir / 'Source.py', 'motion_core_source')
    core_src, core_hdr, _ = core_mod.derive()
    (mot_gen / 'SscPrivate.h').write_text(core_hdr, encoding='utf-8')
    (mot_gen / 'Core.c').write_text(core_src, encoding='utf-8')

    hid_mod = load_mod(motion_dir / 'HidSource.py', 'motion_hid_source')
    (mot_gen / 'MotionDescriptors.inc').write_bytes(hid_mod.descriptors())

    motion_objs = []
    motion_inc = [mot_gen, motion_dir, qrtr_gen, pmic_dir, smmu_dir, smmu_dir / 'upstream']
    # Compile generated Core.c if present
    for c_cand in sorted(mot_gen.glob('*.c')):
        motion_objs.append(compile_c(c_cand, out / ('mot-gen-' + c_cand.stem + '.o'), motion_inc, 'mot-' + c_cand.stem))
    for name, src in [
        ('Hid', motion_dir / 'Hid.c'),
        ('Orientation', motion_dir / 'Orientation.c'),
        ('QrtrPorts', motion_dir / 'QrtrPorts.c'),
    ]:
        motion_objs.append(compile_c(src, out / ('mot-' + name + '.o'), motion_inc, 'mot-' + name))

    # NativeMemory.cpp (ADSP sensor contiguous WB+NC memory & 4K table builder)
    natmem_o = out / 'NativeMemory.o'
    compile_cxx_cc1(a.base_native, '/NativeHidInput.cpp', motion_dir / 'NativeMemory.cpp', natmem_o, motion_inc, out, 'mot-NativeMemory')
    verify_scalar_no_init(a.llvm, natmem_o, out, 'mot-NativeMemory')
    motion_objs.append(natmem_o)

    # W2MotionProbe.cpp
    probe_o = out / 'W2MotionProbe.o'
    compile_cxx_cc1(a.base_native, '/NativeHidInput.cpp', motion_dir / 'W2MotionProbe.cpp', probe_o, motion_inc, out, 'mot-W2MotionProbe')
    verify_scalar_no_init(a.llvm, probe_o, out, 'mot-W2MotionProbe')
    motion_objs.append(probe_o)

    motion_ar = out / 'libEldenMotion.a'
    if motion_ar.exists():
        motion_ar.unlink()
    run(['ar', 'rcs', motion_ar, *motion_objs], out, 'motion-ar')
    print('libEldenMotion.a OK:', sha(motion_ar))

    # ---- 4. Recompile ShengUfs.o with W2 motion prepare/start + reboot stop hooks ----
    sdam_candidates = list((a.stage3_objs / 'ufs_src').glob('guard-*EldenSdamRecovery.inc'))
    if len(sdam_candidates) != 1:
        raise RuntimeError(f'Expected 1 Stage 3 EldenSdamRecovery.inc, found {sdam_candidates}')
    sdam_src = sdam_candidates[0].read_text()
    anchor = '  (void)elden_ufs_idle_stop();'
    if sdam_src.count(anchor) != 1:
        anchor = '  elden_ufs_wait_shutdown();'
    new_sdam = out / 'EldenSdamRecovery.inc'
    new_sdam.write_text(
        'extern "C" int elden_motion_stop_for_reboot(void);\n'
        'extern "C" int elden_rtc_stop_for_reboot(void);\n'
        + sdam_src.replace(
            anchor,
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
        + pwr_src.replace(
            pwr_anchor,
            '        elden_motion_w2_prepare();\n'
            '        sheng_adsp_probe();\n'
            '        elden_motion_w2_start();',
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

    # ---- 5. Patch archives & link native.macho ----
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
    replace_ar('libNativeLegacyDisplay.late.a', {'EldenNvtDmaRoute.o': nvt_route_o}, 'display')
    replace_ar('libEldenPcie.a', {'SmmuNativeBinding.o': smmu_binding_o}, 'pcie')
    replace_ar('libEldenAdspRuntime.a', {'ShengQrtr.o': sheng_qrtr_o, 'QcomQrtr.o': qcom_qrtr_o}, 'adsp')

    lcmd[lcmd.index('-o') + 1] = str(out / 'native.macho')
    lcmd += ['-Wl,-force_load,' + str(motion_ar)]
    (out / 'link-command.json').write_text(json.dumps(lcmd, indent=2) + '\n')
    run(lcmd, out, 'native-link', out)
    print('native.macho OK:', sha(out / 'native.macho'))

    # ---- 6. Prelink with XnuPrelink & verify all 30/30 original Apple executable regions ----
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
        'smmu_binding_sha256': sha(smmu_binding_o),
        'nvt_route_sha256': sha(nvt_route_o),
        'motion_archive_sha256': sha(motion_ar),
        'sheng_ufs_sha256': sha(new_ufs),
        'camera_slot_empty': True,
        'full_asset_source_closure': False,
    }, indent=2) + '\n')


if __name__ == '__main__':
    main()
