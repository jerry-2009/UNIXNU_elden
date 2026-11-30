"""Host C++ + static verification suite for M3.1 A830 Kext ABI v2 Parity.

Verifies all 8 UniXNU/Adreno740#32 upgrades derived by drivers/EldenGpu/AbiParitySource.py:
  - T1: Method 19 16B legacy vs 24B HasCpuTags dual-ABI + Method 20 + stats[24][4]
  - T2: NativeAdrenoGlobalImportIndex + NativeAdrenoPhysPageIndex + 4-tuple SurfaceGenTable
  - T3: 'STAT' 64B seqlock shared status page + A830 single-ring + 67b1f32640 preemptDead keep-alive
  - T4: 1876c27c67 Job::reset() + -Wframe-larger-than=2048 stack-frame gate + zero anti-patterns
  - T5: a79222db38 Qualcomm vendor-id (0x5143u) + A830 device-id fallback (0x44050001u)
  - T6: a5304def45 M4.6 OPT-E1 per-surface producer fence (native_adreno_surface_fence)
  - T7: e1cca22db7 M4.8 Component C DisplayFenceWatch hooks + gop-surface-fence=0 global mode

Runs both static/derivation checks (cross-platform, including Windows without clang++)
and full C++ ASan/UBSan + -Wframe-larger-than=2048 compile-and-run when clang++ is available.
Host/model evidence only; no device IO, no hardware claims.
"""
from pathlib import Path
import argparse, json, os, re, shutil, subprocess, sys, tempfile

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / 'drivers/EldenGpu'


def run_cmd(cmd, log_path=None):
    proc = subprocess.run(list(map(str, cmd)), capture_output=True)
    if log_path is not None:
        Path(log_path).write_bytes(proc.stdout + proc.stderr)
    return proc


def detect_compilers(llvm_dir=None):
    if llvm_dir:
        return [str(Path(llvm_dir) / 'clang++')], [str(Path(llvm_dir) / 'clang')]
    if sys.platform == 'darwin':
        return ['xcrun', 'clang++'], ['xcrun', 'clang']
    env_llvm = os.environ.get('LLVM_DIR')
    if env_llvm and (Path(env_llvm) / 'clang++').is_file():
        return [str(Path(env_llvm) / 'clang++')], [str(Path(env_llvm) / 'clang')]
    if sys.platform.startswith('linux') and Path('/root/llvm-20/bin/clang++').is_file():
        return ['/root/llvm-20/bin/clang++'], ['/root/llvm-20/bin/clang']
    cxx = shutil.which('clang++') or shutil.which('g++')
    cc = shutil.which('clang') or shutil.which('gcc')
    if cxx and cc:
        return [cxx], [cc]
    return None, None


