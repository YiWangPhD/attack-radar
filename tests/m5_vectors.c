#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "../firmware/m5/src/receiver_name.h"
#include "../firmware/m5/src/discovery.h"

static struct radar r;
static bool mapped, dynamic;

static void output(unsigned seq,int64_t now,bool healthy)
{
    uint8_t body[BODY_SIZE],packet[20];
    struct frame *f=finish_second(&r,now,healthy);
    encode_snapshot(body,f,healthy);
    if (mapped) append_map(body,&r,42);
    if (dynamic) neutral_roles(body);
    for (int i=0;i<fragment_count(body);i++) {
        fragment(packet,body,42,seq,i);
        for (int j=0;j<20;j++) printf("%02x",packet[j]);
        puts("");
    }
}

int main(int argc,char **argv)
{
    struct identity a={111,11,5}, b={222,11,6};
#ifdef CONFIG_RADAR_FOURTEEN
    char id[9], again[9], other[9];
    radar_name(id,1,2);
    radar_name(again,1,2);
    radar_name(other,1,3);
    assert(!strcmp(id,again) && strcmp(id,other));
    assert(!strncmp(id,"AR",2) && strlen(id)==8 && strspn(id+2,"0123456789ABCDEF")==6);
    radar_name(other,2,2);
    assert(strcmp(id,other));
    struct discovery auto14={0};
    start_automatic(&auto14,&r);
    mapped=dynamic=true;
    output(30,1000,true);
    for (int n=1;n<=14;n++) {
        struct identity key={1000+n,11,n};
        discover(&auto14,&r,key);
        discover(&auto14,&r,key);
        assert(auto14.seen==n);
        for (int j=1;j<=n;j++) {
            struct packet p={.ms=900+1000*n,.key={1000+j,11,j},.rssi=-60-j,
                             .data={16,n,0,80+j}};
            le16(p.data+6,20*j);
            ingest(&r,&p);
        }
        output(30+n,1000+1000*n,true);
    }
    discover(&auto14,&r,(struct identity){1015,11,15});
    assert(auto14.seen==14 && r.m[13].key.num==1014);
    output(45,18000,true);
    assert(minute_watts(&r,13)==280);
    struct packet zero={.key={1014,11,14},.ms=18900,.data={16,15}};
    ingest(&r,&zero);
    ingest(&r,&zero);
    finish_second(&r,19000,true);
    assert(minute_watts(&r,13)==140);
    finish_second(&r,75000,true);
    assert(minute_watts(&r,13)==0);
    finish_second(&r,79000,true);
    assert(minute_watts(&r,13)==65535);
    return 0;
#endif
#ifdef CONFIG_RADAR_FOUR
    struct discovery roster={0};
    struct identity keys[]={a,b,{333,11,7},{444,11,8}};
    mapped=dynamic=true;
    assert(!authorize_list(&roster,&r,keys,5));
    if (argc>1 && !strcmp(argv[1],"auto")) {
        start_automatic(&roster,&r);
        assert(r.bound && roster.automatic && !roster.seen);
        assert(!authorize_list(&roster,&r,keys,4));
        discover(&roster,&r,(struct identity){111,120,5});
        discover(&roster,&r,(struct identity){65535,11,5});
        discover(&roster,&r,(struct identity){111,11,0});
        assert(!roster.seen);
    } else {
        assert(authorize_list(&roster,&r,keys,4));
    }
    output(20,1000,true);
    // Reverse order, including a zero watt rider and a missing cadence.
    for (int j=3;j>=0;j--) {
        discover(&roster,&r,keys[j]);
        discover(&roster,&r,keys[j]);
        assert(same_key(r.m[3-j].key,keys[j]));
        if (!roster.automatic) assert(member(&roster,r.m[3-j].key)==j);
    }
    discover(&roster,&r,(struct identity){555,11,9});
    assert(roster.seen==4 && r.m[3].key.num==111);
    for (int t=2;t<=6;t++) {
        for (int j=0;j<4;j++) {
            if (j==1 && t>2 && t<6) continue;
            struct packet p={.ms=t*1000-100,.key=keys[j],.rssi=-60-j,
                .data={16,t,0,j==2?255:80+j}};
            le16(p.data+6,100*j);
            ingest(&r,&p);
        }
        output(19+t,t*1000,true);
    }
    discover(&roster,&r,(struct identity){444,11,1});
    assert(r.m[0].conflict && !r.m[1].conflict);
    return 0;
#endif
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
