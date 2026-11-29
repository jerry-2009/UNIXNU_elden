"""Host-verify the opt-007 + M0.2-Fix Mesa/Turnip A830 patches & guardrails; no device IO.

Verifies, against the pinned Mesa tree and the exported patch set:
 1. The five appended patches (A830 chip IDs, bindless-UBO const gating, trivial
    PHI chain resolution, A8xx LRZ CNTL reset after flush, Darwin os_misc sysctl
    OOM fix) sit at the tail of adreno-compiler-inputs.json in exact order,
    strict-apply with zero fuzz on the pinned Mesa sources (plus tu_knl_darwin.cc
    after the upstream Darwin stack), and have no unexpected upstream overlaps.
 2. freedreno_devices.py registers all four A830 chip IDs under CHIP.A8XX with
    a8xx_base + a8xx_gen1.
 3. Static A830 Turnip guardrails (positive + fail-closed negative fault injection):
    - tu-a8xx-lrz-reset-cntl-after-flush present and resets LRZ_CNTL after FD_LRZ_FLUSH
    - mesa-darwin-os-misc-sysctl.patch present and guards sysconf + heap.size fallback
    - supports_double_threadsize = False preserved on A830 (never overridden to True)
    - cs_shared_mem_size <= 32 * 1024 on A830
    - WinNative IB cache 0006 and a8xx_sp_hysteresis absent across the entire patch stack
 4. ASan/UBSan host C unit tests of the exact patched logic, extracted verbatim
    from the patched sources at test time: lookup_value() trivial PHI chain
    resolution (single PHI, multi-hop chain, self-cycle termination, NULL) and
    get_ubo_info()'s bindless const-offset gate (const accepted, dynamic
    rejected - with the unpatched form shown to accept dynamic, as the
    regression contrast).
Host/model evidence only.
"""
from pathlib import Path
import argparse, hashlib, json, re, shutil, subprocess, sys

ROOT=Path(__file__).resolve().parents[1]
ADDED=['patches/mesa/freedreno-a830-chip-id-variants.patch',
       'patches/mesa/ir3-bindless-ubo-const-gating.patch',
       'patches/mesa/ir3-array-to-ssa-phi-chains.patch',
       'patches/mesa/tu-a8xx-lrz-reset-cntl-after-flush.patch',
       'patches/mesa/mesa-darwin-os-misc-sysctl.patch']
TARGETS={'patches/mesa/freedreno-a830-chip-id-variants.patch':'src/freedreno/common/freedreno_devices.py',
         'patches/mesa/ir3-bindless-ubo-const-gating.patch':'src/freedreno/ir3/ir3_nir_analyze_ubo_ranges.c',
         'patches/mesa/ir3-array-to-ssa-phi-chains.patch':'src/freedreno/ir3/ir3_array_to_ssa.c',
         'patches/mesa/tu-a8xx-lrz-reset-cntl-after-flush.patch':'src/freedreno/vulkan/tu_lrz.cc',
         'patches/mesa/mesa-darwin-os-misc-sysctl.patch':'src/util/os_misc.c'}
STACK_EXTRA_TARGETS={
    'patches/mesa/mesa-darwin-os-misc-sysctl.patch':'src/freedreno/vulkan/tu_knl_darwin.cc'
}
CHIP_IDS=['0xffff44050000','0xffff44050001','0x44050000','0x44050001']
MAX_A830_CS_SHARED_MEM = 32 * 1024
FORBIDDEN_PATTERNS = [
    ('winnative_ib_cache_0006', re.compile(r'winnative|ib[_\-\s]*cache.*0006|0006.*ib[_\-\s]*cache', re.I)),
    ('a8xx_sp_hysteresis', re.compile(r'a8xx_sp_hysteresis', re.I)),
]

def run(cmd,log,cwd=None):
    proc=subprocess.run(list(map(str,cmd)),capture_output=True,cwd=cwd)
    Path(log).write_bytes(proc.stdout+proc.stderr)
    return proc.returncode

def find_c_compiler():
    if sys.platform == 'darwin':
        return ['xcrun', 'clang']
    for cand in ('clang', 'gcc'):
        path = shutil.which(cand)
        if path:
            return [path]
    raise SystemExit('no C compiler found (tried xcrun clang, clang, gcc)')

