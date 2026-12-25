#include <assert.h>
#include <stdio.h>
#include "../firmware/m5/src/discovery.h"

static struct radar r;
static bool mapped, dynamic;

static void output(unsigned seq,int64_t now,bool healthy)
{
    uint8_t body[84],packet[20];
    struct frame *f=finish_second(&r,now,healthy);
    encode_snapshot(body,f,healthy);
    if (mapped) append_map(body,&r,42);
    if (dynamic) neutral_roles(body);
    for (int i=0;i<body[0]+2*body[6];i++) {
        fragment(packet,body,42,seq,i);
        for (int j=0;j<20;j++) printf("%02x",packet[j]);
        puts("");
    }
}

int main(int argc,char **argv)
{
    struct identity a={111,11,5}, b={222,11,6};
    mapped=argc>1;
    dynamic=mapped && !strcmp(argv[1],"discover");
    if (dynamic) {
        struct discovery d={0};
        struct identity other={333,11,5}, conflict={222,11,7};
        discover(&d,&r,a);
        assert(!d.seen && !authorize_pair(&d,&r,a,a));
        assert(authorize_pair(&d,&r,a,b) && !authorize_pair(&d,&r,b,a));
        discover(&d,&r,other);
        discover(&d,&r,(struct identity){111,120,5});
        assert(!d.seen);
        output(8,1000,true);
        discover(&d,&r,b);
        discover(&d,&r,b);
        assert(d.seen==1 && same_key(r.m[0].key,b) && r.m[0].last==-1);
        struct packet first={.ms=1999,.key=b,.data={16,1,0,84,0,0,80,0},.rssi=-68};
        ingest(&r,&first);
        output(9,2000,true);
        discover(&d,&r,a);
        assert(d.seen==2 && same_key(r.m[1].key,a));
        simulate(&r,3000,10);
        output(10,3000,true);
        output(11,7000,true);
        discover(&d,&r,b);
        assert(d.seen==2 && same_key(r.m[0].key,b));
        first.ms=7900;
        ingest(&r,&first);
        output(12,8000,true);
        discover(&d,&r,conflict);
        assert(r.m[0].conflict && !r.m[1].conflict);
        output(14,9000,true);
        return 0;
    }
    if (mapped && !strcmp(argv[1],"swap")) {
        struct identity tmp=a; a=b; b=tmp;
    }
    assert(bind_pair(&r,a,b));
    output(8,1000,true);
    simulate(&r,2000,9);
    output(9,2000,true);
    struct packet p={.ms=2999,.key=b,.data={16,9},.rssi=-60};
    ingest(&r,&p);
    output(10,3000,true);
    p.ms=4900; p.data[0]=18; p.rssi=256; ingest(&r,&p);
    output(11,5000,true);
    p.ms=5900; p.data[0]=16; p.data[1]=10;
    p.data[3]=p.data[6]=p.data[7]=255;
    ingest(&r,&p);
    output(12,6000,true);
    r.incomplete=true;
    output(13,7000,true);
    p.key.tx++; ingest(&r,&p);
    output(14,8000,true);
    output(15,9000,false);
    return 0;
}
