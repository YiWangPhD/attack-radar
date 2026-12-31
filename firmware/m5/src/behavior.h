#pragma once
#include <stdint.h>
#include <stdbool.h>
#include <string.h>

// Public badge numbers coincide with UI1. Preview is a flag, never a 13th badge.
enum m9_code { M9_NONE, M9_EASY, M9_COAST, M9_HARD, M9_SPRINT, M9_JUMP,
               M9_STEP, M9_BLOW, M9_DROP, M9_LOAD, M9_STEADY, M9_GRIND, M9_SPIN };
enum { M9_NO_W=65535, M9_NO_C=255, M9_PREVIEW=64 };
struct m9_sec { uint16_t w; uint8_t c; };
struct m9_point { int64_t ms; uint16_t w; uint8_t counter; };
struct m9_run {
    int64_t start, deadline;
    int floor, base, samples;
    bool preview;
};
struct m9_lane {
    uint16_t source;
    struct m9_sec sec[32]; // 30 seconds plus two falling seconds
    unsigned head, count;
    uint8_t state;
    int64_t unlock, last_second;
    struct m9_point points[32];
    int used;
    struct m9_run high, jump;
    int64_t until[5], cool[5]; // codes 04..08
    int64_t platform_start;
    int platform_n, platform_min;
    unsigned decisions, evaluated;
};

static inline void m9_reset(struct m9_lane *l,uint16_t source)
{
    memset(l,0,sizeof(*l));
    l->source=source;
}

static inline struct m9_sec m9_at(const struct m9_lane *l,unsigned ago)
{
    return l->sec[(l->head-1-ago)&31];
}

static inline bool m9_cv(int n,int sum,int64_t squares,int percent)
{
    int64_t s2=(int64_t)sum*sum;
    return sum>0 && 10000*(n*squares-s2)<=percent*percent*s2;
}

static inline bool m9_strong(const struct m9_lane *l,unsigned ago,unsigned width,int mean)
{
    if (l->count<ago+width || m9_at(l,ago).w<200 || m9_at(l,ago).w==M9_NO_W) return false;
    int n=0, sum=0, high=0;
    for (unsigned i=0;i<width;i++) {
        int w=m9_at(l,ago+i).w;
        if (w==M9_NO_W) continue;
        n++; sum+=w; high+=w>=200;
    }
    return n>=(width==30?26:10) && sum>=mean*n && high*5>=4*n;
}

static inline bool m9_low_rpm(int c) { return c>=25 && c<=65; }

static inline int m9_state(struct m9_lane *l)
{
    l->decisions++;
    if (l->count<3) return M9_NONE;
    struct m9_sec x=m9_at(l,0);
    if (x.w==M9_NO_W) return M9_NONE;
    if (x.c!=M9_NO_C) {
        bool zero=true, pedal=true;
        int sum=0;
        for (int i=0;i<3;i++) {
            struct m9_sec s=m9_at(l,i);
            zero &= !s.w && !s.c;
            pedal &= s.w && s.c && s.w!=M9_NO_W && s.c!=M9_NO_C;
            sum+=s.w;
        }
        if (zero) return M9_COAST;
        if (pedal && sum<=300) return M9_EASY;
        if (l->count>=5 && ((m9_low_rpm(x.c) && x.w) || x.c>=105)) {
            int torque=0, fast=0;
            for (int i=0;i<5;i++) {
                struct m9_sec s=m9_at(l,i);
                if (s.w==M9_NO_W || s.c==M9_NO_C) { torque=fast=0; break; }
                torque+=m9_low_rpm(s.c) && 12000*s.w>=43981*s.c;
                fast+=s.c>=105 && s.w>=50;
            }
            if (m9_low_rpm(x.c) && torque>=4) return M9_GRIND;
            if (fast==5) return M9_SPIN;
        }
    }
    if (x.w>=200) {
        if (m9_strong(l,0,30,250)) return M9_LOAD;
        if (m9_strong(l,0,10,300)) return M9_HARD;
    }
    if (l->count>=30 && x.c!=M9_NO_C) {
        int n=0, w=0, c=0;
        int64_t ww=0, cc=0;
        for (int i=0;i<30;i++) {
            struct m9_sec s=m9_at(l,i);
            if (s.w==M9_NO_W || s.c==M9_NO_C) continue;
            n++; w+=s.w; c+=s.c; ww+=(int64_t)s.w*s.w; cc+=s.c*s.c;
        }
        if (n>=26 && w>=80*n && c>=50*n && m9_cv(n,w,ww,8) && m9_cv(n,c,cc,5))
            return M9_STEADY;
    }
    return M9_NONE;
}