def parse_int_expr(expr):
    expr = expr.strip()
    if not re.fullmatch(r'[0-9xXa-fA-F\s\*]+', expr):
        raise ValueError('unsupported integer expression: ' + expr)
    val = 1
    for part in expr.split('*'):
        val *= int(part.strip(), 0)
    return val

def check_lrz_reset_in_source(tu_lrz_text):
    problems = []
    m = re.search(r'tu_lrz_tiling_end\s*\([^)]*\)\s*\{(.*?)\n\}\s*\nTU_GENX\(tu_lrz_tiling_end\)',
                  tu_lrz_text, re.S)
    if not m:
        return ['tu_lrz_tiling_end body not found']
    body = m.group(1)
    flush_at = body.rfind('FD_LRZ_FLUSH')
    if flush_at < 0:
        problems.append('FD_LRZ_FLUSH missing in tu_lrz_tiling_end')
        return problems
    after = body[flush_at:]
    if not re.search(r'if\s*\(\s*CHIP\s*>=\s*A8XX\s*\)\s*tu6_write_lrz_cntl<CHIP>\(cmd,\s*cs,\s*\{\}\s*\);', after):
        problems.append('A8XX tu6_write_lrz_cntl reset missing after FD_LRZ_FLUSH')
    return problems

def check_darwin_sysctl_in_sources(os_misc_text, knl_darwin_text):
    problems = []
    if os_misc_text.count('#if HAVE_SYSCONF && !DETECT_OS_APPLE') < 2:
        problems.append('os_misc.c missing HAVE_SYSCONF && !DETECT_OS_APPLE guards')
    if '#include <sys/sysctl.h>' not in knl_darwin_text:
        problems.append('tu_knl_darwin.cc missing <sys/sysctl.h>')
    if 'CTL_HW, HW_MEMSIZE' not in knl_darwin_text or 'if (device->heap.size == 0)' not in knl_darwin_text:
        problems.append('tu_knl_darwin.cc missing heap.size==0 HW_MEMSIZE fallback')
    return problems

def check_a830_devices_guardrails(devices_text):
    problems = []
    m_base = re.search(r'a8xx_base\s*=\s*GPUProps\((.*?)\n\s*\)', devices_text, re.S)
    if not m_base:
        problems.append('a8xx_base GPUProps block not found')
    else:
        base_body = m_base.group(1)
        if not re.search(r'supports_double_threadsize\s*=\s*False\b', base_body):
            problems.append('a8xx_base missing supports_double_threadsize = False')
        if re.search(r'supports_double_threadsize\s*=\s*True\b', base_body):
            problems.append('a8xx_base sets supports_double_threadsize = True')
    try:
        block_at = devices_text.index('0xffff44050000')
        add_start = devices_text.rindex('add_gpus', 0, block_at)
        add_end = devices_text.index('))', block_at) + 2
        a830_block = devices_text[add_start:add_end]
    except ValueError:
        problems.append('Adreno 830 add_gpus block not found')
        return problems
    if re.search(r'supports_double_threadsize\s*=\s*True\b', a830_block):
        problems.append('A830 block overrides supports_double_threadsize = True')
    m_cs = re.search(r'cs_shared_mem_size\s*=\s*([^,\n]+)', a830_block)
    if not m_cs:
        problems.append('A830 block missing cs_shared_mem_size')
    else:
        try:
            cs_bytes = parse_int_expr(m_cs.group(1))
            if cs_bytes <= 0 or cs_bytes > MAX_A830_CS_SHARED_MEM:
                problems.append(f'A830 cs_shared_mem_size={cs_bytes} exceeds {MAX_A830_CS_SHARED_MEM}')
        except ValueError as exc:
            problems.append(str(exc))
    return problems

