#pragma once
#include "snapshot.h"

// Accessed under the radar lock. Slots are reserved until reboot so a
// returning meter cannot inherit another rider's history or short number.
struct discovery {
    struct identity approved[METER_LIMIT];
    struct identity pending[METER_LIMIT];
    unsigned seen, opened, count;
    bool automatic;
};

static inline void start_discovery(struct radar *r)
{
    for (int i=0;i<METER_LIMIT;i++) {
        struct meter *m=&r->m[i];
        *m=(struct meter){.last=-1,.event=-1,.stamp={-1,-1,-1}};
        reset_bucket(&m->current);
    }
    r->bound=true;
}

static inline void start_automatic(struct discovery *d,struct radar *r)
{
    *d=(struct discovery){.automatic=true,.count=METER_LIMIT};
    start_discovery(r);
}

static inline bool valid_list(const struct identity *keys,unsigned count)
{
    if (count<2 || count>METER_LIMIT) return false;
    for (unsigned i=0;i<count;i++) {
        if (!allowed(keys[i])) return false;
        for (unsigned j=0;j<i;j++) if (keys[i].num==keys[j].num) return false;
    }
    return true;
}

static inline bool authorize_list(struct discovery *d,struct radar *r,
                                  const struct identity *keys,unsigned count)
{
    if (r->bound || !valid_list(keys,count)) return false;
    *d=(struct discovery){.count=count};
    memcpy(d->approved,keys,count*sizeof(*keys));
    start_discovery(r);
    return true;
}

static inline bool authorize_pair(struct discovery *d,struct radar *r,
                                  struct identity a,struct identity b)
{
    return authorize_list(d,r,(struct identity[]){a,b},2);
}

static inline int member(const struct discovery *d,struct identity k)
{
    for (unsigned i=0;i<d->count;i++) if (same_key(k,d->approved[i])) return i;
    return -1;
}

static inline void discover(struct discovery *d,struct radar *r,struct identity k)
{
    if (!r->bound || !allowed(k)) return;
    for (unsigned i=0;i<d->seen;i++) {
        if (d->pending[i].num!=k.num) continue;
        if (!same_key(d->pending[i],k)) r->m[i].conflict=true;
        return;
    }
    if (d->seen>=d->count || (!d->automatic && member(d,k)<0)) return;
    d->pending[d->seen]=k;
    r->m[d->seen++].key=k;
}

// No board-side self assignment. The Edge resolves its current meter.
static inline void neutral_roles(uint8_t *body)
{
    for (unsigned i=0;i<body[6];i++) body[15+28*i]&=~3u;
    if (body[7]) body[8]=255;
}
