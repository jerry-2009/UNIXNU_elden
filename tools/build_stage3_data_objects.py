#!/usr/bin/env python3
"""Build Stage 3 persistent Data incremental objects/archives in WSL Ubuntu-22.04.

Produces:
  - kern_exec.o (2 GiB guard + edus alias + Resumed EEXIST handling)
  - libShengUfs.a (ShengUfs.o with -DELDEN_DATA_STORE=1 + 2 GiB guard + sdp/edw/edi/edb + EldenPersistentData/{Layout,Fence,Gpt,Command}.o)
  - libRamBlock.a (NativeRamBlock.o with -DELDEN_DATA_STORE=1 + PersistOverlay.h guard + ELDEN_RAM_PERSIST telemetry)
  - libNativeLegacyDisplay.late.a (EldenKeyEventsGlue.o with 2 GiB guard + persist_state 0|2|3)
"""
from pathlib import Path
import argparse, hashlib, importlib.util, json, os, shutil, subprocess, sys

ROOT = Path(__file__).resolve().parents[1]
WORK_BASE = Path('/root/elden-r86-work')
CLANG = '/opt/unixnu-linux/llvm/bin/clang-24'


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fix_linux_cmd(cmd, clang_bin=CLANG, rewrite_paths=True):
    skip_exact = {'-fno-strict-bool', '-fstack-check', '-fno-odr-hash-protocols', '-fapple-link-rtlib'}
    skip_pair = {'-resource-dir', '-fdebug-compilation-dir'}
    out = []
    i = 0
    while i < len(cmd):
        arg = cmd[i]
        if i == 0 and ('clang' in arg):
            out.append(clang_bin)
        elif arg in skip_exact or arg.startswith('-clang-vendor-feature='):
            pass
        elif arg == '-fno-c++-static-destructors':
            out.append('-fc++-static-destructors=none')
        elif arg in skip_pair:
            if arg == '-resource-dir':
                out.extend(['-resource-dir', '/opt/unixnu-linux/llvm/lib/clang/24'])
            i += 1
        elif rewrite_paths and arg.startswith('/Users/ciscohe/Desktop/UniXNU_elden'):
            out.append(arg.replace('/Users/ciscohe/Desktop/UniXNU_elden', '/root/elden-r86-work/UniXNU_elden'))
        elif rewrite_paths and arg.startswith('-fsanitize-ignorelist=/Users/ciscohe/Desktop/UniXNU_elden'):
            out.append(arg.replace('/Users/ciscohe/Desktop/UniXNU_elden', '/root/elden-r86-work/UniXNU_elden'))
        else:
            out.append(arg)
        i += 1
    if '-cc1' in out:
        out.extend(['-Wno-error=missing-designated-field-initializers', '-Wno-error=c99-designator',
                    '-Wno-error=reorder-init-list', '-Wno-error=unused-but-set-global',
                    '-Wno-error=unnecessary-virtual-specifier'])
    return out


def fix_overlay_paths(overlay):
    for item in overlay.get('roots', []):
        ec = item.get('external-contents', '')
        if ec.startswith('/Users/ciscohe/Desktop/UniXNU_elden'):
            item['external-contents'] = ec.replace('/Users/ciscohe/Desktop/UniXNU_elden', '/root/elden-r86-work/UniXNU_elden')
    return overlay