def check_patch_stack_guardrails(patch_items):
    """patch_items: iterable of (name, text) for all patches in the series."""
    problems = []
    names = [n for n, _ in patch_items]
    for req in ('tu-a8xx-lrz-reset-cntl-after-flush.patch', 'mesa-darwin-os-misc-sysctl.patch'):
        if not any(n.endswith(req) for n in names):
            problems.append('required patch missing from series: ' + req)
    for name, text in patch_items:
        for label, pat in FORBIDDEN_PATTERNS:
            if pat.search(name) or pat.search(text):
                problems.append(f'forbidden pattern {label} found in {name}')
        for line in text.splitlines():
            if not line.startswith('+') or line.startswith('+++'):
                continue
            if re.search(r'supports_double_threadsize\s*=\s*True\b', line):
                problems.append(f'{name} overrides supports_double_threadsize = True')
            m_cs = re.search(r'cs_shared_mem_size\s*=\s*([^,\n#]+)', line)
            if m_cs:
                try:
                    val = parse_int_expr(m_cs.group(1))
                    if val > MAX_A830_CS_SHARED_MEM:
                        problems.append(f'{name} raises cs_shared_mem_size to {val}')
                except ValueError:
                    problems.append(f'{name} sets non-constant cs_shared_mem_size')
    return problems

def run_guardrail_negative_tests(devices_text, tu_lrz_text, os_misc_text, knl_darwin_text, patch_items):
    neg = []
    def must_fail(case_name, fn):
        errs = fn()
        if not errs:
            raise SystemExit('guardrail negative case escaped: ' + case_name)
        neg.append(case_name)
    must_fail('lrz_reset_removed_rejected',
              lambda: check_lrz_reset_in_source(tu_lrz_text.replace('tu6_write_lrz_cntl<CHIP>(cmd, cs, {});', '')))
    must_fail('darwin_sysctl_removed_rejected',
              lambda: check_darwin_sysctl_in_sources(os_misc_text.replace(' && !DETECT_OS_APPLE', ''), knl_darwin_text))
    must_fail('double_threadsize_true_rejected',
              lambda: check_a830_devices_guardrails(devices_text.replace('supports_double_threadsize = False', 'supports_double_threadsize = True', 1)))
    must_fail('cs_shared_mem_64k_rejected',
              lambda: check_a830_devices_guardrails(devices_text.replace('cs_shared_mem_size = 32 * 1024', 'cs_shared_mem_size = 64 * 1024')))
    must_fail('winnative_ib_cache_0006_rejected',
              lambda: check_patch_stack_guardrails(list(patch_items) + [('patches/mesa/0006-WinNative-ib-cache.patch', '+/* ib cache */')]))
    must_fail('a8xx_sp_hysteresis_rejected',
              lambda: check_patch_stack_guardrails(list(patch_items) + [('patches/mesa/a8xx-sp-hysteresis.patch', '+a8xx_sp_hysteresis = 1')]))
    must_fail('patch_double_threadsize_override_rejected',
              lambda: check_patch_stack_guardrails(list(patch_items) + [('patches/mesa/bad-dt.patch', '+        supports_double_threadsize = True')]))
    must_fail('patch_cs_shared_mem_64k_rejected',
              lambda: check_patch_stack_guardrails(list(patch_items) + [('patches/mesa/bad-cs.patch', '+        cs_shared_mem_size = 64 * 1024')]))
    return neg

