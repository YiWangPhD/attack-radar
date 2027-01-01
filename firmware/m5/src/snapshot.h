#pragma once
#include "../../m4/src/meter.h"

#define MAP_VERSION (METER_LIMIT==14?4:1+METER_LIMIT/2)
#define MAP_PARTS(n) ((2+(MAP_VERSION==4?8:6)*(n)+13)/14)
#define BODY_SIZE (14*(1+MAP_PARTS(METER_LIMIT)+2*METER_LIMIT))

static inline uint8_t fragment_count(const uint8_t *body)
{
    return 2*body[6]+(body[0]==4?1+MAP_PARTS(body[6]):body[0]);
}
#define AR_BOARD 0x41520301u

static inline void le16(uint8_t *p,uint16_t v) { p[0]=v; p[1]=v>>8; }
static inline void le32(uint8_t *p,uint32_t v) { le16(p,v); le16(p+2,v>>16); }

static inline void encode_status(uint8_t *p,uint16_t session,bool live)
{
    p[0]=1; p[1]=!live;
    le32(p+2,AR_BOARD); le16(p+6,session);
    p[8]=0; p[9]=METER_LIMIT; p[10]=7; p[11]=0;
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
    memset(body,0,14+28*METER_LIMIT);
    body[0]=1;
    body[1]=healthy;
    le32(body+2,f->end);
    le16(body+12,WINDOW_MS);
    for (int i=0;i<METER_LIMIT;i++) {
        const struct bucket *b=&f->b[i];
        uint8_t q=quality(b->quality);
        body[10]|=q&64;
        if (f->last[i]<0) continue;
        uint8_t *p=body+14+28*body[6]++;
        p[0]=i+1;
        p[1]=(METER_LIMIT>2?0:i+1)|((q&32)?0:4);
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
    out[4]=index; out[5]=fragment_count(body);
    memcpy(out+6,body+14*index,14);
}

// Synthetic page 16 input uses exactly the same decoder and history as LIVE.
static inline void simulate(struct radar *r,int64_t now,uint32_t seq)
{
    for (int i=0;i<METER_LIMIT;i++) {
        struct packet p={.ms=now-100,.key=r->m[i].key,.rssi=-41-i};
        p.data[0]=16; p.data[1]=seq; p.data[3]=73+i;
        le16(p.data+6,(i && seq%10==9)?0:134+4*i+seq%40);
        ingest(r,&p);
    }
}

// Equal weight per measured second, including zero. A cached value has n=0.
static inline uint16_t minute_watts(const struct radar *r,unsigned slot)
{
    uint32_t sum=0, seconds=0;
    int64_t end=r->history[(r->head-1)%64].end;
    for (unsigned j=0;j<60 && j<r->head;j++) {
        const struct frame *f=&r->history[(r->head-1-j)%64];
        if (end-f->end>=60000) break;
        const struct bucket *b=&f->b[slot];
#ifdef CONFIG_RADAR_RANKING
        // A conflict on a different channel invalidates v4 counts, not this measurement.
        if (f->incomplete || !b->n[0] || (b->quality&(CONFLICT|OFFLINE))) continue;
#else
        if (f->visible<0 || !b->n[0] || (b->quality&CONFLICT)) continue;
#endif
        sum+=((uint32_t)b->sum[0]*256u+b->n[0]/2u)/b->n[0];
        seconds++;
    }
    return seconds?(sum+128*seconds)/(256*seconds):UINT16_MAX;
}

// v4 pads only the final fragment, preserving v2/v3 fixed layouts.
static inline uint32_t meter_tag(uint16_t sid, struct identity k)
{
    uint32_t h=2166136261u;
    uint8_t fields[]={sid,sid>>8,k.type,k.tx,k.num,k.num>>8};
    for (unsigned i=0;i<sizeof(fields);i++) h=(h^fields[i])*16777619u;
    return h;
}

static inline void append_map(uint8_t *body,const struct radar *r,uint16_t sid)
{
    body[0]=MAP_VERSION;
    uint8_t *map=body+14+28*body[6];
    memset(map,0,14*(MAP_VERSION==4?MAP_PARTS(body[6]):MAP_VERSION-1));
    map[0]=1;
    map[1]=body[6];
    for (unsigned i=0;i<body[6];i++) {
        struct identity k=r->m[body[14+28*i]-1].key;
        uint8_t *p=map+2+6*i;
        p[0]=k.type; p[1]=k.tx;
        le32(p+2,meter_tag(sid,k));
        if (MAP_VERSION==4) le16(map+2+6*body[6]+2*i,minute_watts(r,body[14+28*i]-1));
    }
}
