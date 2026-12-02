"""Derive the Elden runtime from a hash-pinned real A830 implementation."""
from pathlib import Path
import hashlib,json
HERE=Path(__file__).resolve().parent
def sha(b):return hashlib.sha256(b).hexdigest()
def once(s,a,b):
    if s.count(a)!=1:raise ValueError('Runtime source anchor not unique: '+a[:90])
    return s.replace(a,b)
def board():
    spec=json.loads((HERE/'upstream/source.json').read_text());raw=(HERE/'upstream/PaganiGpu.cpp').read_bytes().replace(b'\r\n',b'\n')
    if sha(raw)!=spec['sha256']:raise ValueError('Donor runtime source changed')
    s=raw.decode().replace('\r\n','\n')
    # Keep the real platform operations; discard phone-only status integration.
    s=s[:s.index('extern "C" int pagani_gpu_start()')]
    s=once(s,'#include "PaganiGpuVotes.h"','#include "EldenGpuVotes.h"\n#include "Runtime.h"\n#include "Sm8750Rpmh.h"')
    s=once(s,'#include "PeripheralStatus.h"','')
    s=once(s,'int startup_result=kIOReturnNotReady;','')
    for line in ['extern "C" void boot_progress_display_status(const char *,uint64_t);',
                 'extern "C" int boot_log_export_put(uint32_t,uint32_t,uint32_t,const void *,uint32_t) {return -1;}',
                 'extern "C" void pagani_gpu_trace_start();']:
        s=once(s,line,'')
    s=once(s,'namespace {','''extern "C" int elden_recovery_armed(void);
extern "C" int elden_recovery_rpc_ready(void);
extern "C" IOReturn native_adreno_quiesce_for_reboot(uint32_t);
extern "C" void native_adreno_close_gate(void);
extern "C" void elden_gpu_framebuffer_block_for_reboot(void);
extern "C" volatile int32_t native_adsp_stats[16];
namespace {
static volatile uint32_t runtimeState=EldenGpuIdle,runtimeStage,runtimeResult,stopRequested;
static uint64_t targetHz,startDeadline;
static uint64_t clockUs(){uint64_t ns=0;absolutetime_to_nanoseconds(mach_absolute_time(),&ns);return ns/1000;}
static bool ioAllowed(){unsigned state=__atomic_load_n(&runtimeState,__ATOMIC_ACQUIRE);
    return state==EldenGpuStarting?(!__atomic_load_n(&stopRequested,__ATOMIC_ACQUIRE)&&clockUs()<startDeadline):
        state==EldenGpuReady||state==EldenGpuClosing;}
''')
    s=once(s,'    bool open(uint64_t physical,size_t length,bool memory=false) {','    bool open(uint64_t physical,size_t length,bool memory=false) {\n        if(!ioAllowed())return false;')
    s=once(s,'return cpu && !(at&3)','return ioAllowed() && cpu && !(at&3)')
    s=once(s,'struct State {','''struct State {
    static void *operator new(size_t bytes) noexcept {return IOMallocZero(bytes);}
    static void operator delete(void *p,size_t bytes) noexcept {if(p)IOFree(p,bytes);}''')
    s=once(s,'} g;','};\nstatic State *context;\n#define g (*context)')
    s=once(s,'__atomic_store_n(&current_stage,name,__ATOMIC_RELEASE);boot_progress_display_status(name,value);',
              '__atomic_store_n(&current_stage,name,__ATOMIC_RELEASE);__atomic_fetch_add(&runtimeStage,1u,__ATOMIC_RELAXED);')
    s=s.replace('Pagani GPU:', 'Elden GPU:')
    begin=s.index('int vote(const rpmh_command *commands,unsigned count) {');end=s.index('\nuint32_t maximum',begin)
    s=s[:begin]+'''int vote(const rpmh_command *commands,unsigned count) {
    if(!count||count>16||!ioAllowed())return -22;
    Sm8750RpmhCmd request[16];for(unsigned i=0;i<count;++i)request[i]={commands[i].address,commands[i].value};
    const Sm8750RpmhIo io={nullptr,rsc_read,rsc_write,rsc_delay};Sm8750RpmhResult result{};
    const uint32_t wait_mask=(count>0 && count<32)?((1u<<count)-1u):0u;
    int rc=Sm8750RpmhWriteActive(&io,request,count,wait_mask,&result);
    if(rc) {
        IOLog("Elden GPU rpmh vote fail rc=%d count=%u wait_mask=0x%x step=%u status=0x%x reg=0x%x value=0x%x tcs=0x%x\\n",
            rc,count,wait_mask,result.step,result.status,result.reg,result.value,result.tcs);
        stage("GPU shared RPMh failed",(uint64_t(result.tcs)<<32)|uint32_t(rc));
    }
    return rc;
}'''+s[end:]
    prep_begin=s.index('int prepare_inputs() {');prep_end=s.index('\nint prepare_smmu()',prep_begin)
    s=s[:prep_begin]+'''int prepare_inputs() {
    int snap_rc=0,cmd_db_rc=0,soc_rc1=0,soc_rc2=0,qfprom_rc=0,build_rc=0;
    const char *fail_step=nullptr;
    if(!g.cmddb.open(0x81c60000,0x20000,true)) {fail_step="open_cmddb";}
    else if(!g.smem.open(0x81d00000,0x200000,true)) {fail_step="open_smem";}
    else if(!g.qfprom.open(0x221c8000,0x1000)) {fail_step="open_qfprom";}
    else if((snap_rc=snapshot(g.cmddb,g.db_snapshot))!=0) {fail_step="snapshot";}
    else if((cmd_db_rc=Sm8750GmuCommandDbInputs(static_cast<const uint8_t *>(g.db_snapshot.mapping()),g.db_snapshot.bytes(),&g.votes))!=0) {fail_step="cmd_db";}
    else if((soc_rc1=Sm8750SocInfoGpuCode(g.smem.cpu,g.smem.bytes,&g.soc_id,&g.soc_code))!=0) {fail_step="socinfo1";}
    else if((g.soc_id&0xffff)!=0x26a && (g.soc_id&0xffff)!=0x27f) {fail_step="soc_whitelist";}
    else {
        uint32_t second_id=0,second_code=0;
        barrier(nullptr);
        if((soc_rc2=Sm8750SocInfoGpuCode(g.smem.cpu,g.smem.bytes,&second_id,&second_code))!=0) {fail_step="socinfo2";}
        else if(second_id!=g.soc_id || second_code!=g.soc_code) {fail_step="socinfo_mismatch";}
        else if((qfprom_rc=g.qfprom.read(0x138,&g.speed_bin))!=0) {fail_step="qfprom_read";}
        else {
            g.speed_bin&=511;
            build_rc=int(elden_gpu_build_startup(&g.votes,g.speed_bin,targetHz,&g.startup,&g.initial,&g.bandwidth));
            if(build_rc) fail_step="build_startup";
        }
    }
    if(fail_step) {
        IOLog("Elden GPU prepare_inputs fail step=%s snap_rc=%d cmd_db_rc=%d soc_rc=%d/%d soc_id=0x%x soc_code=0x%x qfprom_rc=%d speed_bin=0x%x target_hz=%llu build_rc=%d\\n",
            fail_step,snap_rc,cmd_db_rc,soc_rc1,soc_rc2,g.soc_id,g.soc_code,qfprom_rc,g.speed_bin,(unsigned long long)targetHz,build_rc);
        return -1;
    }
    IOLog("Elden GPU prepare_inputs ok soc_id=0x%x soc_code=0x%x speed_bin=0x%x target_hz=%llu initial=%u bw=%u gpu_cnt=%u gmu_cnt=%u\\n",
        g.soc_id,g.soc_code,g.speed_bin,(unsigned long long)targetHz,g.initial,g.bandwidth,g.startup.gpu_count,g.startup.gmu_count);
    return 0;
}'''+s[prep_end:]
    s=once(s,'    int power_rc=Sm8750GpuPowerOn(&power,&g.power);\n    if(power_rc)return power_rc;',
              '    int power_rc=Sm8750GpuPowerOn(&power,&g.power);\n    IOLog("Elden GPU power rc=%d stage=%u win=%u off=0x%x val=0x%x\\n",power_rc,g.power.stage,g.power.window,g.power.offset,g.power.value);\n    if(power_rc)return power_rc;')
    s=once(s,'    uint32_t reset;\n    if(gmu_read(nullptr,REG_GMU_CM3_SYSRESET,&reset) || reset!=1)return -1;',
              '    uint32_t reset=~0u;\n    int reset_rc=gmu_read(nullptr,REG_GMU_CM3_SYSRESET,&reset);\n    if(reset_rc || reset!=1){IOLog("Elden GPU cm3_reset fail rc=%d val=0x%x\\n",reset_rc,reset);return -1;}')
    s=once(s,'    stage("GPU secure CX");if(Sm8750GpuSecureCxInit(&scm_io,&g.cx_result))return -1;',
              '    stage("GPU secure CX");\n    wait_adsp_scm_idle();\n    uint32_t cx_smc0=scm_invoke_calls,cx_tr20=scm_tr2_retries,cx_wq0=scm_wq_resumes;\n    int cx_rc=Sm8750GpuSecureCxInit(&scm_io,&g.cx_result);\n    IOLog("Elden GPU secure_cx rc=%d tr=%lld res=0x%llx calls=%u smc=%u tr2=%u wq=%u\\n",cx_rc,(long long)g.cx_result.transport,(unsigned long long)g.cx_result.result,g.cx_result.calls,scm_invoke_calls-cx_smc0,scm_tr2_retries-cx_tr20,scm_wq_resumes-cx_wq0);\n    if(cx_rc)return -1;')
    s=once(s,'const Sm8750ScmIo scm_io={nullptr,Sm8750ScmInvoke,now,delay,scm_publish};',
              'static uint32_t scm_invoke_calls=0,scm_tr2_retries=0,scm_wq_resumes=0;\nstatic void wait_adsp_scm_idle() {\n    int32_t st0=__atomic_load_n(&native_adsp_stats[0],__ATOMIC_ACQUIRE);\n    if(st0<=0 || st0>=10)return;\n    uint32_t waited_ms=0;\n    while(waited_ms<4000 && ioAllowed()) {\n        IOSleep(10);\n        waited_ms+=10;\n        int32_t st=__atomic_load_n(&native_adsp_stats[0],__ATOMIC_ACQUIRE);\n        if(st<0 || st>=10){IOLog("Elden GPU adsp_scm_wait st0=%d st1=%d waited_ms=%u\\n",st0,st,waited_ms);return;}\n    }\n    IOLog("Elden GPU adsp_scm_wait timeout st0=%d st1=%d waited_ms=%u\\n",st0,__atomic_load_n(&native_adsp_stats[0],__ATOMIC_ACQUIRE),waited_ms);\n}\nint elden_scm_invoke(void *cookie,uint64_t r[8]) {\n    uint64_t orig[8];\n    for(unsigned i=0;i<8;++i)orig[i]=r[i];\n    for(unsigned attempt=0;attempt<=32;++attempt) {\n        for(unsigned i=0;i<8;++i)r[i]=orig[i];\n        ++scm_invoke_calls;\n        int rc=Sm8750ScmInvoke(cookie,r);\n        if(rc)return rc;\n        if((int64_t)r[0]!=2)return 0;\n        if(attempt==32)return 0;\n        ++scm_tr2_retries;\n        uint32_t wq_ctx=(uint32_t)r[1];\n        uint32_t call_ctx=(uint32_t)r[2];\n        bool woken=false;\n        for(unsigned wq_poll=0;wq_poll<32 && !woken;++wq_poll) {\n            uint64_t gq[8]={0xc2002403ULL,0,0,0,0,0,0,0};\n            ++scm_invoke_calls;\n            if(!Sm8750ScmInvoke(cookie,gq) && gq[0]==0) {\n                if((uint32_t)gq[1]==wq_ctx){woken=true;break;}\n            } else {\n                IODelay(wq_poll<3?(2000u+wq_poll*1000u):5000u);\n            }\n        }\n        if(woken) {\n            ++scm_wq_resumes;\n            uint64_t wfn=0x42002402ULL,wa6=0;\n            for(unsigned cont=0;cont<64;++cont) {\n                uint64_t res[8]={wfn,1ULL,(uint64_t)call_ctx,0,0,0,wa6,0};\n                ++scm_invoke_calls;\n                int wrc=Sm8750ScmInvoke(cookie,res);\n                if(wrc)return wrc;\n                if(res[0]==1){wfn=1ULL;wa6=res[6];continue;}\n                for(unsigned i=0;i<8;++i)r[i]=res[i];\n                if((int64_t)r[0]!=2)return 0;\n                break;\n            }\n        }\n        IODelay(attempt<3?(2000u+attempt*1000u):5000u);\n    }\n    return 0;\n}\nconst Sm8750ScmIo scm_io={nullptr,elden_scm_invoke,now,delay,scm_publish};')
    s=once(s,'    if(vote(&cnoc,1) || vote(ddr,3))return -1;',
              '    int cnoc_rc=vote(&cnoc,1),ddr_rc=cnoc_rc?0:vote(ddr,3);\n    if(cnoc_rc || ddr_rc){IOLog("Elden GPU bus_vote fail cnoc=%d ddr=%d\\n",cnoc_rc,ddr_rc);return -1;}')
    s=once(s,'    stage("GPU SMMU");int smmu_rc=prepare_smmu();if(smmu_rc)return smmu_rc;',
              '    stage("GPU SMMU");int smmu_rc=prepare_smmu();\n    IOLog("Elden GPU smmu rc=%d phase=%u id1=0x%x off=0x%zx val=0x%x ctx=%u gmu_step=%u gpu_step=%u\\n",smmu_rc,g.smmu_plan.phase,g.smmu_id1,g.smmu_offset,g.smmu_value,g.smmu_context,g.gmu_report.step,g.gpu_report.step);\n    if(smmu_rc)return smmu_rc;')
    s=once(s,'    stage("GPU firmware memory");if(prepare_memory())return -1;',
              '    stage("GPU firmware memory");int mem_rc=prepare_memory();\n    if(mem_rc){IOLog("Elden GPU memory fail rc=%d\\n",mem_rc);return -1;}')
    s=once(s,'    if(Sm8750GmuColdStart(&g.gmu,&g.config,&g.startup,&limits,&g.gmu_result) ||\n        Sm8750GmuSetPerformance(&g.gmu,g.initial,g.bandwidth,&g.runtime))return -1;',
              '    int cold_rc=int(Sm8750GmuColdStart(&g.gmu,&g.config,&g.startup,&limits,&g.gmu_result));\n    int perf_rc=cold_rc?0:int(Sm8750GmuSetPerformance(&g.gmu,g.initial,g.bandwidth,&g.runtime));\n    IOLog("Elden GPU gmu cold=%d perf=%d load_p=%u fw=0x%x hfi=0x%x proto=%u ao=0x%x cm3=0x%x\\n",cold_rc,perf_rc,g.gmu_result.load.phase,g.gmu_result.load.firmware_init_result,g.gmu_result.load.hfi_status,unsigned(g.gmu_result.protocol_status),g.gmu_result.load.ao_fault_status,g.gmu_result.load.cm3_fault_status);\n    if(cold_rc || perf_rc)return -1;')
    s=once(s,'    if(Sm8750GmuGpuOob(&g.gmu,1,&g.runtime))return -1;\n    uint32_t gx;\n    if(gmu_read(nullptr,0x1f7e8,&gx) || (gx&3) || g.cxmisc.read(0x83*4,&gx) || (gx&0x18))return -1;',
              '    int oob_rc=int(Sm8750GmuGpuOob(&g.gmu,1,&g.runtime));\n    uint32_t gx=0,cxm=0;\n    int gx_rc=oob_rc?0:gmu_read(nullptr,0x1f7e8,&gx);\n    int cxm_rc=(oob_rc||gx_rc)?0:g.cxmisc.read(0x83*4,&cxm);\n    IOLog("Elden GPU oob=%d gx_rc=%d gx=0x%x cxm_rc=%d cxm=0x%x\\n",oob_rc,gx_rc,gx,cxm_rc,cxm);\n    if(oob_rc || gx_rc || (gx&3) || cxm_rc || (cxm&0x18))return -1;')
    s=once(s,'    const NativeAdrenoCpInitConfig cp={GpuSqeIova,GpuPwrupIova,1,GpuAqeIova};uint32_t fence,observed;\n    if(g.cp.run(&gpu_io,&g.ring,&cp,&fence) || g.ring.wait(fence,&clock_io,200000,&observed)!=NativeAdrenoRingFenceComplete)return -1;',
              '    const NativeAdrenoCpInitConfig cp={GpuSqeIova,GpuPwrupIova,1,GpuAqeIova};uint32_t fence=0,observed=0;\n    int cp_rc=g.cp.run(&gpu_io,&g.ring,&cp,&fence);\n    int cp_wait=cp_rc?-1:int(g.ring.wait(fence,&clock_io,200000,&observed));\n    IOLog("Elden GPU cp run=%d wait=%d fence=%u obs=%u\\n",cp_rc,cp_wait,fence,observed);\n    if(cp_rc || cp_wait!=NativeAdrenoRingFenceComplete)return -1;')
    s=once(s,'    stage("GPU ZAP secure exit");\n    if(g.hardware.finish(&g.ring,&g.cp,&clock_io,200000,authenticate,nullptr,\n        const_cast<uint8_t *>(g.gpu_memory[3].cpu),GpuPageBytes,&visibility))return -1;',
              '    stage("GPU ZAP secure exit");\n    wait_adsp_scm_idle();\n    uint32_t zap_smc0=scm_invoke_calls,zap_tr20=scm_tr2_retries,zap_wq0=scm_wq_resumes;\n    int zap_rc=g.hardware.finish(&g.ring,&g.cp,&clock_io,200000,authenticate,nullptr,\n        const_cast<uint8_t *>(g.gpu_memory[3].cpu),GpuPageBytes,&visibility);\n    IOLog("Elden GPU zap rc=%d phase=%u auth=%u tr=%lld res=0x%llx calls=%u smc=%u tr2=%u wq=%u\\n",zap_rc,g.zap_result.phase,g.zap_result.authenticated,(long long)g.zap_result.scm.transport,(unsigned long long)g.zap_result.scm.result,g.zap_result.scm.calls,scm_invoke_calls-zap_smc0,scm_tr2_retries-zap_tr20,scm_wq_resumes-zap_wq0);\n    if(zap_rc)return -1;')
    s=once(s,'    if(g.ring.submit(packet,4,&fence) || g.ring.wait(fence,&clock_io,200000,&observed)!=NativeAdrenoRingFenceComplete ||\n        scratch[0]!=packet[3] || health())return -1;',
              '    int sub_rc=g.ring.submit(packet,4,&fence);\n    int fw_rc=sub_rc?-1:int(g.ring.wait(fence,&clock_io,200000,&observed));\n    uint32_t sc0=scratch[0];int hlth_rc=health();\n    IOLog("Elden GPU fence sub=%d wait=%d obs=%u scratch=0x%x health=%d\\n",sub_rc,fw_rc,observed,sc0,hlth_rc);\n    if(sub_rc || fw_rc!=NativeAdrenoRingFenceComplete || sc0!=packet[3] || hlth_rc)return -1;')
    s=once(s,'    if(g.submit.attach(g.gpu_context.vm(),&g.ring) || g.timer.attach(&time,NativeAdrenoTimeCp,NativeAdrenoChipA830) ||\n        native_adreno_publish(g.gpu_context.vm(),&g.submit,&g.ring,&clock_io,&g.timer,&info,g.gpu_context.inputBits(),g.gpu_report.output_bits))return -1;\n    stage("GPU Metal service");return metal();',
              '    int pub_rc=(g.submit.attach(g.gpu_context.vm(),&g.ring) || g.timer.attach(&time,NativeAdrenoTimeCp,NativeAdrenoChipA830) ||\n        native_adreno_publish(g.gpu_context.vm(),&g.submit,&g.ring,&clock_io,&g.timer,&info,g.gpu_context.inputBits(),g.gpu_report.output_bits))?-1:0;\n    IOLog("Elden GPU publish rc=%d\\n",pub_rc);\n    if(pub_rc)return -1;\n    stage("GPU Metal service");int metal_rc=metal();\n    IOLog("Elden GPU metal rc=%d\\n",metal_rc);\n    return metal_rc;')
    s=once(s,'g.gpucc.open(0x3d90000,0xa000)','g.gpucc.open(0x3d90000,0x9800)')
    # TB322FC Linux arm-smmu-qcom: PREFETCH_DEEP|CPRE|CMTLB for both
    # qcom,adreno and qcom,adreno-gmu. Do not inherit the phone's extra bits.
    s=once(s,'g.smmu.write(g.smmu_offset,0x32b) || g.smmu.read(g.smmu_offset,&g.smmu_value) || g.smmu_value!=0x32b',
              'g.smmu.write(g.smmu_offset,0x303) || g.smmu.read(g.smmu_offset,&g.smmu_value) || g.smmu_value!=0x303')
    s=once(s,'    for(unsigned i=0;i<2;++i)g.bank_offset[i]=g.smmu_plan.bank_offset[i];',
              '    for(unsigned i=0;i<2;++i)g.bank_offset[i]=g.smmu_plan.bank_offset[i];\n    IOLog("Elden GPU smmu plan banks=%u/%u slots=%u/%u/%u\\n",g.smmu_plan.banks[0],g.smmu_plan.banks[1],g.smmu_plan.slots[0],g.smmu_plan.slots[1],g.smmu_plan.slots[2]);')
    s=once(s,'    return g.gpu_context.bringUp(&g.smmu_io,0,2,g.smmu_plan.slots,sids,nullptr,&g.gpu_report,NativeAdrenoChipA830);',
              '    rc=g.gpu_context.bringUp(&g.smmu_io,g.smmu_plan.banks[0],2,g.smmu_plan.slots,sids,nullptr,&g.gpu_report,NativeAdrenoChipA830);\n    IOLog("Elden GPU smmu gpu_report rc=%d step=%u status=0x%x id2=0x%x out_bits=%u prog=%u/%u route=%u/%u\\n",rc,g.gpu_report.step,unsigned(g.gpu_report.status),g.gpu_report.id2,g.gpu_report.output_bits,g.gpu_report.program_phase,g.gpu_report.program_status,g.gpu_report.route_phase,g.gpu_report.route_status);\n    return rc;')
    # Reuse maximum-vote retention while shared firmware consumers have no
    # precise live ledger. Do not lower a shared rail on shutdown.
    s=s.replace('// shortcut: retain maximum valid shared corners; replace when inherited display/CPU votes have a common owner.',
       '// Initial retention policy: keep highest valid shared corners; do not lower inherited consumers. Dynamic power management is separate.')
    s+=r'''
extern "C" int elden_gpu_start(uint64_t hz) {
    if(!hz||hz>1100000000ULL||!elden_recovery_armed()||!elden_recovery_rpc_ready())return kIOReturnNotReady;
    uint32_t idle=EldenGpuIdle;
    if(!__atomic_compare_exchange_n(&runtimeState,&idle,EldenGpuStarting,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))return kIOReturnBusy;
    __atomic_store_n(&targetHz,hz,__ATOMIC_RELEASE);startDeadline=clockUs()+15000000ULL;
    __atomic_store_n(&context,new State,__ATOMIC_RELEASE);
    int rc=context?start():kIOReturnNoMemory;
    if(!rc&&__atomic_load_n(&stopRequested,__ATOMIC_ACQUIRE))rc=kIOReturnAborted;
    if(rc)native_adreno_close_gate();
    __atomic_store_n(&runtimeResult,uint32_t(rc),__ATOMIC_RELAXED);
    __atomic_store_n(&runtimeState,rc?EldenGpuHeld:EldenGpuReady,__ATOMIC_RELEASE);
    IOLog("Elden GPU startup rc=%x requested=%llu retained=1\n",unsigned(rc),hz);
    return rc;
}
extern "C" int elden_gpu_quiesce_for_reboot(uint32_t budget) {
    if(!budget||budget>2000000)return kIOReturnBadArgument;
    __atomic_store_n(&stopRequested,1u,__ATOMIC_RELEASE);
    unsigned state=__atomic_load_n(&runtimeState,__ATOMIC_ACQUIRE);
    if(state==EldenGpuIdle){unsigned old=EldenGpuIdle;__atomic_compare_exchange_n(&runtimeState,&old,EldenGpuDrained,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);state=__atomic_load_n(&runtimeState,__ATOMIC_ACQUIRE);}
    if(state==EldenGpuDrained)return 0;
    if(state!=EldenGpuReady)return kIOReturnBusy;
    unsigned ready=EldenGpuReady;
    if(!__atomic_compare_exchange_n(&runtimeState,&ready,EldenGpuClosing,false,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))return kIOReturnBusy;
    int rc=native_adreno_quiesce_for_reboot(budget);
    if(!rc)elden_gpu_framebuffer_block_for_reboot();
    __atomic_store_n(&runtimeResult,uint32_t(rc),__ATOMIC_RELAXED);
    __atomic_store_n(&runtimeState,rc?EldenGpuHeld:EldenGpuDrained,__ATOMIC_RELEASE);
    return rc;
}
extern "C" void elden_gpu_runtime_status(EldenGpuRuntimeStatus *out) {
    if(!out)return;
    out->state=__atomic_load_n(&runtimeState,__ATOMIC_ACQUIRE);
    out->stage=__atomic_load_n(&runtimeStage,__ATOMIC_RELAXED);
    out->status=__atomic_load_n(&runtimeResult,__ATOMIC_RELAXED);
    out->retained=__atomic_load_n(&context,__ATOMIC_ACQUIRE)!=nullptr;out->requested_hz=__atomic_load_n(&targetHz,__ATOMIC_ACQUIRE);
}
'''
    return s.encode()

