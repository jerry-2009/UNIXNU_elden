"""Derive the fixed OEM EAPOL critical-queue fields over the ready object."""

import hashlib

from ProfileReadySource import derive


READY_SOURCE_SHA = '66585bb02c6a5428a23efbc1ab7de8b29482ebb202d99f500ad8ca741f81c592'
DP_SOURCE_SHA = 'e34fd826570c827b3c20790a895296a963066450790196df55b8d2d4a3afa5ef'


# r86: the r55-era ScanHttDrain residue accidentally discards the intended
# 8-byte HTT version request and always sends the 4-byte form.  Commit
# 04d275f explicitly selected 8-byte HTT + OEM v1 TCL metadata after the
# 4-byte form stalled CE.  The build imports this module before ScanHttDrain,
# so installing the corrected derivation here keeps the change inside this
# patcher while preserving the 56-byte Peach SRNG setup.
def _install_htt8_negotiation_fix():
    try:
        import ScanHttDrain as drain
    except ImportError:
        return

    def oem_srng_header_htt8(data, *, oem_htt_v1=False):
        if sha(data) != drain.HTT_SHA:
            raise ValueError('OEM SRNG setup requires the pinned HTT header')
        old = b'  const uint32_t bytes = kHttSrngSetupWords * 4;'
        new = b'''  // TB322FC htt_srng_setup sends 56 bytes. Its final word contains
  // IPA drop thresholds, which are unused on this polling path.
  const uint32_t bytes = (kHttSrngSetupWords + 1) * 4;'''
        if data.count(old) != 1:
            raise ValueError('SRNG setup encoder differs')
        return data.replace(old, new, 1)

    drain.oem_srng_header = oem_srng_header_htt8


_install_htt8_negotiation_fix()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def replace_once(text, old, new, label):
    if text.count(old) != 1:
        raise ValueError('OEM EAPOL critical anchor differs: ' + label)
    return text.replace(old, new, 1)


