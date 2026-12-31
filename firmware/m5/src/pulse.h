#pragma once
#include "behavior.h"

static inline int m9_median(int *v,int n)
{
    for (int i=1;i<n;i++) {
        int x=v[i], j=i;
        while (j && v[j-1]>x) { v[j]=v[j-1]; j--; }
        v[j]=x;
    }
    return (v[n/2]+v[(n-1)/2]+1)/2;
}

// The newest point is included for period detection but excluded from the baseline.
static inline int m9_period(const struct m9_lane *l)
{
    int gaps[7], n=0;
    for (int i=l->used-1;i>0 && i>=l->used-7;i--) {
        int d=l->points[i].ms-l->points[i-1].ms;
        if (d>=100 && d<=1250) gaps[n++]=d;
    }
    if (!n) return 250;
    int t=m9_median(gaps,n);
    if (n==1 && !(t>=400 && t<=600) && !(t>=880 && t<=1120)) return 250;
    return t<375?250:t<750?500:1000;
}

static inline int m9_baseline(const struct m9_lane *l,int64_t now)
{
    if (l->used<3 || now-l->points[0].ms<1500) return -1;
    int total[6]={0}, count[6]={0}, n=0;
    for (int i=0;i<l->used-1;i++) {
        int j=(now-l->points[i].ms-1)/1000;
        total[j]+=l->points[i].w;
        count[j]++;
    }
    for (int i=0;i<6;i++)
        if (count[i]) total[n++]=(total[i]+count[i]/2)/count[i];
    return n<2?-1:m9_median(total,n);
}

static inline bool m9_near(int x,int target,int margin)
{
    return x>=target-margin && x<=target+margin;
}

// M9.2 recovery needs counter evidence, never just an elapsed timer.
static inline bool m9_bridge(const struct m9_lane *l,const struct m9_run *r,bool jump)
{
    const struct m9_point *v=l->points;
    int k=l->used-r->samples;
    if (k<1 || r->samples<3 || v[k].ms!=r->start || v[k-1].w>=r->floor) return false;
    int span=v[l->used-1].ms-r->start;
    if (span<1100) return false;
    bool all_one=true, fast=true;
    int ticks[32], nt=0, steps=0;
    for (int i=k;i<l->used;i++) {
        int delta=(uint8_t)(v[i].counter-v[i-1].counter);
        int dt=v[i].ms-v[i-1].ms;
        if (!delta || delta>7) return false;
        if (delta==1) ticks[nt++]=dt; else all_one=false;
        if (!m9_near(dt,250*delta,110) || (i>k && dt>800)) fast=false;
        if (i>k) steps+=delta;
    }
    if (!all_one)
        return !jump && fast && span>=1400 && r->samples>=5 && steps>=6 &&
               nt>=2 && m9_near(m9_median(ticks,nt),250,40);
    for (int period=1000;period>=(jump?1000:500);period-=500) {
        if (r->samples<(period==1000?3:4) || ticks[0]<period+150 ||
            ticks[1]>period-150 || !m9_near(ticks[0]+ticks[1],2*period,100)) continue;
        int prior=0;
        for (int i=k-1;i>0 && i>=k-4;i--)
            prior+=(uint8_t)(v[i].counter-v[i-1].counter)==1 &&
                   m9_near(v[i].ms-v[i-1].ms,period,80);
        bool regular=true;
        for (int i=2;i<nt;i++) regular &= m9_near(ticks[i],period,100);
        if (prior>=2 && regular) return true;
    }
    return false;
}

static inline void m9_expire(struct m9_lane *l,int64_t now)
{
    if (l->jump.deadline && now>=l->jump.deadline) l->jump=(struct m9_run){0};
    if (l->used && now-l->points[l->used-1].ms>1800) {
        l->used=0;
        l->high=l->jump=(struct m9_run){0};
        l->until[0]=l->until[1]=0;
        l->platform_min=0;
        l->state=0;
        l->evaluated=l->head;
    }
}

static inline bool m9_armed(const struct m9_lane *l)
{
    for (int i=l->used-2;i>=0;i--) {
        if (l->points[i].w>=500) return false;
        if (i>0 && l->points[i].w<450 && l->points[i-1].w<450) return true;
    }
    return true;
}

static inline void m9_run_point(struct m9_lane *l,int code,int period)
{
    bool jump=code==M9_JUMP;
    struct m9_run *r=jump?&l->jump:&l->high;
    const struct m9_point *p=&l->points[l->used-1];
    int64_t now=p->ms;
    if (now<l->cool[code-M9_SPRINT]) return;
    if (r->samples && p->w<r->floor) *r=(struct m9_run){0};
    if (!r->samples) {
        int floor=500, base=0;
        if (jump) {
            if (l->used<2 || p->w-p[-1].w<50) return;
            base=m9_baseline(l,now);
            if (base<0) return;
            floor=base+100;
            if (floor<200) floor=200;
            if (floor<(3*base+1)/2) floor=(3*base+1)/2;
            if (p->w<floor) return;
        } else if (p->w<500 || !m9_armed(l)) return;
        *r=(struct m9_run){.start=now,.floor=floor,.base=base};
    }
    r->samples++;
    int span=now-r->start, duration=jump?3000:2000;
    if (span>duration+1250) { *r=(struct m9_run){0}; return; }
    int need=(3*(duration/period)+4)/5;
    bool enough=r->samples>=2 && r->samples>=need && span>=duration-period-90;
    if (enough || (!jump && m9_bridge(l,r,false))) {
        m9_fire(l,code,now);
        if (jump && !l->platform_min) {
            l->platform_start=now;
            l->platform_min=r->base+80;
            l->platform_n=0;
        }
        *r=(struct m9_run){0};
    } else if (jump && r->samples>=2) {
        if (!r->deadline && span>=(period==1000?1000:1250)-90) r->deadline=now+2000;
        if (r->deadline-now>=250 && r->samples>=3 && (span>=1800 || m9_bridge(l,r,true)))
            r->preview=true;
    }
}

static inline void m9_power(struct m9_lane *l,struct m9_point p)
{
    if (p.w==M9_NO_W || (l->used && p.ms<=l->points[l->used-1].ms)) return;
    m9_expire(l,p.ms);
    int skip=l->used==32?1:0;
    while (skip<l->used && p.ms-l->points[skip].ms>6000) skip++;
    if (skip) {
        l->used-=skip;
        memmove(l->points,l->points+skip,l->used*sizeof(p));
    }
    l->points[l->used++]=p;
    int period=m9_period(l);
    m9_run_point(l,M9_SPRINT,period);
    m9_run_point(l,M9_JUMP,period);
}