def static_audit_derived(derived):
    """Static & anti-pattern audit of derived A830 ABI v2 sources (T1..T5)."""
    pos, neg, failures = [], [], []
    derived = Path(derived)

    def read_text(name):
        p = derived / name
        if not p.is_file():
            failures.append('missing derived file: ' + name)
            return ''
        return p.read_text(encoding='utf-8', errors='replace')

    abi = read_text('NativeAdrenoABI.h')
    mem_h = read_text('NativeAdrenoMemory.h')
    mem_cpp = read_text('NativeAdrenoMemory.cpp')
    vm_h = read_text('NativeAdrenoVm.h')
    vm_cpp = read_text('NativeAdrenoVm.cpp')
    sub_h = read_text('NativeAdrenoSubmit.h')
    sub_cpp = read_text('NativeAdrenoSubmit.cpp')
    uc_h = read_text('NativeAdrenoUserClient.h')
    uc_cpp = read_text('NativeAdrenoUserClient.cpp')
    pub_cpp = read_text('NativeAdrenoPublish.cpp')
    gii_h = read_text('NativeAdrenoGlobalImportIndex.h')
    ppi_h = read_text('NativeAdrenoPhysPageIndex.h')

    # T1: ABI layout, Method 19/20, all 7 static_asserts, stats[24][4]
    t1_checks = [
        ('NativeAdrenoMethodSubmitManifest = 19', abi),
        ('NativeAdrenoMethodGetSurfaceGen = 20', abi),
        ('NativeAdrenoParamsSubmitManifest = 8', abi),
        ('NativeAdrenoParamsSubmitManifestSeed = 16', abi),
        ('NativeAdrenoParamsStatusPage = 32', abi),
        ('sizeof(NativeAdrenoAbiSubmitAccess) == 24', abi),
        ('sizeof(NativeAdrenoAbiSubmitManifest) == 4080', abi),
        ('sizeof(NativeAdrenoAbiSurfaceGenQuery) == 8', abi),
        ('sizeof(NativeAdrenoAbiSurfaceGenReply) == 8', abi),
        ('sizeof(NativeAdrenoAbiSubmitAccessLegacy) == 16', abi),
        ('sizeof(NativeAdrenoSharedStatus) == 64', abi),
        ('native_adreno_method_stats[24][4]', uc_cpp),
        ('if(method>=24)return;', uc_cpp),
        ('NativeAdrenoManifestFlagHasCpuTags', uc_cpp),
    ]
    for needle, hay in t1_checks:
        if needle in hay:
            pos.append('T1:' + needle)
        else:
            failures.append('T1 missing: ' + needle)

    # T2: GlobalImportIndex + PhysPageIndex + 4-tuple SurfaceGenTable + partial-alias guard
    t2_checks = [
        ('class NativeAdrenoGlobalImportIndex', gii_h),
        ('hasPartialAlias()', gii_h),
        ('class NativeAdrenoPhysPageIndex', ppi_h),
        ('struct NativeAdrenoWriteTarget', vm_h),
        ('out[k].byte_len==t.byte_len', vm_cpp),
        ('global_imports_.hasPartialAlias()', sub_cpp),
        ('trackImportedSurfaceMap', uc_cpp),
        ('trackImportedSurfaceUnmap', uc_cpp),
    ]
    for needle, hay in t2_checks:
        if needle in hay:
            pos.append('T2:' + needle)
        else:
            failures.append('T2 missing: ' + needle)

    # T3: STAT 4 KiB RO page, seqlock, single-ring parity, 67b1f32640 preemptDead keep-alive
    t3_checks = [
        ('NativeAdrenoStatusPageType', pub_cpp),
        ('kIOMapAnywhere|kIOMapReadOnly', pub_cpp),
        ('publishSharedStatus()', pub_cpp),
        ('!g.submit->preemptDead()', pub_cpp),
        ('softwareFenceStatus', sub_cpp),
        ('r_ret[1]=r_ret[0]', sub_cpp),
        ('++recovery_epoch_;bumpSurfaceGenOverflow();', sub_cpp),
    ]
    for needle, hay in t3_checks:
        if needle in hay:
            pos.append('T3:' + needle)
        else:
            failures.append('T3 missing: ' + needle)

    # T4: Job::reset() + zero 12 KiB stack temporary anti-patterns + R1-1 coherent skip
    t4_checks = [
        ('void reset() { memset(this, 0, sizeof(*this)); priority = -1; }', sub_h),
        ('static_assert(__is_trivially_copyable(Job)', sub_h),
        ('job.reset();', sub_cpp),
        ('job->reset();', sub_cpp),
        ('bool coherent=false', mem_h),
        ('!write_combined && !coherent', mem_cpp),
    ]
    for needle, hay in t4_checks:
        if needle in hay:
            pos.append('T4:' + needle)
        else:
            failures.append('T4 missing: ' + needle)

    anti_patterns = [
        ('T4:no job={}; in NativeAdrenoSubmit.cpp', 'job={};', sub_cpp),
        ('T4:no *job=Job{}; in NativeAdrenoSubmit.cpp', '*job=Job{};', sub_cpp),
        ('T4:no pending_manifest_={}; in NativeAdrenoSubmit.cpp', 'pending_manifest_={};', sub_cpp),
        ('T4:no legacy_accesses[ stack array in UserClient', 'NativeAdrenoAbiSubmitAccessLegacy legacy_accesses[', uc_cpp),
    ]
    for label, bad, hay in anti_patterns:
        if bad not in hay:
            neg.append(label)
        else:
            failures.append('anti-pattern present: ' + label)

    # T5: Honest Qualcomm vendor-id (0x5143u) + A830 fallback (NativeAdrenoChipA830), no A740/Apple spoof, table len 20
    pub_idx_vendor = pub_cpp.find('"vendor-id"')
    pub_idx_device = pub_cpp.find('"device-id"')
    pub_idx_name = pub_cpp.find('service->setName("NativeAdrenoGpu");')
    pub_idx_reg = pub_cpp.find('service->registerService();')
    if 0 < pub_idx_vendor < pub_idx_name and 0 < pub_idx_device < pub_idx_name < pub_idx_reg:
        pos.append('T5:vendor-id/device-id published before setName/registerService')
    else:
        failures.append('T5:vendor-id/device-id ordering invalid in NativeAdrenoPublish.cpp')
    if '0x5143u' in pub_cpp and 'NativeAdrenoChipA830' in pub_cpp:
        pos.append('T5:Qualcomm 0x5143u + NativeAdrenoChipA830 fallback')
    else:
        failures.append('T5:missing 0x5143u or NativeAdrenoChipA830 in NativeAdrenoPublish.cpp')
    if '0x43050a01' not in pub_cpp and '0x106b' not in pub_cpp.lower():
        neg.append('T5:no A740 0x43050a01 fallback or Apple 0x106b spoof')
    else:
        failures.append('T5:forbidden A740 fallback or Apple vendor-id found in NativeAdrenoPublish.cpp')
    m_tbl = re.search(r'static const IOExternalMethodDispatch table\[\]=\{(.*?)\};', pub_cpp, re.S)
    if m_tbl:
        entries = re.findall(r'\{&action,', m_tbl.group(1))
        if len(entries) == 20 and 'NativeAdrenoAbiSubmitManifest' in m_tbl.group(1) and 'NativeAdrenoAbiSurfaceGenQuery' in m_tbl.group(1):
            pos.append('T5:externalMethod table has 20 entries incl selector 19/20')
        else:
            failures.append('T5:externalMethod table count=%d (expected 20)' % len(entries))
    else:
        failures.append('T5:externalMethod table not found')

    # T6: OPT-E1 per-surface producer fence (a5304def45)
    t6_checks = [
        ('struct NativeAdrenoSurfaceFenceInfo', sub_h),
        ('surfaceFenceProgress(uint64_t first_pa,uint64_t mid_pa,uint64_t last_pa,NativeAdrenoSurfaceFenceInfo *info)', sub_h),
        ('NativeAdrenoSubmit::surfaceFenceProgress(', sub_cpp),
        ('extern "C" bool native_adreno_surface_fence(uint64_t first_pa,uint64_t mid_pa,uint64_t last_pa,NativeAdrenoSurfaceFenceInfo *info)', pub_cpp),
        ('IOLockTryLock(g.lock)', pub_cpp),
    ]
    for needle, hay in t6_checks:
        if needle in hay:
            pos.append('T6:' + needle)
        else:
            failures.append('T6 missing: ' + needle)

    # T7: DisplayFenceWatch hooks (e1cca22db7) + gop-surface-fence=0 global mode
    t7_checks = [
        ('extern "C" void native_adreno_register_display_wake(void (*cb)(void *ctx),void *ctx);', sub_h),
        ('extern "C" void native_adreno_arm_display_watch(uint32_t r0Target,uint32_t r1Target,uint32_t globalTarget,bool useSurface);', sub_h),
        ('extern "C" void native_adreno_disarm_display_watch(void);', sub_h),
        ('void checkDisplayWatch(bool forceWake=false);', sub_h),
        ('extern "C" void native_adreno_register_display_wake(void (*cb)(void *ctx),void *ctx)', sub_cpp),
        ('extern "C" void native_adreno_arm_display_watch(uint32_t r0Target,uint32_t r1Target,uint32_t globalTarget,bool useSurface)', sub_cpp),
        ('extern "C" void native_adreno_disarm_display_watch(void)', sub_cpp),
        ('checkDisplayWatch(false);', sub_cpp),
        ('checkDisplayWatch(true);', sub_cpp),
    ]
    for needle, hay in t7_checks:
        if needle in hay:
            pos.append('T7:' + needle)
        else:
            failures.append('T7 missing: ' + needle)

    return pos, neg, failures


