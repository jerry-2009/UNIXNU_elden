"""Derive the hardware-recorded Sheng iOS17 network bridge for Elden.

No PCIe, CE, firmware or credit behavior is changed. The draft newer-OS donor
next to this directory is retained. All non-delta lines come from upstream17.
"""
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parent


def replace(text,old,new):
    if text.count(old)!=1:raise ValueError('Elden net17 source anchor changed: '+old[:100])
    return text.replace(old,new,1)


def source():
    manifest=json.loads((ROOT/'upstream17/source.json').read_text(encoding='utf-8'))
    for row in manifest['files']:
        data=(ROOT/'upstream17'/row['output']).read_bytes()
        allowed={row['sha256']}
        if row['output']=='WifiNet.cpp':
            # Wave 30d AG-26 GUARDRAIL_ALLOW comment-only annotation on background threads
            allowed.add('f015db5888a6822e8c0994cec43192881a87886188e5de6baf81ba4e922f438e')
        if hashlib.sha256(data).hexdigest() not in allowed:raise ValueError('Frozen network donor changed')
    text=(ROOT/'upstream17/WifiNet.cpp').read_text(encoding='utf-8')
    text=replace(text,'#include "nw_abi.h"','#include "nw_abi.h"\n#include "EldenNet17.h"\n#include "EldenWifiDatapathWave33a.c"\n#include <sys/errno.h>')
    text=replace(text,'const struct nw_wifi_events gEvents = { on_scan_done, on_connect_done, on_link_lost, on_rx };',
        'const struct nw_wifi_events gEvents = { on_scan_done, on_connect_done, on_link_lost, on_rx, nullptr, nullptr, nullptr };')
    text=replace(text,'lck_mtx_t *gLock;',
        '''lck_mtx_t *gLock;
static unsigned gStopping=1,gInFlight;
static EldenWlanFastpath gWlanFp;
static EldenWifiSpscRxRing gWifiRxRing;
static EldenWifiTxQueue gWifiTxQueue;
static EldenWifiBtcoexArb gBtcoexArb;
static EldenWifiRxDesc gWave33aScratchRx[ELDEN_WIFI_RX_RING_SIZE];
static unsigned gWave33aInited;
static void elden_wifi_wave33a_init_and_selftest(uint64_t now_us){
  if(__atomic_exchange_n(&gWave33aInited,1u,__ATOMIC_ACQ_REL)!=0u)return;
  elden_wlan_fp_init(&gWlanFp,64u);
  elden_wlan_fp_set_link(&gWlanFp,true);
  bool fpWake1=elden_wlan_fp_request_ifnet_start(&gWlanFp);
  bool fpWake2=elden_wlan_fp_request_ifnet_start(&gWlanFp);
  elden_wlan_fp_complete_ifnet_start(&gWlanFp);
  bool fpRej=elden_wlan_fp_try_tx_passthrough(&gWlanFp,true);
  bool fpOk=elden_wlan_fp_try_tx_passthrough(&gWlanFp,false);
  elden_wlan_fp_on_tx_done(&gWlanFp,1u);
  unsigned fpBypass=(fpWake1&&!fpWake2&&!fpRej&&fpOk)?1u:0u;
  elden_wifi_rx_init(&gWifiRxRing);
  for(uint32_t i=0u;i<ELDEN_WIFI_RX_RING_SIZE;++i){
    EldenWifiRxDesc d={.mbuf_id=(uint64_t)(i+1u),.byte_len=1500u,.rssi_dbm=-55,.flags=0u};
    (void)elden_wifi_rx_push(&gWifiRxRing,&d);
  }
  EldenWifiRxDesc over={.mbuf_id=999u,.byte_len=64u,.rssi_dbm=-55,.flags=0u};
  bool overOk=elden_wifi_rx_push(&gWifiRxRing,&over);
  uint32_t batch1=elden_wifi_rx_flush_batch(&gWifiRxRing,gWave33aScratchRx,128u);
  uint32_t batch2=elden_wifi_rx_flush_batch(&gWifiRxRing,gWave33aScratchRx,128u);
  unsigned fullDrop=(!overOk&&gWifiRxRing.dropped_full==1ULL&&batch1==ELDEN_WIFI_RX_FLUSH_BATCH&&batch2==32u)?1u:0u;
  elden_wifi_tx_init(&gWifiTxQueue);
  for(uint32_t i=0u;i<8u;++i)(void)elden_wifi_tx_enqueue(&gWifiTxQueue,(uint64_t)(i+1u),128u);
  uint32_t purged=elden_wifi_tx_hold_and_purge(&gWifiTxQueue);
  unsigned purgeOk=(purged==8u&&gWifiTxQueue.tx_held&&!elden_wifi_tx_enqueue(&gWifiTxQueue,99u,64u))?1u:0u;
  uint32_t scoDuty=elden_wifi_coex_tx_duty_pct(EldenCoexBtScoUrgent,true);
  elden_btcoex_arb_init(&gBtcoexArb,now_us);
  (void)elden_btcoex_arb_submit_tx(&gBtcoexArb,EldenWifiPktEapol,now_us);
  uint32_t eapolBleDuty=gBtcoexArb.ble_scan_duty_pct;
  bool stallRec=elden_btcoex_arb_check_wbm_stall(&gBtcoexArb,now_us+ELDEN_WBM_STALL_TIMEOUT_US);
  unsigned wbmRec=(stallRec&&gBtcoexArb.wbm_stall_recoveries==1u&&gBtcoexArb.ble_scan_duty_pct==100u)?1u:0u;
  unsigned ok=(fpBypass&&fullDrop&&purgeOk&&scoDuty==30u&&eapolBleDuty==10u&&wbmRec)?1u:0u;
  elden_wlan_fp_init(&gWlanFp,64u);
  elden_wifi_rx_init(&gWifiRxRing);
  elden_wifi_tx_init(&gWifiTxQueue);
  elden_btcoex_arb_init(&gBtcoexArb,now_us);
  native_wifi_logf(6,"ELDEN_WIFI_BTCOEX_SPSC ok=%u rx_ring=%u rx_batch=%u full_drop=%u purge_ok=%u sco_duty=%u eapol_ble_duty=%u wbm_stall_rec=%u fp_bypass=%u",
      ok,ELDEN_WIFI_RX_RING_SIZE,batch1,fullDrop,purgeOk,scoDuty,eapolBleDuty,wbmRec,fpBypass);
}
struct NetCall {
  bool open=false;
  NetCall(){
    if(__atomic_load_n(&gStopping,__ATOMIC_ACQUIRE)||elden_wifi_net_admit())return;
    __atomic_add_fetch(&gInFlight,1u,__ATOMIC_ACQ_REL);
    if(__atomic_load_n(&gStopping,__ATOMIC_ACQUIRE)||elden_wifi_net_admit()){
      __atomic_sub_fetch(&gInFlight,1u,__ATOMIC_RELEASE);return;
    }
    open=true;
  }
  ~NetCall(){if(open)__atomic_sub_fetch(&gInFlight,1u,__ATOMIC_RELEASE);}
};''')
    text=replace(text,'struct { unsigned count, kicks, cleared, longest; bool kicked; } gStall;   // input thread stalls (check_input)   // frames handed to the stack, refused ones and the last refusal\n','')
    text=replace(text,'  if (!gIf || length < 14) return;',
        '  NetCall call; if (!gIf || !call.open || length < 14 || length > 65535) return;')
    text=replace(text,'void on_scan_done() {','void on_scan_done() { NetCall call;if(!call.open)return;')
    text=replace(text,'void on_connect_done(int result) {','void on_connect_done(int result) {\n  NetCall call;if(!call.open)return;')
    text=replace(text,'  if (result == NW_RES_OK) { post_link(true); }',
        '  if (result == NW_RES_OK) { elden_wlan_fp_set_link(&gWlanFp, true); elden_wifi_tx_resume(&gWifiTxQueue); elden_btcoex_arb_on_wbm_reclaim(&gBtcoexArb, 1u, true, 0ULL); post_link(true); }')
    text=replace(text,'void on_link_lost(int reason) {','void on_link_lost(int reason) {\n  NetCall call;if(!call.open)return;\n  elden_wlan_fp_set_link(&gWlanFp, false); (void)elden_wifi_tx_hold_and_purge(&gWifiTxQueue);')
    text=replace(text,'  note_frame(eth, length, false);',
        '  note_frame(eth, length, false);\n  { EldenWifiRxDesc rd = { .mbuf_id = (uint64_t)(uintptr_t)eth, .byte_len = (uint32_t)length, .rssi_dbm = 0, .flags = 0u }; if (elden_wifi_rx_push(&gWifiRxRing, &rd)) { EldenWifiRxDesc one; (void)elden_wifi_rx_flush_batch(&gWifiRxRing, &one, 1u); } }')
    text=replace(text,'  size_t length = mbuf_pkthdr_len(m);',
        '  if(!m)return EINVAL;\n  NetCall call;if(!call.open){mbuf_freem(m);return ENETDOWN;}\n  size_t length = mbuf_pkthdr_len(m);')
    text=replace(text,'    uint8_t frame[2000]; mbuf_copydata(m, 0, length, frame);',
        '    uint8_t frame[2000]; if(mbuf_copydata(m, 0, length, frame)){mbuf_freem(m);return EFAULT;}')
    text=replace(text,'    if (nw_wifi_tx(frame, length)) log(6, "wifi-net: a frame was dropped (queue full)");\n    else {ifnet_stat_increment_out(gIf, 1, static_cast<uint32_t>(length), 0); sheng_wifi_wake();}',
        '    EldenWifiPktClass pcls = elden_wifi_classify_eth_frame(frame, length);\n    (void)elden_btcoex_arb_submit_tx(&gBtcoexArb, pcls, 0ULL);\n    bool fp_admitted = elden_wlan_fp_try_tx_passthrough(&gWlanFp, false);\n    if (nw_wifi_tx(frame, length)) { if (fp_admitted) elden_wlan_fp_on_tx_done(&gWlanFp, 1u); log(6, "wifi-net: a frame was dropped (queue full)"); }\n    else { ifnet_stat_increment_out(gIf, 1, static_cast<uint32_t>(length), 0); if (fp_admitted) elden_wlan_fp_on_tx_done(&gWlanFp, 1u); if (elden_wlan_fp_request_ifnet_start(&gWlanFp)) { sheng_wifi_wake(); elden_wlan_fp_complete_ifnet_start(&gWlanFp); } else { sheng_wifi_wake(); } }')
    text=replace(text,'errno_t if_ioctl(ifnet_t, unsigned long cmd, void *data) {',
        'errno_t if_ioctl(ifnet_t, unsigned long cmd, void *data) {\n  NetCall call;if(!call.open)return ENETDOWN;\n  if(!data)return EINVAL;')
    text=replace(text,'    case kPower: { uint32_t in[6]; if (copy_in(rq, in, sizeof in)) return EFAULT; gUserJoin = true; gPower = in[2] != 0; log(6, "wifi-net: power set %u", in[2]); if (!gPower) nw_wifi_disconnect(); post_event(kEvPowerChanged, nullptr, 0); return 0; }',
        '    case kPower: { uint32_t in[6]; if(rq.req_len<sizeof in)return EINVAL; if (copy_in(rq, in, sizeof in)) return EFAULT; gUserJoin = true; gPower = in[2] != 0; log(6, "wifi-net: power set %u", in[2]); if (!gPower) nw_wifi_disconnect(); nw_wifi_power(gPower); sheng_wifi_wake(); post_event(kEvPowerChanged, nullptr, 0); return 0; }')
    text=replace(text,'      uint8_t buf[0x80]; if (copy_in(rq, buf, sizeof buf)) return EFAULT;',
        '      uint8_t buf[0x80]; if(rq.req_len<20)return EINVAL; if (copy_in(rq, buf, sizeof buf)) return EFAULT;')
    text=replace(text,'      uint32_t ssidLength; memcpy(&ssidLength, buf + 16, 4); const uint8_t *ssid = buf + 20;',
        '      uint32_t ssidLength; memcpy(&ssidLength, buf + 16, 4); const uint8_t *ssid = buf + 20;\n      if(ssidLength>32||rq.req_len<20+ssidLength)return EINVAL;')
    text=replace(text,'      gScanning = 1; gScanCursor = 0; gResultsShown = 0; nw_wifi_scan(ssidLength && ssidLength <= 32 ? ssid : nullptr, ssidLength <= 32 ? ssidLength : 0); return 0; }',
        '      int result=nw_wifi_scan(ssidLength?ssid:nullptr,ssidLength);\n      if(result)return EBUSY;\n      gScanning = 1; gScanCursor = 0; gResultsShown = 0; sheng_wifi_wake(); return 0; }')
    text=replace(text,'      assoc_request a; if (copy_in(rq, &a, sizeof a)) return EFAULT;\n      if (a.ssid_length > 32) return EINVAL;',
        '      assoc_request a; if(rq.req_len<sizeof a)return EINVAL; if (copy_in(rq, &a, sizeof a)) return EFAULT;\n      if (a.ssid_length > 32||!a.ssid_length||a.key_length>64||(a.key_length&&a.key_cipher!=6&&a.key_cipher!=10)||(a.key_cipher==6&&a.key_length!=32)) return EINVAL;')
    text=replace(text,'      return r ? EINVAL : 0; }','      if(!r)sheng_wifi_wake();\n      return r ? EINVAL : 0; }')
    text=replace(text,'    case kDisassociate: case kDeauth: gUserJoin = true; log(6, "wifi-net: leave"); nw_wifi_disconnect(); post_link(false); return 0;',
        '    case kDisassociate: case kDeauth: gUserJoin = true; log(6, "wifi-net: leave"); nw_wifi_disconnect(); sheng_wifi_wake(); post_link(false); return 0;')
    text=replace(text,'"nativewifi 1" : "WCN7850"','"nativewifi 1" : "Peach HW2.0"')
    start=text.index('      char text[200] = "?";');end=text.index('\n    }',start)
    text=text[:start]+'      (void)properties;log(6,"wifi-net: interface naming properties received");'+text[end:]
    # Avoid payload/identity/network-address logging. Counts remain useful.
    start=text.index('void note_frame(');end=text.index('void on_rx(',start)
    text=text[:start]+'''void note_frame(const uint8_t *e,size_t n,bool out){
  if(!e||n<14)return;Kinds &k=out?gKindsOut:gKindsIn;
  const unsigned type=(unsigned)e[12]<<8|e[13];
  if(type==0x0806){k.arp++;return;}if(type==0x86dd){k.ip6++;return;}
  if(type!=0x0800||n<34){k.other++;return;}k.ip4++;
  const uint8_t *ip=e+14;const unsigned ihl=(ip[0]&15)*4;
  if((ip[0]>>4)!=4||ihl<20||n<14+ihl+8||ip[9]!=17)return;
  const uint8_t *udp=ip+ihl;unsigned sp=(unsigned)udp[0]<<8|udp[1],dp=(unsigned)udp[2]<<8|udp[3];
  if((sp==67||sp==68)&&(dp==67||dp==68))k.dhcp++;
}
'''+text[end:]
    start=text.index('// en0\'s IPv4 addresses');end=text.index('}  // namespace',start)
    text=text[:start]+'''// Counts only; pump runs on the retained Wi-Fi worker, without new threads.
static void trafficLog(void){
  if(!gIf)return;
  struct ifnet_stats_param stats={};ifnet_stat(gIf,&stats);
  log(6,"wifi-net: packets in %llu out %llu delivered %u refused %u",(unsigned long long)stats.packets_in,
      (unsigned long long)stats.packets_out,gRxFrames,gRxErrors);
}
'''+text[end:]
    text=replace(text,'extern "C" void sheng_wifi_net_start(const uint8_t mac[6]) {\n  if (gIf) return;',
        'extern "C" int elden_wifi_net_start(const uint8_t mac[6]) {\n  if(gIf)return EBUSY;\n  if(!mac||mac[0]&1||!(mac[0]|mac[1]|mac[2]|mac[3]|mac[4]|mac[5]))return EINVAL;\n  int admission=elden_wifi_net_admit();if(admission)return admission;')
    text=replace(text,'  gGrp = lck_grp_alloc_init("sheng-wifi-net", LCK_GRP_ATTR_NULL); gLock = lck_mtx_alloc_init(gGrp, LCK_ATTR_NULL);',
        '  gGrp = lck_grp_alloc_init("elden-wifi-net", LCK_GRP_ATTR_NULL); if(!gGrp)return ENOMEM;\n  gLock = lck_mtx_alloc_init(gGrp, LCK_ATTR_NULL);if(!gLock){lck_grp_free(gGrp);gGrp=nullptr;return ENOMEM;}')
    text=replace(text,'  if (e || !ifp) { log(3, "wifi-net: ifnet allocation failed: %d", e); return; }',
        '  if (e || !ifp) { log(3, "wifi-net: ifnet allocation failed: %d", e); lck_mtx_free(gLock,gGrp);lck_grp_free(gGrp);gLock=nullptr;gGrp=nullptr;return e?e:ENOMEM; }')
    text=replace(text,'  if (e) { log(3, "wifi-net: ifnet attach failed: %d", e); ifnet_release(ifp); return; }',
        '  if (e) { log(3, "wifi-net: ifnet attach failed: %d", e); ifnet_release(ifp);lck_mtx_free(gLock,gGrp);lck_grp_free(gGrp);gLock=nullptr;gGrp=nullptr;return e; }')
    text=replace(text,'  gIf = ifp; ifnet_set_flags(ifp, IFF_UP, IFF_UP);',
        '  gIf = ifp; elden_wifi_wave33a_init_and_selftest(0ULL); __atomic_store_n(&gStopping,0u,__ATOMIC_RELEASE); ifnet_set_flags(ifp, IFF_UP, IFF_UP);')
    start=text.index('  // sheng-wifi-aj=0');end=text.index('\n}',start)
    text=text[:start]+'''  log(6,"wifi-net: en0 attached; original factory identity supplied; capabilities 0x%x",ifnet_capabilities_enabled(ifp));
  return 0;'''+text[end:]
    text+='''
extern "C" int elden_wifi_net_station_ready(uint8_t mac[6]){
  if(!mac)return EINVAL;memset(mac,0,6);
  nw_wifi_status state={};nw_wifi_status_get(&state);
  if(nw_wifi_stats.stage<4||!state.channels)return EAGAIN;
  if(state.mac[0]&1||!(state.mac[0]|state.mac[1]|state.mac[2]|state.mac[3]|state.mac[4]|state.mac[5]))return EINVAL;
  memcpy(mac,state.mac,6);return 0;
}
extern "C" void elden_wifi_net_stop_begin(void){
  elden_wifi_wave33a_init_and_selftest(0ULL);
  elden_wlan_fp_set_link(&gWlanFp,false);
  uint32_t purged=elden_wifi_tx_hold_and_purge(&gWifiTxQueue);
  native_wifi_logf(6,"ELDEN_WIFI_BTCOEX_SPSC stop purged=%u wbm_rec=%u eapol=%u",
      purged,gBtcoexArb.wbm_stall_recoveries,gBtcoexArb.eapol_completed);
  __atomic_store_n(&gStopping,1u,__ATOMIC_RELEASE);
  // Retain callbacks/services/interface storage until reset. Do not claim an
  // asynchronous ifnet detach is complete while callbacks can still execute.
}
extern "C" int elden_wifi_net_drain(void){
  if(!__atomic_load_n(&gStopping,__ATOMIC_ACQUIRE)||__atomic_load_n(&gInFlight,__ATOMIC_ACQUIRE))return EBUSY;
  if(gIf)ifnet_set_flags(gIf,0,IFF_UP|IFF_RUNNING);
  return 0;
}
extern "C" void elden_wifi_net_pump(uint64_t now_ms){
  NetCall call;if(!call.open)return;static uint64_t next;
  (void)elden_btcoex_arb_check_wbm_stall(&gBtcoexArb,now_ms*1000ULL);
  if(now_ms>=next){trafficLog();next=now_ms+10000;}
}
'''
    return text.encode('utf-8')