def build_kern_exec(out_dir: Path, guard):
    core_dir = WORK_BASE / 'r86-chain/core3'
    core_res = json.loads((core_dir / 'result.json').read_text())
    overlay = fix_overlay_paths(json.loads((core_dir / 'overlay.json').read_text()))
    src_dir = out_dir / 'kern_exec_src'
    src_dir.mkdir(parents=True, exist_ok=True)

    # 1) EldenWatchdogPolicy.inc from repo (already has edus + persist==2 EEXIST)
    wd_bytes, wd_n = guard.patch((ROOT / 'patches/xnu/EldenWatchdogPolicy.inc').read_bytes())
    assert wd_n == 1, f'Expected 1 predicate in EldenWatchdogPolicy.inc, got {wd_n}'
    wd_file = src_dir / 'EldenWatchdogPolicy.inc'
    wd_file.write_bytes(wd_bytes)

    # 2) EldenIconCpuStage.inc & EldenBtRuntime.inc: 2GiB guard + EEXIST reuse when persist==2
    icon_src_path = WORK_BASE / 'clean-bt-kernel-linux2/units/source/77a1f8b321d734aa31e8b0532403c954e1f378c9d91ed1bd10cc9d1d677f60f0'
    icon_bytes, icon_n = guard.patch(icon_src_path.read_bytes())
    assert icon_n == 1, f'Expected 1 predicate in EldenIconCpuStage.inc, got {icon_n}'
    icon_text = icon_bytes.decode()
    old_icon_mkdir = '    if (error && (error!=EEXIST || fresh)) return error;'
    new_icon_mkdir = (
        '    if (error==EEXIST) { extern volatile uint32_t native_data_persist_state; if (native_data_persist_state==2) error=0; }\n'
        '    if (error && (error!=EEXIST || fresh)) return error;'
    )
    assert icon_text.count(old_icon_mkdir) == 1, 'Ambiguous EldenIconCpuStage.inc mkdir anchor'
    icon_text = icon_text.replace(old_icon_mkdir, new_icon_mkdir, 1)
    old_icon_open = '    int error=vnode_open(path,O_CREAT|O_EXCL|O_NOFOLLOW|FREAD|FWRITE,0600,0,&vp,ctx),resid=0;\n    if (error) return error;'
    new_icon_open = (
        '    int error=vnode_open(path,O_CREAT|O_EXCL|O_NOFOLLOW|FREAD|FWRITE,0600,0,&vp,ctx),resid=0;\n'
        '    if (error==EEXIST) { extern volatile uint32_t native_data_persist_state; if (native_data_persist_state==2) return 0; }\n'
        '    if (error) return error;'
    )
    assert icon_text.count(old_icon_open) == 1, 'Ambiguous EldenIconCpuStage.inc open anchor'
    icon_file = src_dir / 'EldenIconCpuStage.inc'
    icon_file.write_text(icon_text.replace(old_icon_open, new_icon_open, 1), newline='\n')

    bt_src_path = WORK_BASE / 'UniXNU_elden/lab/wifi-service-owner-v175-20261116/core1/EldenBtRuntime.inc'
    bt_bytes, bt_n = guard.patch(bt_src_path.read_bytes())
    assert bt_n == 1, f'Expected 1 predicate in EldenBtRuntime.inc, got {bt_n}'
    bt_text = bt_bytes.decode()
    lines = bt_text.splitlines(keepends=True)
    patched_lines = []
    eexist_hits = 0
    for line in lines:
        patched_lines.append(line)
        if 'vnode_open(path,O_CREAT|O_EXCL|O_NOFOLLOW|FREAD|FWRITE,0600,0,&vp,ctx)' in line:
            indent = line[:len(line) - len(line.lstrip())]
            patched_lines.append(f'{indent}if(error==EEXIST){{extern volatile uint32_t native_data_persist_state;if(native_data_persist_state==2)return 0;}}\n')
            eexist_hits += 1
    assert eexist_hits == 2, f'Expected 2 vnode_open sites in EldenBtRuntime.inc, got {eexist_hits}'
    bt_file = src_dir / 'EldenBtRuntime.inc'
    bt_file.write_text(''.join(patched_lines), newline='\n')

    for item in overlay['roots']:
        n = item['name']
        if n.endswith('/EldenWatchdogPolicy.inc'):
            item['external-contents'] = str(wd_file)
        elif n.endswith('/EldenIconCpuStage.inc'):
            item['external-contents'] = str(icon_file)
        elif n.endswith('/EldenBtRuntime.inc'):
            item['external-contents'] = str(bt_file)

    ov_path = out_dir / 'kern_exec.overlay.json'
    ov_path.write_text(json.dumps(overlay, indent=2) + '\n')
    cmd = fix_linux_cmd(core_res['command'])
    cmd[cmd.index('-ivfsoverlay') + 1] = str(ov_path)
    obj = out_dir / 'kern_exec.o'
    cmd[cmd.index('-o') + 1] = str(obj)
    cwd = WORK_BASE / 'clean-bt-kernel-linux2/units/working/kern_exec'
    res = subprocess.run(cmd, cwd=cwd, capture_output=True)
    (out_dir / 'kern_exec.log').write_bytes(res.stdout + res.stderr)
    if res.returncode != 0:
        raise RuntimeError(f'kern_exec compile failed:\n{res.stderr.decode(errors="ignore")[-2000:]}')
    return obj


