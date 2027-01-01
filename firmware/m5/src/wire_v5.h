#pragma once
#include "ranking.h"

enum { V5_VERSION=5, V5_PARTS=M9_TOP+2, V5_PACKET=20, V5_PERIOD_MS=500, V5_PACE_MS=15 };

struct v5_frame {
    uint8_t part[V5_PARTS][V5_PACKET];
    uint8_t total;
    int64_t captured; // Local uptime only, never serialized.
};

// Slot 1 at 500 ms is sequence 0. A missed slot leaves a sequence gap.
static inline bool v5_tick(int64_t elapsed,int64_t *last,uint16_t *seq)
{
    int64_t slot=elapsed/V5_PERIOD_MS;
    if (slot<=*last) return false;
    *last=slot;
    *seq=(uint16_t)(slot-1);
    return true;
}

static inline void v5_status(uint8_t *out,uint16_t sid)
{
    encode_status(out,sid,true);
    out[0]=V5_VERSION;
}

// Serialize from the immutable rank result, never look a rider up by physical slot.
static inline void v5_encode(struct v5_frame *out,const struct m9_group *g,
                             uint16_t sid,uint16_t seq)
{
    memset(out,0,sizeof(*out));
    out->total=2+g->count;
    for (unsigned i=0;i<out->total;i++) {
        uint8_t *p=out->part[i];
        le16(p,sid); le16(p+2,seq);
        p[4]=i; p[5]=out->total;
    }
    uint8_t *h=out->part[0]+6;
    h[0]=V5_VERSION;
    h[1]=(g->healthy?1:0)|(g->events>M9_TOP?2:0);
    le32(h+2,(uint32_t)g->ms);
    h[6]=g->count; h[7]=g->tracked; h[8]=g->valid; h[9]=g->events;
    le32(h+10,(uint32_t)(g->ms/1000));
    uint8_t *avg=out->part[1]+6;
    le16(avg,g->watts); le16(avg+2,g->mean);
    avg[4]=g->rpm; avg[5]=g->healthy?g->scan_down:2;
    for (unsigned i=0;i<g->count;i++) {
        const struct m9_row *x=&g->top[i];
        uint8_t *p=out->part[i+2]+6;
        le16(p,x->source);
        p[2]=x->key.type; p[3]=x->key.tx;
        le32(p+4,meter_tag(sid,x->key));
        le16(p+8,x->watts); le16(p+10,x->mean);
        p[12]=x->rpm;
        p[13]=(x->badge&0x4f)|(x->reception<<4);
    }
}

// Producer and sender serialize changes under a short lock. A retry does not
// advance index. Only the waiting snapshot may be replaced.
struct v5_queue {
    struct v5_frame active, waiting;
    uint8_t index;
};

static inline bool v5_offer(struct v5_queue *q,const struct v5_frame *f)
{
    if (!q->active.total) { q->active=*f; return false; }
    bool replaced=q->waiting.total!=0;
    q->waiting=*f;
    return replaced;
}

static inline bool v5_advance(struct v5_queue *q,bool abort_frame)
{
    if (!abort_frame && ++q->index<q->active.total) return false;
    q->active=q->waiting;
    q->waiting.total=0;
    q->index=0;
    return true;
}
