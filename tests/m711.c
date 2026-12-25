#define CONFIG_RADAR_DISCOVERY 1
#include <assert.h>
#include "../firmware/m5/src/discovery.h"

int main(void)
{
    struct radar r={0};
    struct discovery d={0};
    struct identity a={111,11,1}, b={222,11,2};
    assert(authorize_pair(&d,&r,a,b));
    discover(&d,&r,b);
    discover(&d,&r,a);
    struct packet p={.key=b,.rssi=-75,.data={16,250}};
    struct frame *f;
    for (int s=1;s<=40;s++) {
        p.data[3]=s<=20?90:0;
        for (int j=0;j<4;j++) {
            p.ms=s*1000-800+j*250;
            if (!(j%2)) p.data[1]++;
            ingest(&r,&p);
        }
        f=finish_second(&r,s*1000,true);
        struct bucket *x=&f->b[0];
        assert(x->rx==4 && x->rx16==4 && x->raw_zero==4 && x->new_zero==2);
        assert(x->dup==2 && !x->late && x->samples==2 && x->n[0]==2);
        assert(f->mask==1 && f->valid==1 && f->value[0][0]==0 && f->value[0][1]==p.data[3]);
        uint8_t body[84];
        encode_snapshot(body,f,true);
        neutral_roles(body);
        assert(body[15]==(4|8|16|32) && !body[16] && !body[17] && body[18]==p.data[3]);
        assert(body[20]==0 && body[21]==3 && !(body[24]&32));
    }
    for (int s=41;s<=45;s++) {
        p.ms=s*1000-10;
        ingest(&r,&p);
        f=finish_second(&r,s*1000,true);
        assert(f->mask==1 && f->b[0].dup==1 && !f->b[0].new_zero);
    }
    assert(!f->valid && f->value[0][0]==-999);
    p.ms=45990;
    p.data[1]++;
    p.data[6]=p.data[7]=p.data[3]=255;
    ingest(&r,&p);
    f=finish_second(&r,46000,true);
    assert(f->mask==1 && !f->valid && !f->b[0].raw_zero);
    assert(finish_second(&r,48989,true)->mask==1);
    assert(finish_second(&r,48990,true)->mask==0);
    p.ms=49000;
    p.data[6]=p.data[7]=p.data[3]=0;
    ingest(&r,&p);
    f=finish_second(&r,50000,true);
    assert(f->valid==1 && f->b[0].new_zero==1 && f->value[0][0]==0);
}
