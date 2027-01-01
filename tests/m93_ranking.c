#define CONFIG_RADAR_FOURTEEN 1
#define CONFIG_RADAR_DISCOVERY 1
#define CONFIG_RADAR_RECYCLE 1
#define CONFIG_RADAR_BEHAVIOR 1
#define CONFIG_RADAR_RANKING 1
#include <assert.h>
#include <stdio.h>
#include "../firmware/m5/src/ranking.h"

static struct radar radar;
static struct pool pool;
static struct m9_board board;
static struct m9_ranking ranker;

static void prepare(int count)
{
    memset(&radar,0,sizeof radar);
    memset(&pool,0,sizeof pool);
    memset(&board,0,sizeof board);
    memset(&ranker,0,sizeof ranker);
    start_discovery(&radar);
    for (int i=0;i<count;i++) {
        observe_meter(&pool,&radar,(struct identity){100+i,11,1},0);
        complete_change(&pool,&radar,next_change(&pool,&radar,0),0,true,false);
        board.lanes[i].source=i+1;
    }
}

static void reading(int slot,int ms,int watts,int rpm)
{
    struct packet p={.ms=ms,.key=radar.m[slot].key,.data={16,ms/100,0,rpm}};
    le16(p.data+6,watts);
    receive_meter(&pool,&radar,slot,&p);
}

static const struct m9_group *run(int ms)
{
    m9_capture(&ranker,&radar,&pool,ms,true);
    m9_rank(&ranker,&radar,&board);
    return &ranker.group;
}

static void full_group(void)
{
    prepare(14);
    for (int i=0;i<14;i++) reading(i,900,10*(i+1),i==13?255:60+i);
    finish_pool(&pool,&radar,1000,true);
    reading(0,1400,0,60);
    const struct m9_group *g=run(1500);
    assert(g->tracked==14 && g->valid==14 && g->count==6);
    assert(g->watts==74 && g->mean==75 && g->rpm==66);
    assert(g->top[0].source==14 && g->top[5].source==9);
    // Even a low-power event beats the strongest ordinary rider.
    uint8_t badges[]={M9_JUMP|M9_PREVIEW,M9_DROP,M9_BLOW,M9_JUMP,M9_SPRINT,M9_STEP,M9_STEP};
    memcpy(board.badge,badges,sizeof badges);
    g=run(1600);
    const int expected[]={7,6,5,4,3,2};
    for (int i=0;i<6;i++) assert(g->top[i].source==expected[i]);
    assert(g->events==7 && g->watts==74 && g->mean==75);
    board.badge[6]=M9_HARD;
    g=run(1700);
    assert(g->events==6 && g->top[5].source==1);
    puts("PASS 14 riders, all-source AVG, zero W, missing rpm, events and Top 6");
}

static void blend(void)
{
    prepare(3);
    reading(0,900,400,90);
    reading(1,900,100,90);
    finish_pool(&pool,&radar,1000,true);
    reading(0,1400,100,90);
    reading(1,1400,401,90);
    reading(2,1400,249,90);
    const struct m9_group *g=run(1500);
    assert(g->top[0].source==2 && g->top[1].source==1);
    assert(g->top[2].mean==M9_NO_W && g->mean==250);
    reading(1,1600,400,90);
    g=run(1650);
    assert(g->top[0].source==2); // exact tie retains previous order
    reading(1,1700,399,90);
    g=run(1750);
    assert(g->top[0].source==1 && g->top[0].mean==400);
    puts("PASS half-watt ordering, tie retention, cold start and intra-second updates");
}

static void availability(void)
{
    prepare(3);
    reading(0,900,200,80);
    reading(1,900,500,100);
    radar.m[1].conflict=true;
    finish_pool(&pool,&radar,1000,true);
    const struct m9_group *g=run(1000);
    assert(g->valid==1 && g->watts==200 && g->mean==200 && g->rpm==80);
    g=run(3900);
    assert(!g->valid && !g->count && !g->top[0].source);
    assert(g->watts==M9_NO_W && g->mean==M9_NO_W && g->rpm==M9_NO_C);
    puts("PASS conflict isolation, stale exclusion and empty group");
}

static void freshness(void)
{
    prepare(2);
    reading(0,50,900,90);
    reading(1,1900,0,80);
    board.badge[0]=M9_SPRINT;
    reading(0,1990,65535,90);
    assert(run(2049)->valid==2);
    const struct m9_group *g=run(2050);
    assert(g->tracked==2 && g->valid==1 && !g->events && g->watts==0);
    reading(0,2100,300,90);
    assert(run(2100)->valid==2);
    prepare(14);
    for (int i=0;i<14;i++) { pool.slots[i].opened=10000; reading(i,20000,100,80); }
    m9_malformed(&board,&radar,0);
    assert(run(20100)->valid==13 && !radar.incomplete);
    const struct frame *fr=finish_pool(&pool,&radar,20200,true);
    m9_process(&board,m9_take(&board,&pool,&radar),fr,20200);
    assert(!board.lanes[0].count && board.lanes[1].count==1);
    assert(minute_watts(&radar,0)==M9_NO_W && minute_watts(&radar,1)==100);
    assert(pool.slots[0].state==TRACKING);
    reading(0,20300,0,80);
    assert(run(20300)->valid==14);
    puts("PASS stale power, valid zero, isolated malformed channel and recovery");
}

int main(void) { freshness(); full_group(); blend(); availability(); return 0; }