def run_static_self_test():
    """Worktree-local static guardrail check when run without --tree/--mesa."""
    pins = json.loads((ROOT / 'config/inputs/adreno-compiler-inputs.json').read_text())
    lock = json.loads((ROOT / 'config/gpu-build.lock.json').read_text())
    compat = lock.get('compatibility_inputs', {})
    tail = pins['patches'][-len(ADDED):]
    if tail != ADDED:
        raise SystemExit('patch series tail differs: ' + json.dumps(tail))
    patch_dir = ROOT / 'config/inputs/mesa-patches'
    patch_items = []
    for rel in ADDED:
        entry = compat.get(rel)
        if not entry or not entry.get('worktree_file'):
            raise SystemExit('missing lock compatibility_inputs entry: ' + rel)
        wf = ROOT / entry['worktree_file']
        if not wf.is_file():
            raise SystemExit('missing worktree patch file: ' + str(wf))
        raw = wf.read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry['sha256']:
            raise SystemExit('sha256 mismatch for ' + rel)
        patch_items.append((rel, raw.decode('utf-8', errors='replace')))
    for pfile in sorted(patch_dir.glob('*.patch')):
        rel = 'patches/mesa/' + pfile.name
        if not any(n == rel for n, _ in patch_items):
            patch_items.append((rel, pfile.read_text(errors='replace')))
    errs = check_patch_stack_guardrails(patch_items)
    lrz_text = (patch_dir / 'tu-a8xx-lrz-reset-cntl-after-flush.patch').read_text()
    if 'FD_LRZ_FLUSH' not in lrz_text or 'if (CHIP >= A8XX)' not in lrz_text or 'tu6_write_lrz_cntl<CHIP>(cmd, cs, {});' not in lrz_text:
        errs.append('lrz patch missing expected reset hunk')
    sys_text = (patch_dir / 'mesa-darwin-os-misc-sysctl.patch').read_text()
    if '#if HAVE_SYSCONF && !DETECT_OS_APPLE' not in sys_text or 'CTL_HW, HW_MEMSIZE' not in sys_text:
        errs.append('darwin sysctl patch missing expected hunks')
    if errs:
        raise SystemExit('static turnip guardrail failure: ' + '; '.join(errs))
    # Negative self-tests on synthetic fixtures
    synth_dev = (
        'a8xx_base = GPUProps(\n        supports_double_threadsize = False,\n    )\n'
        'add_gpus([\n        GPUId(chip_id=0xffff44050000, name="Adreno (TM) 830"),\n'
        '    ], A6xxGPUInfo(\n        cs_shared_mem_size = 32 * 1024,\n    ))\n'
    )
    synth_lrz = (
        'void tu_lrz_tiling_end(struct tu_cmd_buffer *cmd, struct tu_cs *cs)\n{\n'
        '   tu_emit_event_write<CHIP>(cmd, cs, FD_LRZ_FLUSH);\n'
        '   if (CHIP >= A8XX)\n      tu6_write_lrz_cntl<CHIP>(cmd, cs, {});\n}\n'
        'TU_GENX(tu_lrz_tiling_end);\n'
    )
    synth_os = '#if HAVE_SYSCONF && !DETECT_OS_APPLE\n#if HAVE_SYSCONF && !DETECT_OS_APPLE\n'
    synth_knl = '#include <sys/sysctl.h>\nif (device->heap.size == 0) { int mib[2] = { CTL_HW, HW_MEMSIZE }; }\n'
    if check_a830_devices_guardrails(synth_dev) or check_lrz_reset_in_source(synth_lrz) or check_darwin_sysctl_in_sources(synth_os, synth_knl):
        raise SystemExit('synthetic positive guardrail control failed')
    neg = run_guardrail_negative_tests(synth_dev, synth_lrz, synth_os, synth_knl, patch_items)
    print(f'PASS: turnip patch static guardrails ({len(patch_items)} patches verified, {len(neg)} negative cases rejected); host/model evidence only')
    return 0

def extract_function(text,name):
    scan=0;at=-1
    while True:
        cand=text.index(name,scan)
        window=text[cand:cand+120]
        if '{' in window and (';' not in window[:window.index('{')]):
            at=cand;break
        scan=cand+1
    blank=text.rindex('\n\n',0,at)
    start=blank+2
    depth=0;began=False
    for i in range(at,len(text)):
        c=text[i]
        if c=='{':depth+=1;began=True
        elif c=='}':
            depth-=1
            if began and depth==0:return text[start:i+1]
    raise ValueError('unterminated function: '+name)

