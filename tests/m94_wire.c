#define CONFIG_RADAR_FOURTEEN 1
#define CONFIG_RADAR_DISCOVERY 1
#define CONFIG_RADAR_RECYCLE 1
#define CONFIG_RADAR_BEHAVIOR 1
#define CONFIG_RADAR_RANKING 1
#define CONFIG_RADAR_BLE_V5 1
#include <assert.h>
#include <stdio.h>
#include "../firmware/m5/src/wire_v5.h"

static void hex(const uint8_t *p,unsigned n)
{
    for (unsigned i=0;i<n;i++) printf("%02x",p[i]);
    puts("");
}

static struct m9_row rider(int id,int w,int mean,int rpm,int badge,int rx)
{
    return (struct m9_row){.key={1000+id,11,1},.source=id,.watts=w,.mean=mean,
                           .rpm=rpm,.badge=badge,.reception=rx};
}

// Construct rank results independently from the frozen Python packet encoder.
static struct v5_frame emit(struct m9_group *g,int i,int tracked,int events,
                            int n,int w,int mean,int rpm)
{
    g->healthy=true;
    g->ms=60000+i*500;
    g->count=n;
    g->valid=g->tracked=tracked;
    g->events=events;
    g->watts=w; g->mean=mean; g->rpm=rpm;
    struct v5_frame frame;
    v5_encode(&frame,g,1234,(uint16_t)(65534+i));
    for (int j=0;j<frame.total;j++) hex(frame.part[j],20);
    return frame;
}

int main(void)
{
    uint8_t status[12];
    v5_status(status,1234);
    hex(status,12);
    struct m9_group g={0};
    struct v5_frame empty=emit(&g,0,0,0,0,M9_NO_W,M9_NO_W,M9_NO_C);
    g.top[0]=rider(7,620,220,112,M9_SPRINT,0);
    g.top[1]=rider(1,380,205,92,M9_JUMP,0);
    g.top[2]=rider(12,340,320,87,M9_LOAD,0);
    g.top[3]=rider(3,300,250,60,M9_GRIND,0);
    g.top[4]=rider(5,225,220,89,M9_STEADY,1);
    g.top[5]=rider(6,180,180,80,0,0);
    struct v5_frame full=emit(&g,1,14,2,6,270,231,91);
    g.top[0]=rider(3,490,270,98,M9_STEP,0);
    g.top[1]=rider(7,415,230,95,M9_JUMP|M9_PREVIEW,0);
    g.top[3]=g.top[4]; g.top[4]=g.top[5]; g.top[5]=rider(9,150,160,75,0,0);
    emit(&g,2,14,2,6,268,232,89);
    g.top[0]=rider(3,510,270,99,M9_STEP,0);
    emit(&g,3,14,2,6,272,232,90);
    g.top[0]=rider(5,0,197,0,M9_COAST,0);
    g.top[1]=rider(7,0,175,M9_NO_C,0,1);
    emit(&g,4,2,0,2,0,186,0);
    for (int i=0;i<6;i++) g.top[i]=rider(i+2,538-i,250,106,M9_SPRINT,0);
    struct v5_frame latest=emit(&g,5,9,8,6,511,246,101);

    int64_t last=0;
    uint16_t seq;
    assert(!v5_tick(499,&last,&seq));
    assert(v5_tick(500,&last,&seq) && seq==0);
    assert(!v5_tick(999,&last,&seq));
    assert(v5_tick(1000,&last,&seq) && seq==1);
    assert(v5_tick(2001,&last,&seq) && seq==3);
    assert(v5_tick(65537LL*500,&last,&seq) && seq==0);

    struct v5_queue q={0};
    assert(!v5_offer(&q,&full));
    assert(!v5_advance(&q,false));
    assert(!v5_offer(&q,&empty));
    assert(v5_offer(&q,&latest));
    assert(q.index==1 && !memcmp(q.active.part[1],full.part[1],20));
    for (int i=1;i<8;i++) {
        assert(!memcmp(q.active.part[i],full.part[i],20));
        assert(v5_advance(&q,false)==(i==7));
    }
    assert(!q.index && !memcmp(&q.active,&latest,sizeof latest));
    assert(v5_advance(&q,true) && !q.active.total);
    return 0;
}