def station(data, *, oem_target_pdev=False, oem_tcl_v1=False):
    if sha(data) != READY_SOURCE_SHA:
        raise ValueError('OEM EAPOL critical patch requires the qualified ready object')
    send = '        const bool sent=dpSend(dp,{owner_io.owner,owner_io.read,owner_io.write},f->bytes,f->length);'
    critical_arg = 'f->eapol'
    replacement = f'''        // The successful station donor uses voice TID 7 on WMM peers.
        // OEM critical-flow routing remains a separate TCL decision.
        const uint32_t normal_tid=dp.tid;
        if(false&&f->eapol&&sta.phy.qos)dp.tid=7;
        const bool sent=dpSend(dp,{{owner_io.owner,owner_io.read,owner_io.write}},f->bytes,f->length,{critical_arg});
        dp.tid=normal_tid;
        if(sent)(void)owner_io.read(owner_io.owner,dp.tcl.r2);
        if(sent&&!f->eapol&&f->length>=14){{
            static unsigned en0_tx_log,en0_tx_arp,en0_tx_v6;
            const uint32_t et=(((uint32_t)f->bytes[12])<<8)|f->bytes[13];
            const bool log_it=(et==0x0800u&&en0_tx_log<32)||(et==0x0806u&&en0_tx_arp<4)||(et==0x86ddu&&en0_tx_v6<2);
            if(log_it){{
                if(et==0x0806u)++en0_tx_arp;
                else if(et==0x86ddu)++en0_tx_v6;
                ++en0_tx_log;
                uint32_t pr=0,sp=0,dp_p=0,sip=0,dip=0,aux=0;
                if(et==0x0800u&&f->length>=34){{
                    const uint32_t ihl=((uint32_t)(f->bytes[14]&0x0fu))*4u;
                    const uint32_t l4=14u+(ihl>=20u?ihl:20u);
                    pr=f->bytes[23];
                    sip=(((uint32_t)f->bytes[26])<<24)|(((uint32_t)f->bytes[27])<<16)|(((uint32_t)f->bytes[28])<<8)|f->bytes[29];
                    dip=(((uint32_t)f->bytes[30])<<24)|(((uint32_t)f->bytes[31])<<16)|(((uint32_t)f->bytes[32])<<8)|f->bytes[33];
                    if((pr==17u||pr==6u)&&f->length>=l4+4u){{
                        sp=(((uint32_t)f->bytes[l4])<<8)|f->bytes[l4+1u];
                        dp_p=(((uint32_t)f->bytes[l4+2u])<<8)|f->bytes[l4+3u];
                        if(pr==17u&&(sp==68u||dp_p==67u)&&f->length>=l4+9u)aux=f->bytes[l4+8u];
                        else if(pr==6u&&f->length>=l4+14u)aux=f->bytes[l4+13u];
                    }}else if(pr==1u&&f->length>=l4+2u){{
                        sp=f->bytes[l4];dp_p=f->bytes[l4+1u];
                    }}
                }}else if(et==0x0806u&&f->length>=42){{
                    pr=(((uint32_t)f->bytes[20])<<8)|f->bytes[21];
                    sip=(((uint32_t)f->bytes[28])<<24)|(((uint32_t)f->bytes[29])<<16)|(((uint32_t)f->bytes[30])<<8)|f->bytes[31];
                    dip=(((uint32_t)f->bytes[38])<<24)|(((uint32_t)f->bytes[39])<<16)|(((uint32_t)f->bytes[40])<<8)|f->bytes[41];
                }}
                const uint32_t v[]={{en0_tx_log,et,f->length,pr,sp,dp_p,sip,dip,aux}};
                diag_line("EN0_TX n/et/len/proto/sp/dp/srcIp/dstIp/aux",v,9);
            }}
        }}'''
    edits = [(send, replacement)]
    if oem_target_pdev or oem_tcl_v1:
        dp_state = 'static Dp dp;'
        begin = '        sta.note=sta_notice;sta.report=station_report;sta.ctx=owner_io.owner;staBegin(sta,o,environment,now);'
        response = '            uint32_t facts[9];for(unsigned i=0;i<9;i++)facts[i]=wmiGet(reply,i);'
        tx_setup = '''    if(current&&sta.vdevUp&&!dp.txReady){
        dpTxSetupPeer(dp,{owner_io.owner,owner_io.read,owner_io.write},link.options.vdevId,kDpPdevSingle,httPeerMapOf(htt,link.options.vdevId,sta.bssid));
    }'''
        if oem_tcl_v1:
            tx_replace = '''    if(current&&sta.vdevUp&&!dp.txReady&&tx_target_pdev){
        const HttPeerMap *pm=httPeerMapOf(htt,link.options.vdevId,sta.bssid);
        {const uint32_t pv[]={0u,pm?pm->type:0,pm?pm->peerId:0,pm?pm->hwPeerId:0,pm?pm->astHash:0,pm?(uint32_t)pm->hasSearch:0};diag_line("TX_LMAC_PM lmac/type/pid/hwpid/hash/has",pv,6);}
        if(!dp.programmed)dpProgram(dp,{owner_io.owner,owner_io.read,owner_io.write});
        dpTxSetupPeer(dp,{owner_io.owner,owner_io.read,owner_io.write},link.options.vdevId,tx_target_pdev-1u,pm);
    }'''
        else:
            tx_replace = '''    if(current&&sta.vdevUp&&!dp.txReady&&tx_target_pdev){
        dpTxSetupPeer(dp,{owner_io.owner,owner_io.read,owner_io.write},link.options.vdevId,tx_target_pdev,httPeerMapOf(htt,link.options.vdevId,sta.bssid));
    }'''
        edits.extend([
            (dp_state, dp_state + '\nstatic uint32_t tx_target_pdev;'),
            (begin, '        tx_target_pdev=0;o.phy=kPhyLegacy;\n' + begin),
            (response, response + '''
            if(station_began&&sta.step==kStaVdevStart&&sta.vdevStartSent&&facts[1]==0&&facts[2]==0)
                tx_target_pdev=(facts[3]==kWmiVdevStartOk)?(facts[6]+1u):0;'''),
            (tx_setup, tx_replace),
        ])
        diag_anchor = '    diag_line("TX_DESC metadata-only words2..7",desc,6);'
        diag_extra = diag_anchor + '''
    const uint32_t wbm_sum[]={
        dp.st.lastTxSource,dp.st.lastTxReason,dp.st.txNotAcked,dp.st.txBadCookie,
        dp.st.rxEntries,dp.st.excEntries
    };
    diag_line("WBM_SUM src/rsn/nAck/badC/rx/exc",wbm_sum,6);
    if(dp.st.txFrames&&!dp.st.txCompletions){
        const uint32_t bhi=owner_io.read(owner_io.owner,0x28u);
        const uint32_t cepwr_tx[]={
            owner_io.read(owner_io.owner,0x1e04040u),owner_io.read(owner_io.owner,0x3004u),
            owner_io.read(owner_io.owner,0x3278u),
            bhi<0x10000u?owner_io.read(owner_io.owner,bhi+0x28u):0xffffffffu,
            bhi<0x10000u?owner_io.read(owner_io.owner,bhi+0x30u):0xffffffffu,link.events
        };
        diag_line("CEPWR_TX scratch/wake/win/ee/err/ev",cepwr_tx,6);}'''
        edits.append((diag_anchor, diag_extra))
        wake_anchor = 'follow(now);key_turn(now);transmit();tx_diagnostic(now);port_replies();publish_snapshot();protocol_status(out);'
        wake_extra = wake_anchor + '''
    {static bool pre_stats_sent;
     if(dp.txReady&&!pre_stats_sent){
       uint8_t sb[64];WmiWriter ww;wmiBegin(ww,sb,sizeof(sb),kWmiCmdRequestStats);
       uint8_t *sc=wmiStruct(ww,kWmiTagRequestStatsCmd,5);
       if(sc){wmiPut(sc,0,kWmiStatsPdev);wmiPut(sc,1,0);wmiPut(sc,4,kWmiPdevIdSoc);}
       const uint32_t sl=wmiEnd(ww);
       if(sl&&linkSendWmi(link,sb,sl)==1)pre_stats_sent=true;}}'''
        edits.append((wake_anchor, wake_extra))
    edits.append((
        'static uint64_t control_session,profile_revision,join_revision;',
        'static uint64_t control_session,profile_revision,join_revision;\nstatic uint64_t rx_now,tx_ready_ms;'
    ))
    edits.append((
        'static EldenPortableIo owner_io;',
        'static EldenPortableIo owner_io;\n'
        'static void (*raw_io_write)(void *,uint32_t,uint32_t);\n'
        'static void barrier_io_write(void *ctx,uint32_t address,uint32_t value){\n'
        '#if defined(__aarch64__)\n'
        '    __asm__ volatile("dmb oshst" ::: "memory");\n'
        '#else\n'
        '    __atomic_thread_fence(__ATOMIC_RELEASE);\n'
        '#endif\n'
        '    raw_io_write(ctx,address,value);\n'
        '}'
    ))
    edits.append((
        'prepared=1;owner_io=*io;arenaInit(arena,(uint8_t *)cpu,bus,bytes);',
        'prepared=1;owner_io=*io;raw_io_write=owner_io.write;owner_io.write=barrier_io_write;arenaInit(arena,(uint8_t *)cpu,bus,bytes);'
    ))
    edits.append((
        'httFill(htt);const ChipIo chip{io->owner,io->read,io->write};',
        'httFill(htt);const ChipIo chip{owner_io.owner,owner_io.read,owner_io.write};'
    ))
    edits.append((
        '    linkRun(link,now);\n    if(link.step==kLinkHandOff){',
        '    linkRun(link,now);\n'
        '    {static unsigned scan_ce_diag;if(!scan_ce_diag&&(link.step==612||link.error==-4)){\n'
        '      scan_ce_diag=1;\n'
        '      const ChipIo cio{owner_io.owner,owner_io.read,owner_io.write};\n'
        '      const int cp0=ceIndexOf(0),cp1=ceIndexOf(1),cp2=ceIndexOf(2),cp3=ceIndexOf(3),cp4=ceIndexOf(4);\n'
        '      const CePipe *p0=cp0>=0?&ce.pipes[cp0]:nullptr,*p1=cp1>=0?&ce.pipes[cp1]:nullptr;\n'
        '      const CePipe *p2=cp2>=0?&ce.pipes[cp2]:nullptr,*p3=cp3>=0?&ce.pipes[cp3]:nullptr,*p4=cp4>=0?&ce.pipes[cp4]:nullptr;\n'
        '      const uint32_t cw[]={cio.read(cio.ctx,0x3278),\n'
        '        p0?cio.read(cio.ctx,p0->src.r2):0,p0?cio.read(cio.ctx,p0->src.r2+4):0,\n'
        '        p3?cio.read(cio.ctx,p3->src.r2):0,p3?cio.read(cio.ctx,p3->src.r2+4):0,\n'
        '        p4?cio.read(cio.ctx,p4->src.r2):0,p4?cio.read(cio.ctx,p4->src.r2+4):0,\n'
        '        p1?cio.read(cio.ctx,p1->dst.r2):0,p1?cio.read(cio.ctx,p1->dst.r2+4):0,\n'
        '        p2?cio.read(cio.ctx,p2->dst.r2):0,p2?cio.read(cio.ctx,p2->dst.r2+4):0,\n'
        '        p2?cio.read(cio.ctx,p2->status.r2):0,p2?cio.read(cio.ctx,p2->status.r2+4):0};\n'
        '      diag_line("CEWIN_SCAN win/c0hp/c0tp/c3hp/c3tp/c4hp/c4tp/d1hp/d1tp/d2hp/d2tp/s2hp/s2tp",cw,13);\n'
        '      const uint32_t cpw[]={cio.read(cio.ctx,0x1e04040),cio.read(cio.ctx,0x3008),cio.read(cio.ctx,0x38),cio.read(cio.ctx,0x48),cio.read(cio.ctx,0x3004),link.events};\n'
        '      diag_line("CEPWR_SCAN scratch/reset/mhictrl/mhistat/wake/ev",cpw,6);\n'
        '    }}\n'
        '    if(link.step==kLinkHandOff){'
    ))
    edits.append((
        '    dpPoll(dp,{owner_io.owner,owner_io.read,owner_io.write},receive);',
        '    rx_now=now;if(dp.txReady&&sta.vdevUp){if(!tx_ready_ms)tx_ready_ms=now;}else tx_ready_ms=0;{static unsigned short txAge[80];for(unsigned bi=0;bi<kDpTxBuffers&&bi<80;++bi){if(dp.tx[bi].busy){if(++txAge[bi]>120){dp.tx[bi].busy=false;txAge[bi]=0;}}else txAge[bi]=0;}dpPoll(dp,{owner_io.owner,owner_io.read,owner_io.write},receive);}'
    ))
    rx_old="""        uint8_t message[PIANO_WIFI_8021X_MSG_MAX];
        const uint32_t n=netBuildEapolRx(message,sizeof(message),++message_sequence,generation,frame+6,frame+14,bytes-14);
        const auto kind=netEapolKind(frame+14,bytes-14);
        uint32_t facts[]={kind.message,bytes-14,(uint32_t)dp.txReady,(uint32_t)sta.vdevUp};diag_line("EAPOL_RX message/bytes/TXready/up",facts,4);
        if(n)(void)send_message(session,message,n);"""
    rx_new="""        static uint64_t last_m1_ms;static bool m3_seen;
        if(!sta.vdevUp){last_m1_ms=0;m3_seen=false;}
        uint32_t eapol_bytes=bytes-14;
        const uint32_t eapol_len=4u+(((uint32_t)frame[16]<<8)|frame[17]);
        if(eapol_len>=4&&eapol_len<eapol_bytes)eapol_bytes=eapol_len;
        const uint32_t info=bytes>=21?(((uint32_t)frame[19]<<8)|frame[20]):0;
        const bool is_m1=(info&0x0088u)==0x0088u&&!(info&0x0100u);
        const bool is_m3=(info&0x01c8u)==0x01c8u;
        if(is_m1){
            const bool settle=!tx_ready_ms||(rx_now-tx_ready_ms<350);
            const uint64_t m1_guard=dp.st.txCompletions?4000ull:900ull;
            const bool skip=!dp.txReady||!sta.vdevUp||m3_seen||settle||(last_m1_ms&&rx_now-last_m1_ms<m1_guard);
            if(skip){const uint32_t sv[]={(uint32_t)dp.txReady,(uint32_t)sta.vdevUp,(uint32_t)m3_seen,(uint32_t)(last_m1_ms?rx_now-last_m1_ms:(tx_ready_ms?rx_now-tx_ready_ms:0))};diag_line("EAPOL_M1_SKIP ready/up/m3/dt",sv,4);return;}
            last_m1_ms=rx_now;
        }
        if(is_m3)m3_seen=true;
        uint8_t message[PIANO_WIFI_8021X_MSG_MAX];
        const uint32_t n=netBuildEapolRx(message,sizeof(message),++message_sequence,generation,frame+6,frame+14,eapol_bytes);
        const auto kind=netEapolKind(frame+14,eapol_bytes);
        uint32_t facts[]={kind.message,eapol_bytes,(uint32_t)dp.txReady,(uint32_t)sta.vdevUp};diag_line("EAPOL_RX message/bytes/TXready/up",facts,4);
        if(n)(void)send_message(session,message,n);"""
    edits.append((rx_old,rx_new))
    edits.append((
        '}else if(live&&sta.authorized&&callbacks.rx){callbacks.rx(frame,bytes);}',
        '}else if(live&&sta.authorized&&callbacks.rx){\n'
        '        static unsigned en0_rx_log,en0_rx_arp,en0_rx_v6;\n'
        '        if(bytes>=14){\n'
        '            const uint32_t et=(((uint32_t)frame[12])<<8)|frame[13];\n'
        '            const bool log_it=(et==0x0800u&&en0_rx_log<32)||(et==0x0806u&&en0_rx_arp<4)||(et==0x86ddu&&en0_rx_v6<2);\n'
        '            if(log_it){\n'
        '                if(et==0x0806u)++en0_rx_arp;\n'
        '                else if(et==0x86ddu)++en0_rx_v6;\n'
        '                ++en0_rx_log;\n'
        '                uint32_t pr=0,sp=0,dp_p=0,sip=0,dip=0,aux=0;\n'
        '                if(et==0x0800u&&bytes>=34){\n'
        '                    const uint32_t ihl=((uint32_t)(frame[14]&0x0fu))*4u;\n'
        '                    const uint32_t l4=14u+(ihl>=20u?ihl:20u);\n'
        '                    pr=frame[23];\n'
        '                    sip=(((uint32_t)frame[26])<<24)|(((uint32_t)frame[27])<<16)|(((uint32_t)frame[28])<<8)|frame[29];\n'
        '                    dip=(((uint32_t)frame[30])<<24)|(((uint32_t)frame[31])<<16)|(((uint32_t)frame[32])<<8)|frame[33];\n'
        '                    if((pr==17u||pr==6u)&&bytes>=l4+4u){\n'
        '                        sp=(((uint32_t)frame[l4])<<8)|frame[l4+1u];\n'
        '                        dp_p=(((uint32_t)frame[l4+2u])<<8)|frame[l4+3u];\n'
        '                        if(pr==17u&&(sp==67u||dp_p==68u)&&bytes>=l4+28u){\n'
        '                            const uint32_t op=frame[l4+8u];\n'
        '                            const uint32_t yi=(((uint32_t)frame[l4+24u])<<24)|(((uint32_t)frame[l4+25u])<<16)|(((uint32_t)frame[l4+26u])<<8)|frame[l4+27u];\n'
        '                            if(yi)dip=yi;\n'
        '                            aux=(op<<8)|(yi?1u:0u);\n'
        '                        }else if(pr==6u&&bytes>=l4+14u){\n'
        '                            aux=frame[l4+13u];\n'
        '                        }\n'
        '                    }else if(pr==1u&&bytes>=l4+2u){\n'
        '                        sp=frame[l4];dp_p=frame[l4+1u];\n'
        '                    }\n'
        '                }else if(et==0x0806u&&bytes>=42){\n'
        '                    pr=(((uint32_t)frame[20])<<8)|frame[21];\n'
        '                    sip=(((uint32_t)frame[28])<<24)|(((uint32_t)frame[29])<<16)|(((uint32_t)frame[30])<<8)|frame[31];\n'
        '                    dip=(((uint32_t)frame[38])<<24)|(((uint32_t)frame[39])<<16)|(((uint32_t)frame[40])<<8)|frame[41];\n'
        '                }\n'
        '                const uint32_t v[]={en0_rx_log,et,bytes,pr,sp,dp_p,sip,dip,aux};\n'
        '                diag_line("EN0_RX n/et/len/proto/sp/dp/srcIp/dstIp/aux",v,9);\n'
        '            }\n'
        '        }\n'
        '        callbacks.rx(frame,bytes);}'
    ))
    return derive(data, READY_SOURCE_SHA, edits)