def extract_condition(text):
    at=text.index('ir3_bindless_resource(instr->src[0])')
    line_start=text.index('if',at)
    cond_start=text.index('(',line_start)
    depth=0
    for i in range(cond_start,len(text)):
        if text[i]=='(':depth+=1
        elif text[i]==')':
            depth-=1
            if depth==0:return text[cond_start+1:i]
    raise ValueError('condition not found')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for n in ('tree','mesa','output'):p.add_argument('--'+n,type=Path,required=False)
    p.add_argument('--self-test',action='store_true',help='Run worktree-local static guardrail checks without --tree/--mesa')
    a=p.parse_args()
    if a.self_test or (a.tree is None and a.mesa is None and a.output is None):
        return run_static_self_test()
    if a.tree is None or a.mesa is None or a.output is None:
        raise SystemExit('full mode requires --tree, --mesa, and --output (or omit all three for static self-test)')
    tree=a.tree.resolve();mesa=a.mesa.resolve();out=a.output.resolve()
    out.mkdir(parents=True,exist_ok=False)
    result={'phases':{},'device_access':False}
    pins=json.loads((tree/'scripts/data/adreno-compiler-inputs.json').read_text())

    # Phase 1a: the five additions are the tail of the recorded patch series, in order.
    tail=pins['patches'][-len(ADDED):]
    ok=tail==ADDED
    result['phases']['series_tail']={'pass':ok,'tail':tail}
    if not ok:raise SystemExit('patch series tail differs: '+json.dumps(tail))
    patch_bytes={n:(tree/n).read_bytes() for n in ADDED}
    result['patch_sha256']={n:hashlib.sha256(b).hexdigest() for n,b in patch_bytes.items()}

    # Phase 1b: no earlier stack patch touches any of the five pristine-Mesa target files,
    # so per-file application on pristine source equals application after the stack.
    overlap=[]
    for n in pins['patches'][:-len(ADDED)]:
        text=(tree/n).read_text(errors='replace')
        for target in TARGETS.values():
            if target in text:overlap.append((n,target))
    result['phases']['overlap_free']={'pass':not overlap,'overlap':overlap}
    if overlap:raise SystemExit('upstream stack overlaps patch targets: '+json.dumps(overlap))

    # Phase 1c: strict zero-fuzz apply on the pristine pinned sources.
    scratch=out/'apply-scratch';scratch.mkdir()
    run(['git','init','-q',scratch],out/'git-init.log')
    patched={}
    for name,target in TARGETS.items():
        head=subprocess.run(['git','-C',str(mesa),'show','HEAD:'+target],capture_output=True)
        if head.returncode:raise SystemExit('pinned Mesa source missing: '+target)
        dest=scratch/target;dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(head.stdout)
        base=hashlib.sha256(head.stdout).hexdigest()
        include_args=['--include='+target] if name in STACK_EXTRA_TARGETS else []
        rc=run(['git','apply',*include_args,'--check',tree/name],out/(Path(name).stem+'-check.log'),cwd=scratch)
        if rc:raise SystemExit('strict apply check failed: '+name)
        rc=run(['git','apply',*include_args,tree/name],out/(Path(name).stem+'-apply.log'),cwd=scratch)
        if rc:raise SystemExit('strict apply failed: '+name)
        data=dest.read_bytes()
        patched[target]=data.decode()
        result['phases']['strict_apply_'+Path(name).stem]={'pass':True,'base_sha256':base,
            'patched_sha256':hashlib.sha256(data).hexdigest(),'changed':data!=head.stdout}
    # Phase 1d: stacked apply for patches touching upstream-created Darwin files (tu_knl_darwin.cc).
    for name,extra_target in STACK_EXTRA_TARGETS.items():
        for prev in pins['patches'][:-len(ADDED)]:
            prev_text=(tree/prev).read_text(errors='replace')
            if f'diff --git a/{extra_target}' in prev_text:
                rc=run(['git','apply','--include='+extra_target,tree/prev],
                       out/('stack-'+Path(prev).stem+'.log'),cwd=scratch)
                if rc:raise SystemExit('upstream stack apply failed for '+extra_target+': '+prev)
        rc=run(['git','apply','--include='+extra_target,'--check',tree/name],
               out/(Path(name).stem+'-extra-check.log'),cwd=scratch)
        if rc:raise SystemExit('strict extra-target apply check failed: '+name+' -> '+extra_target)
        rc=run(['git','apply','--include='+extra_target,tree/name],
               out/(Path(name).stem+'-extra-apply.log'),cwd=scratch)
        if rc:raise SystemExit('strict extra-target apply failed: '+name+' -> '+extra_target)
        extra_data=(scratch/extra_target).read_bytes()
        patched[extra_target]=extra_data.decode()
        result['phases']['strict_apply_extra_'+Path(name).stem]={'pass':True,
            'target':extra_target,'patched_sha256':hashlib.sha256(extra_data).hexdigest()}

    # Phase 2: A830 chip-ID registration in the patched generator.
    devices=patched['src/freedreno/common/freedreno_devices.py']
    block_at=devices.index('0xffff44050000')
    add_start=devices.rindex('add_gpus',0,block_at)
    info_end=devices.index('num_ccu',block_at)
    block=devices[add_start:info_end]
    ids=sorted(set(re.findall(r'chip_id=(0x[0-9a-fA-F]+)',block)))
    reg={'pass':ids==sorted(CHIP_IDS) and 'CHIP.A8XX' in block and 'a8xx_base' in block and 'a8xx_gen1' in block,
         'chip_ids':ids,'a8xx':'CHIP.A8XX' in block,'a8xx_base':'a8xx_base' in block,'a8xx_gen1':'a8xx_gen1' in block}
    result['phases']['chip_id_registration']=reg
    if not reg['pass']:raise SystemExit('chip-ID registration incomplete: '+json.dumps(reg))

    # Phase 2b: A830 Turnip static guardrails + fail-closed negative fault injection.
    all_patch_items=[(n,(tree/n).read_text(errors='replace')) for n in pins['patches']]
    guard_errs=[]
    guard_errs+=check_lrz_reset_in_source(patched['src/freedreno/vulkan/tu_lrz.cc'])
    guard_errs+=check_darwin_sysctl_in_sources(patched['src/util/os_misc.c'],
                                               patched['src/freedreno/vulkan/tu_knl_darwin.cc'])
    guard_errs+=check_a830_devices_guardrails(devices)
    guard_errs+=check_patch_stack_guardrails(all_patch_items)
    if guard_errs:
        raise SystemExit('A830 Turnip guardrail failed: '+'; '.join(guard_errs))
    neg_cases=run_guardrail_negative_tests(devices,patched['src/freedreno/vulkan/tu_lrz.cc'],
                                           patched['src/util/os_misc.c'],
                                           patched['src/freedreno/vulkan/tu_knl_darwin.cc'],
                                           all_patch_items)
    result['phases']['a830_guardrails']={'pass':True,'lrz_reset_after_flush':True,
        'darwin_os_misc_sysctl':True,'supports_double_threadsize_false':True,
        'cs_shared_mem_size_le_32k':True,'forbidden_patches_absent':True,
        'negative_cases':neg_cases}
    cc=find_c_compiler()

    # Phase 3a: lookup_value behavioral unit test, exact body extracted from the patched source.
    ssa=patched['src/freedreno/ir3/ir3_array_to_ssa.c']
    body=extract_function(ssa,'lookup_value')
    harness='#include <stdio.h>\n#include <stdlib.h>\n' \
        'struct ir3_register;\n' \
        'struct ir3_instruction { int opc; struct ir3_register *data; };\n' \
        'struct ir3_register { struct ir3_instruction *instr; };\n' \
        '#define OPC_META_PHI 1\n' + body + '''
static struct ir3_register *mkreg(struct ir3_instruction *instr){
   struct ir3_register *r=calloc(1,sizeof *r);r->instr=instr;return r;}
int main(void){
   /* NULL input */
   if(lookup_value(NULL)!=NULL)return 1;
   /* non-phi register passes through */
   struct ir3_instruction *real=calloc(1,sizeof *real);real->opc=2;real->data=NULL;
   struct ir3_register *rdst=mkreg(real);
   if(lookup_value(rdst)!=rdst)return 2;
   /* single trivial phi */
   struct ir3_instruction *phi1=calloc(1,sizeof *phi1);phi1->opc=OPC_META_PHI;phi1->data=rdst;
   struct ir3_register *r1=mkreg(phi1);
   if(lookup_value(r1)!=rdst)return 3;
   /* multi-hop chain: phi2 -> phi1 -> real */
   struct ir3_instruction *phi2=calloc(1,sizeof *phi2);phi2->opc=OPC_META_PHI;phi2->data=r1;
   struct ir3_register *r2=mkreg(phi2);
   if(lookup_value(r2)!=rdst)return 4;
   /* three-hop chain */
   struct ir3_instruction *phi3=calloc(1,sizeof *phi3);phi3->opc=OPC_META_PHI;phi3->data=r2;
   struct ir3_register *r3=mkreg(phi3);
   if(lookup_value(r3)!=rdst)return 5;
   /* direct self-cycle terminates and returns the phi itself */
   struct ir3_instruction *selfp=calloc(1,sizeof *selfp);selfp->opc=OPC_META_PHI;
   struct ir3_register *rs=mkreg(selfp);selfp->data=rs;
   if(lookup_value(rs)!=rs)return 6;
   puts("lookup_value: all cases pass");
   return 0;
}
'''
    (out/'test_lookup_value.c').write_text(harness)
    rc=run([*cc,'-std=c11','-O1','-g','-Wall','-Wextra','-Werror',
            '-fsanitize=address,undefined','-fno-omit-frame-pointer',
            out/'test_lookup_value.c','-o',out/'test_lookup_value'],out/'lookup-compile.log')
    if rc:raise SystemExit('lookup_value harness compile failed; see lookup-compile.log')
    rc=run([out/'test_lookup_value'],out/'lookup-run.log')
    result['phases']['lookup_value_unit']={'pass':rc==0,'run_rc':rc,
        'cases':['null','non_phi_passthrough','single_phi','two_hop','three_hop','self_cycle']}
    if rc:raise SystemExit('lookup_value harness failed rc='+str(rc))

    # Phase 3b: get_ubo_info bindless const-offset gate - exact condition extracted from both
    # the pristine (regression contrast) and patched sources, compiled and truth-tabled.
    pristine=subprocess.run(['git','-C',str(mesa),'show','HEAD:src/freedreno/ir3/ir3_nir_analyze_ubo_ranges.c'],
                            capture_output=True,text=True).stdout
    cond_new=extract_condition(patched['src/freedreno/ir3/ir3_nir_analyze_ubo_ranges.c'])
    cond_old=extract_condition(pristine)
    result['conditions']={'pristine':cond_old,'patched':cond_new}
    harness2='#include <stdlib.h>\n#include <stdio.h>\n' \
        'typedef struct { unsigned const_tag; } nir_src;\n' \
        'typedef struct nir_intrinsic_instr { nir_src src[4]; } nir_intrinsic_instr;\n' \
        'static int nir_src_is_const(nir_src s){return s.const_tag!=0;}\n' \
        'static int gate_new(nir_intrinsic_instr *instr,nir_intrinsic_instr *rsrc){\n' \
        '   (void)instr;(void)rsrc;return (' + '('+cond_new+')' + ')?1:0;}\n' \
        'static int gate_old(nir_intrinsic_instr *instr,nir_intrinsic_instr *rsrc){\n' \
        '   (void)instr;(void)rsrc;return (' + '('+cond_old+')' + ')?1:0;}\n' \
        'static nir_intrinsic_instr *mk(unsigned c0,unsigned c1){\n' \
        '   nir_intrinsic_instr *x=calloc(1,sizeof *x);x->src[0].const_tag=c0;x->src[1].const_tag=c1;return x;}\n' \
        'int main(void){\n' \
        '   nir_intrinsic_instr *instr_dyn=mk(0,0),*rsrc_c=mk(1,0);\n' \
        '   if(gate_new(instr_dyn,rsrc_c)!=0)return 11;\n' \
        '   nir_intrinsic_instr *instr_con=mk(0,1);\n' \
        '   if(gate_new(instr_con,rsrc_c)!=1)return 12;\n' \
        '   if(gate_new(instr_con,NULL)!=0)return 13;\n' \
        '   nir_intrinsic_instr *rsrc_nc=mk(0,0);\n' \
        '   if(gate_new(instr_con,rsrc_nc)!=0)return 14;\n' \
        '   if(gate_old(instr_dyn,rsrc_c)!=1)return 15;\n' \
        '   puts("get_ubo_info gate: all cases pass");\n' \
        '   return 0;\n' \
        '}\n'
    (out/'test_ubo_gate.c').write_text(harness2)
    rc=run([*cc,'-std=c11','-O1','-g','-Wall','-Wextra','-Werror',
            '-fsanitize=address,undefined','-fno-omit-frame-pointer',
            out/'test_ubo_gate.c','-o',out/'test_ubo_gate'],out/'ubo-compile.log')
    if rc:raise SystemExit('ubo gate harness compile failed; see ubo-compile.log')
    rc=run([out/'test_ubo_gate'],out/'ubo-run.log')
    result['phases']['ubo_gate_unit']={'pass':rc==0,'run_rc':rc,
        'cases':['dynamic_offset_rejected','const_offset_accepted','null_rsrc_rejected',
                 'nonconst_base_rejected','unpatched_accepts_dynamic_contrast']}
    if rc:raise SystemExit('ubo gate harness failed rc='+str(rc))

    result['pass']=True;result['passed']=True
    result['case_counts']={'positive':10,'negative':len(neg_cases)}
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print('PASS: turnip patch verification; host/model evidence only')
if __name__=='__main__':main()