def build_ufs_archive(out_dir: Path, guard):
    v173 = WORK_BASE / 'UniXNU_elden/lab/wifi-fence-v173-20261116/kernel1'
    v173_res = json.loads((v173 / 'result.json').read_text())
    ufs_row = v173_res['native_objects']['ShengUfs']
    overlay = fix_overlay_paths(json.loads((v173 / 'ShengUfs.overlay.json').read_text()))
    overlay['fallthrough'] = True

    src_dir = out_dir / 'ufs_src'
    src_dir.mkdir(parents=True, exist_ok=True)
    for fname in ('NativeUfs.cpp', 'RootCommands.h', 'EldenSdamRecovery.inc'):
        shutil.copyfile(v173 / 'source' / fname, src_dir / fname)

    # Apply patch-elden-data-store.py --ufs
    subprocess.run([sys.executable, str(ROOT / 'scripts/patch-elden-data-store.py'), '--ufs', str(src_dir)], check=True)

    for item in overlay['roots']:
        for fname in ('NativeUfs.cpp', 'RootCommands.h', 'EldenSdamRecovery.inc'):
            if item['name'].endswith('/' + fname):
                item['external-contents'] = str(src_dir / fname)

    # Apply 2 GiB GuardSource.py across ALL ShengUfs overlay source/header/inc files
    total_preds = 0
    patched_by_hash = {}
    for item in overlay['roots']:
        if Path(item['name']).suffix not in ('.h', '.inc', '.c', '.cpp'):
            continue
        f = Path(item['external-contents'])
        if not f.is_file():
            continue
        h = sha(f)
        if h not in patched_by_hash:
            data = f.read_bytes()
            if b'native_owner_data_seed_size' not in data:
                patched_by_hash[h] = None
            else:
                updated, n = guard.patch(data)
                if n:
                    target = src_dir / f'guard-{h[:12]}-{f.name}'
                    target.write_bytes(updated)
                    patched_by_hash[h] = target
                    total_preds += n
                else:
                    patched_by_hash[h] = None
        if patched_by_hash[h] is not None:
            item['external-contents'] = str(patched_by_hash[h])
    assert total_preds == 5, f'Expected 5 predicates in ShengUfs, got {total_preds}'

    ov_path = out_dir / 'ShengUfs.overlay.json'
    ov_path.write_text(json.dumps(overlay, indent=2) + '\n')

    cmd = fix_linux_cmd(ufs_row['command'], rewrite_paths=False)
    cmd[cmd.index('-ivfsoverlay') + 1] = str(ov_path)
    obj = out_dir / 'ShengUfs.o'
    cmd[cmd.index('-o') + 1] = str(obj)
    extra_flags = [
        '-D', 'ELDEN_DATA_STORE=1',
        '-I', str(ROOT / 'scripts/driver-patches'),
        '-I', str(ROOT / 'drivers'),
        '-I', str(ROOT / 'package'),
    ]
    insert_at = cmd.index('-cc1') + 1
    cmd = cmd[:insert_at] + extra_flags + cmd[insert_at:]

    cwd = WORK_BASE / 'clean-bt-kernel-linux2/units/working/ShengUfs'
    if not cwd.exists():
        cwd = out_dir
    res = subprocess.run(cmd, cwd=cwd, capture_output=True)
    (out_dir / 'ShengUfs.log').write_bytes(res.stdout + res.stderr)
    if res.returncode != 0:
        raise RuntimeError(f'ShengUfs compile failed:\n{res.stderr.decode(errors="ignore")[-2000:]}')

    # Compile EldenPersistentData/{Layout,Fence,Gpt,Command}.c
    pd_inc = out_dir / 'pd_inc'
    pd_inc.mkdir(parents=True, exist_ok=True)
    (pd_inc / 'string.h').write_text(
        '#pragma once\n#include <stddef.h>\n'
        'void *memset(void *, int, size_t);\n'
        'void *memcpy(void *, const void *, size_t);\n'
        'int memcmp(const void *, const void *, size_t);\n'
    )
    pd_objs = []
    for mod_name in ('Layout', 'Fence', 'Gpt', 'Command'):
        c_file = ROOT / 'drivers/EldenPersistentData' / f'{mod_name}.c'
        o_file = out_dir / f'EldenPersistentData_{mod_name}.o'
        c_cmd = [
            CLANG, '--target=arm64-apple-ios17.0.0', '-ffreestanding', '-nostdinc', '-O2',
            '-fno-builtin', '-mgeneral-regs-only', '-Wall', '-Wextra',
            '-isystem', '/opt/unixnu-linux/llvm/lib/clang/24/include',
            '-I', str(pd_inc),
            '-I', str(ROOT / 'package'),
            '-I', str(ROOT / 'drivers/EldenPersistentData'),
            '-c', str(c_file), '-o', str(o_file),
        ]
        r = subprocess.run(c_cmd, capture_output=True)
        (out_dir / f'{mod_name}.log').write_bytes(r.stdout + r.stderr)
        if r.returncode != 0:
            raise RuntimeError(f'{mod_name}.c compile failed:\n{r.stderr.decode(errors="ignore")[-2000:]}')
        pd_objs.append(o_file)

    old_ar = v173 / 'libShengUfs/libShengUfs.a'
    ar_dir = out_dir / 'libShengUfs'
    ar_dir.mkdir(parents=True, exist_ok=True)
    names = [n for n in subprocess.check_output(['ar', 't', str(old_ar)], text=True).splitlines() if not n.startswith('__.SYMDEF')]
    assert 'ShengUfs.o' in names
    for n in names:
        data = obj.read_bytes() if n == 'ShengUfs.o' else subprocess.check_output(['ar', 'p', str(old_ar), n])
        (ar_dir / n).write_bytes(data)
    final_names = list(names)
    for o_file in pd_objs:
        shutil.copyfile(o_file, ar_dir / o_file.name)
        final_names.append(o_file.name)
    new_ar = ar_dir / 'libShengUfs.a'
    subprocess.run(['ar', 'rcs', str(new_ar), *final_names], cwd=ar_dir, env=dict(os.environ, ZERO_AR_DATE='1'), check=True)
    return new_ar


