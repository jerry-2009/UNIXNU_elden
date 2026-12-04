"""Lift shared USB_ICL above 500mA only after hardware-verified 9V PD handoff.

Preserves the Wi-Fi r98 battery admission client and all SDP-only / thermal /
dual-FG guards. Falls back immediately to 500mA (or 100mA) whenever 9V PD on
port 2 is lost or unqualified.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
USB_ICL_PATH = ROOT / "profiles/v91/sources/power/UsbIcl.c"
PD_BOOTSTRAP_PATH = ROOT / "profiles/v91/sources/power/PdBootstrap.c"


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError("PdHighIcl anchor changed: " + old[:90])
    return text.replace(old, new, 1)


def pd_bootstrap():
    """Stagger PD thermal pulse past Wi-Fi cold-boot and drop the 20s suspend_icl=0 window."""
    text = PD_BOOTSTRAP_PATH.read_text(encoding="utf-8")
    old_wait = "        if(s->stable<2)break;"
    new_wait = "        if(s->stable<2||in->cycle<20)break;"
    if text.count(old_wait) != 2:
        raise ValueError("PdBootstrap stable wait anchor changed")
    # Only stagger the first occurrence (EldenPdBootWait -> EldenPdBootPulse), not EldenPdBootContract.
    text = text.replace(old_wait, new_wait, 1)
    old_suspend = """        if(s->mode==1){s->phase=EldenPdBootDone;s->restored=true;}
        else{s->phase=EldenPdBootSuspend;s->expires=in->now_ms+20000;s->saw_zero=false;}"""
    new_suspend = """        if(s->mode==1||s->mode==2){s->phase=EldenPdBootDone;s->restored=true;}
        else{s->phase=EldenPdBootSuspend;s->expires=in->now_ms+20000;s->saw_zero=false;}"""
    text = replace(text, old_suspend, new_suspend)
    return text.encode("utf-8")

def usb_icl():
    text = USB_ICL_PATH.read_text(encoding="utf-8")
    old = """    if(allowed&&budget==500000){
        uint32_t limit=raw->value[EldenChargeUsbLimit].raw;
        if(!s->owns_limit&&limit!=100000)return 0; /* preserve a foreign policy */
        want=s->suspend_requested&&s->owns_limit?0:500000;have=true;
    }else if(s->owns_limit){want=budget==2000?2000:100000;have=true;}"""
    new = """    const bool pdHighAllowed=allowed&&s->owns_limit&&!s->suspend_requested&&
        budget>=1000000&&budget<=2000000&&
        ucsi->port[1].status_valid&&ucsi->port[1].connected&&!ucsi->port[1].source&&
        ucsi->port[1].power_mode==3&&
        raw->value[EldenChargeUsb2Online].raw==1&&
        raw->value[EldenChargeWlsOnline].raw==1&&
        raw->value[EldenChargeWlsVoltage].raw>=8000000&&
        raw->value[EldenChargeWlsVoltage].raw<=10000000;
    if(pdHighAllowed){
        want=budget;have=true;
    }else if(allowed&&budget==500000){
        uint32_t limit=raw->value[EldenChargeUsbLimit].raw;
        if(!s->owns_limit&&limit!=100000)return 0; /* preserve a foreign policy */
        want=s->suspend_requested&&s->owns_limit?0:500000;have=true;
    }else if(s->owns_limit){want=budget==2000?2000:100000;have=true;}"""
    text = replace(text, old, new)
    old_lower = "        bool lower=(want==100000||want==2000)&&observed>want;"
    new_lower = "        bool lower=(want<=500000)&&observed>want;"
    text = replace(text, old_lower, new_lower)
    return text.encode("utf-8")


def client():
    sys.path.insert(0, str(ROOT / "drivers/EldenWifi"))
    from BatteryAdmissionSource import client as wifi_client

    text = wifi_client().decode("utf-8")
    text = replace(text, '#include "ChargePolicy.h"', '#include "ChargePolicy.h"\n#include "EldenChargerEfccFsm.h"')
    old_var = "static unsigned usbIclSends;"
    new_var = ("static unsigned usbIclSends;\n"
               "static uint32_t pdHighIclSeen,fccLimNextCycle;\n"
               "static unsigned fccLimStep,fccLimDirty,fccLimPending,fccLimSentVal,efccLogged;\n"
               "static uint64_t fccLimDeadline;\n"
               "static EldenChargerEfccFsm efccFsm;\n"
               "static EldenHealthProbe healthProbe;\n"
               "static uint64_t healthDeadline;\n"
               "static unsigned healthLogged;")
    text = replace(text, old_var, new_var)
    text = replace(
        text,
        "static void publishRaw(const EldenChargePoll &poll,uint64_t ageMs) {",
        "static void logHealthProbe(const EldenHealthProbe &hp) {\n"
        "    report(\n"
        "        \"\\nELDEN_BATTERY_HEALTH_RO valid=0x%x err=0x%x batt_soh=%u/%u fg1_prod=%u/%u fg2_prod=%u/%u fg1_act=%u/%u fg2_act=%u/%u writes=0\\n\",\n"
        "        hp.valid_mask,hp.error_mask,\n"
        "        hp.value[EldenHealthBattSoh],hp.fw_error[EldenHealthBattSoh],\n"
        "        hp.value[EldenHealthFg1Prod],hp.fw_error[EldenHealthFg1Prod],\n"
        "        hp.value[EldenHealthFg2Prod],hp.fw_error[EldenHealthFg2Prod],\n"
        "        hp.value[EldenHealthFg1Act],hp.fw_error[EldenHealthFg1Act],\n"
        "        hp.value[EldenHealthFg2Act],hp.fw_error[EldenHealthFg2Act]);\n"
        "    report(\n"
        "        \"\\nELDEN_BATTERY_HEALTH_RO_2 fg1_soh=%u/%u fg2_soh=%u/%u fg1_cyc=%u/%u fg2_cyc=%u/%u agg_prod=%u/%u agg_act=%u/%u agg_soh=%u/%u writes=0\\n\",\n"
        "        hp.value[EldenHealthFg1Soh],hp.fw_error[EldenHealthFg1Soh],\n"
        "        hp.value[EldenHealthFg2Soh],hp.fw_error[EldenHealthFg2Soh],\n"
        "        hp.value[EldenHealthFg1Cyc],hp.fw_error[EldenHealthFg1Cyc],\n"
        "        hp.value[EldenHealthFg2Cyc],hp.fw_error[EldenHealthFg2Cyc],\n"
        "        hp.value[EldenHealthAggProd],hp.fw_error[EldenHealthAggProd],\n"
        "        hp.value[EldenHealthAggAct],hp.fw_error[EldenHealthAggAct],\n"
        "        hp.value[EldenHealthAggSoh],hp.fw_error[EldenHealthAggSoh]);\n"
        "}\n"
        "static void publishRaw(const EldenChargePoll &poll,uint64_t ageMs) {",
    )

    old_pdos = """    unsigned pdos=0;PE_parse_boot_argn("elden-ucsi-pdos",&pdos,sizeof(pdos));
    elden_ucsi_enable_pdos(&ucsi,pdos==1);
    unsigned bootMode=0,thermalMode=0;if(!PE_parse_boot_argn("elden-pd-bootstrap",&bootMode,sizeof(bootMode)))PE_parse_boot_argn("epd",&bootMode,sizeof(bootMode));"""
    new_pdos = """    unsigned pdos=0;PE_parse_boot_argn("elden-ucsi-pdos",&pdos,sizeof(pdos));
    unsigned ep2=0;if(PE_parse_boot_argn("ep2",&ep2,sizeof(ep2))&&ep2==1&&!pdos)pdos=1;
    elden_ucsi_enable_pdos(&ucsi,pdos==1);
    elden_health_probe_init(&healthProbe);healthDeadline=0;healthLogged=0;
    unsigned bootMode=0,thermalMode=0;if(!PE_parse_boot_argn("elden-pd-bootstrap",&bootMode,sizeof(bootMode))){
        if(!PE_parse_boot_argn("epd",&bootMode,sizeof(bootMode))&&ep2==1)bootMode=2;
    }
    unsigned efccMode=0,efccStop=60,efccResume=55;
    PE_parse_boot_argn("efcc",&efccMode,sizeof(efccMode));
    PE_parse_boot_argn("efcc-stop",&efccStop,sizeof(efccStop));
    PE_parse_boot_argn("efcc-resume",&efccResume,sizeof(efccResume));
    elden_chg_fsm_init(&efccFsm,efccMode==1,(uint8_t)efccStop,(uint8_t)efccResume);
    report("\\nELDEN_CHARGER_EFCC_GATE efcc=%u stop=%u resume=%u writes=%u restores=%u refused=%u; charger SET=%u\\n",
        (unsigned)efccFsm.efcc_enabled,(unsigned)efccFsm.soc_stop_pct,(unsigned)efccFsm.soc_resume_pct,
        efccFsm.writes_count,efccFsm.restores_count,efccFsm.refused_count,(unsigned)efccFsm.efcc_enabled);"""
    text = replace(text, old_pdos, new_pdos)

    old_link = "if(iclEnable==1){elden_usb_icl_link(&icl,false);elden_usb_icl_link(&icl,nowUp);}"
    new_link = ("if(iclEnable==1){elden_usb_icl_link(&icl,false);elden_usb_icl_link(&icl,nowUp);}\n"
                "            elden_health_probe_reset(&healthProbe);healthDeadline=0;\n"
                "            fccLimPending=0;fccLimDeadline=0;\n"
                "            if(efccFsm.efcc_enabled&&!nowUp){\n"
                "                EldenChargerEvent linkEv={false,false,false,false,false,0,0,ELDEN_CHG_RESTORE_MAX_UA};\n"
                "                uint32_t linkOut=ELDEN_CHG_RESTORE_MAX_UA;\n"
                "                (void)elden_chg_fsm_step(&efccFsm,&linkEv,&linkOut);\n"
                "            }\n"
                "            if(fccLimDirty){fccLimStep=3;fccLimNextCycle=0;}")
    text = replace(text, old_link, new_link)

    old_rx33 = """                if(result) {
                    iclDeadline=0;
                    report("\\nELDEN_USB_ICL ack=%d requested=%u applied=%u ret=%x bytes=%u; verify next GET\\n",
                        result,icl.requested,icl.applied,icl.ret_code,message.size);
                }
                continue;
            }"""
    new_rx33 = old_rx33 + """
            if(efccFsm.efcc_enabled && bootMode==2 && fccLimPending && message.size>=24 && messageOwner(message.bytes)==ELDEN_CHARGE_OWNER &&
               messageOwner(message.bytes+8)==0x31 && messageOwner(message.bytes+12)==10) {
                uint32_t ret=messageOwner(message.bytes+20);
                fccLimPending=0;fccLimDeadline=0;
                if(!ret)fccLimDirty=(fccLimSentVal!=13000000u)?1u:0u;
                report("\\nELDEN_FCC_LIM ack=1 step=%u req=%u ret=%x dirty=%u writes=%u restores=%u cycle=%u wls-uv=%u wls-ua=%u batt-ua=%d; verify ELDEN_VOTE fcc_1\\n",
                    fccLimStep,fccLimSentVal,ret,fccLimDirty,efccFsm.writes_count,efccFsm.restores_count,poll.committed.cycle,
                    poll.committed.value[EldenChargeWlsVoltage].raw,poll.committed.value[EldenChargeWlsCurrent].raw,
                    (int32_t)poll.committed.value[EldenChargeCurrent].raw);
                if(chargeVotes.ready){votesRefresh=0;elden_charge_votes_refresh(&chargeVotes);}
                continue;
            }
            if(healthProbe.pending && message.size>=16 && messageOwner(message.bytes)==ELDEN_CHARGE_OWNER) {
                int hrc=elden_health_probe_receive(&healthProbe,message.bytes,message.size);
                if(hrc!=EldenHealthProbeIgnored) {
                    healthDeadline=0;
                    if(hrc==EldenHealthProbeDone && !healthLogged) {
                        healthLogged=1;
                        logHealthProbe(healthProbe);
                    }
                    continue;
                }
            }"""
    text = replace(text, old_rx33, new_rx33)

    old_high = "bool high=ucsiFresh&&!elden_pd_contract(pd.source_pdos,pd.pdo_count,pd.rdo,&contract)&&contract.type==0&&contract.exact_voltage&&"
    new_high = "bool high=ucsiFresh&&!elden_pd_contract(pd.source_pdos,pd.pdo_count,pd.rdo,&contract)&&(contract.type==0||contract.type==3)&&contract.exact_voltage&&"
    text = replace(text, old_high, new_high)

    old_stop = "__atomic_store_n(&bootstrapStopped,(unsigned)(input.stop&&action.stop_ready),__ATOMIC_RELEASE);"
    new_stop = """                if(!efccLogged&&poll.committed.cycle>=1){
                    efccLogged=1;
                    report("\\nELDEN_CHARGER_EFCC_STATE efcc=%u writes=%u restores=%u refused=%u wls-on=%u wls-uv=%u usb1=%u usb2=%u cycle=%u\\n",
                        (unsigned)efccFsm.efcc_enabled,efccFsm.writes_count,efccFsm.restores_count,efccFsm.refused_count,
                        poll.committed.value[EldenChargeWlsOnline].raw,poll.committed.value[EldenChargeWlsVoltage].raw,
                        poll.committed.value[EldenChargeUsb1Online].raw,poll.committed.value[EldenChargeUsb2Online].raw,
                        poll.committed.cycle);
                }
                bool fccTimedOut=false;
                if(fccLimPending&&fccLimDeadline&&now>=fccLimDeadline){fccLimPending=0;fccLimDeadline=0;fccTimedOut=true;}
                if(efccFsm.efcc_enabled&&bootMode==2&&poll.up&&bootstrap.phase==EldenPdBootDone&&bootstrap.restored&&notify.registered&&!notify.quarantined&&!fccLimPending&&!icl.pending){
                    bool wantEval=false;uint32_t reqVal=ELDEN_CHG_RESTORE_MAX_UA;unsigned nextStep=fccLimStep;
                    if(input.stop&&fccLimDirty){wantEval=true;reqVal=ELDEN_CHG_RESTORE_MAX_UA;nextStep=4;}
                    else if(fccTimedOut&&fccLimDirty){wantEval=true;reqVal=ELDEN_CHG_RESTORE_MAX_UA;nextStep=4;}
                    else if(!input.stop){
                        if(fccLimStep==0&&poll.committed.cycle>=31){wantEval=true;reqVal=ELDEN_CHG_BYPASS_0_UA;nextStep=1;}
                        else if(fccLimStep==1&&poll.committed.cycle>=fccLimNextCycle){wantEval=true;reqVal=ELDEN_CHG_BYPASS_50MA_UA;nextStep=2;}
                        else if(fccLimStep==2&&poll.committed.cycle>=fccLimNextCycle){wantEval=true;reqVal=ELDEN_CHG_BYPASS_100MA_UA;nextStep=3;}
                        else if(fccLimStep==3&&poll.committed.cycle>=fccLimNextCycle){wantEval=true;reqVal=ELDEN_CHG_RESTORE_MAX_UA;nextStep=4;}
                    }
                    if(wantEval){
                        EldenChargerEvent ev={};
                        ev.glink_up=poll.up;
                        ev.wls_online=(poll.committed.value[EldenChargeWlsOnline].raw==1u);
                        ev.long_usb_online=(poll.committed.value[EldenChargeUsb1Online].raw==1u);
                        ev.cmd_timeout=fccTimedOut;
                        ev.request_spoof_900ma=false;
                        ev.temp_mc=(int32_t)poll.committed.value[EldenChargeTemperature].signed_value*10;
                        ev.soc_pct=(uint8_t)((poll.committed.value[EldenChargeCapacity].raw+50u)/100u);
                        ev.requested_fcc_ua=reqVal;
                        uint32_t wantVal=ELDEN_CHG_RESTORE_MAX_UA;
                        EldenChgAction act=elden_chg_fsm_step(&efccFsm,&ev,&wantVal);
                        if(act==EldenChgActionWriteProp10||act==EldenChgActionRestore13A){
                            uint8_t fccReq[24];memset(fccReq,0,sizeof(fccReq));
                            uint32_t words[6]={ELDEN_CHARGE_OWNER,1u,0x31u,0u,10u,wantVal};
                            memcpy(fccReq,words,sizeof(fccReq));
                            if(!sheng_adsp_send_epoch(channel,seen,fccReq,sizeof(fccReq))){
                                fccLimPending=1;fccLimSentVal=wantVal;fccLimStep=(act==EldenChgActionRestore13A)?4u:nextStep;fccLimNextCycle=poll.committed.cycle+5;
                                clock_interval_to_deadline(1000,kMillisecondScale,&fccLimDeadline);
                                report("\\nELDEN_FCC_LIM send=1 act=%u step=%u val=%u writes=%u restores=%u cycle=%u\\n",
                                    (unsigned)act,fccLimStep,wantVal,efccFsm.writes_count,efccFsm.restores_count,poll.committed.cycle);
                            }
                        }
                    }
                }
                __atomic_store_n(&bootstrapStopped,(unsigned)(input.stop&&action.stop_ready&&(!fccLimDirty||!poll.up)&&!fccLimPending),__ATOMIC_RELEASE);"""
    text = replace(text, old_stop, new_stop)

    old_call = """            bool writeFresh=fresh&&(!icl.sdp_only||(ucsiCommittedExpiry&&now<ucsiCommittedExpiry&&
                ucsi.phase!=EldenUcsiFailed&&ucsi.events_ready&&!ucsi.active_connector));
            int bytes=elden_usb_icl_next(&icl,&poll.committed,&ucsi.committed,writeFresh,
                notify.registered&&!notify.quarantined,budget,request);"""
    new_call = """            uint32_t iclBudget=budget;
            if(bootMode==2&&bootstrap.phase==EldenPdBootDone&&bootstrap.restored&&
                !__atomic_load_n(&bootstrapStop,__ATOMIC_ACQUIRE)&&
                budget==500000&&!icl.suspend_requested&&
                ucsiCommittedExpiry&&now<ucsiCommittedExpiry&&ucsi.phase!=EldenUcsiFailed&&
                poll.committed.value[EldenChargeUsb2Online].raw==1&&
                poll.committed.value[EldenChargeWlsOnline].raw==1&&
                poll.committed.value[EldenChargeWlsVoltage].raw>=8000000&&
                poll.committed.value[EldenChargeWlsVoltage].raw<=10000000){
                EldenPdContract pdc={};const auto &pd2=ucsi.committed.port[1];
                if(!elden_pd_contract(pd2.source_pdos,pd2.pdo_count,pd2.rdo,&pdc)&&
                    (pdc.type==0||pdc.type==3)&&pdc.exact_voltage&&!pdc.capability_mismatch&&!pdc.give_back&&
                    pdc.requested_mv>=8000&&pdc.requested_mv<=10000&&pdc.requested_ma>=2000){
                    iclBudget=1500000;
                }
            }
            if(iclBudget!=pdHighIclSeen){
                pdHighIclSeen=iclBudget;
                report("\\nELDEN_PD_HIGH_ICL budget=%u phase=%u restored=%u usb2=%u wls-on=%u wls-uv=%u wls-ua=%u icl-get=%u\\n",
                    iclBudget,(unsigned)bootstrap.phase,(unsigned)bootstrap.restored,
                    poll.committed.value[EldenChargeUsb2Online].raw,
                    poll.committed.value[EldenChargeWlsOnline].raw,
                    poll.committed.value[EldenChargeWlsVoltage].raw,
                    poll.committed.value[EldenChargeWlsCurrent].raw,
                    poll.committed.value[EldenChargeUsbLimit].raw);
            }
            bool writeFresh=fresh&&(!icl.sdp_only||(ucsiCommittedExpiry&&now<ucsiCommittedExpiry&&
                ucsi.phase!=EldenUcsiFailed&&ucsi.events_ready&&!ucsi.active_connector));
            int bytes=elden_usb_icl_next(&icl,&poll.committed,&ucsi.committed,writeFresh,
                notify.registered&&!notify.quarantined,iclBudget,request);"""
    text = replace(text, old_call, new_call)
    old_log = """                    report("\\nELDEN_USB_ICL request=%u budget=%u previous-get=%u cycle=%u; SDP-guard=%u, verify firmware GET\\n",
                        icl.requested,budget,poll.committed.value[EldenChargeUsbLimit].raw,poll.committed.cycle,(unsigned)icl.sdp_only);"""
    new_log = """                    report("\\nELDEN_USB_ICL request=%u budget=%u previous-get=%u cycle=%u; SDP-guard=%u, verify firmware GET\\n",
                        icl.requested,iclBudget,poll.committed.value[EldenChargeUsbLimit].raw,poll.committed.cycle,(unsigned)icl.sdp_only);"""
    text = replace(text, old_log, new_log)

    old_poll_tx = """            if(poll.up && !poll.active && (!nextRefresh || now>=nextRefresh))elden_charge_poll_refresh(&poll);
            uint8_t request[24];int bytes=elden_charge_poll_next(&poll,request);
            if(bytes==24) {
                if(!cycleStart)cycleStart=now;
                if(sheng_adsp_send_epoch(channel,seen,request,sizeof(request))) elden_charge_poll_unsent(&poll);
                else {clock_interval_to_deadline(1000,kMillisecondScale,&deadline);elden_pmic_stats[0]=2;}
            }"""
    new_poll_tx = """            if(healthProbe.pending && healthDeadline && now>=healthDeadline) {
                int hrc=elden_health_probe_timeout(&healthProbe);
                healthDeadline=0;
                if(hrc==EldenHealthProbeDone && !healthLogged) {
                    healthLogged=1;
                    logHealthProbe(healthProbe);
                }
            }
            if(poll.up && !poll.pending && poll.committed.cycle>=5 && !healthProbe.done && !healthProbe.active) {
                elden_health_probe_start(&healthProbe);
            }
            if(poll.up && !poll.pending && healthProbe.active && !healthProbe.pending) {
                uint8_t hreq[24];int hbytes=elden_health_probe_next(&healthProbe,hreq);
                if(hbytes==24) {
                    if(sheng_adsp_send_epoch(channel,seen,hreq,sizeof(hreq))) elden_health_probe_unsent(&healthProbe);
                    else clock_interval_to_deadline(500,kMillisecondScale,&healthDeadline);
                }
            } else if(!healthProbe.active && !healthProbe.pending) {
                if(poll.up && !poll.active && (!nextRefresh || now>=nextRefresh))elden_charge_poll_refresh(&poll);
                uint8_t request[24];int bytes=elden_charge_poll_next(&poll,request);
                if(bytes==24) {
                    if(!cycleStart)cycleStart=now;
                    if(sheng_adsp_send_epoch(channel,seen,request,sizeof(request))) elden_charge_poll_unsent(&poll);
                    else {clock_interval_to_deadline(1000,kMillisecondScale,&deadline);elden_pmic_stats[0]=2;}
                }
            }"""
    text = replace(text, old_poll_tx, new_poll_tx)
    text = replace(
        text,
        "assert_wait_timeout((event_t)&linkEpoch,THREAD_UNINT,(poll.pending||",
        "assert_wait_timeout((event_t)&linkEpoch,THREAD_UNINT,(poll.pending||healthProbe.pending||healthProbe.active||",
    )
    return text.encode("utf-8")
