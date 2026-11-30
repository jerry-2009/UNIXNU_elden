"""Add bounded GPU drain before the qualified UFS/radio shutdown sequence."""
from pathlib import Path
import argparse,hashlib,json,subprocess
from replay_xnu_objects import global_symbols,sections
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--base',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
 out=a.output.resolve();out.mkdir(parents=True,exist_ok=False);base=json.loads((a.base/'result.json').read_text());job=base['native_objects']['ShengUfs']
 src=a.base/'source/EldenSdamRecovery.inc'
 if sha(src)!=job['recovery_sha256']:raise ValueError('Current recovery source changed')
 text=src.read_text()
 if 'ELDEN_DATA_STORE' in text:
  if 'eldenShutdownPersistentData' not in text:
   old_rb=(
    '  int rebootFlags=RB_QUICK;\n'
    '#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE\n'
    '  if(storeMode()==2)rebootFlags=0; // process shutdown and both VFS unmount stages\n'
    '#endif'
   )
   new_rb=(
    '  int rebootFlags=RB_QUICK;\n'
    '#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE\n'
    '  if(storeMode()==2)eldenShutdownPersistentData();\n'
    '#endif'
   )
   shutdown_anchor='static void eldenRecoveryShutdown(void){'
   if text.count(shutdown_anchor)!=1 or text.count(old_rb)!=1:
    raise ValueError('Unable to apply Stage 6 eldenShutdownPersistentData() fix to EldenSdamRecovery.inc')
   persist_helper=(
    '#if defined(ELDEN_DATA_STORE) && ELDEN_DATA_STORE\n'
    '#pragma pack(4)\n'
    'struct elden_vfsstatfs {\n'
    '  uint32_t f_bsize; size_t f_iosize;\n'
    '  uint64_t f_blocks,f_bfree,f_bavail,f_bused,f_files,f_ffree;\n'
    '  struct { int32_t val[2]; } f_fsid;\n'
    '  uint32_t f_owner; uint64_t f_flags;\n'
    '  char f_fstypename[16]; char f_mntonname[1024]; char f_mntfromname[1024];\n'
    '  uint32_t f_fssubtype; void *f_reserved[2];\n'
    '};\n'
    '#pragma pack()\n'
    'extern "C" {\n'
    '  int elden_data_reboot_fence(void);\n'
    '  void *vfs_context_kernel(void);\n'
    '  int vnode_lookup(const char *,int,void **,void *);\n'
    '  void *vnode_mount(void *);\n'
    '  int vnode_put(void *);\n'
    '  struct elden_vfsstatfs *vfs_statfs(void *);\n'
    '  int vfs_unmountbyfsid(void *,int,void *);\n'
    '}\n'
    'static int eldenUnmountMountPath(const char *path,const char *expectFs,bool writableOnly){\n'
    '  void *ctx=vfs_context_kernel();if(!ctx)return 22;\n'
    '  int lastErr=0;\n'
    '  for(unsigned iter=0;iter<4;iter++){\n'
    '    void *vp=nullptr;int err=vnode_lookup(path,0x01,&vp,ctx);\n'
    '    if(err||!vp)return iter?0:err;\n'
    '    void *mp=vnode_mount(vp);struct elden_vfsstatfs *sf=mp?vfs_statfs(mp):nullptr;\n'
    '    bool match=sf&&!strcmp(sf->f_fstypename,expectFs)&&(!writableOnly||!(sf->f_flags&1ULL));\n'
    '    struct { int32_t val[2]; } fsid={{0,0}};if(match){fsid.val[0]=sf->f_fsid.val[0];fsid.val[1]=sf->f_fsid.val[1];}\n'
    '    vnode_put(vp);\n'
    '    if(!match)return lastErr;\n'
    '    lastErr=vfs_unmountbyfsid(&fsid,0x00080000,ctx);\n'
    '    char line[160];snprintf(line,sizeof(line),"\\nELDEN_DATA UNMOUNT path=%s fs=%s err=%d\\n",path,expectFs,lastErr);eldenSdamLog(line);\n'
    '    if(lastErr||writableOnly)return lastErr;\n'
    '  }\n'
    '  return lastErr;\n'
    '}\n'
    'static void eldenShutdownPersistentData(void){\n'
    '  static const char *const overlays[]={"/System/Library/xpc","/usr/libexec","/usr/sbin","/System/Library/CoreServices","/System/Library/Extensions","/System/Library/LaunchDaemons"};\n'
    '  for(unsigned i=0;i<sizeof(overlays)/sizeof(overlays[0]);i++)(void)eldenUnmountMountPath(overlays[i],"bindfs",false);\n'
    '  int derr=eldenUnmountMountPath("/private/var","apfs",true);\n'
    '  if(derr){char line[128];snprintf(line,sizeof(line),"\\nELDEN_DATA UNMOUNT_WARN path=/private/var err=%d\\n",derr);eldenSdamLog(line);}\n'
    '  (void)elden_data_reboot_fence();\n'
    '}\n'
    '#endif\n'
   )
   text=text.replace(shutdown_anchor,persist_helper+shutdown_anchor,1).replace(old_rb,new_rb,1)
  if 'eldenShutdownPersistentData()' not in text or 'rebootFlags=0' in text:
   raise ValueError('Stage 6 invariant violated: EldenSdamRecovery.inc must preserve eldenShutdownPersistentData() + RB_QUICK (never rebootFlags=0)')
 marker='  (void)elden_ufs_idle_stop();'
 if text.count(marker)!=1:
  marker='  elden_ufs_wait_shutdown();'
  if text.count(marker)!=1:raise ValueError('Qualified shutdown hook changed')
 text='extern "C" int elden_gpu_quiesce_for_reboot(uint32_t);\n'+text
 text=text.replace(marker,'''  int gpuStatus=elden_gpu_quiesce_for_reboot(2000000);
  char gpuLine[144];snprintf(gpuLine,sizeof(gpuLine),"\\nELDEN_GPU RPC quiesce=%d; resources retained until reset\\n",gpuStatus);eldenSdamLog(gpuLine);
'''+marker)
 target=out/'EldenSdamRecovery.inc';target.write_text(text)
 overlay=json.loads((a.base/'ShengUfs.overlay.json').read_text());changed=[]
 def replace(nodes):
  for n in nodes:
   if n.get('type')=='file' and n.get('name','').endswith('/EldenSdamRecovery.inc'):
    if sha(Path(n['external-contents']))!=job['recovery_sha256']:raise ValueError('Recovery VFS source differs')
    n['external-contents']=str(target);changed.append(n['name'])
   if 'contents' in n:replace(n['contents'])
 replace(overlay['roots'])
 if not changed:raise ValueError('No actual recovery mapping replaced')
 vfs=out/'ShengUfs.overlay.json';vfs.write_text(json.dumps(overlay,indent=2)+'\n')
 cmd=list(job['command']);index=cmd.index('-ivfsoverlay');cmd[index+1]=str(vfs);obj=out/'ShengUfs.o';cmd[cmd.index('-o')+1]=str(obj)
 r=subprocess.run(cmd,cwd=job['cwd'],capture_output=True);(out/'compile.log').write_bytes(r.stdout+r.stderr);r.check_returncode()
 old=a.base/'ShengUfs.o';symbols=global_symbols(obj);before=global_symbols(old)
 defs=lambda x:{k for k,v in x.items() if v[0]&0xe}
 if defs(symbols)!=defs(before):raise ValueError('Recovery hook changed exports')
 new_imports=set(symbols)-set(before)
 if new_imports!={'_elden_gpu_quiesce_for_reboot'}:raise ValueError('Unexpected new recovery imports: '+str(new_imports))
 if sections(obj).get('__DATA/__mod_init_func')!=sections(old).get('__DATA/__mod_init_func'):raise ValueError('Initializer bytes changed')
 (out/'result.json').write_text(json.dumps({'passed':True,'source_before':sha(src),'source_after':sha(target),'object_sha256':sha(obj),
  'command':cmd,'cwd':job['cwd'],'replaced_mappings':changed,'new_imports':sorted(new_imports),'warnings':r.stderr.count(b'warning:'),
  'gpu_budget_us':2000000,'gpu_before_ufs_shutdown':True,'stage6_persistent_data_guard':True,'panic_path_modified':False,'hardware':False},indent=2)+'\n')
 print('PASS: GPU drain before UFS shutdown; exports/initializers preserved')
if __name__=='__main__':main()