def run_cpp_suite(tree, derived, out, cxx, cc):
    gpu = tree / 'drivers/Adreno740'
    kits = tree / 'kits'
    stubs = out / 'host-headers'
    for rel in ('IOKit/IOTypes.h', 'IOKit/IOLib.h', 'IOKit/IOReturn.h', 'IOKit/IOBufferMemoryDescriptor.h',
                'kern/task.h', 'sys/resource_private.h'):
        f = stubs / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('// Host only; upstream XnuMemoryFixture supplies doubles.\n')

    contents = [{'type': 'file', 'name': h.name, 'external-contents': str(h)}
                for h in sorted(derived.glob('*.h')) if (gpu / h.name).is_file()]
    vfs = out / 'derived-overlay.yaml'
    vfs.write_text(json.dumps({
        'version': 0, 'case-sensitive': False, 'fallthrough': True,
        'roots': [{'type': 'directory', 'name': str(gpu), 'contents': contents}],
    }, indent=2) + '\n')

    use_vfs = any('clang' in str(x).lower() for x in cxx)
    includes = (['-ivfsoverlay', vfs] if use_vfs else []) + [
        '-I', derived, '-I', gpu, '-I', gpu / 'tests', '-I', stubs,
        '-I', kits / 'ArmSmmu4K', '-I', kits / 'AdrenoPM4',
        '-I', kits / 'AdrenoFirmware', '-I', kits / 'Sm8750Platform',
    ]
    san = ['-fsanitize=address,undefined', '-fno-omit-frame-pointer'] if sys.platform != 'win32' else []
    flags = ['-std=c++17', '-O1', '-g', '-Wall', '-Wextra', '-Werror', *san,
             '-DNATIVE_ADRENO_HOST_TEST', '-include', gpu / 'tests/XnuMemoryFixture.h', *includes]

    def unit(stem):
        return derived / (stem + '.cpp') if (derived / (stem + '.cpp')).is_file() else gpu / (stem + '.cpp')

    # Frame-size gate (-Wframe-larger-than=2048 -Werror=frame-larger-than) on Submit & UserClient
    frame_ok = True
    for stem in ('NativeAdrenoSubmit', 'NativeAdrenoUserClient', 'NativeAdrenoClient', 'NativeAdrenoA830HwInit'):
        obj = out / (stem + '.frame.o')
        fcmd = [*cxx, *flags, '-Wframe-larger-than=2048', '-Werror=frame-larger-than', '-c', unit(stem), '-o', obj]
        proc = run_cmd(fcmd, out / (stem + '.frame.log'))
        if proc.returncode != 0:
            frame_ok = False

    kits_c = sorted(p for p in (kits / 'ArmSmmu4K').glob('ArmSmmu4K*.c') if p.name != 'ArmSmmu4KMmio.c') + \
        [kits / 'AdrenoPM4' / 'AdrenoPM4.c', kits / 'AdrenoPM4' / 'AdrenoConstants.c']
    kit_objs = []
    for i, src in enumerate(kits_c):
        obj = out / ('kit%d.o' % i)
        kc = [*cc, '-std=c11', '-O1', '-Wall', '-Wextra', '-Werror', *san,
              '-I', kits / 'ArmSmmu4K', '-I', kits / 'AdrenoPM4', '-c', src, '-o', obj]
        proc = run_cmd(kc, out / ('kit%d.log' % i))
        if proc.returncode != 0:
            return False, 0, frame_ok, ['kit compile failed: ' + src.name]
        kit_objs.append(obj)

    units = [
        DRIVER / 'tests' / 'test_a830_abi_v2_parity.cpp',
        unit('NativeAdrenoUserClient'),
        unit('NativeAdrenoSubmit'),
        unit('NativeAdrenoVm'),
        unit('NativeAdrenoMemory'),
        gpu / 'NativeAdrenoRing.cpp',
        gpu / 'NativeAdrenoSmmuMemory.cpp',
        gpu / 'NativeAdrenoPreempt.cpp',
        gpu / 'NativeAdrenoTimer.cpp',
    ]
    binary = out / ('test-a830-abi-v2-parity' + ('.exe' if sys.platform == 'win32' else ''))
    link_flags = []
    if sys.platform.startswith('linux') and use_vfs:
        cxx_dir = Path(cxx[0]).parent
        if (cxx_dir / 'ld.lld').exists() or shutil.which('ld.lld'):
            link_flags.append('-fuse-ld=lld')
        elif shutil.which('ld.bfd'):
            link_flags.append('-fuse-ld=bfd')
    proc = run_cmd([*cxx, *flags, *link_flags, *units, *kit_objs, '-o', binary], out / 'build.log')
    if proc.returncode != 0:
        return False, 0, frame_ok, ['C++ compile failed; see build.log']

    env = dict(os.environ)
    env['ASAN_OPTIONS'] = (env.get('ASAN_OPTIONS', '') + ':detect_leaks=0').lstrip(':')
    runp = subprocess.run([str(binary)], capture_output=True, env=env)
    (out / 'run.log').write_bytes(runp.stdout + runp.stderr)
    text = runp.stdout.decode(errors='replace') + runp.stderr.decode(errors='replace')
    errs = []
    iters = 0
    if runp.returncode != 0:
        errs.append('C++ harness exited %d' % runp.returncode)
    m = re.search(r'ABI_V2_PARITY_RESULT \{"iterations":(\d+),"failures":(\d+)\}', text)
    if not m:
        errs.append('ABI_V2_PARITY_RESULT line missing')
    else:
        iters = int(m.group(1))
        if int(m.group(2)) != 0:
            errs.append('C++ harness reported %d failures' % int(m.group(2)))
    if 'runtime error' in text or 'AddressSanitizer' in text:
        errs.append('sanitizer error detected')
    if not frame_ok:
        errs.append('-Wframe-larger-than=2048 gate failed')
    return not errs, iters, frame_ok, errs


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--tree', type=Path)
    p.add_argument('--derived', type=Path)
    p.add_argument('--output', type=Path)
    p.add_argument('--llvm', type=Path)
    p.add_argument('--self-test', action='store_true')
    a = p.parse_args()

    default_tree = ROOT / 'lab/gpu-opt-002/prepared-complete/tree'
    tree = a.tree.resolve() if a.tree else (default_tree if default_tree.is_dir() else None)
    if tree is None or not (tree / 'drivers/Adreno740').is_dir():
        raise SystemExit('pinned tree not found; pass --tree')

    tmp_root = None
    if a.output:
        out = a.output.resolve()
        out.mkdir(parents=True, exist_ok=True)
    else:
        tmp_root = Path(tempfile.mkdtemp(prefix='a830-abi-v2-parity-'))
        out = tmp_root

    try:
        derived = a.derived.resolve() if a.derived else (out / 'derived')
        if not a.derived:
            prep = run_cmd([sys.executable, str(ROOT / 'tools/prepare_gpu_runtime.py'),
                            '--tree', str(tree), '--output', str(derived)], out / 'prepare.log')
            if prep.returncode != 0:
                raise SystemExit('prepare_gpu_runtime.py failed; see prepare.log')

        pos, neg, failures = static_audit_derived(derived)
        cxx, cc = detect_compilers(a.llvm)
        cpp_executed = False
        cpp_iters = 0
        frame_check_passed = None

        if cxx and cc:
            cpp_ok, cpp_iters, frame_check_passed, cpp_errs = run_cpp_suite(tree, derived, out, cxx, cc)
            cpp_executed = True
            if not cpp_ok:
                failures.extend(cpp_errs)
        elif not a.self_test and a.tree and a.derived and a.output:
            # Full offline suite gate requires C++ execution on host toolchain
            failures.append('no C++ compiler (clang++/g++) available to run test_a830_abi_v2_parity.cpp')

        total_iters = len(pos) + len(neg) + cpp_iters
        report = {
            'passed': not failures,
            'case_counts': {'positive': len(pos), 'negative': len(neg)},
            'iterations': total_iters,
            'cpp_executed': cpp_executed,
            'cpp_iterations': cpp_iters,
            'frame_check_passed': frame_check_passed,
            'failures': failures,
            'device_access': False,
            'hardware_qualified': False,
        }
        (out / 'result.json').write_text(json.dumps(report, indent=2) + '\n')
        print('ABI_V2_PARITY_RESULT ' + json.dumps({'iterations': total_iters, 'failures': len(failures)}, separators=(',', ':')))
        if failures:
            raise SystemExit('a830-abi-v2-parity failed: ' + '; '.join(failures))
        print('PASS: a830-abi-v2-parity suite (%d positive + %d negative static, cpp=%s)'
              % (len(pos), len(neg), 'ran' if cpp_executed else 'skipped-no-cxx-on-host'))
    finally:
        if tmp_root is not None:
            shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == '__main__':
    main()