def build_ramblock_archive(out_dir: Path):
    res_json = json.loads((WORK_BASE / 'clean-bt-kernel-linux2/native/build/results.json').read_text())
    job = res_json['543']
    ov_src = Path(job['command'][job['command'].index('-ivfsoverlay') + 1])
    overlay = json.loads(ov_src.read_text())

    src_dir = out_dir / 'ram_src'
    src_dir.mkdir(parents=True, exist_ok=True)
    orig_dir = WORK_BASE / 'clean-bt-kernel-linux2/native/build/project/records/cpu-guard-20261111/tree/build/ram-block/src'
    shutil.copyfile(orig_dir / 'NativeRamBlock.cpp', src_dir / 'NativeRamBlock.cpp')
    shutil.copyfile(orig_dir / 'PersistOverlay.h', src_dir / 'PersistOverlay.h')

    subprocess.run([sys.executable, str(ROOT / 'scripts/patch-elden-data-store.py'), '--ramblock', str(src_dir)], check=True)

    ram_cpp = src_dir / 'NativeRamBlock.cpp'
    text = ram_cpp.read_text()
    anchor = '        native_data_persist_gpt_after = native_ufs_store_gpt_check();'
    telemetry = (
        anchor + '\n'
        '        IOLog("ELDEN_RAM_PERSIST state=%u header=%u gpt=%u/%u first=%llu pages=%llu present=%llu loaded=%llu errors=%llu\\n",\n'
        '              (unsigned)native_data_persist_state, (unsigned)native_data_persist_header,\n'
        '              (unsigned)native_data_persist_gpt, (unsigned)native_data_persist_gpt_after,\n'
        '              (unsigned long long)native_data_persist_first_lba, (unsigned long long)native_data_persist_pages,\n'
        '              (unsigned long long)native_data_persist_present, (unsigned long long)native_data_persist_loaded,\n'
        '              (unsigned long long)native_data_persist_errors);'
    )
    assert text.count(anchor) == 1, 'Ambiguous NativeRamBlock.cpp telemetry anchor'
    ram_cpp.write_text(text.replace(anchor, telemetry, 1), newline='\n')

    for item in overlay['roots']:
        if item['name'].endswith('/NativeRamBlock.cpp'):
            item['external-contents'] = str(ram_cpp)
        elif item['name'].endswith('/PersistOverlay.h'):
            item['external-contents'] = str(src_dir / 'PersistOverlay.h')

    ov_path = out_dir / 'NativeRamBlock.overlay.json'
    ov_path.write_text(json.dumps(overlay, indent=2) + '\n')
    cmd = list(job['command'])
    cmd[cmd.index('-ivfsoverlay') + 1] = str(ov_path)
    obj = out_dir / 'NativeRamBlock.o'
    cmd[cmd.index('-o') + 1] = str(obj)
    insert_at = cmd.index('-cc1') + 1
    cmd = cmd[:insert_at] + ['-D', 'ELDEN_DATA_STORE=1'] + cmd[insert_at:]

    cwd = WORK_BASE / 'clean-bt-kernel-linux2/native/build/project/records/cpu-guard-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT'
    r = subprocess.run(cmd, cwd=cwd, capture_output=True)
    (out_dir / 'NativeRamBlock.log').write_bytes(r.stdout + r.stderr)
    if r.returncode != 0:
        raise RuntimeError(f'NativeRamBlock compile failed:\n{r.stderr.decode(errors="ignore")[-2000:]}')

    old_ar = WORK_BASE / 'clean-bt-kernel-linux2/native/archives/RamBlock/libRamBlock.a'
    ar_dir = out_dir / 'libRamBlock'
    ar_dir.mkdir(parents=True, exist_ok=True)
    names = [n for n in subprocess.check_output(['ar', 't', str(old_ar)], text=True).splitlines() if not n.startswith('__.SYMDEF')]
    replaced = 0
    for n in names:
        if 'NativeRamBlock' in n or '543' in n:
            (ar_dir / n).write_bytes(obj.read_bytes())
            replaced += 1
        else:
            (ar_dir / n).write_bytes(subprocess.check_output(['ar', 'p', str(old_ar), n]))
    assert replaced == 1, f'Expected 1 NativeRamBlock member in libRamBlock.a, got {replaced} ({names})'
    new_ar = ar_dir / 'libRamBlock.a'
    subprocess.run(['ar', 'rcs', str(new_ar), *names], cwd=ar_dir, env=dict(os.environ, ZERO_AR_DATE='1'), check=True)
    return new_ar


def build_display_archive(out_dir: Path, guard):
    res_json = json.loads((WORK_BASE / 'clean-bt-kernel-linux2/native/build/results.json').read_text())
    job = res_json['592']
    ov_src = Path(job['command'][job['command'].index('-ivfsoverlay') + 1])
    overlay = json.loads(ov_src.read_text())

    ks_mod = load_module('ks_patch', ROOT / 'drivers/EldenKeyStore/SourcePatch.py')
    glue_bytes = ks_mod.glue()
    glue_bytes, n = guard.patch(glue_bytes)
    assert n == 2, f'Expected 2 predicates in EldenKeyEventsGlue.cpp, got {n}'

    src_dir = out_dir / 'key_src'
    src_dir.mkdir(parents=True, exist_ok=True)
    glue_cpp = src_dir / 'EldenKeyEventsGlue.cpp'
    glue_cpp.write_bytes(glue_bytes)

    for item in overlay['roots']:
        if item['name'].endswith('/EldenKeyEventsGlue.cpp'):
            item['external-contents'] = str(glue_cpp)

    ov_path = out_dir / 'EldenKeyEventsGlue.overlay.json'
    ov_path.write_text(json.dumps(overlay, indent=2) + '\n')
    cmd = list(job['command'])
    cmd[cmd.index('-ivfsoverlay') + 1] = str(ov_path)
    obj = out_dir / 'EldenKeyEventsGlue.o'
    cmd[cmd.index('-o') + 1] = str(obj)

    cwd = WORK_BASE / 'clean-bt-kernel-linux2/native/build/project/records/cpu-full-20261111/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/iokit/DEVELOPMENT'
    r = subprocess.run(cmd, cwd=cwd, capture_output=True)
    (out_dir / 'EldenKeyEventsGlue.log').write_bytes(r.stdout + r.stderr)
    if r.returncode != 0:
        raise RuntimeError(f'EldenKeyEventsGlue compile failed:\n{r.stderr.decode(errors="ignore")[-2000:]}')

    old_ar = WORK_BASE / 'UniXNU_elden/lab/wifi-fence-v173-20261116/kernel1/libNativeLegacyDisplay.late/libNativeLegacyDisplay.late.a'
    ar_dir = out_dir / 'libNativeLegacyDisplay.late'
    ar_dir.mkdir(parents=True, exist_ok=True)
    names = [n for n in subprocess.check_output(['ar', 't', str(old_ar)], text=True).splitlines() if not n.startswith('__.SYMDEF')]
    assert 'EldenKeyEventsGlue.o' in names
    for n in names:
        data = obj.read_bytes() if n == 'EldenKeyEventsGlue.o' else subprocess.check_output(['ar', 'p', str(old_ar), n])
        (ar_dir / n).write_bytes(data)
    new_ar = ar_dir / 'libNativeLegacyDisplay.late.a'
    subprocess.run(['ar', 'rcs', str(new_ar), *names], cwd=ar_dir, env=dict(os.environ, ZERO_AR_DATE='1'), check=True)
    return new_ar


