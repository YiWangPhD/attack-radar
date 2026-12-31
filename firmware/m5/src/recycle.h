#pragma once
#include "discovery.h"

enum { LOST_MS=5000, RELEASE_MS=15000, WAIT_LIMIT=2*METER_LIMIT };
enum lease_state { VACANT, OPENING, TRACKING, LOST, CLOSING };
struct lease {
    enum lease_state state;
    uint16_t source;
    int64_t opened, retry, close_sent_until;
};
struct candidate { struct identity key; int64_t seen; };
struct pool {
    struct lease slots[METER_LIMIT];
    struct candidate wait[WAIT_LIMIT];
    unsigned waiting, cursor;
    uint16_t issued;
    uint32_t released, failures;
};

// Caller serializes all changes. Only the main loop owns channel programming.
static inline void prune_wait(struct pool *pool,int64_t now)
{
    unsigned keep=0;
    for (unsigned j=0;j<pool->waiting;j++) {
        if (now-pool->wait[j].seen<RELEASE_MS) pool->wait[keep++]=pool->wait[j];
    }
    pool->waiting=keep;
}

static inline void observe_meter(struct pool *pool,struct radar *r,struct identity key,int64_t now)
{
    if (!allowed(key)) return;
    for (unsigned i=0;i<METER_LIMIT;i++) {
        struct meter *m=&r->m[i];
        if (m->key.num!=key.num) continue;
        if (!same_key(m->key,key)) m->conflict=true;
        return;
    }
    prune_wait(pool,now);
    for (unsigned j=0;j<pool->waiting;j++) {
        if (pool->wait[j].key.num!=key.num) continue;
        if (same_key(pool->wait[j].key,key)) pool->wait[j].seen=now;
        return;
    }
    if (pool->waiting<WAIT_LIMIT)
        pool->wait[pool->waiting++]=(struct candidate){key,now};
}

static inline void age_slot(struct pool *pool,const struct radar *r,unsigned i,int64_t now)
{
    struct lease *s=&pool->slots[i];
    if (s->state!=TRACKING && s->state!=LOST) return;
    int64_t sample=r->m[i].stamp[0];
    int64_t age=now-(sample<0?s->opened:sample);
    if (age>=RELEASE_MS) {
        s->state=CLOSING;
        s->retry=now;
    } else if (age>=LOST_MS) s->state=LOST;
}

static inline void receive_meter(struct pool *pool,struct radar *r,unsigned i,const struct packet *p)
{
    struct lease *s=&pool->slots[i];
    age_slot(pool,r,i,p->ms);
    if (s->state!=TRACKING && s->state!=LOST) return;
    struct meter *m=&r->m[i];
    if (!same_key(m->key,p->key) || p->ms<s->opened) return;
    uint16_t before=m->current.n[0];
    ingest(r,p);
    if (m->current.n[0]!=before) s->state=TRACKING;
}

// Prepare exactly one operation. Never wait for ANT under the spinlock.
struct change {
    unsigned slot;
    uint16_t source;
    struct identity key;
    enum lease_state op;
    bool poll_only;
};

static inline struct change next_change(struct pool *pool,struct radar *r,int64_t now)
{
    if (pool->waiting) prune_wait(pool,now);
    for (unsigned n=0;n<METER_LIMIT;n++) {
        unsigned i=(pool->cursor+n)%METER_LIMIT;
        struct lease *s=&pool->slots[i];
        age_slot(pool,r,i,now);
        if (s->state==VACANT && pool->waiting && pool->issued<UINT16_MAX) {
            r->m[i].key=pool->wait[0].key;
            pool->waiting--;
            memmove(pool->wait,pool->wait+1,pool->waiting*sizeof(pool->wait[0]));
            *s=(struct lease){.state=OPENING,.source=++pool->issued};
        } else if (s->state!=CLOSING || now<s->retry) continue;
        pool->cursor=(i+1)%METER_LIMIT;
        return (struct change){i,s->source,r->m[i].key,s->state,now<s->close_sent_until};
    }
    return (struct change){0};
}

static inline void complete_change(struct pool *pool,struct radar *r,struct change c,
                                   int64_t now,bool done,bool error)
{
    struct lease *s=&pool->slots[c.slot];
    if (s->source!=c.source || s->state!=c.op || !c.source) return;
    if (error) pool->failures++;
    if (c.op==OPENING && done) {
        s->state=TRACKING;
        s->opened=now;
    } else if (!done) {
        s->state=CLOSING;
        if (!error && !c.poll_only) s->close_sent_until=now+1000;
        s->retry=now+(error?500:50);
    } else if (c.op==CLOSING) {
        // The ANT channel is confirmed assigned (closed). Invalidate only its history.
        unsigned i=c.slot;
        for (unsigned j=0;j<64;j++) {
            struct frame *f=&r->history[j];
            reset_bucket(&f->b[i]);
            f->last[i]=-1;
            if (f->mask>=0) f->mask&=~(1<<i);
            for (int k=0;k<3;k++) { f->stamp[i][k]=-1; f->value[i][k]=-999; }
        }
        r->m[i]=(struct meter){.last=-1,.event=-1,.stamp={-1,-1,-1}};
        reset_bucket(&r->m[i].current);
        *s=(struct lease){0};
        pool->released++;
    }
}

// A continued stream of non-power pages must not keep a lost source visible.
static inline struct frame *finish_pool(struct pool *pool,struct radar *r,int64_t now,bool healthy)
{
    for (unsigned i=0;i<METER_LIMIT;i++) {
        age_slot(pool,r,i,now);
        if (pool->slots[i].state!=TRACKING) r->m[i].last=-1;
    }
    return finish_second(r,now,healthy);
}
