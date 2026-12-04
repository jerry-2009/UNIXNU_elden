/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "Core.h"
#include "EldenRtcMonotonic.c"
#include "EldenNvramDualSlot.c"
#include "EldenSleepDtwRtc.c"
#include "EldenThermalShutdown.c"
#include "Wcd9395MicProbe.c"
#include "EldenTouchFilter165Hz.c"
#include "EldenStylusPalmBle.c"
#include "EldenDataExpandGuard.c"
#include "EldenCameraCciRdi.c"
#include "EldenHapticsSafetyGate.c"
#include "EldenAudioSafetyGate.c"
#include "EldenCompatInject.c"
#include "EldenAksCompat.c"
#include "Spmi.h"
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOMemoryDescriptor.h>
#include <IOKit/IOLib.h>
#include <pexpert/pexpert.h>
extern "C" {
void armdt_platform_clock_register(int (*read)(uint64_t *),void (*set)(uint64_t));
boolean_t ml_at_interrupt_context(void);
uint64_t mach_absolute_time(void);
void elden_rtc_register_monotonic_sysctls(void);
}
namespace {
struct Window {
    IOMemoryMap *keep=nullptr;uintptr_t va=0;uint32_t size=0;
    bool map(uint64_t physical,uint32_t bytes){
        if(keep)return false;IODeviceMemory *memory=IODeviceMemory::withRange(physical,bytes);if(!memory)return false;
        keep=memory->map(kIOMapAnywhere|kIOMapInhibitCache);memory->release();
        va=keep?(uintptr_t)keep->getVirtualAddress():0;size=bytes;return va!=0;
    }
    int read(uint32_t reg,uint32_t *out){
        if(!va||!out||(reg&3)||reg>size-4)return -14;uintptr_t p=va+reg;
        __asm__ volatile("ldr %w0,[%1]":"=r"(*out):"r"(p):"memory");return 0;
    }
    int write(uint32_t reg,uint32_t value){
        if(!va||(reg&3)||reg>size-4)return -14;uintptr_t p=va+reg;
        __asm__ volatile("str %w0,[%1]\n\tdsb sy"::"r"(value),"r"(p):"memory");return 0;
    }
};
static Window maps[3];static EldenRtcSpmi spmi;static EldenRtc rtc;static EldenRtcMonotonic mono;
static EldenNvramDualStore nvramStore;
static EldenRtcNvramPersist rtcNvramPersist;
static EldenPmDepGraph pmDepGraph;
static EldenDtwFilter dtwFilter;
static EldenShutdownTrace shutdownTrace;
static EldenTouchFilter touchFilter165;
static EldenPalmState palmState;
static EldenBleBtnDedup bleBtnDedup;
static EldenPenBatteryFusion penBattFusion;
static EldenPowerlossFence powerlossFence;
static EldenRdiRing camRdiRing;
static EldenHapticsGate hapticsLockedGate;
static EldenAudioGate audioLockedGate;
static uint32_t owned,initialized,attempted,stopping,raw0,firstReadLogged,monoRegistered,nvramReady,ag29Ready,ag20Ready,ag1Ready,ag17Ready,ag23Ready,ag27Ready,ag4Ready,ag2Ready,agAudioReady,ag5Ready;

/* Wave 36b-Cam / AG-4: Pure-scalar zero-MMIO/LDO-write in-memory model for S5KJNS/GC08A8 CCI + VFE4 RDI self-test */
struct CamCciModel {
    bool     rails[2][5];
    uint16_t chip_id[2];
    unsigned indirect_6f12_writes;
    unsigned indirect_autoinc_violations;
    unsigned total_writes;
    uint16_t last_reg;
    uint16_t last_val;
};
static int cam_model_set_rail(void *v,EldenCamSensorId s,EldenCamPowerRail r,bool en){
    CamCciModel *m=(CamCciModel *)v;
    if((unsigned)s<2U&&(unsigned)r<5U)m->rails[s][r]=en;
    return 0;
}
static int cam_model_cci_read(void *v,uint8_t bus,uint8_t addr,uint16_t reg,uint8_t width,uint16_t *out){
    CamCciModel *m=(CamCciModel *)v;
    if(width!=2U||out==nullptr)return -22;
    if(bus==S5KJNS_CCI_BUS&&addr==S5KJNS_I2C_ADDR&&reg==S5KJNS_REG_CHIP_ID){*out=m->chip_id[0];return 0;}
    if(bus==GC08A8_CCI_BUS&&addr==GC08A8_I2C_ADDR&&reg==GC08A8_REG_CHIP_ID){*out=m->chip_id[1];return 0;}
    return -22;
}
static int cam_model_cci_write(void *v,uint8_t bus,uint8_t addr,uint16_t reg,uint8_t width,uint16_t val,bool no_auto_inc){
    CamCciModel *m=(CamCciModel *)v;
    (void)bus;(void)addr;
    if(width!=1U&&width!=2U)return -22;
    if(reg==S5KJNS_REG_INDIRECT_PORT){
        if(no_auto_inc)m->indirect_6f12_writes++;
        else m->indirect_autoinc_violations++;
    }
    m->total_writes++;
    m->last_reg=reg;
    m->last_val=val;
    return 0;
}
static void cam_model_delay(void *,uint32_t){}

/* Wave 36a / AG-1: Pure-scalar zero-MMIO-write in-memory model for WCD9395 mic safety gate self-test */
struct MicRoModel {
    uint16_t last_reg;
    uint8_t  last_cmd_id;
    uint8_t  rd_cnt;
    uint32_t swr2_rd_cmd_writes;
    uint32_t other_writes;
    uint32_t lpass_reads;
    uint32_t votes_acq;
    uint32_t votes_rel;
};
static uint32_t mic_model_rd32(void *ctx,EldenWcdMicSpace space,uint32_t off){
    MicRoModel *m=(MicRoModel *)ctx;
    if(space==EldenWcdMicSpaceTlmm){
        uint32_t base=ELDEN_MIC_WCD_RESET_GPIO*ELDEN_MIC_TLMM_STRIDE;
        if(off==base+ELDEN_TLMM_REG_CTL)return 0x000003C0U;
        if(off==base+ELDEN_TLMM_REG_IO)return 0x00000003U;
        return 0U;
    }
    m->lpass_reads++;
    if(space==EldenWcdMicSpaceTxMacro){
        return (off==ELDEN_TXMACRO_MCLK_CTL)?ELDEN_TXMACRO_MCLK_EN:0U;
    }
    if(space==EldenWcdMicSpaceLpassTlmm){
        return 0x00000004U;
    }
    if(space==EldenWcdMicSpaceSwr2){
        if(off==SWRM_COMP_HW_VERSION)return SWRM_VERSION_2_1_0;
        if(off==SWRM_COMP_MASTER_ID)return SWRM_MASTER_ID_TX;
        if(off==SWRM_COMP_PARAMS)return (8U<<10)|(8U<<15)|(3U<<5);
        if(off==SWRM_V2_0_LINK_STATUS)return SWRM_FRM_GEN_ENABLED;
        if(off==SWRM_MCP_SLV_STATUS)return (SDW_SLAVE_ATTACHED<<2)|(SDW_SLAVE_ATTACHED<<4);
        if(off==SWRM_ENUMERATOR_SLAVE_DEV_ID_1(1))return 0x01170234U; /* WCD9395 RX unique_id=4 */
        if(off==SWRM_ENUMERATOR_SLAVE_DEV_ID_2(1))return 0x0000000EU;
        if(off==SWRM_ENUMERATOR_SLAVE_DEV_ID_1(2))return 0x01170233U; /* WCD9395 TX unique_id=3 */
        if(off==SWRM_ENUMERATOR_SLAVE_DEV_ID_2(2))return 0x0000000EU;
        if(off==SWRM_V2_0_CMD_FIFO_STATUS)return ((uint32_t)m->rd_cnt)<<SWRM_RD_CMD_FIFO_CNT_SHIFT;
        if(off==SWRM_V2_0_CMD_FIFO_RD_FIFO_ADDR){
            uint8_t v=0U;
            if(m->last_reg==WCD939X_DIGITAL_CHIP_ID0)v=0x00U;
            else if(m->last_reg==WCD939X_DIGITAL_CHIP_ID1)v=0x01U;
            else if(m->last_reg==WCD939X_DIGITAL_CHIP_ID2)v=0x0EU;
            else if(m->last_reg==WCD939X_DIGITAL_CHIP_ID3)v=0x01U;
            else if(m->last_reg==WCD939X_EAR_STATUS_REG_1)v=0x03U;
            else if(m->last_reg==WCD939X_DIGITAL_EFUSE_REG_0)v=0x0BU; /* variant=5 WCD9395, blown=1 */
            else if(m->last_reg==WCD939X_BIAS_VBG_FINE_ADJ)v=WCD939X_BIAS_VBG_TRIMMED_MARKER;
            if(m->rd_cnt>0U)m->rd_cnt--;
            return (((uint32_t)m->last_cmd_id)<<SWRM_RD_FIFO_CMD_ID_SHIFT)|(uint32_t)v;
        }
    }
    return 0U;
}
static void mic_model_wr32(void *ctx,EldenWcdMicSpace space,uint32_t off,uint32_t val){
    MicRoModel *m=(MicRoModel *)ctx;
    if(space==EldenWcdMicSpaceSwr2&&off==SWRM_V2_0_CMD_FIFO_RD_CMD){
        m->last_reg=(uint16_t)(val&0xFFFFU);
        m->last_cmd_id=(uint8_t)((val>>16)&0xFU);
        m->rd_cnt=1U;
        m->swr2_rd_cmd_writes++;
    }else{
        m->other_writes++;
    }
}
static int mic_model_acq(void *ctx){((MicRoModel *)ctx)->votes_acq++;return 0;}
static void mic_model_rel(void *ctx){((MicRoModel *)ctx)->votes_rel++;}
static volatile uint32_t monoLock;
static inline void mono_lock(){while(__atomic_exchange_n(&monoLock,1u,__ATOMIC_ACQUIRE)!=0u){__asm__ volatile("yield");}}
static inline void mono_unlock(){__atomic_store_n(&monoLock,0u,__ATOMIC_RELEASE);}
static int lastResult;
static int result(int rc){__atomic_store_n(&lastResult,rc,__ATOMIC_RELEASE);return rc;}
static bool enter(){
    if(ml_at_interrupt_context()||__atomic_load_n(&stopping,__ATOMIC_ACQUIRE))return false;
    for(unsigned i=0;i<1000;++i){uint32_t empty=0;if(__atomic_compare_exchange_n(&owned,&empty,1u,false,__ATOMIC_ACQUIRE,__ATOMIC_RELAXED))return true;IODelay(1);}return false;
}
static void leave(){__atomic_store_n(&owned,0u,__ATOMIC_RELEASE);}
static int read32(void *,unsigned w,uint32_t reg,uint32_t *out){return w<3?maps[w].read(reg,out):-22;}
static int write32(void *,unsigned w,uint32_t reg,uint32_t value){
    // Only the read transaction command; no PMIC counter/alarm/SDAM writer map.
    return w==EldenRtcSpmiObserver&&reg==0?maps[w].write(reg,value):-22;
}
static void delay(void *,unsigned us){IODelay(us);}
static int prepare(){
    if(attempted)return initialized?0:__atomic_load_n(&lastResult,__ATOMIC_ACQUIRE);attempted=1;
    unsigned mode=0;PE_parse_boot_argn("elden-rtc",&mode,sizeof(mode));
    if(mode!=1)PE_parse_boot_argn("ert",&mode,sizeof(mode));
    if(mode!=1)return result(-19);
    if(!maps[0].map(0x0c400000,0x3000)||!maps[1].map(0x0c42d000,0x4000)){IOLog("ELDEN_RTC prepare map01 failed\n");return result(-12);}
    spmi.io={nullptr,read32,write32,delay};int rc=elden_rtc_spmi_select(&spmi);
    if(rc){
        uint32_t ver=0,cnt=0;read32(nullptr,0,0,&ver);read32(nullptr,0,4,&cnt);
        IOLog("ELDEN_RTC spmi_select failed rc=%d ver=0x%08x cnt=0x%08x\n",rc,ver,cnt);
        unsigned printed=0;
        for(unsigned i=0;i<896&&printed<8;++i){
            uint32_t m=0,o=0;if(read32(nullptr,0,0x2000+4*i,&m))break;
            unsigned pp=(m>>8)&0xfff;
            if(m&&((pp&0xff)==0x61||(pp&0xff)==0x62||(pp&0xff)==0x60)){
                read32(nullptr,1,4*i,&o);
                IOLog("ELDEN_RTC spmi-scan apid=%u ppid=0x%03x map=0x%08x owner=%u\n",i,pp,m,o&7);
                ++printed;
            }
        }
        return result(rc);
    }
    uint64_t obs=0x0c440000ULL+UINT64_C(0x20)*spmi.apid;
    if(!maps[2].map(obs&~4095ULL,4096)){IOLog("ELDEN_RTC map2 failed apid=0x%x\n",spmi.apid);return result(-12);}
    maps[2].va+=(uintptr_t)(obs&4095ULL);maps[2].size=0x20;
    EldenRtcIo io={&spmi,elden_rtc_spmi_read};rc=elden_rtc_core_init(&rtc,&io);
    if(rc){IOLog("ELDEN_RTC core_init failed rc=%d apid=0x%x owner=%u cmds=%u uncertain=%u\n",rc,spmi.apid,spmi.owner,spmi.commands,(unsigned)spmi.uncertain);return result(rc);}
    uint8_t rawb[4]={0,0,0,0};int rrc=elden_rtc_spmi_read(&spmi,0x6148,rawb,sizeof(rawb));
    if(!rrc)raw0=(uint32_t)rawb[0]|((uint32_t)rawb[1]<<8)|((uint32_t)rawb[2]<<16)|((uint32_t)rawb[3]<<24);
    uint32_t bootOffset=0;
    uint64_t monoSeed=ELDEN_RTC_MIN_VALID_EPOCH_SEC;
    if(!rrc&&(PE_parse_boot_argn("elden-rtc-offset",&bootOffset,sizeof(bootOffset))||
              PE_parse_boot_argn("erto",&bootOffset,sizeof(bootOffset)))&&bootOffset){
        uint64_t seeded=(uint64_t)raw0+(uint64_t)bootOffset;
        if(seeded>=ELDEN_RTC_MIN_VALID_EPOCH_SEC)monoSeed=seeded;
        int lrc=elden_rtc_core_learn(&rtc,seeded);
        IOLog("ELDEN_RTC offset-seed off=%u raw0=0x%08x unix=%llu lrc=%d\n",
              bootOffset,raw0,(unsigned long long)seeded,lrc);
    }
    uint64_t nowTicks=mach_absolute_time();
    mono_lock();
    int mrc=elden_rtc_init(&mono,ELDEN_RTC_CNTVCT_HZ_SM8750,monoSeed,nowTicks);
    uint64_t probeUs=0,probeTicks=0;
    if(mrc==0)mrc=elden_rtc_get_monotonic_us(&mono,nowTicks,&probeUs,&probeTicks);
    mono_unlock();
    if(mrc==0&&!monoRegistered){
        monoRegistered=1;
        elden_rtc_register_monotonic_sysctls();
        IOLog("ELDEN_RTC monotonic-sysctl ok=1 usecs=%llu ticks=%llu rate_us=1000000 write_back_pmic=%u\n",
              (unsigned long long)probeUs,(unsigned long long)probeTicks,(unsigned)mono.write_back_pmic);
    }
    if(!nvramReady){
        elden_nvram_store_init(&nvramStore);
        char p0[64],p1[64];
        int n0=snprintf(p0,sizeof(p0),"erto=%u;raw0=%08x;slot=0",bootOffset,raw0);
        int n1=snprintf(p1,sizeof(p1),"erto=%u;raw0=%08x;unix=%llu",bootOffset,raw0,(unsigned long long)monoSeed);
        uint32_t l0=(n0>0&&n0<(int)sizeof(p0))?(uint32_t)n0:0u;
        uint32_t l1=(n1>0&&n1<(int)sizeof(p1))?(uint32_t)n1:0u;
        int w0=l0?elden_nvram_store_write(&nvramStore,(const uint8_t *)p0,l0):-22;
        int w1=l1?elden_nvram_store_write(&nvramStore,(const uint8_t *)p1,l1):-22;
        uint8_t recBuf[64];uint32_t recLen=0u;
        unsigned corruptReject=0u,fallbackOk=0u;
        if(w0==0&&w1==1){
            nvramStore.slots[1].adler32^=0x00010001u;
            corruptReject=!elden_nvram_slot_valid(&nvramStore.slots[1])?1u:0u;
            int fb=elden_nvram_store_recover(&nvramStore,recBuf,sizeof(recBuf),&recLen);
            fallbackOk=(fb==0&&recLen==l0)?1u:0u;
            w1=elden_nvram_store_write(&nvramStore,(const uint8_t *)p1,l1);
        }
        int recSlot=elden_nvram_store_recover(&nvramStore,recBuf,sizeof(recBuf),&recLen);
        unsigned nvOk=(recSlot==1&&recLen==l1&&corruptReject==1u&&fallbackOk==1u&&nvramStore.write_back_pmic==0u)?1u:0u;
        nvramReady=nvOk;
        const EldenNvramSlot *as=&nvramStore.slots[nvramStore.active_slot&1u];
        IOLog("ELDEN_NVRAM_DUAL_SLOT ok=%u active_slot=%u seq=%u crc32=0x%08x adler32=0x%08x fallback_ok=%u corrupt_reject=%u write_back_pmic=%u\n",
              nvOk,nvramStore.active_slot,nvramStore.last_seq,as->crc32,as->adler32,fallbackOk,corruptReject,nvramStore.write_back_pmic);
    }
    if(!ag29Ready){
        /* Wave 35a / AG-29 Module A: RTC Offset/Alarm Dual-Slot NVRAM Persistence (0 PMIC writes) */
        elden_rtc_nvram_init(&rtcNvramPersist);
        int64_t offUs0=(int64_t)bootOffset*1000000LL;
        uint64_t alm0=monoSeed+3600ULL;
        uint64_t alm1=monoSeed+7200ULL;
        int s0=elden_rtc_nvram_save(&rtcNvramPersist,offUs0,alm0);
        int s1=elden_rtc_nvram_save(&rtcNvramPersist,offUs0+1000000LL,alm1);
        rtcNvramPersist.slots[1].rtc_offset_us^=0x55AAULL;
        int64_t fbOff=0LL;uint64_t fbAlm=0ULL;
        int fbSlot=elden_rtc_nvram_load(&rtcNvramPersist,&fbOff,&fbAlm);
        unsigned rtcFbOk=(s0==0&&s1==1&&fbSlot==0&&fbOff==offUs0&&fbAlm==alm0&&!rtcNvramPersist.write_back_pmic)?1u:0u;
        int s2=elden_rtc_nvram_save(&rtcNvramPersist,offUs0,alm1);
        int64_t ldOff=0LL;uint64_t ldAlm=0ULL;
        int ldSlot=elden_rtc_nvram_load(&rtcNvramPersist,&ldOff,&ldAlm);
        unsigned rtcNvOk=(rtcFbOk==1u&&s2==1&&ldSlot==1&&ldOff==offUs0&&ldAlm==alm1&&!rtcNvramPersist.write_back_pmic)?1u:0u;
        IOLog("ELDEN_RTC_NVRAM_PERSIST ok=%u active_slot=%u seq=%u offset_us=%lld alarm=%llu fallback_ok=%u write_back_pmic=%u\n",
              rtcNvOk,rtcNvramPersist.active_slot,rtcNvramPersist.last_seq,(long long)ldOff,(unsigned long long)ldAlm,rtcFbOk,rtcNvramPersist.write_back_pmic?1u:0u);

        /* Wave 35a / AG-29 Module B: Unified setPowerState DAG + Charger Bypass Pre-Suspend Gate (self-test only, no STR) */
        elden_pm_dag_init(&pmDepGraph,6U);
        bool depsOk=elden_pm_dag_add_dep(&pmDepGraph,0U,1U)&&elden_pm_dag_add_dep(&pmDepGraph,1U,2U)&&
                    elden_pm_dag_add_dep(&pmDepGraph,3U,2U)&&elden_pm_dag_add_dep(&pmDepGraph,4U,5U)&&
                    elden_pm_dag_add_dep(&pmDepGraph,5U,2U);
        uint32_t suspOrd[ELDEN_PM_MAX_NODES];
        bool planOk=depsOk&&elden_pm_dag_plan_suspend(&pmDepGraph,suspOrd)&&suspOrd[5]==2U;
        bool sus1=planOk&&elden_pm_dag_suspend_all(&pmDepGraph,true)&&pmDepGraph.charger_bypass_exited;
        bool res1=sus1&&elden_pm_dag_resume_all(&pmDepGraph,-1);
        bool sus2=res1&&elden_pm_dag_suspend_all(&pmDepGraph,false);
        bool rbFail=sus2&&!elden_pm_dag_resume_all(&pmDepGraph,1)&&pmDepGraph.suspended[2]&&pmDepGraph.suspended[1]&&pmDepGraph.suspended[0];
        bool res2=rbFail&&elden_pm_dag_resume_all(&pmDepGraph,-1);
        EldenPmDepGraph cyc=pmDepGraph;
        bool cycRej=elden_pm_dag_add_dep(&cyc,2U,0U)&&!elden_pm_dag_plan_suspend(&cyc,suspOrd);
        unsigned pmOk=(res2&&cycRej&&pmDepGraph.suspend_cycles==2U&&pmDepGraph.resume_cycles==2U)?1u:0u;
        IOLog("ELDEN_SLEEP_GRAPH ok=%u nodes=%u suspend_cycles=%u resume_cycles=%u bypass_exit=%u rollback_ok=%u cycle_reject=%u\n",
              pmOk,pmDepGraph.node_count,pmDepGraph.suspend_cycles,pmDepGraph.resume_cycles,
              sus1?1u:0u,rbFail?1u:0u,cycRej?1u:0u);

        /* Wave 35a / AG-29 Module C: NT36536 Double-Tap-to-Wake Spatio-Temporal Filter (disabled at rest during screen-on) */
        elden_dtw_init(&dtwFilter,true);
        bool t1=!elden_dtw_feed_tap(&dtwFilter,500,1000,100ULL,false);
        bool t2=t1&&elden_dtw_feed_tap(&dtwFilter,550,1050,250ULL,false)&&dtwFilter.wakes==1U;
        unsigned fastRej=(!elden_dtw_feed_tap(&dtwFilter,500,1000,500ULL,false)&&!elden_dtw_feed_tap(&dtwFilter,500,1000,520ULL,false))?1u:0u;
        unsigned distRej=(!elden_dtw_feed_tap(&dtwFilter,500,1000,1000ULL,false)&&!elden_dtw_feed_tap(&dtwFilter,800,1000,1200ULL,false))?1u:0u;
        unsigned edgeRej=(!elden_dtw_feed_tap(&dtwFilter,20,1000,1500ULL,false)&&!elden_dtw_feed_tap(&dtwFilter,20,1000,1650ULL,false))?1u:0u;
        unsigned proxRej=(!elden_dtw_feed_tap(&dtwFilter,500,1000,2000ULL,true))?1u:0u;
        uint32_t wakesCount=dtwFilter.wakes;
        elden_dtw_init(&dtwFilter,false); /* Keep disabled during normal screen-on touch */
        unsigned disOk=(!elden_dtw_feed_tap(&dtwFilter,500,1000,3000ULL,false)&&!elden_dtw_feed_tap(&dtwFilter,500,1000,3150ULL,false)&&!dtwFilter.enabled)?1u:0u;
        unsigned dtwOk=(t2&&fastRej==1u&&distRej==1u&&edgeRej==1u&&proxRej==1u&&disOk==1u)?1u:0u;
        IOLog("ELDEN_DTW_FILTER ok=%u wakes=%u fast_reject=%u dist_reject=%u edge_reject=%u prox_reject=%u disabled_ok=%u\n",
              dtwOk,wakesCount,fastRej,distRej,edgeRej,proxRej,disOk);

        ag29Ready=(rtcNvOk&&pmOk&&dtwOk)?1u:0u;
    }
    if(!ag20Ready){
        /* Wave 36a / AG-20: TP0Z=51.82C Fixed-Point Scalar CLTM Offset & Bounds + Ordered Shutdown FSM */
        bool okRef=false,ok3250=false,okHigh=true;
        int32_t dRef=elden_thermal_cltm_delta_from_tp0z_cc(ELDEN_TEMP_TP0Z_REF_CC,&okRef);
        int32_t d3250=elden_thermal_cltm_delta_from_tp0z_cc(3250,&ok3250);
        int32_t dHigh=elden_thermal_cltm_delta_from_tp0z_cc(20000,&okHigh);
        unsigned boundsRej=(!elden_thermal_temp_is_valid_cc(ELDEN_TEMP_MIN_VALID_CC)&&
                            !elden_thermal_temp_is_valid_cc(ELDEN_TEMP_MAX_VALID_CC)&&
                            !okHigh&&dHigh==0)?1u:0u;
        unsigned cltmOk=(okRef&&dRef==0&&ok3250&&d3250==-1932&&boundsRej==1u)?1u:0u;
        IOLog("ELDEN_THERMAL_CLTM ok=%u tp0z_cc=%d delta_3250_cc=%d min_cc=%d max_cc=%d bounds_reject=%u\n",
              cltmOk,ELDEN_TEMP_TP0Z_REF_CC,d3250,ELDEN_TEMP_MIN_VALID_CC,ELDEN_TEMP_MAX_VALID_CC,boundsRej);

        EldenShutdownTrace st;
        elden_shutdown_trace_init(&st);
        unsigned oooRej=(!elden_shutdown_trace_advance(&st,EldenShutUfsIdle)&&st.order_violations==1U)?1u:0u;
        bool seqOk=elden_shutdown_trace_advance(&st,EldenShutStopDaemons)&&
                   elden_shutdown_trace_advance(&st,EldenShutGpuRpcQuiesce)&&
                   elden_shutdown_trace_advance(&st,EldenShutUfsIdle)&&
                   elden_shutdown_trace_advance(&st,EldenShutUnmountBindfs)&&
                   elden_shutdown_trace_advance(&st,EldenShutRebootFence)&&
                   st.stage==EldenShutRebootFence&&st.completed_mask==0x3EU;
        unsigned shutOk=(oooRej==1u&&seqOk)?1u:0u;
        IOLog("ELDEN_SHUTDOWN_FSM ok=%u stages=%u mask=0x%x ooo_reject=%u violations=%u\n",
              shutOk,(unsigned)st.stage,st.completed_mask,oooRej,st.order_violations);
        elden_shutdown_trace_init(&shutdownTrace);
        ag20Ready=(cltmOk&&shutOk)?1u:0u;
    }
    if(!ag1Ready){
        /* Wave 36a / AG-1: Physically-Isolated Zero-Audio WCD9395 Mic Read-Only Probe & Safety Gate */
        MicRoModel m0={0,0,0,0,0,0,0,0};
        EldenWcdMicIo ioNoVotes={&m0,mic_model_rd32,mic_model_wr32,nullptr,nullptr,nullptr};
        EldenWcdMicProbeConfig cfgOff={EldenWcdMicLevelOff,false,false};
        EldenWcdMicProbeConfig cfgFull={EldenWcdMicLevelFullProbe,false,false};
        EldenWcdMicProbeReport repOff,repNoVotes,repFull;
        int rcOff=elden_wcd_mic_run_probe(&ioNoVotes,&cfgOff,&repOff);
        int rcNoVotes=elden_wcd_mic_run_probe(&ioNoVotes,&cfgFull,&repNoVotes);
        unsigned noVotesRej=(rcOff==EldenWcdMicOk&&rcNoVotes==EldenWcdMicErrNoVotes&&m0.lpass_reads==0U)?1u:0u;
        unsigned forbidRegRej=(elden_wcd9395_reg_is_readonly_whitelisted(WCD939X_DIGITAL_CHIP_ID0)&&
                               !elden_wcd9395_reg_is_readonly_whitelisted(0x3400U)&&
                               !elden_wcd9395_reg_is_readonly_whitelisted(0x3000U))?1u:0u;
        MicRoModel m1={0,0,0,0,0,0,0,0};
        EldenWcdMicIo ioFull={&m1,mic_model_rd32,mic_model_wr32,nullptr,mic_model_acq,mic_model_rel};
        int rcFull=elden_wcd_mic_run_probe(&ioFull,&cfgFull,&repFull);
        unsigned micOk=(noVotesRej==1u&&forbidRegRej==1u&&rcFull==EldenWcdMicOk&&
                        repFull.swr2.rx_rejected_count==1U&&repFull.swr2.tx_found&&
                        repFull.fifo_reads==7U&&repFull.wcd.valid&&
                        repFull.wcd.variant==WCD939X_VARIANT_WCD9395&&
                        repFull.wcd.version==EldenWcdVersion2_0&&repFull.wcd.trimmed&&
                        m1.votes_acq==1U&&m1.votes_rel==1U&&m1.other_writes==0U)?1u:0u;
        IOLog("ELDEN_WCD9395_MIC_RO ok=%u mode=0 speaker_tx_isolated=1 speaker_writes=0 audio_out=0 no_votes_rej=%u rx_rej=%u forbid_reg_rej=%u fifo_reads=%u var=%s ver=%s trimmed=%u\n",
              micOk,noVotesRej,(unsigned)repFull.swr2.rx_rejected_count,forbidRegRej,repFull.fifo_reads,
              elden_wcd_variant_name(repFull.wcd.variant),elden_wcd_version_name(repFull.wcd.version),
              repFull.wcd.trimmed?1u:0u);
        ag1Ready=micOk;
    }
    if(!ag17Ready){
        /* Wave 29c-Prep / AG-17: 1904x3040 @ 165Hz Pure-Scalar Touch Filter, Anti-Flick & Ghost-Touch Watchdog */
        EldenTouchFilteredOut tfOut;
        elden_touch_filter_init(&touchFilter165);
        unsigned oobFb=(elden_touch_filter_verify_event(&touchFilter165,952,1520)&&
                        !elden_touch_filter_verify_event(&touchFilter165,2000,1520)&&
                        touchFilter165.fallback_standard_report)?1u:0u;
        elden_touch_filter_init(&touchFilter165);
        bool d0=elden_touch_filter_step(&touchFilter165,0U,true,500,1000,1000ULL,&tfOut)&&tfOut.x==500&&tfOut.y==1000;
        bool d1=d0&&elden_touch_filter_step(&touchFilter165,0U,true,510,1010,7060ULL,&tfOut)&&tfOut.x==500&&tfOut.y==1000&&!touchFilter165.slots[0].panning;
        bool d2=d1&&elden_touch_filter_step(&touchFilter165,0U,true,530,1000,13120ULL,&tfOut)&&tfOut.x==530&&tfOut.y==1000&&touchFilter165.slots[0].panning;
        unsigned panOk=d2?1u:0u;
        bool h0=d2&&elden_touch_filter_step(&touchFilter165,0U,true,532,1002,19180ULL,&tfOut)&&tfOut.x==530&&tfOut.y==1000;
        bool h1=h0&&elden_touch_filter_step(&touchFilter165,0U,true,540,1000,25240ULL,&tfOut)&&tfOut.x==540&&tfOut.y==1000;
        unsigned hystOk=h1?1u:0u;
        bool liftC=h1&&elden_touch_filter_step(&touchFilter165,0U,false,580,1040,25240ULL+50000ULL,&tfOut)&&!tfOut.touching&&tfOut.x==540&&tfOut.y==1000;
        bool edgeHit=elden_touch_filter_step(&touchFilter165,1U,true,10,500,200000ULL,&tfOut)&&tfOut.flags==ELDEN_TOUCH_EDGE_FLAG;
        uint32_t edgeFlags=tfOut.flags;
        uint32_t ghostPurged=elden_touch_filter_sweep_ghosts(&touchFilter165,200000ULL+ELDEN_TOUCH_GHOST_TIMEOUT_US);
        unsigned tfOk=(oobFb==1u&&panOk==1u&&hystOk==1u&&liftC&&edgeHit&&ghostPurged==1U)?1u:0u;
        elden_touch_filter_init(&touchFilter165);
        IOLog("ELDEN_TOUCH_FILTER_165HZ ok=%u w=%d h=%d pan_px=%d hyst_px=%d pause_us=%u oob_fb=%u pan_ok=%u hyst_ok=%u lift_clamp=%u edge_flag=0x%x ghost_purge=%u\n",
              tfOk,ELDEN_TOUCH_WIDTH_PX,ELDEN_TOUCH_HEIGHT_PX,ELDEN_TOUCH_PAN_GATE_PX,ELDEN_TOUCH_HYSTERESIS_PX,
              (unsigned)ELDEN_TOUCH_PAUSE_LIFT_US,oobFb,panOk,hystOk,liftC?1u:0u,edgeFlags,ghostPurged);
        ag17Ready=tfOk;
    }
    if(!ag23Ready){
        /* Wave 29c-Prep / AG-23: AP501U Palm Rejection + BLE 17EF:617F Side-Button Dedup & Battery Fusion */
        elden_palm_init(&palmState);
        elden_palm_update_pen(&palmState,true,true,500,1000,30,30,100000ULL);
        unsigned coneRej=elden_palm_should_suppress_touch(&palmState,740,1240,40U,106000ULL)?1u:0u;
        unsigned majorRej=elden_palm_should_suppress_touch(&palmState,100,100,120U,106000ULL)?1u:0u;
        unsigned fingerAllow=!elden_palm_should_suppress_touch(&palmState,100,100,30U,106000ULL)?1u:0u;
        elden_palm_update_pen(&palmState,true,false,500,1000,-30,30,110000ULL);
        unsigned leftConeRej=elden_palm_should_suppress_touch(&palmState,260,1240,40U,116000ULL)?1u:0u;
        elden_palm_update_pen(&palmState,false,false,500,1000,-30,30,120000ULL);
        unsigned tailOk=(elden_palm_should_suppress_touch(&palmState,260,1240,40U,250000ULL)&&
                         !elden_palm_should_suppress_touch(&palmState,260,1240,40U,350000ULL))?1u:0u;
        elden_ble_btn_init(&bleBtnDedup);
        bool b0=elden_ble_btn_feed(&bleBtnDedup,1U,true,1000ULL);
        bool b1=!elden_ble_btn_feed(&bleBtnDedup,1U,true,3000ULL);
        bool b2=!elden_ble_btn_feed(&bleBtnDedup,2U,true,5000ULL);
        bool bRel=elden_ble_btn_on_disconnect(&bleBtnDedup)&&!bleBtnDedup.pressed;
        elden_pen_batt_init(&penBattFusion);
        uint8_t bt0=elden_pen_batt_update(&penBattFusion,true,85U);
        uint8_t bt1=elden_pen_batt_update(&penBattFusion,true,ELDEN_PEN_BATT_UNKNOWN);
        uint8_t bt2=elden_pen_batt_update(&penBattFusion,false,0U);
        uint8_t bt3=elden_pen_batt_update(&penBattFusion,true,84U);
        unsigned ag23Ok=(coneRej&&majorRej&&fingerAllow&&leftConeRej&&tailOk&&b0&&b1&&b2&&bRel&&
                         bleBtnDedup.dedup_dropped==2U&&bleBtnDedup.forced_releases==1U&&
                         bt0==85U&&bt1==85U&&bt2==85U&&bt3==84U)?1u:0u;
        IOLog("ELDEN_STYLUS_PALM_BLE ok=%u vid_pid=17ef:617f cone_rej=%u major_rej=%u finger_ok=%u left_rej=%u tail_ok=%u ble_dedup=%u ble_rel=%u batt_pct=%u\n",
              ag23Ok,coneRej,majorRej,fingerAllow,leftConeRej,tailOk,bleBtnDedup.dedup_dropped,bleBtnDedup.forced_releases,(unsigned)bt3);
        ag23Ready=ag23Ok;
    }
    if(!ag27Ready){
        /* Wave 32a / AG-27: Pure-Scalar LUN0 APFS Expand Bounds Guard & Power-Loss REBOOT_FENCE FSM (0 disk/GPT writes) */
        EldenLun0Layout lay={6ULL,1000ULL,50000000ULL,50000000ULL,60000000ULL,60000000ULL};
        unsigned validOk=elden_lun0_expand_bounds_valid(&lay,50000000ULL,58000000ULL,0ULL,true,false)?1u:0u;
        unsigned udataRej=!elden_lun0_expand_bounds_valid(&lay,49999999ULL,58000000ULL,0ULL,false,false)?1u:0u;
        unsigned gptRej=(!elden_lun0_expand_bounds_valid(&lay,50000000ULL,60000001ULL,0ULL,false,false)&&
                         !elden_lun0_expand_bounds_valid(&lay,5ULL,58000000ULL,0ULL,false,false))?1u:0u;
        unsigned alignRej=!elden_lun0_expand_bounds_valid(&lay,50000000ULL,58000000ULL,512ULL,false,false)?1u:0u;
        unsigned nxsbRej=!elden_lun0_expand_bounds_valid(&lay,50000000ULL,58000000ULL,0ULL,true,true)?1u:0u;
        unsigned guardOk=(validOk&&udataRej&&gptRej&&alignRej&&nxsbRej)?1u:0u;
        IOLog("ELDEN_DATA_EXPAND_GUARD ok=%u gpt_untouched=1 userdata_protected=1 sector=%llu valid_ok=%u udata_rej=%u gpt_rej=%u align_rej=%u nxsb_rej=%u\n",
              guardOk,(unsigned long long)ELDEN_LUN0_SECTOR_BYTES,validOk,udataRej,gptRej,alignRej,nxsbRej);

        elden_fence_init(&powerlossFence);
        elden_fence_begin_write_epoch(&powerlossFence);
        unsigned dirtyOk=(powerlossFence.state==EldenFenceDirtyOpen&&powerlossFence.half_written_tx)?1u:0u;
        unsigned flushRej=(!elden_fence_commit_and_close(&powerlossFence,false)&&powerlossFence.state==EldenFenceDirtyOpen)?1u:0u;
        unsigned roDegrOk=(!elden_fence_cold_boot_recover(&powerlossFence,false)&&powerlossFence.state==EldenFenceReadOnlyDegr)?1u:0u;
        elden_fence_begin_write_epoch(&powerlossFence);
        unsigned replayOk=(elden_fence_cold_boot_recover(&powerlossFence,true)&&powerlossFence.state==EldenFenceCleanClosed&&!powerlossFence.half_written_tx)?1u:0u;
        elden_fence_begin_write_epoch(&powerlossFence);
        unsigned commitOk=(elden_fence_commit_and_close(&powerlossFence,true)&&powerlossFence.cache_flushed&&powerlossFence.state==EldenFenceCleanClosed)?1u:0u;
        unsigned fsmOk=(dirtyOk&&flushRej&&roDegrOk&&replayOk&&commitOk&&powerlossFence.dirty_recoveries==2U&&powerlossFence.epoch==3U)?1u:0u;
        IOLog("ELDEN_POWERLOSS_FSM ok=%u state=%u epoch=%u dirty_rec=%u flush_rej=%u ro_degr=%u replay_ok=%u commit_ok=%u\n",
              fsmOk,(unsigned)powerlossFence.state,powerlossFence.epoch,powerlossFence.dirty_recoveries,
              flushRej,roDegrOk,replayOk,commitOk);
        ag27Ready=(guardOk&&fsmOk)?1u:0u;
    }
    if(!ag4Ready){
        /* Wave 36b-Cam / AG-4: S5KJNS/GC08A8 CCI + VFE4 RDI Pure-Scalar Safe Kernel Base Self-Test (0 MMIO/LDO writes) */
        CamCciModel cm={{ {false,false,false,false,false},{false,false,false,false,false} },
                        {S5KJNS_EXPECTED_CHIP_ID,GC08A8_EXPECTED_CHIP_ID},0U,0U,0U,0U,0U};
        EldenCamCciIo cio={&cm,cam_model_set_rail,cam_model_cci_read,cam_model_cci_write,cam_model_delay};
        EldenCamSensorCtx rear,front;
        int r0=elden_cam_sensor_init(&rear,EldenCamSensorRearS5kjns);
        int r1=(r0==EldenCamOk)?elden_cam_sensor_power_and_probe(&rear,&cio):r0;
        int r2=(r1==EldenCamOk)?elden_cam_sensor_apply_init_seq(&rear,&cio):r1;
        int r3=(r2==EldenCamOk)?elden_cam_sensor_set_exposure_gain(&rear,&cio,99999U,9999U):r2;
        int r4=(r3==EldenCamOk)?elden_cam_sensor_set_stream(&rear,&cio,true):r3;
        int r5=(r4==EldenCamOk)?elden_cam_sensor_power_down(&rear,&cio):r4;
        bool rearRailsOff=true;
        for(int i=0;i<5;++i)if(cm.rails[0][i])rearRailsOff=false;
        unsigned rearOk=(r5==EldenCamOk&&rear.observed_chip_id==S5KJNS_EXPECTED_CHIP_ID&&
                         rear.exposure==S5KJNS_EXPOSURE_MAX&&rear.analog_gain==512U&&
                         cm.indirect_6f12_writes==4U&&cm.indirect_autoinc_violations==0U&&
                         !rear.powered&&!rear.streaming&&rearRailsOff)?1u:0u;

        int f0=elden_cam_sensor_init(&front,EldenCamSensorFrontGc08a8);
        int f1=(f0==EldenCamOk)?elden_cam_sensor_power_and_probe(&front,&cio):f0;
        int f2=(f1==EldenCamOk)?elden_cam_sensor_apply_init_seq(&front,&cio):f1;
        int f3=(f2==EldenCamOk)?elden_cam_sensor_set_stream(&front,&cio,true):f2;
        int f4=(f3==EldenCamOk)?elden_cam_sensor_power_down(&front,&cio):f3;
        bool frontRailsOff=true;
        for(int i=0;i<5;++i)if(cm.rails[1][i])frontRailsOff=false;
        unsigned frontOk=(f4==EldenCamOk&&front.observed_chip_id==GC08A8_EXPECTED_CHIP_ID&&
                          !front.powered&&!front.streaming&&frontRailsOff)?1u:0u;

        cm.chip_id[0]=0xDEADU;
        EldenCamSensorCtx badRear;
        int b0=elden_cam_sensor_init(&badRear,EldenCamSensorRearS5kjns);
        int b1=(b0==EldenCamOk)?elden_cam_sensor_power_and_probe(&badRear,&cio):b0;
        bool rbRailsOff=true;
        for(int i=0;i<5;++i)if(cm.rails[0][i])rbRailsOff=false;
        unsigned rbOk=(b1==EldenCamErrWrongId&&!badRear.powered&&!badRear.probed&&rbRailsOff)?1u:0u;

        EldenVfe4RdiWmPlan planFull,planLite,planBad;
        int pFull=elden_cam_plan_vfe4_rdi_wm(&rear.profile,false,0U,0x80000000ULL,rear.profile.raw10_frame_bytes,ELDEN_CAM_SMMU_SID,&planFull);
        int pLite=elden_cam_plan_vfe4_rdi_wm(&front.profile,true,1U,0x40000000ULL,front.profile.raw10_frame_bytes,ELDEN_CAM_SMMU_SID,&planLite);
        unsigned smmuRej=(elden_cam_plan_vfe4_rdi_wm(&rear.profile,false,0U,0x80000000ULL,rear.profile.raw10_frame_bytes,0x1234U,&planBad)==EldenCamErrSmmuGuard&&
                          elden_cam_plan_vfe4_rdi_wm(&rear.profile,false,0U,0x80000008ULL,rear.profile.raw10_frame_bytes,ELDEN_CAM_SMMU_SID,&planBad)==EldenCamErrSmmuGuard&&
                          elden_cam_plan_vfe4_rdi_wm(&rear.profile,false,0U,0xFFF00000ULL,rear.profile.raw10_frame_bytes,ELDEN_CAM_SMMU_SID,&planBad)==EldenCamErrSmmuGuard)?1u:0u;
        unsigned planOk=(pFull==EldenCamOk&&planFull.wm_index==0x17U&&planFull.reg_cfg==0x2400U&&planFull.val_image_cfg2==5104U&&
                         pLite==EldenCamOk&&planLite.wm_index==1U&&planLite.reg_cfg==0x0800U&&planLite.val_image_cfg2==4080U&&
                         smmuRej==1u)?1u:0u;

        uint32_t fsz=rear.profile.raw10_frame_bytes;
        int g0=elden_cam_rdi_ring_init(&camRdiRing,EldenCamSensorRearS5kjns,false,0U);
        int g1=(g0==EldenCamOk)?elden_cam_rdi_ring_queue(&camRdiRing,101ULL,0x20000000ULL,fsz,ELDEN_CAM_SMMU_SID):g0;
        int g2=(g1==EldenCamOk)?elden_cam_rdi_ring_queue(&camRdiRing,102ULL,0x22000000ULL,fsz,ELDEN_CAM_SMMU_SID):g1;
        uint64_t armedId=0ULL;
        EldenVfe4RdiWmPlan armedPlan;
        int g3=(g2==EldenCamOk)?elden_cam_rdi_ring_arm_next(&camRdiRing,&armedPlan,&armedId):g2;
        unsigned activeDrainRej=(g3==EldenCamOk&&armedId==101ULL&&
                                 elden_cam_rdi_ring_stop_and_drain(&camRdiRing,false)==EldenCamErrState)?1u:0u;
        int g4=(activeDrainRej==1u)?elden_cam_rdi_ring_on_frame_done(&camRdiRing,123456789ULL):-1;
        EldenRdiSlot doneSlot;
        int g5=(g4==EldenCamOk)?elden_cam_rdi_ring_dequeue(&camRdiRing,&doneSlot):-1;
        int g6=(g5==EldenCamOk&&doneSlot.buffer_id==101ULL&&doneSlot.sequence==0ULL)?
               elden_cam_rdi_ring_arm_next(&camRdiRing,&armedPlan,&armedId):-1;
        int g7=(g6==EldenCamOk&&armedId==102ULL)?elden_cam_rdi_ring_stop_and_drain(&camRdiRing,true):-1;
        unsigned ringOk=(g7==EldenCamOk&&camRdiRing.drained&&camRdiRing.active_count==0U&&camRdiRing.queued_count==0U)?1u:0u;

        unsigned ag4Ok=(rearOk&&frontOk&&rbOk&&planOk&&activeDrainRej&&ringOk)?1u:0u;
        IOLog("ELDEN_CAMERA_CCI_RDI ok=%u mmio_writes=0 ldo_writes=0 rear_id=0x%04x front_id=0x%04x s5k_6f12=%u rollback_ok=%u smmu_sid=0x%x smmu_rej=%u wm_full=0x%x wm_lite=0x%x active_drain_rej=%u ring_ok=%u\n",
              ag4Ok,(unsigned)rear.observed_chip_id,(unsigned)front.observed_chip_id,cm.indirect_6f12_writes,
              rbOk,(unsigned)ELDEN_CAM_SMMU_SID,smmuRej,planFull.wm_index,planLite.wm_index,activeDrainRej,ringOk);
        ag4Ready=ag4Ok;
    }
    if(!ag2Ready){
        /* Wave 36c-Haptics-Prep / AG-2: Pure-Scalar AW86937 48 kHz -30 dB Safety Gate Self-Test (0 actuation, 0 HW writes) */
        int h0=elden_haptics_gate_init(&hapticsLockedGate,nullptr);
        int8_t lr[2]={99,-99};
        int h1=elden_haptics_gate_quantize_sample(&hapticsLockedGate,0x3F800000U /* +1.0f */,lr);
        unsigned lockedOk=(h0==EldenHapticsOk&&hapticsLockedGate.policy.has_limits==0U&&
                           hapticsLockedGate.policy.max_gain[0]==0U&&hapticsLockedGate.policy.max_gain[1]==0U&&
                           !hapticsLockedGate.policy.attended_unlock&&hapticsLockedGate.policy.enforce_minus30db&&
                           !elden_haptics_gate_is_armed(&hapticsLockedGate)&&
                           h1==EldenHapticsErrLocked&&lr[0]==0&&lr[1]==0&&
                           hapticsLockedGate.stats.locked_dropped==1ULL&&hapticsLockedGate.stats.frames_out==0ULL)?1u:0u;

        bool san=false,clip=false;
        int32_t qPos=elden_haptics_f32bits_to_q15(0x3F800000U /* +1.0f */,&san,&clip);
        bool d0=(qPos==32767&&!san&&!clip);
        int32_t qNegHalf=elden_haptics_f32bits_to_q15(0xBF000000U /* -0.5f */,&san,&clip);
        bool d1=(qNegHalf==-16384&&!san&&!clip);
        int32_t qNan=elden_haptics_f32bits_to_q15(0x7FC00000U /* qNaN */,&san,&clip);
        bool d2=(qNan==0&&san&&!clip);
        int32_t qOver=elden_haptics_f32bits_to_q15(0x40200000U /* +2.5f */,&san,&clip);
        bool d3=(qOver==32767&&!san&&clip);
        unsigned decodeOk=(d0&&d1&&d2&&d3)?1u:0u;

        /* Pure in-memory synthetic armed test (zero HW/I2C access, zero actuation) */
        EldenHapticsGatePolicy sp=elden_haptics_default_locked_policy();
        sp.has_limits=1U;
        sp.attended_unlock=true;
        sp.enforce_minus30db=false; /* MUST be overridden back to true */
        sp.max_gain[0]=128U;
        sp.max_gain[1]=128U;
        sp.max_sum_gain=256U;
        sp.max_duty_permille=1000U;
        EldenHapticsGate simGate;
        int s0=elden_haptics_gate_init(&simGate,&sp);
        int8_t posLr[2]={0,0},negLr[2]={0,0},antiLr[2]={0,0};
        int s1=(s0==EldenHapticsOk)?elden_haptics_gate_quantize_sample(&simGate,0x3F800000U /* +1.0f */,posLr):s0;
        int s2=(s1==EldenHapticsOk)?elden_haptics_gate_quantize_sample(&simGate,0xC1200000U /* -10.0f */,negLr):s1;
        unsigned clampDbOk=(s2==EldenHapticsOk&&simGate.policy.enforce_minus30db&&
                            posLr[0]==ELDEN_HAPTICS_MINUS30DB_MAX_ABS&&posLr[1]==ELDEN_HAPTICS_MINUS30DB_MAX_ABS&&
                            negLr[0]==-ELDEN_HAPTICS_MINUS30DB_MAX_ABS&&negLr[1]==-ELDEN_HAPTICS_MINUS30DB_MAX_ABS&&
                            simGate.stats.peak_out_abs[0]==ELDEN_HAPTICS_MINUS30DB_MAX_ABS&&
                            simGate.stats.peak_out_abs[1]==ELDEN_HAPTICS_MINUS30DB_MAX_ABS)?1u:0u;

        sp.phase_mode=EldenHapticsPhaseAntiPhase;
        EldenHapticsGate antiGate;
        int a0=elden_haptics_gate_init(&antiGate,&sp);
        int a1=(a0==EldenHapticsOk)?elden_haptics_gate_quantize_sample(&antiGate,0x3F800000U,antiLr):a0;
        unsigned antiPhaseOk=(a1==EldenHapticsOk&&antiLr[0]==4&&antiLr[1]==-4)?1u:0u;

        int8_t outL[ELDEN_HAPTICS_RTP_MAX_CHUNK],outR[ELDEN_HAPTICS_RTP_MAX_CHUNK];
        size_t prod=99U;
        int u0=elden_haptics_gate_process_chunk(&simGate,nullptr,0U,outL,outR,&prod);
        int8_t postUr[2]={7,7};
        int u1=elden_haptics_gate_quantize_sample(&simGate,0x3F800000U,postUr);
        unsigned underrunStopOk=(u0==EldenHapticsErrUnderrun&&prod==0U&&simGate.stats.stopped_on_fault&&
                                 simGate.stats.underrun_stops==1ULL&&!elden_haptics_gate_is_armed(&simGate)&&
                                 u1==EldenHapticsErrLocked&&postUr[0]==0&&postUr[1]==0)?1u:0u;

        elden_haptics_gate_reset_standby(&simGate);
        int8_t postRst[2]={0,0};
        int r0=elden_haptics_gate_quantize_sample(&simGate,0x3F800000U,postRst);
        unsigned standbyResetOk=(elden_haptics_gate_is_armed(&simGate)&&r0==EldenHapticsOk&&
                                 postRst[0]==4&&postRst[1]==4)?1u:0u;

        uint32_t hapticsOptIn=0U;
        (void)PE_parse_boot_argn("elden-haptics-attended",&hapticsOptIn,sizeof(hapticsOptIn));
        if(hapticsOptIn==1U){
            EldenHapticsGatePolicy optPol=elden_haptics_default_locked_policy();
            optPol.has_limits=1U;
            optPol.attended_unlock=true;
            optPol.enforce_minus30db=true;
            optPol.max_gain[0]=ELDEN_HAPTICS_MAX_GAIN_HW;
            optPol.max_gain[1]=ELDEN_HAPTICS_MAX_GAIN_HW;
            optPol.max_sum_gain=256U;
            optPol.max_duty_permille=ELDEN_HAPTICS_DEFAULT_DUTY_PERMILLE;
            (void)elden_haptics_gate_init(&hapticsLockedGate,&optPol);
        }
        int16_t hQ15Max=elden_haptics_clamp_q15_minus30db(32767);
        int16_t hQ15Min=elden_haptics_clamp_q15_minus30db((int16_t)-32768);
        unsigned q15ClampOk=(hQ15Max==ELDEN_HAPTICS_MINUS30DB_Q15_MAX&&hQ15Min==-ELDEN_HAPTICS_MINUS30DB_Q15_MAX)?1u:0u;

        unsigned ag2Ok=(lockedOk&&decodeOk&&clampDbOk&&antiPhaseOk&&underrunStopOk&&standbyResetOk&&q15ClampOk)?1u:0u;
        IOLog("ELDEN_HAPTICS_SAFETY_GATE ok=%u has_limits=%u max_gain=%u/%u attended_unlock=%u starts=0/0 hw_writes=0 clamp_db_minus30=%u underrun_stop=%u locked_ok=%u decode_ok=%u antiphase_ok=%u standby_reset_ok=%u peak_abs=%u/%u\n",
              ag2Ok,(unsigned)hapticsLockedGate.policy.has_limits,
              (unsigned)hapticsLockedGate.policy.max_gain[0],(unsigned)hapticsLockedGate.policy.max_gain[1],
              hapticsLockedGate.policy.attended_unlock?1u:0u,
              clampDbOk,underrunStopOk,lockedOk,decodeOk,antiPhaseOk,standbyResetOk,
              (unsigned)simGate.stats.peak_out_abs[0],(unsigned)simGate.stats.peak_out_abs[1]);
        ag2Ready=ag2Ok;
    }
    if(!agAudioReady){
        /* Wave 36d-Prep: Pure-Scalar Dual AW88461 -30 dB Speaker Safety Gate (default audio_out=0, 0 HW writes) */
        int a0=elden_audio_gate_init(&audioLockedGate,nullptr);
        int16_t lockIn[2]={32767,(int16_t)-32768};
        int16_t lockOut[2]={77,77};
        size_t lockCnt=99U;
        int a1=elden_audio_gate_process_frame(&audioLockedGate,lockIn,2U,lockOut,&lockCnt);
        unsigned aLockedOk=(a0==EldenAudioOk&&audioLockedGate.policy.audio_out_enabled==0U&&
                            !audioLockedGate.policy.attended_unlock&&audioLockedGate.policy.enforce_minus30db&&
                            !elden_audio_gate_is_armed(&audioLockedGate)&&
                            a1==EldenAudioErrLocked&&lockCnt==0U&&lockOut[0]==0&&lockOut[1]==0)?1u:0u;

        EldenAudioGatePolicy ap=elden_audio_default_locked_policy();
        ap.audio_out_enabled=1U;
        ap.attended_unlock=true;
        ap.enforce_minus30db=false; /* MUST be forced true */
        ap.requested_pa_gain_mb=600; /* +6 dB illegal -> MUST clamp to -3000 mB */
        ap.max_dc_run_samples=8U;
        EldenAudioGate simAudio;
        int s0=elden_audio_gate_init(&simAudio,&ap);
        int16_t acIn[4]={32767,(int16_t)-32768,32767,(int16_t)-32768};
        int16_t acOut[4]={0,0,0,0};
        size_t acCnt=0U;
        int s1=(s0==EldenAudioOk)?elden_audio_gate_process_frame(&simAudio,acIn,4U,acOut,&acCnt):s0;
        unsigned aClampOk=(s1==EldenAudioOk&&simAudio.policy.enforce_minus30db&&
                           simAudio.policy.effective_pa_gain_mb==ELDEN_AUDIO_PA_MAX_GAIN_MB&&
                           simAudio.policy.effective_pa_atten_half_db==ELDEN_AUDIO_PA_MIN_ATTEN_HALF_DB&&
                           acCnt==4U&&acOut[0]==ELDEN_AUDIO_PCM_MAX_ABS&&acOut[1]==-ELDEN_AUDIO_PCM_MAX_ABS&&
                           simAudio.stats.peak_out_abs==ELDEN_AUDIO_PCM_MAX_ABS)?1u:0u;

        int16_t dcIn[8]={32767,32767,32767,32767,32767,32767,32767,32767};
        int16_t dcOut[8]={9,9,9,9,9,9,9,9};
        size_t dcCnt=99U;
        int s2=elden_audio_gate_process_frame(&simAudio,dcIn,8U,dcOut,&dcCnt);
        unsigned aDcOk=(s2==EldenAudioErrDcFault&&dcCnt==0U&&simAudio.stats.dc_fault_latched&&dcOut[0]==0&&dcOut[7]==0)?1u:0u;

        elden_audio_gate_reset_faults(&simAudio);
        elden_audio_gate_kill_switch(&simAudio,acOut,4U);
        int s3=elden_audio_gate_process_frame(&simAudio,acIn,4U,acOut,&acCnt);
        unsigned aKillOk=(s3==EldenAudioErrMuted&&simAudio.stats.kill_switch_latched&&acOut[0]==0)?1u:0u;

        uint32_t audioOptIn=0U;
        (void)PE_parse_boot_argn("elden-audio-attended",&audioOptIn,sizeof(audioOptIn));
        if(audioOptIn==1U){
            EldenAudioGatePolicy optAud=elden_audio_default_locked_policy();
            optAud.audio_out_enabled=1U;
            optAud.attended_unlock=true;
            optAud.enforce_minus30db=true;
            optAud.hw_pa_ready=false; /* AW88461 I2C/MI2S HW init not yet in-tree; 0 HW writes */
            optAud.requested_pa_gain_mb=ELDEN_AUDIO_PA_MAX_GAIN_MB;
            (void)elden_audio_gate_init(&audioLockedGate,&optAud);
        }

        unsigned agAudioOk=(aLockedOk&&aClampOk&&aDcOk&&aKillOk)?1u:0u;
        IOLog("ELDEN_AUDIO_SAFETY_GATE ok=%u audio_out=%u attended_unlock=%u clamp_db_minus30=%u pcm_max_abs=%u pa_gain_mb=%d pa_atten_half_db=%u dc_guard_ok=%u kill_switch_ok=%u hw_pa_ready=%u hw_writes=0\n",
              agAudioOk,(unsigned)audioLockedGate.policy.audio_out_enabled,
              audioLockedGate.policy.attended_unlock?1u:0u,
              aClampOk,(unsigned)simAudio.stats.peak_out_abs,
              (int)audioLockedGate.policy.effective_pa_gain_mb,
              (unsigned)audioLockedGate.policy.effective_pa_atten_half_db,
              aDcOk,aKillOk,audioLockedGate.policy.hw_pa_ready?1u:0u);
        agAudioReady=agAudioOk;
    }
    if(!ag5Ready){
        /* Wave 34a-Prep / AG-5: Pure-Scalar DMCA Clean-Room Apple ID / Activation / AKS Dormant Self-Test
         * (0 dylib injection, 0 fairplayd.A2 modification, 0 disabled.plist changes) */
        const char *lLoc=elden_compat_library_for_path("/usr/libexec/locationd",false,false,false);
        const char *lPre=elden_compat_library_for_path("/private/var/Elden/pretranslated/usr/libexec/locationd",false,false,false);
        const char *lLocOff=elden_compat_library_for_path("/usr/libexec/locationd",false,true,false);
        const char *lAct=elden_compat_library_for_path("/usr/libexec/mobileactivationd",false,false,false);
        const char *lAkd=elden_compat_library_for_path("/System/Library/PrivateFrameworks/AuthKit.framework/akd",false,false,false);
        const char *lAppUuid=elden_compat_library_for_path("/private/var/containers/Bundle/Application/12345678-ABCD-1234-ABCD-1234567890AB/AppStore.app/AppStore",false,false,false);
        const char *l3p=elden_compat_library_for_path("/System/Library/PrivateFrameworks/AuthKit.framework/akd",true,false,false);
        const char *lTrav=elden_compat_library_for_path("/private/var/containers/Bundle/Application/../AppStore.app/AppStore",false,false,false);
        const char *lFp=elden_compat_library_for_path("/usr/sbin/fairplayd.A2",false,false,false);
        unsigned whitelistOk=(lLoc&&cstr_eq(lLoc,ELDEN_COMPAT_LOCATION_LIBRARY)&&
                              lPre&&cstr_eq(lPre,ELDEN_COMPAT_LOCATION_LIBRARY)&&
                              lLocOff==nullptr&&
                              lAct&&cstr_eq(lAct,ELDEN_COMPAT_ACTIVATION_LIBRARY)&&
                              lAkd&&cstr_eq(lAkd,ELDEN_COMPAT_APPLEID_LIBRARY)&&
                              lAppUuid&&cstr_eq(lAppUuid,ELDEN_COMPAT_APPLEID_LIBRARY)&&
                              l3p==nullptr&&lTrav==nullptr&&lFp==nullptr)?1u:0u;

        uint64_t amfiF=0x100ULL;
        bool aHit=elden_compat_apply_amfi_dyld_flags(ELDEN_P_LCOMPAT,"AMFI",90,0,&amfiF);
        uint64_t amfiNoBit=0x100ULL;
        bool aMiss0=elden_compat_apply_amfi_dyld_flags(0U,"AMFI",90,0,&amfiNoBit);
        bool aMiss1=elden_compat_apply_amfi_dyld_flags(ELDEN_P_LCOMPAT,"Sandbox",90,0,&amfiNoBit);
        unsigned amfiOk=(aHit&&amfiF==(0x100ULL|ELDEN_AMFI_DYLD_FLAGS_21H461)&&
                         !aMiss0&&!aMiss1&&amfiNoBit==0x100ULL)?1u:0u;

        uint32_t openMode=ELDEN_VFS_FENCRYPTED_MASK|0x3U;
        unsigned vfsStripOk=(elden_vfs_strip_fencrypted_open_mode(true,openMode)==0x3U&&
                             elden_vfs_strip_fencrypted_open_mode(false,openMode)==openMode)?1u:0u;

        uint32_t aksOutCnt=1U,aksNotify=0U;
        uint64_t aksOutVal=77ULL;
        EldenAksDispatchResult rOpen=elden_aks_dispatch_selector(ELDEN_AKS_SEL_OPEN,0U,&aksOutCnt,&aksOutVal,&aksNotify);
        EldenAksDispatchResult rNr=elden_aks_dispatch_selector(2U,0U,&aksOutCnt,&aksOutVal,&aksNotify);
        EldenAksDispatchResult rNf=elden_aks_dispatch_selector(ELDEN_AKS_SEL_GET_CONFIG,0U,&aksOutCnt,&aksOutVal,&aksNotify);
        EldenAksDispatchResult rSet=elden_aks_dispatch_selector(ELDEN_AKS_SEL_NOTIFY_STATE_SET,0U,&aksOutCnt,&aksOutVal,&aksNotify);
        aksOutCnt=1U;
        EldenAksDispatchResult rGet=elden_aks_dispatch_selector(ELDEN_AKS_SEL_NOTIFY_STATE_IS_SET,0U,&aksOutCnt,&aksOutVal,&aksNotify);
        unsigned aksSelOk=(rOpen.handled&&rOpen.result==ELDEN_AKS_RET_SUCCESS&&
                           rNr.handled&&rNr.result==ELDEN_AKS_RET_NOT_READY&&
                           rNf.handled&&rNf.result==ELDEN_AKS_RET_NOT_FOUND&&
                           rSet.handled&&rSet.result==ELDEN_AKS_RET_SUCCESS&&aksNotify==1U&&
                           rGet.handled&&rGet.result==ELDEN_AKS_RET_SUCCESS&&aksOutCnt==1U&&aksOutVal==1ULL)?1u:0u;

        unsigned gidRefused=(!elden_aes_selector_is_uid_allowed(0U)&&
                             !elden_aes_selector_is_uid_allowed(1999U)&&
                             elden_aes_selector_is_uid_allowed(2000U))?1u:0u;

        static const uint8_t kSerialA[8]={0x48,0x41,0x32,0x41,0x31,0x50,0x54,0x32};
        static const uint8_t kSerialB[8]={0x48,0x41,0x32,0x41,0x31,0x50,0x54,0x33};
        static const uint8_t kZeros[8]={0,0,0,0,0,0,0,0};
        uint8_t k1[32],k2[32],k3[32];
        int dk1=elden_aks_derive_sm8750_device_key(kSerialA,sizeof(kSerialA),k1);
        int dk2=elden_aks_derive_sm8750_device_key(kSerialA,sizeof(kSerialA),k2);
        int dk3=elden_aks_derive_sm8750_device_key(kSerialB,sizeof(kSerialB),k3);
        int dkZ=elden_aks_derive_sm8750_device_key(kZeros,sizeof(kZeros),k2);
        unsigned eq12=1u,diff13=0u;
        for(size_t i=0U;i<32U;++i){
            if(k1[i]!=k3[i])diff13=1u;
        }
        int dk1b=elden_aks_derive_sm8750_device_key(kSerialA,sizeof(kSerialA),k2);
        for(size_t i=0U;i<32U;++i){
            if(k1[i]!=k2[i])eq12=0u;
        }
        unsigned keyDeriveOk=(dk1==0&&dk2==0&&dk1b==0&&dk3==0&&dkZ!=0&&eq12&&diff13)?1u:0u;
        unsigned aksOk=(aksSelOk&&gidRefused&&keyDeriveOk)?1u:0u;
        unsigned ag5Ok=(whitelistOk&&amfiOk&&vfsStripOk&&aksOk)?1u:0u;
        IOLog("ELDEN_APPLEID_COMPAT_PREP ok=%u dormant=1 inject_active=0 dylib_count=0 fairplayd_untouched=1 aks_ok=%u whitelist_ok=%u amfi_ok=%u vfs_strip_ok=%u gid_refused=%u key_derive_ok=%u\n",
              ag5Ok,aksOk,whitelistOk,amfiOk,vfsStripOk,gidRefused,keyDeriveOk);
        ag5Ready=ag5Ok;
    }
    IOLog("ELDEN_RTC ready apid=0x%x owner=%u ppid=0x061 raw0=0x%08x rrc=%d cmds=%u uncertain=%u\n",
          spmi.apid,spmi.owner,raw0,rrc,spmi.commands,(unsigned)spmi.uncertain);
    initialized=1;return 0;
}
static int clockRead(uint64_t *seconds){
    if(!seconds||!enter())return -16;int rc=prepare();if(!rc)rc=elden_rtc_core_read(&rtc,seconds);
    if(!rc&&!firstReadLogged){
        firstReadLogged=1;
        IOLog("ELDEN_RTC wall-clock unix=%llu\n",(unsigned long long)*seconds);
    }
    __atomic_store_n(&lastResult,rc,__ATOMIC_RELEASE);leave();return rc;
}
static void clockSet(uint64_t seconds){
    if(!enter())return;int rc=prepare();if(!rc)rc=elden_rtc_core_learn(&rtc,seconds);
    if(!rc){
        mono_lock();
        (void)elden_rtc_set_utc_time(&mono,seconds,0u,mach_absolute_time());
        if(nvramReady){
            char p[64];
            int n=snprintf(p,sizeof(p),"unix=%llu;pmic=0",(unsigned long long)seconds);
            if(n>0&&n<(int)sizeof(p))(void)elden_nvram_store_write(&nvramStore,(const uint8_t *)p,(uint32_t)n);
        }
        if(ag29Ready){
            int64_t newOffUs=((int64_t)seconds-(int64_t)raw0)*1000000LL;
            (void)elden_rtc_nvram_save(&rtcNvramPersist,newOffUs,0ULL);
        }
        mono_unlock();
    }
    __atomic_store_n(&lastResult,rc,__ATOMIC_RELEASE);leave();
}
/* Registration only: no physical access during constructor/default-off. The
 * platform clock invokes prepare only for explicit elden-rtc=1. */
struct Registration {Registration(){armdt_platform_clock_register(clockRead,clockSet);}} registration;
}
extern "C" int elden_rtc_clock_read(uint64_t *seconds){return clockRead(seconds);}
extern "C" void elden_rtc_clock_set(uint64_t seconds){clockSet(seconds);}
extern "C" int elden_rtc_mono_get_us(uint64_t *out_us,uint64_t *out_ticks){
    mono_lock();int rc=elden_rtc_get_monotonic_us(&mono,mach_absolute_time(),out_us,out_ticks);mono_unlock();return rc;
}
extern "C" int64_t elden_rtc_mono_get_offset_us(void){
    mono_lock();int64_t v=elden_rtc_get_monotonic_offset_us(&mono);mono_unlock();return v;
}
extern "C" void elden_rtc_mono_set_offset_us(int64_t offset_us){
    mono_lock();elden_rtc_set_monotonic_offset_us(&mono,offset_us);mono_unlock();
}
extern "C" int elden_rtc_native_result(void){return __atomic_load_n(&lastResult,__ATOMIC_ACQUIRE);}
extern "C" int elden_rtc_stop_for_reboot(void){
    __atomic_store_n(&stopping,1u,__ATOMIC_RELEASE);
    for(unsigned i=0;i<1000;++i){uint32_t empty=0;
        if(__atomic_compare_exchange_n(&owned,&empty,1u,false,__ATOMIC_ACQUIRE,__ATOMIC_RELAXED)){
            if(initialized){
                uint8_t rawb[4]={0,0,0,0};int rrc=elden_rtc_spmi_read(&spmi,0x6148,rawb,sizeof(rawb));
                uint32_t raw1=rrc?0u:((uint32_t)rawb[0]|((uint32_t)rawb[1]<<8)|((uint32_t)rawb[2]<<16)|((uint32_t)rawb[3]<<24));
                IOLog("ELDEN_RTC stop-probe raw0=0x%08x raw1=0x%08x delta=%lld rrc=%d cmds=%u uncertain=%u\n",
                      raw0,raw1,(long long)((int64_t)raw1-(int64_t)raw0),rrc,spmi.commands,(unsigned)spmi.uncertain);
            }else{
                IOLog("ELDEN_RTC stop-uninit att=%u rc=%d cmds=%u uncertain=%u\n",
                      attempted,__atomic_load_n(&lastResult,__ATOMIC_ACQUIRE),spmi.commands,(unsigned)spmi.uncertain);
            }
            elden_rtc_core_stop(&rtc);leave();return 0;
        }IODelay(1);
    }
    return -16;
}
