/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "Core.h"
#include "EldenRtcMonotonic.c"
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
static uint32_t owned,initialized,attempted,stopping,raw0,firstReadLogged,monoRegistered;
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
    if(!rc){mono_lock();(void)elden_rtc_set_utc_time(&mono,seconds,0u,mach_absolute_time());mono_unlock();}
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
