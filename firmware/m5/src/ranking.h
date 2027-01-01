#pragma once
#include "behavior_board.h"

enum { M9_TOP=6, M9_LIVE_MS=2000 };

struct m9_row {
    struct identity key;
    uint16_t source, watts, mean;
    uint8_t rpm, badge;
    uint8_t reception;
    int16_t rssi; // 256 when unavailable
};
struct m9_group {
    int64_t ms;
    uint16_t watts, mean;
    uint8_t rpm, tracked, valid, events, count;
    bool healthy, scan_down;
    struct m9_row top[M9_TOP];
};
struct m9_ranking {
    struct m9_group group;
    struct m9_row input[METER_LIMIT];
    uint16_t previous[METER_LIMIT];
    uint16_t cached_source[METER_LIMIT], cached_mean[METER_LIMIT];
    unsigned cached_head;
};

// Capture only mutable readings under the same lock as m9_take. Completed
// seconds, history resets and ranking are all owned by the main loop.
static inline void m9_capture(struct m9_ranking *rank,const struct radar *r,
                              const struct pool *pool,int64_t now,bool healthy)
{
    struct m9_group *g=&rank->group;
    *g=(struct m9_group){.ms=now,.healthy=healthy && !r->incomplete,
                         .watts=M9_NO_W,.mean=M9_NO_W,.rpm=M9_NO_C};
    for (int i=0;i<METER_LIMIT;i++) {
        const struct lease *s=&pool->slots[i];
        const struct meter *m=&r->m[i];
        struct m9_row *x=&rank->input[i];
        x->source=0;
        if (s->state!=TRACKING && s->state!=LOST) continue;
        g->tracked++;
        if (!g->healthy || s->state!=TRACKING || m->conflict || m->quarantined || m->stamp[0]<0 ||
            now-m->stamp[0]>=M9_LIVE_MS || now<m->stamp[0]) continue;
        *x=(struct m9_row){.source=s->source,.key=m->key,.watts=m->value[0],
                           .mean=M9_NO_W,.rpm=M9_NO_C,.rssi=256};
        if (now-m->stamp[0]>=1500) x->reception=1;
        if (m->stamp[1]>=0 && now>=m->stamp[1] && now-m->stamp[1]<M9_LIVE_MS) x->rpm=m->value[1];
        if (m->stamp[2]>=0 && now-m->stamp[2]<WINDOW_MS) x->rssi=m->value[2];
    }
}

static inline unsigned m9_priority(uint8_t badge)
{
    // Confirmed events, then previews, then all ordinary states.
    static const uint8_t priority[16]={[M9_STEP]=5,[M9_SPRINT]=4,[M9_JUMP]=3,
                                        [M9_BLOW]=2,[M9_DROP]=1};
    unsigned p=priority[badge&15];
    return p && !(badge&M9_PREVIEW)?p+5:p;
}

static inline unsigned m9_score2(const struct m9_row *x)
{
    // Twice the score keeps half-watt differences without floating point.
    return (unsigned)x->watts+(x->mean==M9_NO_W?x->watts:x->mean);
}

static inline bool m9_before(const struct m9_row *a,const struct m9_row *b,
                             const uint16_t *previous)
{
    unsigned ap=m9_priority(a->badge), bp=m9_priority(b->badge);
    if (ap!=bp) return ap>bp;
    unsigned aw=m9_score2(a), bw=m9_score2(b);
    if (aw!=bw) return aw>bw;
    for (int i=0;i<METER_LIMIT && previous[i];i++) {
        if (previous[i]==a->source) return true;
        if (previous[i]==b->source) return false;
    }
    return a->source<b->source;
}

static inline void m9_rank(struct m9_ranking *rank,const struct radar *r,const struct m9_board *board)
{
    struct m9_group *g=&rank->group;
    unsigned watts=0, means=0, rpm=0, nm=0, nc=0;
    uint8_t order[METER_LIMIT];
    if (rank->cached_head!=r->head) {
        memset(rank->cached_source,0,sizeof(rank->cached_source));
        rank->cached_head=r->head;
    }
    for (int i=0;i<METER_LIMIT;i++) {
        struct m9_row *x=&rank->input[i];
        if (!x->source) continue;
        if (rank->cached_source[i]!=x->source) {
            rank->cached_mean[i]=minute_watts(r,i);
            rank->cached_source[i]=x->source;
        }
        x->mean=rank->cached_mean[i];
        x->badge=board->lanes[i].source==x->source?board->badge[i]:0;
        watts+=x->watts;
        if (x->mean!=M9_NO_W) { means+=x->mean; nm++; }
        if (x->rpm!=M9_NO_C) { rpm+=x->rpm; nc++; }
        if (m9_priority(x->badge)) g->events++;
        int j=g->valid++;
        while (j && m9_before(x,&rank->input[order[j-1]],rank->previous)) {
            order[j]=order[j-1];
            j--;
        }
        order[j]=i;
    }
    if (!g->healthy) return;
    if (g->valid) g->watts=(watts+g->valid/2)/g->valid;
    if (nm) g->mean=(means+nm/2)/nm;
    if (nc) g->rpm=(rpm+nc/2)/nc;
    g->count=g->valid>M9_TOP?M9_TOP:g->valid;
    memset(rank->previous,0,sizeof(rank->previous));
    for (int j=0;j<g->valid;j++) {
        const struct m9_row *x=&rank->input[order[j]];
        rank->previous[j]=x->source;
        if (j<g->count) g->top[j]=*x;
    }
}
