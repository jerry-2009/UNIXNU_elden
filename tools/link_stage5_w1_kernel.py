"""Link Stage 5 Window 1 (EldenRtc + EldenPen) over a Stage 3 Data parent kernel on WSL."""
from pathlib import Path
import argparse, hashlib, json, subprocess, sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from link_v91_kernel import verify_original_executables


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run(cmd, out: Path, name: str, cwd=None):
    r = subprocess.run(list(map(str, cmd)), cwd=cwd, capture_output=True)
    (out / (name + '.log')).write_bytes(r.stdout + r.stderr)
    if r.returncode:
        raise RuntimeError(f'{name} failed:\n{r.stderr.decode(errors="ignore")[-1500:]}')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--parent', type=Path, required=True)
    p.add_argument('--base-native', type=Path, required=True)
    p.add_argument('--stage3-objs', type=Path, required=True)
    p.add_argument('--rtc-build', type=Path, required=True)
    p.add_argument('--pen-build', type=Path, required=True)
    p.add_argument('--prelink-tool', type=Path, required=True)
    p.add_argument('--original-kernelcache', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    a = p.parse_args()

    out = a.output.resolve()
    out.mkdir(parents=True, exist_ok=True)

    # 1. Recompile Stage 3 ShengUfs.o with RTC stop hook immediately before elden_ufs_wait_shutdown()
    sdam_candidates = list((a.stage3_objs / 'ufs_src').glob('guard-*EldenSdamRecovery.inc'))
    if len(sdam_candidates) != 1:
        raise RuntimeError(f'Expected 1 Stage 3 EldenSdamRecovery.inc, found {sdam_candidates}')
    sdam_src = sdam_candidates[0].read_text()
    anchor = '  (void)elden_ufs_idle_stop();'
    if sdam_src.count(anchor) != 1:
        anchor = '  elden_ufs_wait_shutdown();'
    if sdam_src.count(anchor) != 1:
        raise RuntimeError('Expected single elden_ufs_wait_shutdown() anchor in Stage 3 SDAM')
    new_sdam = out / 'EldenSdamRecovery.inc'
    new_sdam.write_text(
        'extern "C" int elden_rtc_stop_for_reboot(void);\n'
        + sdam_src.replace(
            anchor,
            '  int rtcStop=elden_rtc_stop_for_reboot();\n'
            '  eldenSdamLog(rtcStop?"\\nELDEN_RTC stop unconfirmed; maps retained to reset\\n":"\\nELDEN_RTC stopped; maps retained\\n");\n'
            + anchor,
        )
    )
    ov = json.loads((a.stage3_objs / 'ShengUfs.overlay.json').read_text())

    def patch_ov(nodes):
        for n in nodes:
            if n.get('type') == 'file' and n.get('name', '').endswith('/EldenSdamRecovery.inc'):
                n['external-contents'] = str(new_sdam)
            if 'contents' in n:
                patch_ov(n['contents'])

    patch_ov(ov['roots'])
    ov['fallthrough'] = True
    ov_p = out / 'ShengUfs.overlay.json'
    ov_p.write_text(json.dumps(ov))

    res = json.loads((a.base_native / 'build/results.json').read_text())
    cap = json.loads((a.base_native / 'capture.json').read_text())
    ufs_idx = next(i for i, j in enumerate(cap['jobs']) if j['file'].endswith('/NativeUfs.cpp'))
    cmd = list(res[str(ufs_idx)]['command'])
    cmd[cmd.index('-ivfsoverlay') + 1] = str(ov_p)
    new_ufs = out / 'ShengUfs.o'
    cmd[cmd.index('-o') + 1] = str(new_ufs)
    ins = cmd.index('-cc1') + 1
    cmd = (
        cmd[:ins]
        + [
            '-D', 'ELDEN_DATA_STORE=1',
            '-I', str(ROOT / 'scripts/driver-patches'),
            '-I', str(ROOT / 'drivers'),
            '-I', str(ROOT / 'package'),
        ]
        + cmd[ins:]
    )
    ufs_cwd = Path('/root/elden-r86-work/clean-bt-kernel-linux2/units/working/ShengUfs')
    if not ufs_cwd.exists(): ufs_cwd = out
    run(cmd, out, 'shengufs-compile', ufs_cwd)
    print('ShengUfs.o OK:', sha(new_ufs))

    # 2. Replace archives/objects in parent link-command.json
    lcmd = json.loads((a.parent / 'link-command.json').read_text())

    def replace_ar(suffix, repl, label):
        args = [s for s in lcmd if s.startswith('-Wl,-force_load,') and s.endswith('/' + suffix)]
        if len(args) != 1:
            raise RuntimeError(f'Expected unique archive {suffix}, got {args}')
        old = Path(args[0].split(',', 2)[2])
        names = [
            n for n in subprocess.check_output(['ar', 't', str(old)], text=True).splitlines()
            if not n.startswith('__.SYMDEF')
        ]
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

    replace_ar('libArmDTPlatform.a', {'ArmDTPlatform.o': a.rtc_build / 'ArmDTPlatform.o'}, 'platform')
    replace_ar('libShengUfs.a', {'ShengUfs.o': new_ufs}, 'ufs')
    replace_ar('libNativeLegacyDisplay.late.a', {'EldenNvtRuntime.o': a.pen_build / 'EldenTouchRuntime.o'}, 'display')

    gates = [s for s in lcmd if Path(s).name == 'TransactionGate.o']
    if len(gates) != 1:
        raise RuntimeError(f'Expected unique TransactionGate.o, got {gates}')
    lcmd[lcmd.index(gates[0])] = str(a.rtc_build / 'TransactionGate.o')
    lcmd[lcmd.index('-o') + 1] = str(out / 'native.macho')
    lcmd += [
        '-Wl,-force_load,' + str(a.rtc_build / 'libEldenRtc.a'),
        '-Wl,-force_load,' + str(a.pen_build / 'libEldenPen.a'),
    ]
    (out / 'link-command.json').write_text(json.dumps(lcmd, indent=2) + '\n')
    run(lcmd, out, 'native-link', out)
    print('native.macho OK:', sha(out / 'native.macho'))

    # 3. Prelink with XnuPrelink and verify all 30 original Apple executable regions
    orig_meta = json.loads((a.parent / 'kernel.json').read_text())
    plan = json.loads((ROOT / 'profiles/v91/image-build/plan.json').read_text())['prelink']
    pre = [
        sys.executable,
        a.prelink_tool / 'emit_prelink.py',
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
    (out / 'result.json').write_text(
        json.dumps(
            {
                'passed': True,
                'native_sha256': sha(out / 'native.macho'),
                'kernel_sha256': sha(out / 'kernel.macho'),
                'original_regions_preserved': cnt,
                'parent_kernel_sha256': orig_meta.get('candidate_sha256'),
                'sheng_ufs_sha256': sha(new_ufs),
                'rtc_archive_sha256': sha(a.rtc_build / 'libEldenRtc.a'),
                'pen_archive_sha256': sha(a.pen_build / 'libEldenPen.a'),
                'full_asset_source_closure': False,
            },
            indent=2,
        )
        + '\n'
    )


if __name__ == '__main__':
    main()
