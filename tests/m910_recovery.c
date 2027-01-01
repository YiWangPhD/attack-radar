#define CONFIG_RADAR_FOURTEEN 1
#define CONFIG_RADAR_DISCOVERY 1
#define CONFIG_RADAR_RECYCLE 1
#define CONFIG_RADAR_BEHAVIOR 1
#define CONFIG_RADAR_RANKING 1
#define CONFIG_RADAR_BLE_V5 1
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include "../firmware/m5/src/wire_v5.h"

// Drive the production workers with a deterministic clock and radio responses.
typedef int atomic_t;
typedef int k_spinlock_key_t;
struct k_spinlock { int unused; };
struct k_work { int unused; };
#define atomic_set(a,v) (*(a)=(v))
#define atomic_clear(a) atomic_set(a,0)
#define atomic_get(a) (*(a))
#define atomic_inc(a) (++*(a))
#define atomic_cas(a,x,y) (*(a)==(x)?(*(a)=(y),true):false)
#define MIN(a,b) ((a)<(b)?(a):(b))
#define ARG_UNUSED(x) (void)(x)
#define K_WORK_DELAYABLE_DEFINE(name,fn) struct k_work name
#define k_spin_lock(l) ((void)(l),0)
#define k_spin_unlock(l,k) (void)(k)
#define k_work_schedule(w,t) (void)(w)
enum { STATUS_CHANNEL_STATE_MASK=3, STATUS_ASSIGNED_CHANNEL=1, STATUS_SEARCHING_CHANNEL=2 };
static int closed, opens, state, subscribed, status_pending, linked=1;
static int ant_channel_status_get(int ch,uint8_t *s) { *s=state; return state<0; }
static int ant_channel_open(int ch) { assert(!ch); opens++; return 0; }
#include "../firmware/m5/src/scan_recovery.inc"

static uint8_t info[12];
static uint16_t session=42;
static struct { int attrs[6]; } gatt_radar;
static int64_t clock_ms;
static int64_t k_uptime_get(void) { return clock_ms; }
static int rc, sent;
static int bt_gatt_notify(void *conn,int *attr,uint8_t *p,int len)
{
    if (!rc) {
        assert(len==20 && p[2]==(sent==2?11:8) && p[4]==sent%2);
        if (sent%2==0) assert(p[7]==1);
        else assert(p[11]==1);
        sent++;
    }
    return rc;
}
#include "../firmware/m5/src/send_v5.inc"

int main(void)
{
    uint8_t s;
    state=-1;
    check_scan(0,&s);
    assert(closed && !opens);
    state=STATUS_ASSIGNED_CHANNEL;
    for (int i=1;i<=6;i++) check_scan(i*1000,&s);
    assert(closed && opens==3);
    state=STATUS_SEARCHING_CHANNEL;
    check_scan(7000,&s);
    assert(!closed && !scan_attempts);

    v5_subscription(true);
    struct m9_group g={.healthy=true,.scan_down=true};
    for (int i=1;i<=9;i++) {
        clock_ms=g.ms=10000+500*i;
        v5_publish(&g,10000);
        rc=i==9?0:i%2?-ENOMEM:-EAGAIN;
        v5_send(NULL);
    }
    clock_ms+=15;
    v5_send(NULL);
    assert(sent==2 && tx_sent==1 && tx_expired==8 && tx_retries==8);
    clock_ms=g.ms=15000;
    v5_publish(&g,10000);
    clock_ms=g.ms=15500;
    v5_publish(&g,10000);
    clock_ms+=500;
    v5_send(NULL);
    assert(tx_expired==10 && !v5_tx.active.total);
    clock_ms=g.ms=16000;
    v5_publish(&g,10000);
    v5_send(NULL);
    assert(v5_tx.index==1);
    clock_ms+=15;
    rc=-ENOMEM;
    v5_send(NULL);
    clock_ms=16500;
    rc=0;
    v5_send(NULL);
    assert(!v5_tx.index && !v5_tx.active.total && tx_expired==11 && sent==3);
    puts("PASS CH0 recovery, backoff, blocked BLE and expired waiting frame");
}
