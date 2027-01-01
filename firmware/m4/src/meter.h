#pragma once
#include <stdint.h>
#include <stdbool.h>
#include <string.h>

#if defined(CONFIG_RADAR_FOURTEEN)
#define METER_LIMIT 14
#elif defined(CONFIG_RADAR_FOUR)
#define METER_LIMIT 4
#else
#define METER_LIMIT 2
#endif

#ifndef WINDOW_MS
#define WINDOW_MS 3000
#endif
enum { DUPLICATE=1, LATE=2, UNSUPPORTED=4, BAD_W=8, BAD_RPM=16,
       NO_RSSI=32, OFFLINE=64, CONFLICT=128 };
struct identity { uint16_t num; uint8_t type, tx; };
struct packet {
    int64_t ms;
    struct identity key;
    uint8_t data[8];
    int rssi; // 256 means unavailable
};
struct bucket {
    int32_t sum[3];
    uint16_t n[3], rx, samples, quality;
    int page, event;
    uint8_t pages[32];
#ifdef CONFIG_RADAR_DISCOVERY
    uint16_t raw_w;
    uint8_t raw_rpm, event16, rx16, dup, late, raw_zero, new_zero;
#endif
};
struct meter {
    struct identity key;
    int64_t last, stamp[3];
    int value[3], event;
    bool conflict, quarantined;
    struct bucket current;
};
struct frame {
    int64_t end;
#ifdef CONFIG_RADAR_RANKING
    bool incomplete;
#endif
    int visible, peers, valid, mask;
    struct bucket b[METER_LIMIT];
    int64_t last[METER_LIMIT], stamp[METER_LIMIT][3];
    int value[METER_LIMIT][3];
};
struct radar {
    struct meter m[METER_LIMIT];
    struct frame history[64];
    unsigned head;
    bool bound, incomplete;
};
static inline bool same_key(struct identity a, struct identity b)
{
    return a.num==b.num && a.type==b.type && a.tx==b.tx;
}
static inline bool allowed(struct identity k)
{
    return k.type==11 && k.num && k.num!=65535 && k.tx;
}
static inline void reset_bucket(struct bucket *b)
{
    *b=(struct bucket){.page=-1,.event=-1};
}
static inline bool bind_sources(struct radar *r, struct identity a, struct identity b)
{
    if (!allowed(a) || (b.num && !allowed(b)) || a.num==b.num) return false;
    memset(r,0,sizeof(*r));
    r->bound=true;
    for (int i=0;i<METER_LIMIT;i++) {
        struct meter *m=&r->m[i];
        m->key=i==0?a:i==1?b:(struct identity){0};
        m->last=m->event=-1;
        for (int j=0;j<3;j++) m->stamp[j]=-1;
        reset_bucket(&m->current);
    }
    return true;
}
static inline bool bind_pair(struct radar *r, struct identity a, struct identity b)
{
    return b.num && bind_sources(r,a,b);
}
static inline void metric(struct meter *m,int j,int v,int64_t ms)
{
    m->value[j]=v;
    m->stamp[j]=ms;
    m->current.sum[j]+=v;
    m->current.n[j]++;
}
static inline void ingest(struct radar *r,const struct packet *p)
{
    if (!r->bound || p->key.type!=11 || !p->key.num) return;
    unsigned slot=0;
    while (slot<METER_LIMIT && r->m[slot].key.num!=p->key.num) slot++;
    if (slot==METER_LIMIT) return;
    struct meter *m=&r->m[slot];
    if (!same_key(m->key,p->key)) m->conflict=true;
    if (m->conflict) return;
    struct bucket *b=&m->current;
    if (b->rx>=255) {
#ifdef CONFIG_RADAR_BEHAVIOR
        b->quality|=OFFLINE;
        m->quarantined=true;
#else
        r->incomplete=true;
#endif
        return;
    }
#ifndef CONFIG_RADAR_RECYCLE
    if (p->ms-m->last>=WINDOW_MS) m->event=-1;
#endif
    m->last=p->ms;
    b->rx++;
    b->page=p->data[0];
    b->pages[b->page/8]|=1u<<(b->page%8);
    b->event=-1;
    if (p->rssi>=-128 && p->rssi<=127) metric(m,2,p->rssi,p->ms);
    else b->quality|=NO_RSSI;
    if (b->page!=16) { b->quality|=UNSUPPORTED; return; }
    b->event=p->data[1];
    int w=p->data[6]+256*p->data[7], rpm=p->data[3];
#ifdef CONFIG_RADAR_DISCOVERY
    b->rx16++;
    b->event16=b->event;
    b->raw_w=w;
    b->raw_rpm=rpm;
    b->raw_zero+=w==0;
#endif
    uint8_t delta=(uint8_t)(b->event-m->event);
    if (m->event>=0 && (!delta || delta>=128)) {
        b->quality|=delta?LATE:DUPLICATE;
#ifdef CONFIG_RADAR_DISCOVERY
        if (delta) b->late++; else b->dup++;
#endif
        return;
    }
    m->event=b->event;
#ifdef CONFIG_RADAR_DISCOVERY
    b->new_zero+=w==0;
#endif
    if (w!=65535) { metric(m,0,w,p->ms); m->quarantined=false; } else b->quality|=BAD_W;
    if (rpm!=255) metric(m,1,rpm,p->ms); else b->quality|=BAD_RPM;
    if (w!=65535 || rpm!=255) b->samples++;
}
static inline struct frame *finish_second(struct radar *r,int64_t end,bool healthy)
{
    struct frame *f=&r->history[r->head++%64];
    memset(f,0,sizeof(*f));
    f->end=end;
    bool complete=r->bound && healthy && !r->incomplete;
#ifdef CONFIG_RADAR_RANKING
    f->incomplete=!complete;
#endif
    r->incomplete=false;
    for (int i=0;i<METER_LIMIT;i++) {
        struct meter *m=&r->m[i];
        f->b[i]=m->current;
        reset_bucket(&m->current);
        f->last[i]=m->last;
        bool live=m->last>=0 && end-m->last<WINDOW_MS && !m->conflict && healthy;
        if (m->conflict) { f->b[i].quality|=CONFLICT; complete=false; }
        if (!live) f->b[i].quality|=OFFLINE;
        else { f->visible++; f->peers+=i; f->mask|=1<<i; }
        for (int j=0;j<3;j++) {
            int64_t t=f->stamp[i][j]=m->stamp[j];
            bool fresh=live && t>=0 && end-t<WINDOW_MS;
            f->value[i][j]=fresh?m->value[j]:-999;
            if (!j && fresh) f->valid++;
        }
    }
    if (!complete) f->visible=f->peers=f->valid=f->mask=-1;
    return f;
}