def dp_header(data, *, single_pdev_bank=False, oem_index_bank=False):
    if sha(data) != DP_SOURCE_SHA:
        raise ValueError('OEM EAPOL critical patch requires the fixed donor Dp header')
    text = data.decode()
    if oem_index_bank and not single_pdev_bank:
        raise ValueError('OEM index bank requires the single-PDEV station')
    if single_pdev_bank:
        # The installed TB322FC module clears vdev_id_check_en on attach.
        # Keep the existing station search mode and the descriptor's VDEV ID.
        bank = 'kDpBankStation & ~kDpBankVdevCheck'
        if oem_index_bank:
            # r92: restore exact OEM STA index bank 0x00000204u alongside HTT V2
            # fw_metadata (0x0001 instead of V1 0x0401 which decoded as vdev=128)
            # and pre-WMI dpProgram() timing.
            bank = '0x00000204u'
        text = replace_once(
            text,
            '  write(dp, io, kDpTclBankConfig + 4 * dp.bank, kDpBankStation);',
            f'  write(dp, io, kDpTclBankConfig + 4 * dp.bank, {bank});',
            'single-PDEV station bank',
        )
    text = replace_once(
        text,
        'inline bool dpSend(Dp &dp, const ChipIo &io, const uint8_t *frame, uint32_t length)\n{\n  using namespace dpdetail;',
        'inline bool dpSend(Dp &dp, const ChipIo &io, const uint8_t *frame, uint32_t length, bool critical = false)\n'
        '{\n  using namespace dpdetail;\n',
        'TX encoder and critical descriptor fields',
    )
    text = replace_once(
        text,
        '  put32(e + 8, (dp.bank & 0x3fu) << kDpTclBankShift);                          // a buffer, bank 0',
        '  put32(e + 8, (dp.bank & 0x3fu) << kDpTclBankShift); // r93: clear tx_notify_frame=3 to avoid FW WBM2SW1 bypass',
        'TX notify field',
    )
    text = replace_once(
        text,
        '  put32(e + 4, uint32_t((b.bus >> 32) & 0xffu) | kDpRbmSw0 << 8 | (uint32_t(buffer) & 0xfffffu) << 12);',
        '  put32(e + 4, uint32_t((b.bus >> 32) & 0xffu) | kDpRbmSw0 << 8 | (uint32_t(buffer + 1u) & 0xfffffu) << 12);',
        'r89: nonzero 1-based sw_buffer_cookie',
    )
    text = replace_once(
        text,
        '  put32(e + 20, kDpTclTidOverwrite | (dp.tid & 0xfu) << kDpTclTidShift | (dp.vdevId & 0xffu) << kDpTclVdevShift);',
        '  put32(e + 20, kDpTclTidOverwrite |\n'
        '                    (dp.tid & 0xfu) << kDpTclTidShift |\n'
        '                    ((dp.pdevId & 0x3u) << 9) | (dp.vdevId & 0xffu) << kDpTclVdevShift);',
        'critical queue fields',
    )
    text = replace_once(
        text,
        '  for (uint32_t i = 0; i < length; ++i) b.va[i] = frame[i];',
        '  (void)critical;\n'
        '  for (uint32_t i = 0; i < length; ++i) b.va[i] = frame[i];',
        'r88: Ethernet frame at b.va[0] (pkt_offset=0)',
    )
    text = replace_once(
        text,
        '  put32(e + 16, length & 0xffffu);                                              // no offset, not to the firmware',
        '  put32(e + 16, length & 0xffffu); // r98: clean logs + silent post-TX flush + full L3 telemetry',
        'r88: pktOff=0 in w4',
    )
    text = replace_once(
        text,
        'constexpr uint32_t kDpTclEntries = 64, kDpTxCompEntries = 64',
        'constexpr uint32_t kDpTclEntries = 512, kDpTxCompEntries = 1024',
        'Peach upstream TX ring sizes',
    )
    text = replace_once(
        text,
        '  CeRing tcl, txComp, reo, reoExc, rel3, idle;',
        '  CeRing tcl, txComp, tcl1, txComp1, tcl2, txComp2, reo, reoExc, rel3, idle;',
        'Peach three TX ring pairs',
    )
    text = replace_once(
        text,
        '  uint8_t *pointers = arenaAlloc(arena, 4 * 8, &pointersBus);',
        '  uint8_t *pointers = arenaAlloc(arena, 4 * 16, &pointersBus);',
        'Peach TX shadow pointers',
    )
    text = replace_once(
        text,
        '''  uint32_t index = 0;
  if (!plan(dp.tcl, arena, kDpTclEntries, kDpTclEntryWords, kDpTcl1R0, kDpTcl1R2, 0, pointers, pointersBus, index) ||
      !plan(dp.txComp, arena, kDpTxCompEntries, kDpWbmEntryWords, kDpWbm2Sw0R0, kDpWbm2Sw0R2, kDpRingIdWbm2Sw0, pointers,
            pointersBus, index) ||
      !plan(dp.reo, arena, kDpReoEntries, kDpReoEntryWords, kDpReo2Sw1R0, kDpReo2Sw1R2, kDpRingIdReo2Sw1, pointers, pointersBus,
            index) ||
      !plan(dp.reoExc, arena, kDpReoExcEntries, kDpReoEntryWords, kDpReo2Sw0R0, kDpReo2Sw0R2, kDpRingIdReo2Sw0, pointers,
            pointersBus, index) ||
      !plan(dp.rel3, arena, kDpRelEntries, kDpWbmEntryWords, kDpWbm2Sw0R0 + 3 * kDpWbm2SwR0Stride,
            kDpWbm2Sw0R2 + 3 * kDpWbm2SwR2Stride, kDpRingIdWbm2Sw0 + 3, pointers, pointersBus, index) ||
      !plan(dp.idle, arena, kDpIdleEntries, kDpIdleEntryWords, kDpIdleLinkR0, kDpIdleLinkR2, 0, pointers, pointersBus, index))
    return false;
''',
        '''  uint32_t index = 0;
  if (!plan(dp.tcl, arena, kDpTclEntries, kDpTclEntryWords, kDpTcl1R0, kDpTcl1R2, 0, pointers, pointersBus, index) ||
      !plan(dp.txComp, arena, kDpTxCompEntries, kDpWbmEntryWords, kDpWbm2Sw0R0, kDpWbm2Sw0R2, kDpRingIdWbm2Sw0, pointers,
            pointersBus, index) ||
      !plan(dp.tcl1, arena, kDpTclEntries, kDpTclEntryWords, kDpTcl1R0 + 0x78, kDpTcl1R2 + 8, 0, pointers, pointersBus, index) ||
      !plan(dp.txComp1, arena, kDpTxCompEntries, kDpWbmEntryWords, kDpWbm2Sw0R0 + 4 * kDpWbm2SwR0Stride,
            kDpWbm2Sw0R2 + 4 * kDpWbm2SwR2Stride, kDpRingIdWbm2Sw0 + 4, pointers, pointersBus, index) ||
      !plan(dp.tcl2, arena, kDpTclEntries, kDpTclEntryWords, kDpTcl1R0 + 2 * 0x78, kDpTcl1R2 + 2 * 8, 0, pointers, pointersBus,
            index) ||
      !plan(dp.txComp2, arena, kDpTxCompEntries, kDpWbmEntryWords, kDpWbm2Sw0R0 + 2 * kDpWbm2SwR0Stride,
            kDpWbm2Sw0R2 + 2 * kDpWbm2SwR2Stride, kDpRingIdWbm2Sw0 + 2, pointers, pointersBus, index) ||
      !plan(dp.reo, arena, kDpReoEntries, kDpReoEntryWords, kDpReo2Sw1R0, kDpReo2Sw1R2, kDpRingIdReo2Sw1, pointers, pointersBus,
            index) ||
      !plan(dp.reoExc, arena, kDpReoExcEntries, kDpReoEntryWords, kDpReo2Sw0R0, kDpReo2Sw0R2, kDpRingIdReo2Sw0, pointers,
            pointersBus, index) ||
      !plan(dp.rel3, arena, kDpRelEntries, kDpWbmEntryWords, kDpWbm2Sw0R0 + 3 * kDpWbm2SwR0Stride,
            kDpWbm2Sw0R2 + 3 * kDpWbm2SwR2Stride, kDpRingIdWbm2Sw0 + 3, pointers, pointersBus, index) ||
      !plan(dp.idle, arena, kDpIdleEntries, kDpIdleEntryWords, kDpIdleLinkR0, kDpIdleLinkR2, 0, pointers, pointersBus, index))
    return false;
''',
        'Peach three TCL completion pair layout',
    )
    text = replace_once(
        text,
        '    case kDpBlockTcl: program(dp, io, dp.tcl, true); break;',
        '''    case kDpBlockTcl:
      program(dp, io, dp.tcl, true);
      program(dp, io, dp.tcl1, true);
      program(dp, io, dp.tcl2, true);
      break;''',
        'Peach three TCL rings programmed',
    )
    text = replace_once(
        text,
        '    case kDpBlockTxComp: program(dp, io, dp.txComp, false); break;',
        '''    case kDpBlockTxComp:
      program(dp, io, dp.txComp, false);
      program(dp, io, dp.txComp1, false);
      program(dp, io, dp.txComp2, false);
      break;''',
        'Peach three TX completion rings programmed',
    )
    text = replace_once(
        text,
        '        put32(e + 4, uint32_t((bus >> 32) & 0xffu) | kDpRbmIdleDescDev0 << 8 | (i & 0xfffffu) << 12);',
        '        put32(e + 4, uint32_t((bus >> 32) & 0xffu) | kDpRbmIdleDescDev0 << 8 | ((((i / 32u) + 0x400u) << 9) | (i & 31u)) << 12);',
        'Peach nonzero 16K-page idle-link cookie base',
    )
    # r75: the missing Peach ring fabric. hw_srng_table_peach inside the real qca_cld3_peach_v2.ko initializes
    # SW2WBM_RELEASE (ring id 121), REO_CMD (20), REO_STATUS (21) and REO_REINJECT (16) besides what r68 already
    # had; TCL_CMD_CREDIT/TCL_STATUS carry max_rings 0 there, so this build never sets them up either.
    text = replace_once(
        text,
        '  CeRing tcl, txComp, tcl1, txComp1, tcl2, txComp2, reo, reoExc, rel3, idle;',
        '  CeRing tcl, txComp, tcl1, txComp1, tcl2, txComp2, reo, reoExc, rel3, idle, sw2wbm, reoCmd, reoStatus, reoReinject;',
        'r75 fabric ring objects',
    )
    # The ring fabric constants live here rather than in portable/upstream/WifiHw.h because the donor provenance
    # check hashes that header. Values from the hw_srng_table_peach dump inside qca_cld3_peach_v2.ko.
    text = replace_once(
        text,
        '// Every ring, the link descriptors and the transmit buffers out of the window.',
        '''constexpr uint32_t kDpSw2WbmR0 = kUnitWbm + 0x37c, kDpSw2WbmR2 = kUnitWbm + 0x3010;
constexpr uint32_t kDpReoCmdR0 = kUnitReo + 0x2a8, kDpReoCmdR2 = kUnitReo + 0x3020;
constexpr uint32_t kDpReoStatusR0 = kUnitReo + 0xaa0, kDpReoStatusR2 = kUnitReo + 0x30a8;
constexpr uint32_t kDpReoReinjectR0 = kUnitReo + 0x320, kDpReoReinjectR2 = kUnitReo + 0x3028;
constexpr uint32_t kDpRingIdSw2Wbm = 121, kDpRingIdReoCmd = 20, kDpRingIdReoStatus = 21, kDpRingIdReoReinject = 16;
constexpr uint32_t kDpReoCmdEntryWords = 10, kDpReoStatusEntryWords = 28;

// Every ring, the link descriptors and the transmit buffers out of the window.''',
        'r75 fabric ring constants',
    )
    text = replace_once(
        text,
        '''      !plan(dp.idle, arena, kDpIdleEntries, kDpIdleEntryWords, kDpIdleLinkR0, kDpIdleLinkR2, 0, pointers, pointersBus, index))
    return false;
''',
        '''      !plan(dp.idle, arena, kDpIdleEntries, kDpIdleEntryWords, kDpIdleLinkR0, kDpIdleLinkR2, 0, pointers, pointersBus, index) ||
      !plan(dp.sw2wbm, arena, 128, kDpWbmEntryWords, kDpSw2WbmR0, kDpSw2WbmR2, kDpRingIdSw2Wbm, pointers, pointersBus, index))
    return false;
''',
        'r75 fabric ring planning',
    )
    text = replace_once(
        text,
        '''      program(dp, io, dp.txComp2, false);
      break;''',
        '''      program(dp, io, dp.txComp2, false);
      program(dp, io, dp.sw2wbm, true);
      break;''',
        'r75 fabric rings programmed',
    )
    text = replace_once(
        text,
        '      if (cookie < kDpTxBuffers && dp.tx[cookie].busy && addrOf(e) == dp.tx[cookie].bus) dp.tx[cookie].busy = false;',
        '      if (cookie >= 1u && cookie <= kDpTxBuffers && dp.tx[cookie - 1u].busy && addrOf(e) == dp.tx[cookie - 1u].bus) dp.tx[cookie - 1u].busy = false;',
        'Peach +0x28 TX completion buffer address',
    )
    text = replace_once(
        text,
        """  for (uint32_t block = 0; block < kDpBlocks; ++block) {
    if (block > lastBlock) return;
    trace(block);
    switch (block) {
""",
        """  const uint32_t order[kDpBlocks] = {kDpBlockProbe, kDpBlockIdle, kDpBlockTcl, kDpBlockTxComp, kDpBlockReo,
                                     kDpBlockReoExc, kDpBlockRel, kDpBlockReoSetup};
  for (uint32_t position = 0; position < kDpBlocks; ++position) {
    const uint32_t block = order[position];
    if (position > lastBlock) return;
    trace(block);
    switch (block) {
""",
        'Peach WBM idle-link ring before data rings',
    )
    text = replace_once(
        text,
        '    dp.blocksDone = block + 1;',
        '    dp.blocksDone = position + 1;',
        'Peek ring programming order position',
    )
    return text.encode()
