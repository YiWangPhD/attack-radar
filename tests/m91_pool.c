#define CONFIG_RADAR_FOURTEEN 1
#define CONFIG_RADAR_DISCOVERY 1
#define CONFIG_RADAR_RECYCLE 1
#include <assert.h>
#include <stdio.h>
#include "../firmware/m5/src/recycle.h"

static struct radar r;
static struct pool p;
static struct identity id(unsigned n) { return (struct identity){100+n,11,1}; }

static void sample(unsigned slot,unsigned n,int64_t t,unsigned page,unsigned event,unsigned w)
{
    struct packet packet={.key=id(n),.ms=t,.rssi=-60,.data={page,event,0,85}};
    le16(packet.data+6,w);
    receive_meter(&p,&r,slot,&packet);
}

static void setup(void)
{
    memset(&r,0,sizeof(r));
    memset(&p,0,sizeof(p));
    start_discovery(&r);
    for (unsigned i=0;i<14;i++) {
        observe_meter(&p,&r,id(i),0);
        struct change c=next_change(&p,&r,0);
        assert(c.op==OPENING && c.source==i+1 && c.slot==i);
        complete_change(&p,&r,c,0,true,false);
    }
}

static void full_pool(void)
{
    setup();
    for (unsigned i=0;i<14;i++) sample(i,i,100,16,250,400);
    finish_pool(&p,&r,1000,true);
    observe_meter(&p,&r,id(14),2000);
    observe_meter(&p,&r,id(14),3000);
    observe_meter(&p,&r,id(15),3000);
    assert(p.waiting==2 && !next_change(&p,&r,3000).source);
    sample(0,0,4100,16,250,333); // same counter even after a radio gap
    sample(0,0,4200,16,249,333);
    sample(0,0,4500,16,251,65535);
    sample(0,0,5000,82,252,0);
    assert(r.m[0].stamp[0]==100);
    age_slot(&p,&r,0,5099);
    assert(p.slots[0].state==TRACKING);
    assert(finish_pool(&p,&r,5100,true)->last[0]==-1);
    assert(p.slots[0].state==LOST);
    sample(1,1,5200,16,251,0);
    assert(p.slots[1].state==TRACKING && p.slots[1].source==2);
    for (unsigned i=1;i<14;i++) sample(i,i,15000,16,0,0); // wrap, valid coasting
    assert(!next_change(&p,&r,15099).source);
    struct change close=next_change(&p,&r,15100);
    assert(close.op==CLOSING && close.slot==0);
    complete_change(&p,&r,close,15100,false,false);
    sample(0,0,15101,16,252,600);
    assert(r.m[0].stamp[0]==100 && !next_change(&p,&r,15149).source);
    struct change poll=next_change(&p,&r,15150);
    assert(poll.poll_only && poll.source==close.source);
    complete_change(&p,&r,poll,15150,true,false);
    assert(p.released==1 && minute_watts(&r,0)==UINT16_MAX && minute_watts(&r,1)==400);
    struct change add=next_change(&p,&r,15151);
    assert(add.slot==0 && add.source==15 && same_key(add.key,id(14)));
    complete_change(&p,&r,add,15152,true,false);
    complete_change(&p,&r,close,15153,true,false); // stale completion
    sample(0,0,15155,16,253,600); // stale RX
    assert(r.m[0].last==-1 && !r.m[0].conflict && p.slots[0].source==15);
    sample(0,14,15200,16,250,120);
    assert(finish_pool(&p,&r,16000,true)->valid==14);
    assert(minute_watts(&r,0)==120 && p.waiting==1);
    puts("PASS 14+2, duplicate/late/invalid pages, zero watts, close and replacement");
}

static void timeout_and_retry(void)
{
    setup();
    observe_meter(&p,&r,id(17),0);
    assert(finish_pool(&p,&r,5000,true)->visible==0);
    assert(p.slots[0].state==LOST);
    for (unsigned i=1;i<14;i++) sample(i,i,14000,16,1,0);
    sample(0,0,15000,16,1,100); // first power arrived too late
    struct change close=next_change(&p,&r,15000);
    assert(close.op==CLOSING && p.waiting==0 && r.m[0].last==-1);
    complete_change(&p,&r,close,15000,false,true);
    observe_meter(&p,&r,id(20),15100);
    assert(!next_change(&p,&r,15499).source && p.failures==1);
    complete_change(&p,&r,next_change(&p,&r,15500),15500,true,false);
    struct change open=next_change(&p,&r,15501);
    assert(open.op==OPENING);
    complete_change(&p,&r,open,15502,false,true);
    assert(p.slots[0].state==CLOSING && p.failures==2);
    assert(next_change(&p,&r,16002).op==CLOSING);
    assert(p.slots[1].state==TRACKING);
    puts("PASS no initial W, stale queue, failed open/close isolated and retried");
}

int main(void)
{
    full_pool();
    timeout_and_retry();
    return 0;
}