def package_stage3(kernel_dir: Path, out_dir: Path, live_dir: Path):
    wsl_repo = ROOT
    inputs = Path('/root/elden-r86-inputs')
    seed_dir = Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/data-capacity-20261116')
    k_res = json.loads((kernel_dir / 'result.json').read_text())
    plan = json.loads((WORK_BASE / 'bt-r3-chain/entry-plan.json').read_text())
    plan['candidate_sha256'] = k_res['kernel_sha256']
    if 'expected_entry_return_target' in plan:
        plan['expected_entry_return_target'] = k_res['entry_return_target']
    out_dir.mkdir(parents=True, exist_ok=True)
    plan_path = out_dir / 'entry-plan.json'
    plan_path.write_text(json.dumps(plan, indent=2) + '\n')

    entry_dir = out_dir / 'entry'
    if not entry_dir.exists():
        subprocess.run([
            sys.executable, str(wsl_repo / 'tools/prepare_v91_entry.py'),
            '--kernel', str(kernel_dir / 'kernel.macho'),
            '--plan', str(plan_path),
            '--output', str(entry_dir),
        ], check=True)

    v91_files = {p.name: p for p in (inputs / 'v91-icon').iterdir() if p.is_file()}
    library = next(p for n, p in v91_files.items() if 'dylib' in n or 'lib' in n.lower())
    agent = next(p for n, p in v91_files.items() if 'agent' in n.lower())
    live_dir.mkdir(parents=True, exist_ok=True)
    results = {}
    for mode in ('survey', 'init', 'resume'):
        pkg_dir = out_dir / f'package-{mode}'
        audit_json = out_dir / f'audit-{mode}.json'
        if not pkg_dir.exists():
            subprocess.run([
                sys.executable, str(wsl_repo / 'tools/build_v91_boot.py'),
                '--kernel', str(entry_dir / 'kernel.macho'),
                '--entry-report', str(entry_dir / 'result.json'),
                '--fd', str(inputs / 'boot-assets/UEFI.fd'),
                '--loader', str(inputs / 'boot-assets/EldenPayloadLoader.efi'),
                '--data', str(seed_dir / 'data.packed'),
                '--data-report', str(seed_dir / 'result.json'),
                '--expanded-data',
                '--keep-packed-data',
                '--library', str(library),
                '--agent', str(agent),
                '--stock-boot', str(inputs / 'signing/stock-boot.img'),
                '--avbtool', str(inputs / 'signing/avbtool.py'),
                '--key', str(inputs / 'signing/signing-key.pem'),
                '--wcn-report', str(kernel_dir / 'result.json'),
                '--bt-runtime', str(kernel_dir / 'runtime'),
                '--require-wifi-station',
                '--wifi-bluetooth',
                '--persist-mode', mode,
                '--bootshim', str(WORK_BASE / 'bt-r3-chain/package4/BootShim.bin'),
                '--portable-fat',
                '--output', str(pkg_dir),
            ], check=True)
        if not audit_json.exists():
            subprocess.run([
                sys.executable, str(wsl_repo / 'tools/audit_v91_boot.py'),
                '--image', str(pkg_dir / 'boot-signed.img'),
                '--entry-kernel', str(entry_dir / 'kernel.macho'),
                '--entry-report', str(entry_dir / 'result.json'),
                '--stock-boot', str(inputs / 'signing/stock-boot.img'),
                '--parent-vbmeta', str(inputs / 'signing/stock-vbmeta.img'),
                '--data-report', str(seed_dir / 'result.json'),
                '--expanded-data',
                '--keep-packed-data',
                '--wcn-report', str(kernel_dir / 'result.json'),
                '--bt-runtime', str(kernel_dir / 'runtime'),
                '--wifi-bluetooth',
                '--persist-mode', mode,
                '--output', str(audit_json),
            ], check=True)
        aud = json.loads(audit_json.read_text())
        assert aud['accepted_static'] is True
        assert aud['rollback_index'] == 1738713600
        assert aud['footer_location'] == 0
        assert aud['parent_boot_chain_location'] == 3
        assert aud['boot_args_bytes'] <= 1023
        shutil.copyfile(pkg_dir / 'boot-signed.img', live_dir / f'boot-signed-stage3-{mode}.img')
        shutil.copyfile(audit_json, live_dir / f'audit-stage3-{mode}.json')
        results[mode] = {
            'image_sha256': aud['image_sha256'],
            'audit_sha256': sha(audit_json),
            'kernel_sha256': aud['kernel_sha256'],
            'session': aud['session'],
            'boot_args_bytes': aud['boot_args_bytes'],
            'rollback_index': aud['rollback_index'],
            'footer_location': aud['footer_location'],
            'parent_boot_chain_location': aud['parent_boot_chain_location'],
            'accepted_static': aud['accepted_static'],
        }
    (live_dir / 'stage3-packages-summary.json').write_text(json.dumps(results, indent=2) + '\n')
    print(json.dumps(results, indent=2))


