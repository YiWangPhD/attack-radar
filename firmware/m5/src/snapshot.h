#pragma once
#include "../../m4/src/meter.h"

#define AR_BOARD 0x41520301u

static inline void le16(uint8_t *p,uint16_t v) { p[0]=v; p[1]=v>>8; }
static inline void le32(uint8_t *p,uint32_t v) { le16(p,v); le16(p+2,v>>16); }

static inline void encode_status(uint8_t *p,uint16_t session,bool live)
{
    p[0]=1; p[1]=!live;
    le32(p+2,AR_BOARD); le16(p+6,session);
    p[8]=0; p[9]=2; p[10]=7; p[11]=0;
}

static inline uint8_t age(int64_t end,int64_t t)
{
    if (t<0) return 255;
    int64_t units=(end-t)/100;
    return units>254?254:(uint8_t)units;
}

// M4 internal flags differ from protocol v1.
static inline uint8_t quality(unsigned q)
{
    return ((q&UNSUPPORTED)?1:0) | ((q&BAD_RPM)?2:0) | ((q&BAD_W)?4:0) |
           ((q&DUPLICATE)?8:0) | ((q&LATE)?16:0) | ((q&OFFLINE)?32:0) |
           ((q&CONFLICT)?64:0);
}

static inline void encode_snapshot(uint8_t *body,const struct frame *f,bool healthy)
{
    memset(body,0,70);
    body[0]=1;
    body[1]=healthy;
    le32(body+2,f->end);
    le16(body+12,WINDOW_MS);
    for (int i=0;i<2;i++) {
        const struct bucket *b=&f->b[i];
        uint8_t q=quality(b->quality);
        body[10]|=q&64;
        if (f->last[i]<0) continue;
        uint8_t *p=body+14+28*body[6]++;
        p[0]=i+1;
        p[1]=(i+1)|((q&32)?0:4);
        p[6]=age(f->end,f->last[i]);
        p[10]=q;
        for (int j=0;j<3;j++) {
            int v=f->value[i][j];
            if (v!=-999) {
                p[1]|=8<<j;
                if (!j) le16(p+2,v);
                else p[3+j]=(uint8_t)v;
            }
            p[7+j]=age(f->end,f->stamp[i][j]);
            p[20+j]=b->n[j];
        }
        le32(p+12,b->sum[0]); le16(p+16,b->sum[1]); le16(p+18,b->sum[2]);
        p[23]=b->rx; p[24]=b->samples;
        p[25]=b->page<0?0:b->page;
        if (b->event>=0) { p[26]=b->event; p[27]=1; }
        if (f->stamp[i][1]>=0) p[27]|=2;
    }
    if (healthy && f->visible<0 && !body[10]) {
        body[1]|=2;
        body[10]=128;
    }
    body[7]=f->visible; body[8]=f->peers; body[9]=f->valid;
}

static inline void fragment(uint8_t *out,const uint8_t *body,uint16_t session,
                            uint16_t seq,uint8_t index)
{
    le16(out,session); le16(out+2,seq);
    out[4]=index; out[5]=1+2*body[6];
    memcpy(out+6,body+14*index,14);
}

// Synthetic page 16 input uses exactly the same decoder and history as LIVE.
static inline void simulate(struct radar *r,int64_t now,uint32_t seq)
{
    for (int i=0;i<2;i++) {
        struct packet p={.ms=now-100,.key=r->m[i].key,.rssi=-41-i};
        p.data[0]=16; p.data[1]=seq; p.data[3]=73+i;
        le16(p.data+6,(i && seq%10==9)?0:134+4*i+seq%40);
        ingest(r,&p);
    }
}
