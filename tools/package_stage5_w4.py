"""Prepare entry, package signed boot image, and run strict static audit for Stage 5 W4 Phase 0."""
from pathlib import Path
import argparse, hashlib, json, os, shutil, subprocess, sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from link_v91_kernel import native_identity
from audit_entry_relocation import entry


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run(cmd, env=None):
    r = subprocess.run(list(map(str, cmd)), capture_output=True, env=env)
    if r.returncode:
        raise RuntimeError((r.stdout + r.stderr).decode(errors='ignore')[-2000:])
    return r.stdout.decode(errors='ignore')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--kernel-dir', type=Path, required=True)
    p.add_argument('--w2-pkg', type=Path, required=True)
    p.add_argument('--inputs', type=Path, default=Path('/root/elden-r86-inputs'))
    p.add_argument('--bt-runtime', type=Path, required=True)
    p.add_argument('--data-report', type=Path, default=Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/data-capacity-20261116/result.json'))
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--copy-to', type=Path)
    p.add_argument('--image-name', default='boot-signed-stage5-w4-p0-r1.img')
    a = p.parse_args()

    env = os.environ.copy()
    try:
        import tomllib  # noqa: F401
    except ModuleNotFoundError:
        shim = Path('/tmp/py310_tomllib_shim')
        shim.mkdir(parents=True, exist_ok=True)
        (shim / 'tomllib.py').write_text('from tomli import *\n')
        env['PYTHONPATH'] = f"{shim}:{env['PYTHONPATH']}" if env.get('PYTHONPATH') else str(shim)

    pkg = a.output.resolve()
    pkg.mkdir(parents=True, exist_ok=True)
    for name in ('kernel.macho', 'native.macho', 'kernel.json'):
        shutil.copy2(a.kernel_dir / name, pkg / name)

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
    wcn['native_identity_contract'] = {
        'path': 'native-contract.json',
        'sha256': sha(nc),
        'native_sha256': wcn['native_sha256'],
    }
    _start, target, _word = entry((pkg / 'kernel.macho').read_bytes())
    wcn['entry_return_target'] = hex(target)
    wcn_path = pkg / 'wcn-report-w4.json'
    wcn_path.write_text(json.dumps(wcn, indent=2) + '\n')

    data_report = a.data_report.resolve()
    data_packed = a.w2_pkg / 'out-w2-resume/files/EFI/UniXNU/Payloads/data.packed'
    bootshim = a.w2_pkg / 'out-w2-resume/BootShim.bin'

    kmeta = json.loads((pkg / 'kernel.json').read_text())
    (pkg / 'entry-plan.json').write_text(json.dumps({
        'candidate_sha256': kmeta['candidate_sha256'],
        'original_executable_sha256': kmeta['original_executable_sha256'],
    }, indent=2) + '\n')

    run([sys.executable, ROOT / 'tools/prepare_v91_entry.py',
         '--kernel', pkg / 'kernel.macho',
         '--plan', pkg / 'entry-plan.json',
         '--output', pkg / 'entry'], env=env)

    entry_res = json.loads((pkg / 'entry/result.json').read_text())
    if 'entry_return_target' in entry_res:
        wcn['entry_return_target'] = entry_res['entry_return_target']
        wcn_path.write_text(json.dumps(wcn, indent=2) + '\n')

    run([sys.executable, ROOT / 'tools/build_v91_boot.py',
         '--kernel', pkg / 'entry/kernel.macho',
         '--entry-report', pkg / 'entry/result.json',
         '--fd', a.inputs / 'boot-assets/UEFI.fd',
         '--loader', a.inputs / 'boot-assets/EldenPayloadLoader.efi',
         '--data', data_packed,
         '--data-report', data_report,
         '--expanded-data',
         '--keep-packed-data',
         '--library', a.inputs / 'v91-icon/EldenIconCpuMode.dylib',
         '--agent', a.inputs / 'v91-icon/iconservicesagent',
         '--stock-boot', a.inputs / 'signing/stock-boot.img',
         '--avbtool', a.inputs / 'signing/avbtool.py',
         '--key', a.inputs / 'signing/signing-key.pem',
         '--bootshim', bootshim,
         '--wcn-report', wcn_path,
         '--bt-runtime', a.bt_runtime,
         '--require-wifi-station', '--wifi-bluetooth', '--portable-fat',
         '--persist-mode', 'resume', '--w1-rtc-pen', '--w2-motion', '--w3-camera-wake', '--w4-haptics',
         '--output', pkg / 'package-w4-resume'], env=env)

    audit_path = pkg / 'audit-w4-resume.json'
    run([sys.executable, ROOT / 'tools/audit_v91_boot.py',
         '--image', pkg / 'package-w4-resume/boot-signed.img',
         '--entry-kernel', pkg / 'entry/kernel.macho',
         '--entry-report', pkg / 'entry/result.json',
         '--stock-boot', a.inputs / 'signing/stock-boot.img',
         '--parent-vbmeta', a.inputs / 'signing/stock-vbmeta.img',
         '--data-report', data_report,
         '--expanded-data',
         '--keep-packed-data',
         '--wcn-report', wcn_path,
         '--bt-runtime', a.bt_runtime,
         '--wifi-bluetooth', '--persist-mode', 'resume', '--w1-rtc-pen', '--w2-motion', '--w3-camera-wake', '--w4-haptics',
         '--output', audit_path], env=env)

    img = pkg / 'package-w4-resume/boot-signed.img'
    if a.copy_to:
        a.copy_to.mkdir(parents=True, exist_ok=True)
        shutil.copy2(img, a.copy_to / a.image_name)
        shutil.copy2(audit_path, a.copy_to / 'audit-w4-resume.json')
        shutil.copy2(pkg / 'package-w4-resume/result.json', a.copy_to / 'package-w4-resume-result.json')

    audit = json.loads(audit_path.read_text())
    pkg_res = json.loads((pkg / 'package-w4-resume/result.json').read_text())
    print(json.dumps({
        'accepted_static': audit.get('accepted_static'),
        'boot_args_bytes': audit.get('boot_args_bytes'),
        'rollback_index': audit.get('rollback_index'),
        'footer_location': audit.get('footer_location'),
        'parent_boot_chain_location': audit.get('parent_boot_chain_location'),
        'w1_rtc_pen': audit.get('w1_rtc_pen'),
        'w2_motion': audit.get('w2_motion'),
        'w3_camera_wake': audit.get('w3_camera_wake'),
        'w4_haptics': audit.get('w4_haptics'),
        'persist_mode': audit.get('persist_mode'),
        'session': pkg_res.get('session'),
        'boot_signed_sha256': sha(img),
        'audit_sha256': sha(audit_path),
        'entry_kernel_sha256': sha(pkg / 'entry/kernel.macho'),
        'prelinked_kernel_sha256': sha(pkg / 'kernel.macho'),
    }, indent=2))


if __name__ == '__main__':
    main()