def build_umac_runtime(out_dir: Path):
    import re
    sys.path.insert(0, str(ROOT / 'tools'))
    sys.path.insert(0, str(ROOT / 'drivers/EldenWifi/portable/station'))
    from replay_xnu_objects import global_symbols, sections
    from StationOemEapolCritical import station as patch_station, dp_header
    from ScanHttDrain import link_header, oem_srng_header

    def defs(p): return {n for n, v in global_symbols(Path(p)).items() if v[0] & 0x0e}
    def refs(p): return {n for n, v in global_symbols(Path(p)).items() if not v[0] & 0x0e}

    out_dir.mkdir(parents=True, exist_ok=True)
    hif_dir = WORK_BASE / 'UniXNU_elden/lab/wifi-station-hif-20261121/runtime1'
    hif_res = json.loads((hif_dir / 'result.json').read_text())
    pci_src = (hif_dir / 'pci.c').read_text()
    umac_inc = (ROOT / 'drivers/EldenWifi/UmacRegisterAccess.inc').read_text()
    # Extract new elden_umac_wake_get body from UmacRegisterAccess.inc
    g_start = umac_inc.index('static int elden_umac_wake_get(struct ath12k_base *ab)\n{')
    g_end = umac_inc.index('\n}\n', g_start) + 2
    new_get = umac_inc[g_start:g_end]
    old_g_start = pci_src.index('static int elden_umac_wake_get(struct ath12k_base *ab)\n{')
    old_g_end = pci_src.index('\n}\n', old_g_start) + 2
    pci_patched = pci_src[:old_g_start] + new_get + pci_src[old_g_end:]
    # Also sync elden_umac_register_begin from UmacRegisterAccess.inc
    b_start = umac_inc.index('static int elden_umac_register_begin(struct ath12k_base *ab, u32 offset, bool *taken)\n{')
    b_end = umac_inc.index('\n}\n', b_start) + 2
    new_begin = umac_inc[b_start:b_end]
    old_b_start = pci_patched.index('static int elden_umac_register_begin(struct ath12k_base *ab, u32 offset, bool *taken)\n{')
    old_b_end = pci_patched.index('\n}\n', old_b_start) + 2
    pci_patched = pci_patched[:old_b_start] + new_begin + pci_patched[old_b_end:]
    old_put = (
        '    if (ab != elden_umac_owner || !elden_umac_device) return;\n'
        '    if (READ_ONCE(elden_umac_access_refs)) {\n'
        '        ath12k_warn(ab, "ELDEN_UMAC_REG unbind-refused refs=%u\\n", elden_umac_access_refs);\n'
        '        return;\n'
        '    }\n'
        '    ath12k_warn(ab, "ELDEN_UMAC_REG unbound=1 refs=0 fault=%d no-startup-ref=1\\n",\n'
        '                elden_umac_access_fault);\n'
        '    elden_umac_access_enabled = false;\n'
        '    elden_umac_owner = NULL;\n'
        '    elden_umac_device = NULL;'
    )
    new_put = (
        '    if (ab != elden_umac_owner || !elden_umac_device) return;\n'
        '    if (READ_ONCE(elden_umac_access_refs) > 1) {\n'
        '        ath12k_warn(ab, "ELDEN_UMAC_REG unbind-refused refs=%u\\n", elden_umac_access_refs);\n'
        '        return;\n'
        '    }\n'
        '    {\n'
        '        struct mhi_device *device = elden_umac_device;\n'
        '        if (elden_umac_access_refs == 1) {\n'
        '            elden_umac_access_refs = 0;\n'
        '            elden_pci_write32_raw(ab, ELDEN_UMAC_WAKE_OFFSET, 0);\n'
        '            mhi_device_put(device);\n'
        '        }\n'
        '    }\n'
        '    ath12k_warn(ab, "ELDEN_UMAC_REG unbound=1 refs=0 fault=%d startup-hold=1\\n",\n'
        '                elden_umac_access_fault);\n'
        '    elden_umac_access_enabled = false;\n'
        '    elden_umac_owner = NULL;\n'
        '    elden_umac_device = NULL;'
    )
    assert pci_patched.count(old_put) == 1, 'old_put anchor mismatch in pci.c'
    pci_patched = pci_patched.replace(old_put, new_put, 1)
    pci_c = out_dir / 'pci.c'
    pci_c.write_text(pci_patched)

    pci_cmd = []
    for tok in hif_res['units']['pci.c']['command']:
        if tok.endswith('/clang'):
            pci_cmd.append('/root/llvm-20/bin/clang')
        elif tok == '/Applications/Xcode.app/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/lib/clang/17/include':
            pci_cmd.append('/root/llvm-20/lib/clang/20/include')
        else:
            pci_cmd.append(tok.replace('/Users/ciscohe/Desktop/UniXNU_elden', '/root/elden-r86-work/UniXNU_elden'))
    pci_raw, pci_obj, pci_dep = out_dir / 'ath12k_pci.raw.o', out_dir / 'ath12k_pci.o', out_dir / 'ath12k_pci.d'
    pci_cmd[pci_cmd.index(str(hif_dir / 'pci.c'))] = str(pci_c)
    pci_cmd[pci_cmd.index('-o') + 1] = str(pci_raw)
    pci_cmd[pci_cmd.index('-MF') + 1] = str(pci_dep)
    r = subprocess.run(pci_cmd, cwd=out_dir, capture_output=True)
    (out_dir / 'pci_compile.log').write_bytes(r.stdout + r.stderr)
    if r.returncode != 0:
        raise RuntimeError('pci.c compile failed:\n' + r.stderr.decode(errors='ignore')[-2000:])
    rename_txt = WORK_BASE / 'UniXNU_elden/lab/wifi-runtime-20261113/mhi-fixed/objects/rename.txt'
    subprocess.run(['/root/llvm-20/bin/llvm-objcopy', f'--redefine-syms={rename_txt}', str(pci_raw), str(pci_obj)], check=True)
    old_pci = hif_dir / 'ath12k_pci.o'
    assert defs(pci_obj) == defs(old_pci) and refs(pci_obj) == refs(old_pci), 'ath12k_pci.o ABI changed'
    pci_asm = subprocess.check_output(['/root/llvm-20/bin/llvm-objdump', '-dr', str(pci_obj)], text=True)
    assert not any(n.endswith('/__mod_init_func') for n in sections(pci_obj))
    assert not re.search(r'^\s*[0-9a-f]+:\s+[0-9a-f]{8}\s+.*\b[qvdshb]\d+(?:\b|\.)', pci_asm, re.M)

    r98_dir = WORK_BASE / 'r98-runtime'
    r98_res = json.loads((r98_dir / 'result.json').read_text())
    parent_sta = Path(r98_res['parent_source'].replace('/Users/ciscohe/Desktop/UniXNU_elden', '/root/elden-r86-work/UniXNU_elden'))
    sta_cpp = out_dir / 'Station.cpp'
    sta_cpp.write_bytes(patch_station(parent_sta.read_bytes(), oem_target_pdev=False, oem_tcl_v1=True))
    sta_root = ROOT / 'drivers/EldenWifi/portable/station'
    (out_dir / 'WifiDp.h').write_bytes(dp_header((sta_root / 'upstream/WifiDp.h').read_bytes(), single_pdev_bank=True, oem_index_bank=True))
    (out_dir / 'WifiLink.h').write_bytes(link_header((sta_root.parent / 'upstream/WifiLink.h').read_bytes()))
    (out_dir / 'WifiHtt.h').write_bytes(oem_srng_header((sta_root.parent / 'upstream/WifiHtt.h').read_bytes()))
    ov = json.loads((r98_dir / 'overlay.json').read_text())
    for item in ov['roots']:
        ec = item['external-contents']
        if ec.startswith(str(r98_dir)):
            item['external-contents'] = ec.replace(str(r98_dir), str(out_dir))
    ov_path = out_dir / 'overlay.json'
    ov_path.write_text(json.dumps(ov, indent=2) + '\n')
    sta_obj, sta_dep = out_dir / 'Station.o', out_dir / 'Station.d'
    sta_cmd = []
    for tok in r98_res['command']:
        if tok.endswith('/clang++'):
            sta_cmd.append('/root/llvm-20/bin/clang++')
        elif tok.startswith(str(r98_dir)):
            sta_cmd.append(tok.replace(str(r98_dir), str(out_dir)))
        else:
            sta_cmd.append(tok)
    sta_cmd[sta_cmd.index('-ivfsoverlay') + 1] = str(ov_path)
    sta_cmd[sta_cmd.index('-o') + 1] = str(sta_obj)
    sta_cmd[sta_cmd.index('-MF') + 1] = str(sta_dep)
    r2 = subprocess.run(sta_cmd, cwd=out_dir, capture_output=True)
    (out_dir / 'station_compile.log').write_bytes(r2.stdout + r2.stderr)
    if r2.returncode != 0:
        raise RuntimeError('Station.cpp compile failed:\n' + r2.stderr.decode(errors='ignore')[-2000:])
    assert defs(sta_obj) == defs(r98_dir / 'Station.o') and refs(sta_obj) == refs(r98_dir / 'Station.o'), 'Station.o ABI changed'

    binding = out_dir / 'WifiRuntimeMsiBinding.o'
    link_cmd = []
    for i, tok in enumerate(r98_res['link']):
        if i == 0 and tok == 'xcrun':
            continue
        if tok == str(r98_dir / 'Station.o'):
            link_cmd.append(str(sta_obj))
        elif tok.endswith('/wifi-station-hif-20261121/runtime1/ath12k_pci.o'):
            link_cmd.append(str(pci_obj))
        elif tok == str(r98_dir / 'WifiRuntimeMsiBinding.o'):
            link_cmd.append(str(binding))
        else:
            link_cmd.append(tok.replace('/Users/ciscohe/Desktop/UniXNU_elden', '/root/elden-r86-work/UniXNU_elden'))
    r3 = subprocess.run(link_cmd, cwd=out_dir, capture_output=True)
    (out_dir / 'link.log').write_bytes(r3.stdout + r3.stderr)
    if r3.returncode != 0:
        raise RuntimeError('WifiRuntimeMsiBinding.o link failed:\n' + r3.stderr.decode(errors='ignore')[-2000:])
    assert defs(binding) == defs(r98_dir / 'WifiRuntimeMsiBinding.o') and refs(binding) == refs(r98_dir / 'WifiRuntimeMsiBinding.o')

    new_res = json.loads((r98_dir / 'result.json').read_text())
    new_res.update(
        source=str(sta_cpp), source_sha256=sha(sta_cpp),
        object=str(sta_obj), object_sha256=sha(sta_obj),
        overlay=str(ov_path), overlay_sha256=sha(ov_path),
        dp_header=str(out_dir / 'WifiDp.h'), dp_header_sha256=sha(out_dir / 'WifiDp.h'),
        link_header=str(out_dir / 'WifiLink.h'), link_header_sha256=sha(out_dir / 'WifiLink.h'),
        htt_header=str(out_dir / 'WifiHtt.h'), htt_header_sha256=sha(out_dir / 'WifiHtt.h'),
        command=sta_cmd, link=link_cmd, binding_sha256=sha(binding),
        umac_startup_hold=True, ath12k_pci_object=str(pci_obj), ath12k_pci_sha256=sha(pci_obj),
    )
    new_consumed = {}
    for k, v in new_res['consumed_inputs'].items():
        if k == r98_res['source']:
            new_consumed[str(sta_cpp)] = sha(sta_cpp)
        elif k.startswith(str(r98_dir)):
            nk = k.replace(str(r98_dir), str(out_dir))
            new_consumed[nk] = sha(Path(nk))
        else:
            new_consumed[k] = v
    new_res['consumed_inputs'] = new_consumed
    new_res['source_inputs']['drivers/EldenWifi/portable/station/StationOemEapolCritical.py'] = sha(ROOT / 'drivers/EldenWifi/portable/station/StationOemEapolCritical.py')
    new_res['source_inputs']['drivers/EldenWifi/UmacRegisterAccess.inc'] = sha(ROOT / 'drivers/EldenWifi/UmacRegisterAccess.inc')
    new_res['source_inputs']['tools/build_wifi_station_tx_priority.py'] = sha(ROOT / 'tools/build_wifi_station_tx_priority.py')
    (out_dir / 'result.json').write_text(json.dumps(new_res, indent=2) + '\n')
    print(json.dumps({
        'ath12k_pci_sha256': sha(pci_obj),
        'station_sha256': sha(sta_obj),
        'binding_sha256': sha(binding),
        'result': str(out_dir / 'result.json'),
    }, indent=2))


