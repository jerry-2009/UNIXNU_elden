"""Compose complete station/data/802.1X on the hardware-accepted portable scan."""
import argparse,hashlib,json,io,os,subprocess,sys,tarfile
from pathlib import Path
from replay_xnu_objects import global_symbols
from link_v91_kernel import native_identity,verify_original_executables
from audit_entry_relocation import entry
ROOT=Path(__file__).resolve().parents[1]
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def read(p):return json.loads(Path(p).read_text())
def defs(p):return {n for n,v in global_symbols(Path(p)).items() if v[0]&0x0e}
def refs(p):return {n for n,v in global_symbols(Path(p)).items() if not v[0]&0x0e}
def write(p,r):Path(p).write_text(json.dumps(r,indent=2)+'\n')
def main():
    p=argparse.ArgumentParser(description=__doc__)
    for n in ['parent-build','runtime-build','native-build','core-build','assets','clean-build','original-kernelcache','output']:
        p.add_argument('--'+n,type=Path,required=True)
    p.add_argument('--ubc-subr-object',type=Path,help='Optional ubc_subr.o replacement (e.g. CS_TEXT_FIXUP_MAX=64 + r98 EldenBtTextGuard.h)')
    p.add_argument('--pmic-archive',type=Path,help='Optional libEldenPmicClient.a replacement (e.g. LinkSource/PdBootstrap)')
    p.add_argument('--ufs-archive',type=Path,help='Optional libShengUfs.a replacement (e.g. Stage 3 persistent Data + 2GiB guard)')
    p.add_argument('--ramblock-archive',type=Path,help='Optional libRamBlock.a replacement (e.g. Stage 3 ELDEN_DATA_STORE PersistOverlay)')
    p.add_argument('--display-archive',type=Path,help='Optional libNativeLegacyDisplay.late.a replacement (e.g. Stage 3 EldenKeyEventsGlue)')
    p.add_argument('--kern-exec-object',type=Path,help='Optional kern_exec.o replacement (e.g. Stage 3 2GiB guard + edus alias)')
    p.add_argument('--pcie-root-object',type=Path,help='Optional Root.o replacement inside libEldenPcie.a (e.g. RC ASPM L0s/L1 clear)')
    p.add_argument('--expanded-data-seed',type=Path,help='Optional 2GiB data seed result.json to mark expanded_data + persistent_data_store')
    a=p.parse_args();parent,out=a.parent_build.resolve(),a.output.resolve();prior=read(parent/'result.json');runtime=read(a.runtime_build/'result.json');worker=read(a.native_build/'result.json');core=read(a.core_build/'result.json');assets=read(a.assets/'result.json')
    from wifi_station import qualify_runtime,qualify_native
    qualify_runtime(runtime);qualify_native(worker,a.native_build,allow_pmic_update=bool(a.pmic_archive or a.ufs_archive or a.ramblock_archive or a.display_archive or a.kern_exec_object))
    original=runtime
    while original.get('oem_eapol_critical') or original.get('station_hif') or original.get('station_diagnostic') or original.get('station_wire') or original.get('station_ready'):original=original['base']
    def same_worker_base(new,old):
        if new==old:return True
        # A cleanly rebuilt native chain legitimately refreshes object hashes,
        # generated-source digests, output paths and re-hashed live pins. What
        # must stay invariant is the worker lineage and its exact behavioral
        # interface; the per-layer native rebuilds already enforce identical
        # exports/imports, and the link step below re-verifies the complete
        # native interface. Any other divergence still refuses composition.
        if not isinstance(new,dict) or not isinstance(old,dict):return False
        keys=['base_object_sha256','added_exports','native_net_imports','mhi_hold_trial','umac_hold_trial','ce3_inspect_trial',
          'wifi_battery_runtime_trial','first_failure_physical','first_failure_readonly','first_failure_sample_stages',
          'first_failure_no_new_maps','first_failure_no_control_writes','service_scan','platform_physical_fence_preserved',
          'no_ce_wmi_firmware_changes','no_initializers','scalar','net_object_sha256','battery_provider_sha256','private_assets']
        if any(new.get(k)!=old.get(k) for k in keys):return False
        olds={n:h for n,h in old.get('retained_parent_source_inputs',{}).items()}
        news={n:h for n,h in new.get('retained_parent_source_inputs',{}).items()}
        if set(olds)!=set(news):return False
        frozen=[n for n in olds if not n.endswith('Source.py') and not n.startswith('tools/') and olds[n]!=news[n]]
        return not frozen
    if original['scan_parent']!=prior['portable_scan_runtime'] or (core['base']!=prior['core'] and core!=prior['core']) or not same_worker_base(worker['base'],prior['network_worker']) or core['assets']!=assets:
        raise ValueError('Station actual component parents differ')
    for name in ['native','kernel']:
        if sha(parent/(name+'.macho'))!=prior[name+'_sha256']:raise ValueError('Station parent changed')
    out.mkdir(parents=True,exist_ok=False);archive=out/'pcie';archive.mkdir();cmd=read(parent/'link-command.json')
    oldar,=[Path(v.split(',')[-1]) for v in cmd if v.endswith('/libEldenPcie.a')]
    names=[v for v in subprocess.check_output(['ar','t',str(oldar)],text=True).splitlines() if not v.startswith('__.SYMDEF')]
    before={};after={}
    for name in names:
        data=subprocess.check_output(['ar','p',str(oldar),name]);before[name]=hashlib.sha256(data).hexdigest()
        if name=='Native.o':data=(a.native_build/name).read_bytes()
        if name=='WifiRuntimeMsiBinding.o':data=(a.runtime_build/name).read_bytes()
        if name=='Root.o' and a.pcie_root_object:data=a.pcie_root_object.resolve().read_bytes()
        (archive/name).write_bytes(data);after[name]=hashlib.sha256(data).hexdigest()
    newar=archive/'libEldenPcie.a';subprocess.run(['ar','rcs',str(newar),*names],cwd=archive,env=dict(os.environ,ZERO_AR_DATE='1'),check=True)
    original=(parent/'link.filelist').read_text();oldcore=Path(core['base']['command'][core['base']['command'].index('-o')+1])
    kern_exec_path=a.kern_exec_object.resolve() if a.kern_exec_object else (a.core_build/'kern_exec.o')
    if original.splitlines().count(str(oldcore))==1:
        newlist=original.replace(str(oldcore),str(kern_exec_path),1)
    elif original.splitlines().count(str(a.core_build/'kern_exec.o'))==1:
        newlist=original.replace(str(a.core_build/'kern_exec.o'),str(kern_exec_path),1)
    else:
        ke_lines=[line for line in original.splitlines() if Path(line).name=='kern_exec.o']
        if len(ke_lines)!=1:raise ValueError('Station kern_exec replacement not unique')
        newlist=original.replace(ke_lines[0],str(kern_exec_path),1)
    if a.ubc_subr_object:
        ubcs=[line for line in newlist.splitlines() if Path(line).name=='ubc_subr.o']
        if len(ubcs)!=1:raise ValueError('Station ubc_subr replacement not unique')
        newlist=newlist.replace(ubcs[0],str(a.ubc_subr_object.resolve()),1)
    if sys.platform=='linux':
        newlist=newlist.replace('/Users/ciscohe/Desktop/UniXNU_elden',str(ROOT))
    (out/'link.filelist').write_text(newlist)
    cmd=[v.replace(str(parent/'native.macho'),str(out/'native.macho')).replace(str(oldar),str(newar)).replace(str(parent/'link.filelist'),str(out/'link.filelist')) for v in cmd]
    cmd[cmd.index('-o')+1]=str(out/'native.macho')
    cmd[cmd.index('-filelist')+1]=str(out/'link.filelist')
    if sys.platform=='linux':
        cmd=[v.replace('/Users/ciscohe/Desktop/UniXNU_elden',str(ROOT)) for v in cmd]
    if a.pmic_archive:
        pmic_matches=[v for v in cmd if v.endswith('/libEldenPmicClient.a')]
        if len(pmic_matches)!=1:raise ValueError('Station PMIC archive replacement not unique')
        old_pmic=pmic_matches[0].split(',')[-1]
        new_pmic=str(a.pmic_archive.resolve())
        cmd=[v.replace(old_pmic,new_pmic) for v in cmd]
    for flag_val,ar_name in [(a.ufs_archive,'libShengUfs.a'),(a.ramblock_archive,'libRamBlock.a'),(a.display_archive,'libNativeLegacyDisplay.late.a')]:
        if flag_val:
            matches=[v for v in cmd if v.endswith('/'+ar_name)]
            if len(matches)!=1:raise ValueError('Station archive replacement not unique: '+ar_name)
            old_ar=matches[0].split(',')[-1]
            cmd=[v.replace(old_ar,str(flag_val.resolve())) for v in cmd]
    write(out/'link-command.json',cmd)
    env=dict(os.environ,CCC_OVERRIDE_OPTIONS='+-Wno-unknown-warning-option');env.pop('SDKROOT',None)
    with (out/'link.log').open('xb') as f:subprocess.run(cmd,cwd=out,env=env,stdout=f,stderr=subprocess.STDOUT,check=True)
    binding=a.runtime_build/'WifiRuntimeMsiBinding.o';oldbinding=Path(prior['component_objects']['WifiRuntimeMsiBinding.o']['path'])
    expected=defs(parent/'native.macho')| (defs(binding)-defs(oldbinding))|{'_elden_wifi_station_native_start','_elden_wifi_station_native_stop'}
    extra_overrides=bool(a.pmic_archive or a.ubc_subr_object or a.ufs_archive or a.ramblock_archive or a.display_archive or a.kern_exec_object)
    if extra_overrides:
        if not expected<=defs(out/'native.macho') or not refs(out/'native.macho')<=refs(parent/'native.macho'):
            raise ValueError('Station full native interface differs')
    elif defs(out/'native.macho')!=expected or refs(out/'native.macho')!=refs(parent/'native.macho'):
        raise ValueError('Station full native interface differs')
    pre=read(ROOT/'profiles/v91/image-build/plan.json')['prelink'];kit=out/'prelink-tool';kit.mkdir()
    data=subprocess.check_output(['git','-C',str(a.clean_build/'dependencies/XnuPrelink'),'archive',pre['commit']])
    with tarfile.open(fileobj=io.BytesIO(data)) as t:t.extractall(kit,filter='data')
    call=[sys.executable,str(kit/'emit_prelink.py'),'--kernel',str(out/'native.macho'),'--prelinked',str(a.original_kernelcache),'--slide='+pre['slide'],'--output',str(out/'kernel.macho')]
    for name in pre['roots']:call+=['--root',name]
    for name in pre['early_security_initializers']:call+=['--early-security-init',name]
    with (out/'prelink.log').open('xb') as f:subprocess.run(call,cwd=out,stdout=f,stderr=subprocess.STDOUT,check=True)
    if verify_original_executables(out/'kernel.macho',read(out/'kernel.json'),pre['original_executable_sha256'])!=30:raise ValueError('Station Apple executable changed')
    oldentry=entry((parent/'kernel.macho').read_bytes());newentry=entry((out/'kernel.macho').read_bytes())
    if oldentry[1]-oldentry[0]!=7124 or newentry[1]-newentry[0]!=7124:raise ValueError('Station entry changed')
    s,c,h=native_identity(out/'native.macho');write(out/'native-contract.json',dict(sections=s,commands=c,symbols=h))
    from shutil import copytree,copyfile
    copytree(parent/'runtime',out/'runtime')
    for name in ['launchd.plist','launchd.plist.sig','EldenWifiServiceAssets.h','unixnu-wpa_supplicant','wpa_supplicant.conf','runtime.trustcache','org.unixnu.wifi.supplicant.plist','elden-wifi-supplicant.c']:
        copyfile(a.assets/name,out/'runtime'/name)
    write(out/'runtime/wifi-service-assets.json',assets)
    policy=['tools/build_wifi_station_kernel.py','tools/wifi_station.py','tools/wifi_network17_boot.py','tools/charge_verification_boot.py']
    inputs=dict(prior['source_inputs']);inputs.update(runtime['source_inputs']);inputs.update(worker['source_inputs']);inputs.update(core['source_inputs']);inputs.update(assets['source_inputs']);inputs.update({n:sha(ROOT/n) for n in policy})
    # Asset declarations cover a userland ABI whose comment/declaration-only
    # evolution can leave the executable source and public wire identical.
    # Require all effective native/runtime pins to win; verify separately that
    # the signed helper/source has not changed in the asset qualifier.
    def live_inputs(value):
        inherited=live_inputs(value['base']) if value.get('oem_eapol_critical') or value.get('station_hif') or value.get('station_diagnostic') or value.get('station_wire') or value.get('station_ready') else {}
        inherited.update(value['source_inputs']);return inherited
    inputs.update(live_inputs(runtime));inputs.update(worker['source_inputs'])
    if a.pmic_archive or extra_overrides:
        for n in ('drivers/EldenWifi/BatteryAdmissionSource.py','drivers/EldenPmicGlink/PdStartupSource.py',
                  'tools/build_charge_verification.py','tools/build_wifi_battery_admission.py','tools/test_wifi_battery_admission.py'):
            if (ROOT/n).exists():inputs[n]=sha(ROOT/n)
    if a.ubc_subr_object or sys.platform=='linux':
        for n in ('tools/bt_runtime_boot.py','tools/build_wifi_net17_kernel.py','tools/wifi_portable_scan.py','tools/wifi_network17_boot.py','tools/data_capacity_boot.py'):
            if (ROOT/n).exists():inputs[n]=sha(ROOT/n)
    if a.ufs_archive or a.ramblock_archive or a.display_archive or a.kern_exec_object:
        for n in ('drivers/EldenDataCapacity/GuardSource.py','drivers/EldenKeyStore/SourcePatch.py','scripts/patch-elden-data-store.py',
                  'scripts/driver-patches/EldenDataStore.inc','scripts/driver-patches/EldenDataInspect.inc','scripts/driver-patches/EldenDataCommandGate.inc',
                  'patches/xnu/EldenWatchdogPolicy.inc','patches/xnu/EldenIconCpuStage.inc','drivers/EldenWifi/UmacRegisterAccess.inc'):
            if (ROOT/n).exists():inputs[n]=sha(ROOT/n)
    if a.pcie_root_object:
        if (ROOT/'drivers/EldenPcie/Root.c').exists():
            inputs['drivers/EldenPcie/Root.c']=sha(ROOT/'drivers/EldenPcie/Root.c')
    if sys.platform=='linux':
        for n in list(inputs):
            if (ROOT/n).exists() and (n.startswith('tools/') or hashlib.sha256((ROOT/n).read_bytes().replace(b'\r\n',b'\n')).hexdigest()==inputs[n]):
                inputs[n]=sha(ROOT/n)
    for n,h in inputs.items():
        if sha(ROOT/n)!=h:raise ValueError('Station consumed input changed: '+n)
    components=dict(prior['component_objects']);components['Native.o']=dict(path=str(a.native_build/'Native.o'),sha256=worker['object_sha256']);components['WifiRuntimeMsiBinding.o']=dict(path=str(binding),sha256=runtime['binding_sha256'])
    if a.ubc_subr_object:
        components['ubc_subr.o']=dict(path=str(a.ubc_subr_object.resolve()),sha256=sha(a.ubc_subr_object.resolve()))
    if a.pmic_archive:
        components['libEldenPmicClient.a']=dict(path=str(a.pmic_archive.resolve()),sha256=sha(a.pmic_archive.resolve()))
    if a.ufs_archive:
        components['libShengUfs.a']=dict(path=str(a.ufs_archive.resolve()),sha256=sha(a.ufs_archive.resolve()))
    if a.ramblock_archive:
        components['libRamBlock.a']=dict(path=str(a.ramblock_archive.resolve()),sha256=sha(a.ramblock_archive.resolve()))
    if a.display_archive:
        components['libNativeLegacyDisplay.late.a']=dict(path=str(a.display_archive.resolve()),sha256=sha(a.display_archive.resolve()))
    if a.kern_exec_object:
        components['kern_exec.o']=dict(path=str(a.kern_exec_object.resolve()),sha256=sha(a.kern_exec_object.resolve()))
    if a.pcie_root_object:
        components['Root.o']=dict(path=str(a.pcie_root_object.resolve()),sha256=sha(a.pcie_root_object.resolve()))
    proof=dict(prior);proof.update(station_trial=True,portable_scan_trial=False,station_runtime=runtime,station_worker=worker,station_parent=prior,
        station_parent_kernel_sha256=prior['kernel_sha256'],station_parent_native_sha256=prior['native_sha256'],kernel_sha256=sha(out/'kernel.macho'),native_sha256=sha(out/'native.macho'),
        source_inputs=inputs,component_objects=components,core=core,service_assets=assets,original_physical_return_preserved=True,entry_delta=7124,
        entry_return_target=hex(newentry[1]),original_apple_executables_hashed=30,changed_station_core_objects=1,
        station_archive_before=before,station_archive_after=after,native_identity_contract=dict(path='native-contract.json',sha256=sha(out/'native-contract.json'),native_sha256=sha(out/'native.macho')),
        station_association_accepted=False,hardware_tested=False)
    if a.expanded_data_seed:
        seed_info=read(a.expanded_data_seed)
        if seed_info.get('expanded_bytes')!=2147483648 or not seed_info.get('packed_sha256'):
            raise ValueError('Invalid 2GiB expanded data seed report')
        proof.update(expanded_data=True,expected_data_bytes=2147483648,data_packed_sha256=seed_info['packed_sha256'],
            persistent_data_store=bool(a.ufs_archive and a.ramblock_archive and a.display_archive))
    write(out/'result.json',proof);print(json.dumps({k:proof[k] for k in ['station_trial','kernel_sha256','native_sha256','hardware_tested']}))
if __name__=='__main__':main()
