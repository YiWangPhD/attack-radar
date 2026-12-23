#include <assert.h>
#include "../firmware/m4/src/meter.h"

int main(void)
{
    static struct radar r;
    struct identity a={123,11,5}, b={456,11,6};
    struct packet p={.ms=50,.key=a,.data={16,255,0,80,0,0,44,1},.rssi=-51};
    ingest(&r,&p);
    assert(!r.m[0].current.rx);
    assert(bind_sources(&r,a,(struct identity){0}));
    ingest(&r,&p);
    struct frame *only=finish_second(&r,1000,true);
    assert(only->mask==1 && only->valid==1 && !only->peers);
    assert(!bind_pair(&r,a,(struct identity){0}));
    assert(!bind_pair(&r,a,a) && !bind_pair(&r,a,(struct identity){65535,11,2}));
    assert(bind_pair(&r,a,b));
    p.key.num=789;
    ingest(&r,&p);
    p.key=a;
    ingest(&r,&p);
    p.ms=100; ingest(&r,&p);
    p.key=b; p.data[6]=p.data[7]=p.data[3]=0; p.rssi=256;
    ingest(&r,&p);
    struct frame *f=finish_second(&r,1000,true);
    assert(f->visible==2 && f->peers==1 && f->valid==2 && f->mask==3);
    assert(f->b[0].rx==2 && f->b[0].samples==1 && f->b[0].sum[0]==300);
    assert(f->b[0].sum[2]==-102 && f->stamp[0][0]==50 && f->stamp[0][2]==100);
    assert(f->value[1][0]==0 && f->value[1][1]==0 && f->value[1][2]==-999);
    p.key=a; p.ms=1100; p.data[1]=0; p.data[3]=255;
    ingest(&r,&p);
    p.data[1]=254; ingest(&r,&p);
    p.data[0]=80; ingest(&r,&p);
    f=finish_second(&r,2000,true);
    assert(f->b[0].samples==1 && f->value[0][0]==0 && f->value[0][1]==80);
    assert(f->b[0].event==-1 && f->b[0].pages[10]==1 && (f->b[0].quality&LATE));
    finish_second(&r,3000,true);
    p.ms=3900; ingest(&r,&p);
    f=finish_second(&r,4000,true);
    assert(f->visible==1 && !f->peers && f->valid==1 && f->value[0][1]==-999);
    f=finish_second(&r,4100,true);
    assert(f->valid==0 && f->visible==1);
    p.key=b; p.ms=4200; p.data[0]=16; p.data[1]=255; p.data[6]=p.data[7]=255;
    ingest(&r,&p);
    f=finish_second(&r,5000,true);
    assert(f->visible==2 && !f->valid && (f->b[1].quality&BAD_W));
    p.key.tx++; ingest(&r,&p);
    f=finish_second(&r,6000,true);
    assert(f->visible==-1 && (f->b[1].quality&CONFLICT) && !f->b[1].rx);
    assert(bind_pair(&r,a,b));
    assert(finish_second(&r,1000,false)->visible==-1);
    for (int i=2;i<=70;i++) assert(finish_second(&r,i*1000,true)->visible==0);
    assert(r.history[r.head%64].end==7000);
    return 0;
}
