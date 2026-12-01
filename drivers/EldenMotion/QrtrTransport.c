/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* The existing motion worker consumes the single original QRTR provider. */
#include "NativeSsc.h"
#include "QrtrPorts.h"
typedef struct {uint32_t used,zero_client;EldenMotionTransportClient client;void *context;EldenQrtrPort *port;} Connection;
static Connection connections[3];static uint32_t transport_tag;
static EldenSscServer ssc_server(const EldenQrtrServer *s){return (EldenSscServer){s->service,s->instance,s->node,s->port,s->generation};}
static EldenQrtrServer qrtr_server(const EldenSscServer *s){return (EldenQrtrServer){s->service,s->instance,s->node,s->port,s->generation};}
static uint16_t qt_rd16(const uint8_t *p){return (uint16_t)p[0]|((uint16_t)p[1]<<8);}
static uint64_t qt_rd64(const uint8_t *p){uint64_t v=0;for(unsigned i=0;i<8;i++)v|=(uint64_t)p[i]<<(8*i);return v;}
static int qt_patch_zero_client(Connection *c,const uint8_t *src,uint32_t n,uint8_t *dst,uint32_t cap){
    if(!src||!dst||n<7u||n>cap)return 0;
    uint16_t msg=qt_rd16(src+3),tlen=qt_rd16(src+5);
    if((uint32_t)tlen+7u>n)return 0;
    if(src[0]==0x02u&&msg==0x0020u){
        for(uint32_t at=7u;at+3u<=n;){
            uint8_t tag=src[at];uint16_t l=qt_rd16(src+at+1);
            if(at+3u+l>n)return 0;
            if(tag==0x10u&&l==8u&&qt_rd64(src+at+3)==0ULL){
                for(uint32_t i=0;i<n;i++)dst[i]=src[i];
                dst[at+3]=1u;c->zero_client=1u;return 1;
            }
            at+=3u+l;
        }
    }else if(c->zero_client&&src[0]==0x04u&&(msg==0x0021u||msg==0x0022u)){
        for(uint32_t at=7u;at+3u<=n;){
            uint8_t tag=src[at];uint16_t l=qt_rd16(src+at+1);
            if(at+3u+l>n)return 0;
            if(tag==0x01u&&l==8u&&qt_rd64(src+at+3)==0ULL){
                for(uint32_t i=0;i<n;i++)dst[i]=src[i];
                dst[at+3]=1u;return 1;
            }
            at+=3u+l;
        }
    }
    return 0;
}
static void server(void *context,uint64_t owner,uint64_t epoch,const EldenQrtrServer *s,int up){
    Connection *c=(Connection *)context;EldenSscServer value=ssc_server(s);c->client.server(c->context,owner,epoch,&value,up);
}
static void receive(void *context,uint64_t owner,uint64_t epoch,const EldenQrtrServer *s,const uint8_t *data,uint32_t size){
    Connection *c=(Connection *)context;EldenSscServer value=ssc_server(s);
    uint8_t patched[EldenSscMaxPacket];
    if(qt_patch_zero_client(c,data,size,patched,sizeof(patched))){
        c->client.receive(c->context,owner,epoch,&value,patched,size);
        return;
    }
    c->client.receive(c->context,owner,epoch,&value,data,size);
}
static int admit(void *context,uint64_t owner,uint64_t epoch,int cleanup){
    return context==&transport_tag?elden_qrtr_ports_admit(owner,epoch,cleanup):-116;
}
static void *open(void *context,uint64_t owner,uint64_t epoch,uint32_t service,unsigned number,const EldenMotionTransportClient *client,void *target){
    if(context!=&transport_tag||number>=3||service!=EldenSscService||!client||!client->server||!client->receive||admit(context,owner,epoch,0))return 0;
    Connection *c=&connections[number];uint32_t none=0;
    if(!__atomic_compare_exchange_n(&c->used,&none,1,0,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))return 0;
    c->client=*client;c->context=target;const EldenQrtrClient callbacks={server,receive};
    c->port=elden_qrtr_port_open(owner,epoch,service,ELDEN_QRTR_ANY_INSTANCE,&callbacks,c);
    return c->port?c:0; // attempted/failed handles remain retained, never reused
}
static int handle(void *context,void *p,Connection **out){
    if(context!=&transport_tag||!p)return -116;
    for(unsigned i=0;i<3;i++)if(p==&connections[i]&&connections[i].used&&connections[i].port){*out=&connections[i];return 0;}return -116;
}
static int level(void *context,void *p,uint64_t owner,uint64_t epoch,EldenSscServer *out){
    Connection *c;int rc=handle(context,p,&c);if(rc)return rc;if(!out)return -22;
    EldenQrtrServer s={0};rc=elden_qrtr_port_level(c->port,owner,epoch,&s);if(rc>=0)*out=ssc_server(&s);return rc;
}
static int send_epoch(void *context,void *p,uint64_t owner,uint64_t epoch,const EldenSscServer *s,const uint8_t *data,uint32_t size){
    Connection *c;int rc=handle(context,p,&c);if(rc)return rc;if(!s)return -22;
    EldenQrtrServer value=qrtr_server(s);return elden_qrtr_port_send(c->port,owner,epoch,&value,data,size);
}
static int withdraw(void *context,void *p,uint64_t owner,uint64_t epoch,const EldenSscServer *s){
    Connection *c;int rc=handle(context,p,&c);if(rc)return rc;
    EldenQrtrServer value={0};if(s)value=qrtr_server(s);return elden_qrtr_port_withdraw(c->port,owner,epoch,s?&value:0);
}
int elden_motion_qrtr_transport(EldenMotionTransport *out){
    if(!out)return -22;uint64_t owner=0,epoch=0;uint32_t size=0;int rc=elden_qrtr_ports_owner(&owner,&epoch,&size);if(rc)return rc;
    *out=(EldenMotionTransport){&transport_tag,owner,epoch,size,admit,open,level,send_epoch,withdraw};return 0;
}