def build_pcie_root_object(out_dir: Path):
    """Compile drivers/EldenPcie/Root.c with scalar freestanding flags for libEldenPcie.a."""
    import re
    sys.path.insert(0, str(ROOT / 'tools'))
    from replay_xnu_objects import global_symbols, sections
    out_dir.mkdir(parents=True, exist_ok=True)
    d = ROOT / 'drivers/EldenPcie'
    obj = out_dir / 'Root.o'
    cmd = [
        '/root/llvm-20/bin/clang', '-target', 'arm64-apple-ios17.0',
        '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror',
        '-ffreestanding', '-fno-builtin', '-fno-stack-protector', '-mgeneral-regs-only',
        '-c', str(d / 'Root.c'), '-o', str(obj),
    ]
    r = subprocess.run(cmd, cwd=out_dir, capture_output=True)
    (out_dir / 'Root.log').write_bytes(r.stdout + r.stderr)
    if r.returncode != 0:
        raise RuntimeError('Root.c compile failed:\n' + r.stderr.decode(errors='ignore')[-2000:])
    asm = subprocess.check_output(['/root/llvm-20/bin/llvm-objdump', '-dr', str(obj)], text=True)
    assert not re.search(r'^\s*[0-9a-f]+:\s+[0-9a-f]{8}\s+.*\b[qvdshb]\d+(?:\b|\.)', asm, re.M), 'SIMD/FP in Root.o'
    assert not any(n.endswith('/__mod_init_func') for n in sections(obj)), 'mod_init_func in Root.o'
    syms = global_symbols(obj)
    exports = sorted(n for n, v in syms.items() if v[0] & 0x0e)
    imports = sorted(n for n, v in syms.items() if not v[0] & 0x0e)
    assert imports == ['_elden_pcie_phy_start'], f'unexpected Root.o imports: {imports}'
    res = {'root_object': str(obj), 'root_sha256': sha(obj), 'source_sha256': sha(d / 'Root.c'), 'exports': exports, 'imports': imports}
    (out_dir / 'root_result.json').write_text(json.dumps(res, indent=2) + '\n')
    print(json.dumps(res, indent=2))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--package-kernel', type=Path, help='Skip object build and package/audit G0/G1/G2 from this kernel dir')
    p.add_argument('--build-umac-runtime', action='store_true', help='Build ath12k_pci.o (startup-hold=1) + Station.o (dp.tcl.r2) + WifiRuntimeMsiBinding.o')
    p.add_argument('--build-pcie-root', action='store_true', help='Build drivers/EldenPcie/Root.o for libEldenPcie.a')
    p.add_argument('--live-dir', type=Path, default=Path('/mnt/d/Desktop/Git/Patch/Y700-Elden/edl_work/live-stage3-persist-20261129'))
    a = p.parse_args()
    out = a.output.resolve()
    if a.build_pcie_root:
        build_pcie_root_object(out)
        return
    if a.build_umac_runtime:
        build_umac_runtime(out)
        return
    if a.package_kernel:
        package_stage3(a.package_kernel.resolve(), out, a.live_dir.resolve())
        return
    out.mkdir(parents=True, exist_ok=True)
    guard = load_module('guard_src', ROOT / 'drivers/EldenDataCapacity/GuardSource.py')

    ke = build_kern_exec(out, guard)
    ufs = build_ufs_archive(out, guard)
    ram = build_ramblock_archive(out)
    disp = build_display_archive(out, guard)
    summary = {
        'kern_exec': {'path': str(ke), 'sha256': sha(ke)},
        'libShengUfs': {'path': str(ufs), 'sha256': sha(ufs)},
        'libRamBlock': {'path': str(ram), 'sha256': sha(ram)},
        'libNativeLegacyDisplay': {'path': str(disp), 'sha256': sha(disp)},
    }
    (out / 'stage3-objects.json').write_text(json.dumps(summary, indent=2) + '\n')
    print(json.dumps(summary, indent=2))


if __name__ == '__main__':
    main()
