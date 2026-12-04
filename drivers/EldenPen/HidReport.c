/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Descriptor/matching and symmetric pressure method from gts7xlwifi88b34f9.
 * Kept separate from Elden's already qualified finger report descriptor. */
#include "HidReport.h"
static const uint8_t stylus[]={
    0x05,0x0d,0x09,0x20,0xa1,0x01,0x85,0x07,0x09,0x20,0xa1,0x00,
    0x09,0x42,0x09,0x44,0x09,0x3c,0x09,0x45,0x09,0x32,0x09,0x5a,
    0x15,0x00,0x25,0x01,0x75,0x01,0x95,0x06,0x81,0x02,0x95,0x02,0x81,0x03,
    0x05,0x01,0x09,0x30,0x09,0x31,0x15,0x00,0x26,0xff,0x7f,0x75,0x10,0x95,0x02,0x81,0x02,
    0x05,0x0d,0x09,0x30,0x16,0x01,0xf0,0x26,0xff,0x0f,0x75,0x10,0x95,0x01,0x81,0x02,
    0x09,0x3d,0x09,0x3e,0x15,0xc4,0x25,0x3c,0x35,0xc4,0x45,0x3c,0x65,0x14,0x55,0x00,
    0x75,0x08,0x95,0x02,0x81,0x02,0x65,0x00,0x35,0x00,0x45,0x00,0xc0,
    /* Same-report vendor message, following the proven OS17 motion timestamp
     * method. Private payload remains pending until original dispatch appends
     * it; our owned hook reads that exact pending object, never global tilt. */
    0x06,0x00,0xff,0x09,0x23,0xa1,0x00,
    0x06,0xe0,0xff,0x09,0x01,0x15,0x00,0x26,0xff,0x00,0x75,0x40,0x95,0x01,0x81,0x02,0xc0,0xc0
};
int elden_pen_hid_descriptor(uint16_t max,uint8_t *out,size_t capacity,size_t *used){
    const size_t size=sizeof(stylus);
    if(!out||!used||(max!=4095&&max!=8191)||capacity<size)return EldenPenArgument;
    uint8_t data[sizeof(stylus)];
    for(size_t i=0;i<sizeof(stylus);++i)data[i]=stylus[i];
    unsigned matches=0;
    for(size_t i=0;i+5<size;++i)if(data[i]==0x16&&data[i+1]==0x01&&data[i+2]==0xf0&&data[i+3]==0x26){
        uint16_t min=(uint16_t)(-(int32_t)max);
        data[i+1]=(uint8_t)min;data[i+2]=(uint8_t)(min>>8);
        data[i+4]=(uint8_t)max;data[i+5]=(uint8_t)(max>>8);++matches;
    }
    if(matches!=1)return EldenPenArgument;
    for(size_t i=0;i<size;++i)out[i]=data[i];*used=size;return 0;
}
int elden_pen_hid_report(const EldenPenFrame *f,uint16_t max,uint8_t out[EldenPenHidBytes]){
    if(!f||!out||(max!=4095&&max!=8191))return EldenPenArgument;
    if(f->kind!=EldenPenCoordinate&&f->kind!=EldenPenLeave)return EldenPenUnsupported;
    if(f->x>32767||f->y>32767||f->pressure>max||f->tilt_x< -60||f->tilt_x>60||f->tilt_y< -60||f->tilt_y>60||
       f->tip>1||f->in_range>1||f->buttons>3||f->tip!=(f->pressure!=0)||
       (f->tip&&!f->in_range)||(f->kind==EldenPenLeave&&(f->tip||f->in_range||f->buttons)))return EldenPenRange;
    const uint8_t flags=(uint8_t)(f->tip|((f->buttons&1u)<<1)|(f->in_range<<4)|((f->buttons&2u)<<4));
    const uint8_t data[EldenPenHidBytes]={7,flags,(uint8_t)f->x,(uint8_t)(f->x>>8),(uint8_t)f->y,(uint8_t)(f->y>>8),
        (uint8_t)f->pressure,(uint8_t)(f->pressure>>8),(uint8_t)f->tilt_x,(uint8_t)f->tilt_y,
        0xe7,1,(uint8_t)f->tilt_x,(uint8_t)f->tilt_y,(uint8_t)f->x,(uint8_t)(f->x>>8),(uint8_t)f->y,(uint8_t)(f->y>>8)};
    for(unsigned i=0;i<EldenPenHidBytes;++i)out[i]=data[i];return 0;
}
int elden_pen_pressure_fixed(int32_t value,int32_t *out){
    if(!out||value<0||value>65536)return EldenPenRange;
    *out=value*EldenPenPressureScale;return 0;
}
