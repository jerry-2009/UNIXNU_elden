#!/usr/bin/env python3
"""Build, link, package, and strictly statically audit EldenMotion emo=2 (factory-cal pack.bin + FastRPC + SSC)
over Stage 6 r2 on WSL Ubuntu-22.04. Zero audio, haptics hard-locked max_gain=[0,0], zero firmware in Git."""
from pathlib import Path
import argparse, hashlib, importlib.util, json, os, re, shutil, subprocess, sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from link_v91_kernel import native_identity, verify_original_executables
from replay_xnu_objects import sections
from audit_entry_relocation import entry


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run(cmd, out: Path, name: str, cwd=None, env=None):
    r = subprocess.run(list(map(str, cmd)), cwd=cwd, capture_output=True, env=env)
    (out / (name + '.log')).write_bytes(r.stdout + r.stderr)
    if r.returncode:
        raise RuntimeError(f'{name} failed (rc={r.returncode}):\n' + (r.stdout + r.stderr).decode(errors='ignore')[-2500:])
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
                    extra_includes, out: Path, label: str, extra_defines=None, after_includes=None):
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
    for inc in (after_includes or []):
        extra += ['-idirafter', str(inc)]
    extra += ['-target-feature', '-neon', '-target-feature', '-fp-armv8']
    cmd = cmd[:ins] + extra + cmd[ins:]
    old = job['file'].split('/research/', 1)[0]
    project = base_native / 'build/project'
    cwd = Path(re.sub(re.escape(old) + r'/(research/)?', lambda m: str(project) + ('/records/' if m[1] else '/'), job['directory']))
    if not cwd.exists():
        cwd = out
    run(cmd, out, label + '-compile', cwd)


