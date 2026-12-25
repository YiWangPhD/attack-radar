#pragma once
#include "snapshot.h"

// Accessed under the radar lock. Slots are reserved until reboot so a
// returning meter cannot inherit another rider's history or short number.
struct discovery {
    struct identity approved[2];
    struct identity pending[2];
    unsigned seen, opened;
};

static inline bool authorize_pair(struct discovery *d,struct radar *r,
                                  struct identity a,struct identity b)
{
    if (r->bound || !allowed(a) || !allowed(b) || a.num==b.num) return false;
    *d=(struct discovery){.approved={a,b}};
    for (int i=0;i<2;i++) {
        struct meter *m=&r->m[i];
        *m=(struct meter){.last=-1,.event=-1,.stamp={-1,-1,-1}};
        reset_bucket(&m->current);
    }
    r->bound=true;
    return true;
}

static inline void discover(struct discovery *d,struct radar *r,struct identity k)
{
    if (!r->bound || !allowed(k)) return;
    for (unsigned i=0;i<d->seen;i++) {
        if (d->pending[i].num!=k.num) continue;
        if (!same_key(d->pending[i],k)) r->m[i].conflict=true;
        return;
    }
    if (d->seen>=2 || (!same_key(k,d->approved[0]) && !same_key(k,d->approved[1]))) return;
    d->pending[d->seen]=k;
    r->m[d->seen++].key=k;
}

// No board-side self assignment. The Edge resolves its current meter.
static inline void neutral_roles(uint8_t *body)
{
    for (unsigned i=0;i<body[6];i++) body[15+28*i]&=~3u;
    if (body[7]) body[8]=255;
}