def publisher(raw):
    # Function names/init ABI stay intact; add a caller gate and bounded drain.
    spec=json.loads((HERE/'upstream/publisher-source.json').read_text())
    if sha(raw.replace(b'\r\n',b'\n'))!=spec['sha256']:raise ValueError('Publisher source changed; review the new upstream first')
    s=raw.decode().replace('\r\n','\n')
    s=once(s,'extern "C" int boot_log_export_put(uint32_t generation,uint32_t total,uint32_t offset,const void *data,uint32_t size) __attribute__((weak_import));',
        '''// Elden has no persistent GPU export provider. A static null provider
// preserves the original guarded refusal path without an unreachable BL to0.
using EldenGpuBootLogProvider=int (*)(uint32_t,uint32_t,uint32_t,const void *,uint32_t);
static constexpr EldenGpuBootLogProvider boot_log_export_put=nullptr;''')
    s=once(s,'struct Published {','#include "CallGate.h"\nstatic EldenGpuCallGate eldenGate;\nstruct Published {')
    s=once(s,'        IOSleep(500);\n        IOLockLock(g.lock);','''        IOSleep(500);
        if(eldenGpuClosed(&eldenGate)){thread_terminate(current_thread());return;}
        IOLockLock(g.lock);
        if(eldenGpuClosed(&eldenGate)){IOLockUnlock(g.lock);thread_terminate(current_thread());return;}''')
    s=once(s,'        IOSleep(1);\n        if(!gMailboxOwner',
        '        IOSleep(1);\n        if(eldenGpuClosed(&eldenGate)){thread_terminate(current_thread());return;}\n        if(!gMailboxOwner')
    # Gate complete calls, including sections where existing code drops g.lock.
    for signature,refusal in [('bool AGXDeviceUserClient::mount(', 'false'),
        ('static IOReturn runCore(AGXDeviceUserClient *connection,', 'kIOReturnNotReady'),
        ('IOReturn AGXDeviceUserClient::clientMemoryForType(', 'kIOReturnNotReady'),
        ('IOReturn AGXDeviceUserClient::externalMethod(', 'kIOReturnNotReady')]:
        if s.count(signature)!=1:raise ValueError('Publisher entry changed: '+signature)
        at=s.index('{',s.index(signature))+1
        prefix=''
        if 'clientMemoryForType' in signature:
            s=once(s,'    if(memory)*memory=nullptr;','')
            prefix='\n    if(memory)*memory=nullptr;'
        s=s[:at]+prefix+'\n    EldenGpuCallLease lease(&eldenGate);if(!lease)return '+refusal+';'+s[at:]
    s=once(s,'    IOLockUnlock(g.lock);\n    if(core)delete core;\n    return ok;\n}',
        '    IOLockUnlock(g.lock);\n    if(core)delete core;\n    IOLog("ELDEN_GPU_UC mount proc=%s ok=%d kernel=%d\\n",name_,ok?1:0,kernel?1:0);\n    return ok;\n}')
    s=once(s,'        native_adreno_metal_diag.reports=native_adreno_metal_diag.reports+1;\n    }',
        '        native_adreno_metal_diag.reports=native_adreno_metal_diag.reports+1;\n'
        '        IOLog("ELDEN_GPU_PROBE[%s] %s\\n",connection->name_,line);\n'
        '        static uint32_t elden_meta_logs=0;\n'
        '        if(elden_meta_logs<40){elden_meta_logs++;IOLog("ELDEN_GPU_META n=%u proc=%s handle=0x%llx bytes=%u text=%s\\n",elden_meta_logs,connection->name_,(unsigned long long)meta->handle,(unsigned)meta->bytes,line);}\n'
        '    }')
    s=once(s,'    if(status)__atomic_store_n(&native_adreno_last_error,(uint64_t(method)<<32)|uint32_t(status),__ATOMIC_RELAXED);\n    return status;\n}',
        '    if(status)__atomic_store_n(&native_adreno_last_error,(uint64_t(method)<<32)|uint32_t(status),__ATOMIC_RELAXED);\n'
        '    static uint32_t elden_uc_submit_logs=0;\n'
        '    if(method==NativeAdrenoMethodSubmit && (status || elden_uc_submit_logs<8)){\n'
        '        elden_uc_submit_logs++;\n'
        '        IOLog("ELDEN_GPU_UC submit proc=%s rc=0x%x n=%u\\n",connection->name_,(unsigned)status,elden_uc_submit_logs);\n'
        '    }\n'
        '    return status;\n}')
    s+='\n'+(HERE/'PublisherQuiesce.inc').read_text()
    s+='\n'+(HERE/'NativeAdrenoRotatePresent.inc').read_text()
    return s.encode()