def fmt_hex_array(hexstr: str) -> str:
    b = bytes.fromhex(hexstr)
    assert len(b) == 32
    return '{' + ','.join(f'0x{x:02x}' for x in b) + '}'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--parent', type=Path, default=Path('/root/elden-r86-work/stage6-r2/kernel'))
    p.add_argument('--w2-pkg', type=Path, default=Path('/root/elden-r86-work/stage5-w2-chain/r3/pkg2'))
    p.add_argument('--base-native', type=Path, default=Path('/root/elden-r86-work/clean-bt-kernel-linux2/native'))
    p.add_argument('--inputs', type=Path, default=Path('/root/elden-r86-inputs'))
    p.add_argument('--bt-runtime', type=Path, default=Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/live-stage5-w2-r1-20261130/inputs/bt-runtime'))
    p.add_argument('--llvm', type=Path, default=Path('/root/llvm-20/bin'))
    p.add_argument('--prelink-tool', type=Path, default=Path('/root/elden-r86-work/clean-bt-kernel-linux2/linked/prelink-tool'))
    p.add_argument('--original-kernelcache', type=Path, default=Path('/root/elden-r86-inputs/kernelcache.decompressed'))
    p.add_argument('--data-report', type=Path, default=Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/data-capacity-20261116/result.json'))
    p.add_argument('--pack-zlib', type=Path, required=True)
    p.add_argument('--pack-seal', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--copy-to', type=Path, required=True)
    p.add_argument('--image-name', default='boot-signed-stage6-motion-emo2.img')
    a = p.parse_args()

    out = a.output.resolve()
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    kout = out / 'kernel'
    kout.mkdir()

    resource = run([a.llvm / 'clang', '-print-resource-dir'], kout, 'resource').strip()
    fs_inc = kout / 'freestanding_inc'
    fs_inc.mkdir()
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
        run(cmd, kout, label + '-compile')
        verify_scalar_no_init(a.llvm, obj, kout, label)
        return obj

    smmu_dir = ROOT / 'drivers/EldenSmmu'
    motion_dir = ROOT / 'drivers/EldenMotion'
    wifi_dir = ROOT / 'drivers/EldenWifi'
    cam_dir = ROOT / 'drivers/EldenCamera'
    pmic_dir = ROOT / 'drivers/EldenPmicGlink'
    gen = kout / 'gen'
    gen.mkdir()

    # ---- 1. Generate local-only EldenSensorPackSeed.h (NEVER in Git) ----
    seal = json.loads(a.pack_seal.read_text())
    zbytes = a.pack_zlib.read_bytes()
    (gen / 'EldenSensorPackSeed.h').write_text(
        '#pragma once\n#include "NativePack.h"\n'
        f'#define ELDEN_PACK_RAW_BYTES {seal["bytes"]}u\n'
        'static const unsigned char elden_sensor_pack_seed_zlib[]={\n'
        + ','.join(str(b) for b in zbytes) + '\n};\n'
        'static const EldenSensorPackSeal elden_sensor_pack_seal={\n'
        f'  {seal["version"]}u, {seal["bytes"]}ULL,\n'
        f'  {fmt_hex_array(seal["sha256"])},\n'
        f'  {fmt_hex_array(seal["namespace_sha256"])},\n'
        '  {\n'
        f'    {fmt_hex_array(seal["device_sha256"])},\n'
        f'    {fmt_hex_array(seal["build_sha256"])},\n'
        f'    {fmt_hex_array(seal["adsp_sha256"])},\n'
        f'    {fmt_hex_array(seal["adsp_dtb_sha256"])},\n'
        f'    {fmt_hex_array(seal["registry_sha256"])}\n'
        '  }\n};\n'
    )

    # ---- 2. Rebuild SmmuNativeBinding.o with emo>=1 + elden_smmu_w2_sensor_owner_info + camera ----
    smmu_inc = [gen, smmu_dir, smmu_dir / 'upstream', motion_dir, wifi_dir, cam_dir, ROOT / 'package', ROOT / 'soc/sm8750/include']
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
        smmu_objs.append(compile_c(src, kout / ('smmu_' + name + '.o'), smmu_inc, 'smmu-' + name, extra_defines=['ELDEN_SMMU_WITH_CAMERA=1']))

    prefault_mod = load_mod(smmu_dir / 'PrefaultSource.py', 'prefault_source')
    (gen / 'DmaMemory.cpp').write_bytes(prefault_mod.source())
    dmamem_o = kout / 'smmu_DmaMemory.o'
    compile_cxx_cc1(a.base_native, '/NativeHidInput.cpp', gen / 'DmaMemory.cpp', dmamem_o, [smmu_dir, smmu_dir / 'upstream'], kout, 'smmu-DmaMemory')
    verify_scalar_no_init(a.llvm, dmamem_o, kout, 'smmu-DmaMemory')
    smmu_objs.append(dmamem_o)

    shnat_o = kout / 'smmu_SharedNative.o'
    compile_cxx_cc1(a.base_native, '/NativeHidInput.cpp', smmu_dir / 'SharedNative.cpp', shnat_o, [smmu_dir, smmu_dir / 'upstream'], kout, 'smmu-SharedNative')
    verify_scalar_no_init(a.llvm, shnat_o, kout, 'smmu-SharedNative')
    smmu_objs.append(shnat_o)

    dmanat_mod = load_mod(smmu_dir / 'DmaNativeSource.py', 'dma_native_source')
    (gen / 'EldenWifiDmaArena.h').write_bytes((wifi_dir / 'DmaArena.h').read_bytes())
    (gen / 'Native.cpp').write_bytes(dmanat_mod.source())
    native_o = kout / 'smmu_Native.o'
    compile_cxx_cc1(a.base_native, '/NativeHidInput.cpp', gen / 'Native.cpp', native_o,
                    smmu_inc, kout, 'smmu-Native', extra_defines=['ELDEN_SMMU_WITH_CAMERA=1'])
    verify_scalar_no_init(a.llvm, native_o, kout, 'smmu-Native')
    smmu_objs.append(native_o)

    print('SMMU objs OK:', len(smmu_objs))
    # ---- 3. Rebuild full libEldenMotion.a with FastRPC + NativePack + AdspEndpoint + NativeSsc + SensorRuntime ----
    mot_gen = gen / 'motion'
    mot_gen.mkdir()
    core_src, core_hdr, _ = load_mod(motion_dir / 'Source.py', 'mot_core').derive()
    (mot_gen / 'SscPrivate.h').write_text(core_hdr, encoding='utf-8')
    (mot_gen / 'Core.c').write_text(core_src, encoding='utf-8')
    (mot_gen / 'MotionDescriptors.inc').write_bytes(load_mod(motion_dir / 'HidSource.py', 'mot_hid').descriptors())
    rpc_data, _ = load_mod(motion_dir / 'RpcSource.py', 'mot_rpc').derive()
    for fname, content in rpc_data.items():
        (mot_gen / fname).write_text(content, encoding='utf-8')
    ssc_data, _ = load_mod(motion_dir / 'SscSource.py', 'mot_ssc').derive()
    for fname, content in ssc_data.items():
        (mot_gen / fname).write_text(content, encoding='utf-8')
    adsp_gen = gen / 'adsp'
    adsp_gen.mkdir()
    adsp_data, _ = load_mod(motion_dir / 'AdspChannelSource.py', 'mot_adsp').derive()
    for fname, content in adsp_data.items():
        (adsp_gen / fname).write_text(content, encoding='utf-8')
    qrtr_gen = gen / 'qrtr'
    qrtr_gen.mkdir()
    qrtr_data, _ = load_mod(motion_dir / 'QrtrSource.py', 'mot_qrtr').derive()
    for fname, content in qrtr_data.items():
        (qrtr_gen / fname).write_text(content, encoding='utf-8')

    adsp_inc = [adsp_gen, qrtr_gen, motion_dir, pmic_dir, ROOT / 'soc/sm8750/include']
    adsp_objs = [
        compile_c(qrtr_gen / 'QcomQrtr.c', kout / 'QcomQrtr.o', adsp_inc, 'qrtr-QcomQrtr'),
        compile_c(qrtr_gen / 'ShengQrtr.c', kout / 'ShengQrtr.o', adsp_inc, 'qrtr-ShengQrtr'),
    ]
    glink_o = compile_c(adsp_gen / 'QcomGlink.c', kout / 'QcomGlink.o', adsp_inc, 'adsp-QcomGlink')
    adsp_probe_o = kout / 'AdspProbe.o'
    compile_cxx_cc1(a.base_native, '/AdspProbe.cpp', adsp_gen / 'AdspProbe.cpp', adsp_probe_o, adsp_inc, kout, 'adsp-AdspProbe')
    verify_scalar_no_init(a.llvm, adsp_probe_o, kout, 'adsp-AdspProbe')
    adsp_objs.append(adsp_probe_o)

    motion_inc = [gen, mot_gen, motion_dir, qrtr_gen, pmic_dir, smmu_dir, smmu_dir / 'upstream']
    bsd_after = [Path('/root/xnu-tree/bsd'), Path('/root/xnu-tree/libkern')]
    motion_objs = []
    for name, src in [
        ('Core', mot_gen / 'Core.c'),
        ('RpcCore', mot_gen / 'RpcCore.c'),
        ('RpcPack', mot_gen / 'RpcPack.c'),
        ('SscWire', mot_gen / 'SscWire.c'),
        ('SscPb', mot_gen / 'SscPb.c'),
        ('Hid', motion_dir / 'Hid.c'),
        ('Orientation', motion_dir / 'Orientation.c'),
        ('QrtrPorts', motion_dir / 'QrtrPorts.c'),
        ('QrtrTransport', motion_dir / 'QrtrTransport.c'),
        ('SensorRpc', motion_dir / 'SensorRpc.c'),
        ('PackBinding', motion_dir / 'PackBinding.c'),
        ('MemoryBinding', motion_dir / 'MemoryBinding.c'),
        ('Ssc', motion_dir / 'Ssc.c'),
        ('SscCodec', motion_dir / 'SscCodec.c'),
    ]:
        motion_objs.append(compile_c(src, kout / ('mot_' + name + '.o'), motion_inc, 'mot-' + name))

    for name, src, job_suf, defs in [
        ('NativeMemory', motion_dir / 'NativeMemory.cpp', '/NativeHidInput.cpp', None),
        ('NativePack', motion_dir / 'NativePack.cpp', '/NativeUfs.cpp', None),
        ('AdspEndpoint', motion_dir / 'AdspEndpoint.cpp', '/NativeHidInput.cpp', None),
        ('NativeSsc', motion_dir / 'NativeSsc.cpp', '/NativeHidInput.cpp', None),
        ('SensorRuntimeNative', motion_dir / 'SensorRuntimeNative.cpp', '/NativeHidInput.cpp', None),
        ('W2MotionProbe', motion_dir / 'W2MotionProbe.cpp', '/NativeUfs.cpp', ['ELDEN_MOTION_PACK_SEED=1', 'ELDEN_ADSP_REAL_EPOCH=1']),
    ]:
        o = kout / ('mot_' + name + '.o')
        after = bsd_after if job_suf == '/NativeUfs.cpp' else None
        compile_cxx_cc1(a.base_native, job_suf, src, o, motion_inc, kout, 'mot-' + name, extra_defines=defs, after_includes=after)
        verify_scalar_no_init(a.llvm, o, kout, 'mot-' + name)
        motion_objs.append(o)

    motion_ar = kout / 'libEldenMotion.a'
    run([a.llvm / 'llvm-ar', '--format=darwin', 'rcs', motion_ar, *motion_objs], kout, 'motion-ar')
    print('libEldenMotion.a OK:', sha(motion_ar), 'objs:', len(motion_objs))

    # ---- 4. Patch link-command.json (replace SmmuNativeBinding.o in libEldenPcie.a & libEldenMotion.a) ----
    lcmd = json.loads((a.parent / 'link-command.json').read_text())

    def replace_ar_multi(suffix, drop_name, extra_objs, label):
        args = [s for s in lcmd if s.startswith('-Wl,-force_load,') and s.endswith('/' + suffix)]
        if len(args) != 1:
            raise RuntimeError(f'Expected unique archive {suffix}, got {args}')
        old = Path(args[0].split(',', 2)[2])
        d = kout / label
        d.mkdir()
        ar_bin = a.llvm / 'llvm-ar'
        run([ar_bin, 'x', str(old)], kout, label + '-extract', d)
        for dn in (drop_name if isinstance(drop_name, (list, tuple)) else [drop_name]):
            if dn:
                (d / dn).unlink(missing_ok=True)
        for o in extra_objs:
            shutil.copy2(o, d / o.name)
        members = sorted(p.name for p in d.iterdir() if p.is_file() and not p.name.startswith('__.SYMDEF'))
        ar = d / suffix
        run([ar_bin, '--format=darwin', 'rcs', ar, *members], kout, label + '-ar', d)
        lcmd[lcmd.index(args[0])] = '-Wl,-force_load,' + str(ar)

    replace_ar_multi('libEldenPcie.a', 'SmmuNativeBinding.o', smmu_objs, 'pcie')
    replace_ar_multi('libEldenAdspRuntime.a', ['AdspProbe.o', 'QcomQrtr.o', 'ShengQrtr.o'], adsp_objs, 'adsp')
    replace_ar_multi('libEldenPmicTransport.a', 'QcomGlink.o', [glink_o], 'pmic-transport')
    mot_args = [s for s in lcmd if s.startswith('-Wl,-force_load,') and s.endswith('/libEldenMotion.a')]
    assert len(mot_args) == 1
    lcmd[lcmd.index(mot_args[0])] = '-Wl,-force_load,' + str(motion_ar)
    lcmd[lcmd.index('-o') + 1] = str(kout / 'native.macho')
    (kout / 'link-command.json').write_text(json.dumps(lcmd, indent=2) + '\n')
    run(lcmd, kout, 'native-link', kout)
    print('native.macho OK:', sha(kout / 'native.macho'))

    orig_meta = json.loads((a.parent / 'kernel.json').read_text())
    plan = json.loads((ROOT / 'profiles/v91/image-build/plan.json').read_text())['prelink']
    pre = [
        sys.executable, a.prelink_tool / 'emit_prelink.py',
        '--kernel', kout / 'native.macho',
        '--prelinked', a.original_kernelcache,
        '--slide=' + str(orig_meta['slide']),
        '--output', kout / 'kernel.macho',
    ]
    for n in plan['roots']:
        pre += ['--root', n]
    for n in plan['early_security_initializers']:
        pre += ['--early-security-init', n]
    run(pre, kout, 'prelink', kout)
    meta = json.loads((kout / 'kernel.json').read_text())
    cnt = verify_original_executables(kout / 'kernel.macho', meta, orig_meta['original_executable_sha256'])
    print('kernel.macho OK:', sha(kout / 'kernel.macho'), 'apple_regions:', cnt)

    # ---- 5. Package & Strict Static Audit ----
    env = os.environ.copy()
    try:
        import tomllib  # noqa: F401
    except ModuleNotFoundError:
        shim = Path('/tmp/py310_tomllib_shim')
        shim.mkdir(parents=True, exist_ok=True)
        (shim / 'tomllib.py').write_text('from tomli import *\n')
        env['PYTHONPATH'] = f"{shim}:{env['PYTHONPATH']}" if env.get('PYTHONPATH') else str(shim)

    pkg = out / 'pkg'
    pkg.mkdir()
    for name in ('kernel.macho', 'native.macho', 'kernel.json'):
        shutil.copy2(kout / name, pkg / name)

    wcn = json.loads((a.w2_pkg / 'wcn-report-w2.json').read_text())
    wcn['kernel_sha256'] = sha(pkg / 'kernel.macho')
    wcn['native_sha256'] = sha(pkg / 'native.macho')
    for rel in list(wcn.get('source_inputs', {}).keys()):
        p_src = ROOT / rel
        if p_src.exists():
            wcn['source_inputs'][rel] = sha(p_src)
    s, c, h = native_identity(pkg / 'native.macho')
    nc = pkg / 'native-contract.json'
    nc.write_text(json.dumps({'sections': s, 'commands': c, 'symbols': h}, indent=2) + '\n')
    wcn['native_identity_contract'] = {'path': 'native-contract.json', 'sha256': sha(nc), 'native_sha256': wcn['native_sha256']}
    _start, target, _word = entry((pkg / 'kernel.macho').read_bytes())
    wcn['entry_return_target'] = hex(target)
    wcn_path = pkg / 'wcn-report-emo2.json'
    wcn_path.write_text(json.dumps(wcn, indent=2) + '\n')

    data_packed = a.w2_pkg / 'out-w2-resume/files/EFI/UniXNU/Payloads/data.packed'
    bootshim = a.w2_pkg / 'out-w2-resume/BootShim.bin'
    (pkg / 'entry-plan.json').write_text(json.dumps({
        'candidate_sha256': meta['candidate_sha256'],
        'original_executable_sha256': meta['original_executable_sha256'],
    }, indent=2) + '\n')

    run([sys.executable, ROOT / 'tools/prepare_v91_entry.py',
         '--kernel', pkg / 'kernel.macho', '--plan', pkg / 'entry-plan.json', '--output', pkg / 'entry'], pkg, 'entry', env=env)
    entry_res = json.loads((pkg / 'entry/result.json').read_text())
    if 'entry_return_target' in entry_res:
        wcn['entry_return_target'] = entry_res['entry_return_target']
        wcn_path.write_text(json.dumps(wcn, indent=2) + '\n')

    run([sys.executable, ROOT / 'tools/build_v91_boot.py',
         '--kernel', pkg / 'entry/kernel.macho', '--entry-report', pkg / 'entry/result.json',
         '--fd', a.inputs / 'boot-assets/UEFI.fd', '--loader', a.inputs / 'boot-assets/EldenPayloadLoader.efi',
         '--data', data_packed, '--data-report', a.data_report.resolve(), '--expanded-data', '--keep-packed-data',
         '--library', a.inputs / 'v91-icon/EldenIconCpuMode.dylib', '--agent', a.inputs / 'v91-icon/iconservicesagent',
         '--stock-boot', a.inputs / 'signing/stock-boot.img', '--avbtool', a.inputs / 'signing/avbtool.py',
         '--key', a.inputs / 'signing/signing-key.pem', '--bootshim', bootshim,
         '--wcn-report', wcn_path, '--bt-runtime', a.bt_runtime,
         '--require-wifi-station', '--wifi-bluetooth', '--portable-fat',
         '--persist-mode', 'resume', '--w1-rtc-pen', '--w2-motion-cal', '--w3-camera-wake', '--w4-haptics',
         '--output', pkg / 'package-emo2'], pkg, 'build-boot', env=env)

    audit_path = pkg / 'audit-motion-emo2.json'
    run([sys.executable, ROOT / 'tools/audit_v91_boot.py',
         '--image', pkg / 'package-emo2/boot-signed.img', '--entry-kernel', pkg / 'entry/kernel.macho',
         '--entry-report', pkg / 'entry/result.json', '--stock-boot', a.inputs / 'signing/stock-boot.img',
         '--parent-vbmeta', a.inputs / 'signing/stock-vbmeta.img', '--data-report', a.data_report.resolve(),
         '--expanded-data', '--keep-packed-data', '--wcn-report', wcn_path, '--bt-runtime', a.bt_runtime,
         '--wifi-bluetooth', '--persist-mode', 'resume', '--w1-rtc-pen', '--w2-motion-cal', '--w3-camera-wake', '--w4-haptics',
         '--output', audit_path], pkg, 'audit-boot', env=env)

    img = pkg / 'package-emo2/boot-signed.img'
    a.copy_to.mkdir(parents=True, exist_ok=True)
    shutil.copy2(img, a.copy_to / a.image_name)
    shutil.copy2(audit_path, a.copy_to / 'audit-motion-emo2.json')
    shutil.copy2(pkg / 'package-emo2/result.json', a.copy_to / 'package-emo2-result.json')

    audit = json.loads(audit_path.read_text())
    pkg_res = json.loads((pkg / 'package-emo2/result.json').read_text())
    print(json.dumps({
        'accepted_static': audit.get('accepted_static'),
        'original_regions_preserved': cnt,
        'boot_args_bytes': audit.get('boot_args_bytes'),
        'rollback_index': audit.get('rollback_index'),
        'footer_location': audit.get('footer_location'),
        'parent_boot_chain_location': audit.get('parent_boot_chain_location'),
        'w2_motion_cal': audit.get('w2_motion_cal'),
        'w4_haptics': audit.get('w4_haptics'),
        'session': pkg_res.get('session'),
        'boot_signed_sha256': sha(img),
        'audit_sha256': sha(audit_path),
        'kernel_macho_bytes': (pkg / 'entry/kernel.macho').stat().st_size,
    }, indent=2))


if __name__ == '__main__':
    main()
