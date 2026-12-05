"""Prepare entry, package signed boot image, and run strict static audit for Stage 5 W2."""
from pathlib import Path
import argparse, hashlib, json, shutil, subprocess, sys

ROOT = Path(__file__).resolve().parents[1]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run(cmd):
    r = subprocess.run(list(map(str, cmd)), capture_output=True)
    if r.returncode:
        raise RuntimeError((r.stdout + r.stderr).decode(errors='ignore')[-2000:])
    return r.stdout.decode(errors='ignore')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--kernel-dir', type=Path, required=True)
    p.add_argument('--r7-pkg', type=Path, required=True)
    p.add_argument('--workbench', type=Path, required=True)
    p.add_argument('--bt-runtime', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--copy-to', type=Path)
    a = p.parse_args()

    pkg = a.output.resolve()
    pkg.mkdir(parents=True, exist_ok=True)
    for name in ('kernel.macho', 'native.macho', 'kernel.json'):
        shutil.copy2(a.kernel_dir / name, pkg / name)
    for name in ('wcn-report.json', 'native-contract.json'):
        shutil.copy2(a.r7_pkg / name, pkg / name)

    kmeta = json.loads((pkg / 'kernel.json').read_text())
    (pkg / 'entry-plan.json').write_text(json.dumps({
        'candidate_sha256': kmeta['candidate_sha256'],
        'original_executable_sha256': kmeta['original_executable_sha256'],
    }, indent=2) + '\n')

    run([sys.executable, ROOT / 'tools/prepare_v91_entry.py',
         '--kernel', pkg / 'kernel.macho',
         '--plan', pkg / 'entry-plan.json',
         '--output', pkg / 'entry'])

    run([sys.executable, ROOT / 'tools/build_v91_boot.py',
         '--workbench', a.workbench,
         '--entry', pkg / 'entry',
         '--wcn-report', pkg / 'wcn-report.json',
         '--bt-runtime', a.bt_runtime,
         '--require-wifi-station', '--wifi-bluetooth', '--portable-fat',
         '--persist-mode', 'resume', '--w1-rtc-pen', '--w2-motion',
         '--output', pkg / 'package-w2-resume'])

    audit_path = pkg / 'audit-w2-resume.json'
    run([sys.executable, ROOT / 'tools/audit_v91_boot.py',
         '--workbench', a.workbench,
         '--package', pkg / 'package-w2-resume',
         '--entry', pkg / 'entry',
         '--wcn-report', pkg / 'wcn-report.json',
         '--bt-runtime', a.bt_runtime,
         '--wifi-bluetooth', '--persist-mode', 'resume', '--w1-rtc-pen', '--w2-motion',
         '--output', audit_path])

    img = pkg / 'package-w2-resume/boot-signed.img'
    if a.copy_to:
        a.copy_to.mkdir(parents=True, exist_ok=True)
        shutil.copy2(img, a.copy_to / 'boot-signed-stage5-w2-r1.img')
        shutil.copy2(audit_path, a.copy_to / 'audit-w2-resume.json')

    audit = json.loads(audit_path.read_text())
    pkg_res = json.loads((pkg / 'package-w2-resume/result.json').read_text())
    print(json.dumps({
        'accepted_static': audit.get('accepted_static'),
        'boot_args_bytes': audit.get('boot_args_bytes'),
        'rollback_index': audit.get('rollback_index'),
        'footer_location': audit.get('footer_location'),
        'parent_boot_chain_location': audit.get('parent_boot_chain_location'),
        'w1_rtc_pen': audit.get('w1_rtc_pen'),
        'w2_motion': audit.get('w2_motion'),
        'persist_mode': audit.get('persist_mode'),
        'session': pkg_res.get('session'),
        'boot_signed_sha256': sha(img),
        'audit_sha256': sha(audit_path),
    }, indent=2))


if __name__ == '__main__':
    main()