def memory(raw):
    spec=json.loads((HERE/'upstream/memory-source.json').read_text())
    if sha(raw.replace(b'\r\n',b'\n'))!=spec['sha256']:raise ValueError('Memory source changed; review required')
    s=raw.decode().replace('\r\n','\n')
    return memory_append_rotate_helpers(s).encode()

def memory_append_rotate_helpers(s):
    start=s.index('#if defined(NATIVE_ADRENO_HOST_TEST) && !defined(__APPLE__)\nextern "C" unsigned int native_pmap_user_mappings')
    end=s.index('#endif',start)+len('#endif')
    if 'weak_import' not in s[start:end]:raise ValueError('Mapping diagnostic declaration changed')
    s=s[:start]+'''// Optional observation only: no pmap mapping reporter exists in this
// kernel. Keep the original null guard and all allocation/free protections.
using EldenGpuMappingObserver=unsigned int (*)(ppnum_t,void **,uint64_t *,char *);
static constexpr EldenGpuMappingObserver native_pmap_user_mappings=nullptr;'''+s[end:]
    s+='''
IOReturn NativeAdrenoMemory::importDescriptor(IOMemoryDescriptor *desc,size_t bytes,unsigned bits)
{
    if(descriptor_ || imported_ || spans_ || quarantined_ || borrowed_)return kIOReturnBusy;
    if(!desc || !bytes || (bytes&4095) || !outputWidth(bits) || desc->getLength()<bytes)return kIOReturnBadArgument;
    NativeAdrenoCpuState cpu{};
    IOReturn status=NativeAdrenoQueryCpu4K(&cpu);if(status!=kIOReturnSuccess)return status;
    const uint64_t limit=UINT64_C(1)<<bits;
    desc->retain();
    imported_=desc;
    read_only_=true;
    status=imported_->prepare(kIODirectionOut);
    if(status!=kIOReturnSuccess) {imported_->release();imported_=nullptr;read_only_=false;return status;}
    prepared_=true;bytes_=bytes;
    span_capacity_=bytes/4096;
    spans_=IONewData(NativeAdrenoPhysicalSpan,span_capacity_);
    if(!spans_) {status=kIOReturnNoMemory;goto failed;}
    for(size_t offset=0;offset<bytes;offset+=4096) {
        IOByteCount length=0;
        addr64_t physical=imported_->getPhysicalSegment(offset,&length,kIOMemoryMapperNone);
        if(!physical || (physical&4095) || length<4096 || physical>=limit || 4096>limit-physical) {
            status=kIOReturnUnsupported;goto failed;
        }
        if(span_count_ && physical==spans_[span_count_-1].physical+spans_[span_count_-1].bytes)
            spans_[span_count_-1].bytes+=4096;
        else spans_[span_count_++]={offset,physical,4096};
    }
    owner_uncached_=NativeAdrenoPagesUncached(spans_,span_count_);
    return kIOReturnSuccess;
failed:
    (void)release();return status;
}
IOReturn NativeAdrenoMemory::importPhysical(uint64_t physical,size_t bytes,unsigned bits)
{
    if(descriptor_ || imported_ || spans_ || quarantined_ || borrowed_)return kIOReturnBusy;
    if(!physical || (physical&4095) || !bytes || (bytes&4095) || !outputWidth(bits))return kIOReturnBadArgument;
    const uint64_t limit=UINT64_C(1)<<bits;
    if(physical>=limit || bytes>limit-physical)return kIOReturnUnsupported;
    spans_=IONewData(NativeAdrenoPhysicalSpan,1);
    if(!spans_)return kIOReturnNoMemory;
    span_capacity_=1;span_count_=1;spans_[0]={0,physical,bytes};
    mapping_=nullptr;bytes_=bytes;prepared_=true;borrowed_=true;owner_uncached_=true;synchronized_=true;
    return kIOReturnSuccess;
}
'''
    return s

def memory_header(raw):
    s=raw.decode().replace('\r\n','\n')
    s=once(s,'    IOReturn borrow(void *mapping,uint64_t physical,size_t bytes);',
           '    IOReturn borrow(void *mapping,uint64_t physical,size_t bytes);\n    IOReturn importDescriptor(IOMemoryDescriptor *desc,size_t bytes,unsigned output_bits);\n    IOReturn importPhysical(uint64_t physical,size_t bytes,unsigned output_bits);')
    return s.encode()