static inline bool m9_fire(struct m9_lane *l,int code,int64_t now)
{
    int i=code-M9_SPRINT;
    if (l->cool[i]>now) return false;
    l->until[i]=now+3000;
    l->cool[i]=now+5000;
    return true;
}

static inline int m9_event(const struct m9_lane *l,int64_t now)
{
    static const int order[]={M9_STEP,M9_SPRINT,M9_JUMP,M9_BLOW,M9_DROP};
    int best=0;
    int64_t end=now;
    for (int i=0;i<5;i++) {
        int64_t t=l->until[order[i]-M9_SPRINT];
        if (t>end) { best=order[i]; end=t; }
    }
    if (!best && l->jump.preview && now<l->jump.deadline) return M9_PREVIEW|M9_JUMP;
    return best;
}

// Call after a complete second, or when an event stops masking an expired lock.
static inline int m9_display(struct m9_lane *l,int64_t now)
{
    int event=m9_event(l,now);
    if (event) return event;
    if (l->state && now>=l->unlock) l->state=0;
    if (!l->state && l->count && m9_at(l,0).w!=M9_NO_W &&
        l->evaluated!=l->head) {
        l->evaluated=l->head;
        l->state=m9_state(l);
        l->unlock=l->state?now+5000:0;
    }
    return l->state;
}

// Evaluate a falling edge only once both low readings exist. The preceding
// strength window ends at offset 2, independently of the visible state.
static inline bool m9_fall(struct m9_lane *l,int64_t now)
{
    if (l->count<10) return false;
    int a=m9_at(l,1).w, b=m9_at(l,0).w;
    if (a==M9_NO_W || b==M9_NO_W || m9_at(l,2).w-a<50) return false;
    int sum=0, peak=a>b?a:b;
    for (int j=2;j<10;j++) {
        int w=m9_at(l,j).w;
        if (w==M9_NO_W) return false;
        sum+=w;
    }
    if (sum<1200 || 8*(peak+100)>sum || 40*peak>3*sum) return false;
    bool strong=m9_strong(l,2,10,300) || m9_strong(l,2,30,250);
    for (int i=0;i<3;i++) l->until[i]=0;
    l->high=l->jump=(struct m9_run){0};
    l->platform_min=0;
    m9_fire(l,strong?M9_BLOW:M9_DROP,now);
    return true;
}

// Delay platform statistics by two buckets so a new step cannot raise its own floor.
static inline void m9_platform(struct m9_lane *l,int64_t now)
{
    if (!l->platform_min || now-l->platform_start<1000) return;
    int n=++l->platform_n-2;
    if (n>20 || m9_at(l,0).w<l->platform_min) { l->platform_min=0; return; }
    if (n<3 || m9_at(l,1).w-m9_at(l,2).w<50) return;
    int sum=0;
    int64_t squares=0;
    for (int i=2;i<n+2;i++) {
        int w=m9_at(l,i).w;
        sum+=w; squares+=(int64_t)w*w;
    }
    int low=m9_at(l,0).w;
    if (m9_at(l,1).w<low) low=m9_at(l,1).w;
    if (low*n>=sum+80*n && 4*low*n>=5*sum && m9_cv(n,sum,squares,12)) {
        m9_fire(l,M9_STEP,now);
        l->platform_min=0;
    }
}

static inline void m9_second(struct m9_lane *l,int64_t now,uint16_t w,uint8_t c)
{
    l->sec[l->head++&31]=(struct m9_sec){w,c};
    if (l->count<32) l->count++;
    l->last_second=now;
    if (w==M9_NO_W) {
        l->state=0;
        l->platform_min=0;
        memset(l->until,0,sizeof(l->until));
        l->jump.preview=false;
        return;
    }
    if (c==M9_NO_C && l->state!=M9_HARD && l->state!=M9_LOAD) l->state=0;
    if (!m9_fall(l,now)) m9_platform(l,now);
    m9_display(l,now);
}
