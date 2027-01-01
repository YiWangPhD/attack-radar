#pragma once
#include "recycle.h"
#include "pulse.h"

// Two fixed inboxes separate the ANT producer from the analysis task.
// Capture the next inbox under the same lock as finish_pool().
struct m9_inbox {
    struct m9_point data[8];
    uint16_t source;
    uint8_t n;
    bool bad;
};
struct m9_board {
    struct m9_lane lanes[METER_LIMIT];
    struct m9_inbox inbox[2][METER_LIMIT];
    unsigned writing;
    uint32_t malformed[METER_LIMIT];
    uint8_t badge[METER_LIMIT];
};

// Quarantine just this slot until its bucket rolls over. Do not refresh RF age.
static inline void m9_malformed(struct m9_board *b,struct radar *r,unsigned i)
{
    b->malformed[i]++;
    r->m[i].current.quality|=OFFLINE;
    r->m[i].quarantined=true;
}

static inline void m9_receive(struct m9_board *b,struct pool *pool,struct radar *r,
                              unsigned i,const struct packet *p)
{
    struct meter *m=&r->m[i];
    if (m->current.quality&OFFLINE) return;
    unsigned before=m->current.n[0];
    receive_meter(pool,r,i,p);
    if (m->current.n[0]==before) return;
    struct m9_inbox *q=&b->inbox[b->writing][i];
    if (q->n==8) { q->bad=true; return; }
    q->data[q->n++]=(struct m9_point){p->ms,m->value[0],p->data[1]};
}

static inline struct m9_inbox *m9_take(struct m9_board *b,const struct pool *pool,
                                       const struct radar *r)
{
    struct m9_inbox *batch=b->inbox[b->writing];
    b->writing^=1;
    for (int i=0;i<METER_LIMIT;i++) {
        const struct lease *s=&pool->slots[i];
        if (r->m[i].current.quality&OFFLINE) batch[i].bad=true;
        batch[i].source=s->state==TRACKING && !r->m[i].conflict?s->source:0;
    }
    return batch;
}

static inline int m9_average(const struct bucket *bucket,int field,int missing)
{
    int n=bucket->n[field];
    return n?(bucket->sum[field]+n/2)/n:missing;
}

static inline void m9_process(struct m9_board *b,struct m9_inbox *batch,
                              const struct frame *f,int64_t now)
{
    for (int i=0;i<METER_LIMIT;i++) {
        struct m9_lane *l=&b->lanes[i];
        struct m9_inbox *q=&batch[i];
        if (f && (f->b[i].quality&OFFLINE)) q->bad=true;
        if (l->source!=q->source || q->bad) m9_reset(l,q->source);
        if (q->source && !q->bad) {
            for (int j=0;j<q->n;j++) m9_power(l,q->data[j]);
            m9_expire(l,now);
            if (f) {
                const struct bucket *bucket=&f->b[i];
                // v4 aggregate counts can be unknown because another source conflicted.
                bool good=!(bucket->quality&(OFFLINE|CONFLICT));
                if (l->count && now-l->last_second>=2000) m9_reset(l,q->source);
                m9_second(l,now,good?m9_average(bucket,0,M9_NO_W):M9_NO_W,
                                  good?m9_average(bucket,1,M9_NO_C):M9_NO_C);
            }
        }
        b->badge[i]=m9_display(l,now);
        q->bad=false;
        q->n=0;
    }
}
