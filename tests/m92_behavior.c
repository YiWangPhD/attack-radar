#define CONFIG_RADAR_FOURTEEN 1
#define CONFIG_RADAR_DISCOVERY 1
#define CONFIG_RADAR_RECYCLE 1
#define CONFIG_RADAR_BEHAVIOR 1
#include <assert.h>
#include <stdio.h>
#include "../firmware/m5/src/behavior_board.h"

static struct m9_lane lane;
static void hold(int n,int w,int c)
{
    for (int i=0;i<n;i++) m9_second(&lane,lane.last_second+1000,w,c);
}
static int show(void) { return m9_display(&lane,lane.last_second); }

static void states(void)
{
    const int cases[][4]={
        {3,80,70,1},{3,0,0,2},{10,305,90,3},{30,270,90,9},
        {30,180,90,10},{5,260,55,11},{5,150,110,12}
    };
    for (unsigned i=0;i<7;i++) {
        m9_reset(&lane,1);
        hold(cases[i][0],cases[i][1],cases[i][2]);
        assert(show()==cases[i][3]);
    }
    m9_reset(&lane,1);
    hold(3,0,0);
    unsigned calls=lane.decisions;
    hold(4,90,80);
    assert(show()==M9_COAST && lane.decisions==calls);
    hold(1,90,80);
    assert(show()==M9_EASY && lane.decisions==calls+1);
    hold(1,90,M9_NO_C);
    assert(!show());
    puts("PASS 7 states, short circuit, 5 s expiry and missing cadence");
}

static void attacks(void)
{
    m9_reset(&lane,1);
    hold(3,90,80);
    for (int i=0;i<12;i++) m9_power(&lane,(struct m9_point){250*i,90,i});
    for (int i=12;i<=19;i++) m9_power(&lane,(struct m9_point){250*i,600,i});
    assert(m9_display(&lane,4750)==M9_SPRINT && lane.unlock==8000);
    hold(4,0,0);
    assert(m9_display(&lane,7750)==M9_EASY);
    assert(m9_fire(&lane,M9_STEP,7900));
    hold(3,0,0);
    assert(show()==M9_STEP && lane.unlock==8000);
    assert(m9_display(&lane,10900)==M9_COAST && lane.unlock==15900);

    m9_reset(&lane,1);
    for (int i=0;i<12;i++) m9_power(&lane,(struct m9_point){250*i,150,i});
    for (int i=12;i<=20;i++) m9_power(&lane,(struct m9_point){250*i,300,i});
    assert(m9_event(&lane,5000)==(M9_PREVIEW|M9_JUMP));
    m9_power(&lane,(struct m9_point){5250,150,21});
    assert(!m9_event(&lane,5250));

    m9_reset(&lane,1);
    for (int i=0;i<16;i++) {
        int w=i<4?150:i<14?300:450;
        m9_power(&lane,(struct m9_point){i*1000+100,w,i});
        hold(1,w,85);
        if (i==6) assert(show()==M9_JUMP);
    }
    assert(show()==M9_STEP);
    puts("PASS sprint interrupts lock, jump preview withdrawal, 1 Hz jump and second step");
}

static void falls(void)
{
    m9_reset(&lane,1);
    hold(8,200,90); hold(2,80,90);
    assert(show()==M9_DROP);
    m9_reset(&lane,1);
    hold(30,270,55);
    assert(show()==M9_GRIND);
    hold(2,80,90);
    assert(show()==M9_BLOW);
    m9_reset(&lane,1);
    hold(10,320,85); hold(1,M9_NO_W,M9_NO_C); hold(2,0,0);
    assert(!show());
    puts("PASS drop vs blow under grind badge, missing power does not imply drop");
}

static void board(void)
{
    static struct m9_board b;
    static struct radar r;
    struct pool p={0};
    start_discovery(&r);
    for (unsigned i=0;i<14;i++) {
        observe_meter(&p,&r,(struct identity){100+i,11,1},0);
        complete_change(&p,&r,next_change(&p,&r,0),0,true,false);
    }
    for (int t=1;t<=3;t++) {
        for (int i=0;i<14;i++) {
            struct packet x={.key=r.m[i].key,.ms=t*1000-100,.data={16,t,0,80,0,0,80}};
            m9_receive(&b,&p,&r,i,&x);
            m9_receive(&b,&p,&r,i,&x);
        }
        struct frame *f=finish_pool(&p,&r,t*1000,true);
        m9_process(&b,m9_take(&b,&p,&r),f,t*1000);
    }
    for (int i=0;i<14;i++) assert(b.badge[i]==M9_EASY && b.lanes[i].used==3);
    p.slots[0].source=15;
    m9_process(&b,m9_take(&b,&p,&r),NULL,3010);
    assert(!b.badge[0] && !b.lanes[0].count && b.badge[1]==M9_EASY);
    r.m[2].conflict=true;
    struct packet good={.key=r.m[1].key,.ms=3900,.data={16,4,0,80,0,0,80}};
    m9_receive(&b,&p,&r,1,&good);
    struct frame *f=finish_pool(&p,&r,4000,true);
    assert(f->visible<0);
    m9_process(&b,m9_take(&b,&p,&r),f,4000);
    assert(!b.badge[2] && b.badge[1]==M9_EASY);
    printf("PASS 14 sources, duplicate packets and identity reset (%zu bytes)\n",sizeof(b));
}

int main(void) { states(); attacks(); falls(); board(); return 0; }
