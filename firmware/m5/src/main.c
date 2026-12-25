#include <zephyr/kernel.h>
#include <zephyr/drivers/uart.h>
#include <zephyr/sys/printk.h>
#include <zephyr/sys/reboot.h>
#include <zephyr/random/random.h>
#include <hal/nrf_power.h>
#include "ant_host_init.h"
#include "ant_interface.h"
#include "ant_parameters.h"
#include "ant_error.h"
#include "ant_channel_config.h"
#include "ant_search_config.h"
#include "ant_key_manager.h"
#include "discovery.h"
#define DYNAMIC IS_ENABLED(CONFIG_RADAR_DISCOVERY)
static struct discovery roster;

static struct radar radar;
static struct k_spinlock lock;
static atomic_t closed;
K_MSGQ_DEFINE(commands, 48, 4, 1);

static void radio_event(ant_evt_t *e)
{
    if (e->channel>2) return;
    if (!e->channel && (e->event==EVENT_CHANNEL_CLOSED || e->event==EVENT_RX_SEARCH_TIMEOUT))
        atomic_set(&closed,1);
    if (!IS_ENABLED(CONFIG_RADAR_LIVE) || e->event!=EVENT_RX) return;
    uint8_t id=e->message.ANT_MESSAGE_ucMesgID;
    if (id!=MESG_BROADCAST_DATA_ID && id!=MESG_ACKNOWLEDGED_DATA_ID) return;
    uint8_t size=e->message.ANT_MESSAGE_ucSize;
    k_spinlock_key_t key=k_spin_lock(&lock);
    if (size<14 || !e->message.ANT_MESSAGE_stExtMesgBF.bANTDeviceID) {
        if (e->channel) radar.incomplete=true;

    } else {
        const uint8_t *x=e->message.ANT_MESSAGE_aucExtData;
        struct packet p={.ms=k_uptime_get(),.key={x[0]+256*x[1],x[2]&127,x[3]},.rssi=256};
        if (radar.bound && e->channel) {
            if (size>=17 && e->message.ANT_MESSAGE_stExtMesgBF.bANTRssi && x[4]==RSSI_DBM_TYPE)
                p.rssi=(int8_t)x[5];
            memcpy(p.data,e->message.ANT_MESSAGE_aucPayload,8);
            struct meter *m=&radar.m[e->channel-1];
            if (same_key(m->key,p.key)) ingest(&radar,&p);
            else m->conflict=true;
        } else if (DYNAMIC) {
            discover(&roster,&radar,p.key);
        } else if (radar.bound && p.key.type==11 && p.key.num) {
            for (int i=0;i<2;i++) {
                struct meter *m=&radar.m[i];
                if (m->key.num==p.key.num && !same_key(m->key,p.key)) m->conflict=true;
            }
        }
    }
    k_spin_unlock(&lock,key);
}

static int start_scan(void)
{
    ant_channel_config_t ch={
        .channel_number=0,.network_number=0,.channel_type=CHANNEL_TYPE_SLAVE,
        .ext_assign=EXT_PARAM_ALWAYS_SEARCH,.rf_freq=57,.device_type=11,
        .transmission_type=0,.device_number=0,.channel_period=0
    };
    ant_search_config_t search={
        .channel_number=0,.low_priority_timeout=ANT_LOW_PRIORITY_TIMEOUT_DISABLE,
        .high_priority_timeout=ANT_HIGH_PRIORITY_SEARCH_DISABLE,
        .search_sharing_cycles=1,
        .search_priority=ANT_SEARCH_PRIORITY_DEFAULT,.waveform=ANT_WAVEFORM_DEFAULT
    };
    if (ant_init()) return 1;
    if (ant_cb_register(radio_event)) return 2;
    if (ant_plus_key_set(0)) return 3;
    if (ant_lib_config_set(ANT_LIB_CONFIG_MESG_OUT_INC_RSSI |
                           ANT_LIB_CONFIG_MESG_OUT_INC_DEVICE_ID)) return 4;
    for (int n=0;n<3;n++) {
        ch.channel_number=search.channel_number=n;
        if (n) { ch.ext_assign=0; ch.channel_period=8182; }
        if (ant_channel_init(&ch)) return 5;
        if (ant_search_init(&search)) return 6;
    }
    return ant_channel_open(0)?7:0;
}

// Only reprogram an assigned, closed channel. A close completes asynchronously.
static int configure_meters(struct identity a,struct identity b)
{
    for (int n=1;n<=2;n++) {
        uint8_t state=0;
        if (ant_channel_status_get(n,&state)) return 8;
        if (state>=STATUS_SEARCHING_CHANNEL) {
            if (ant_channel_close(n)) return 9;
            for (int j=0;j<60 && state!=STATUS_ASSIGNED_CHANNEL;j++) {
                k_msleep(10);
                if (ant_channel_status_get(n,&state)) return 10;
            }
        }
        if (state!=STATUS_ASSIGNED_CHANNEL) return 11;
        struct identity k=n==1?a:b;
        if (!k.num) continue;
        if (ant_channel_id_set(n,k.num,k.type,k.tx)) return 12;
        if (ant_channel_open(n)) return 13;
    }
    return 0;
}

// Channel programming must run outside the ANT callback and the spinlock.
static int open_discovered(void)
{
    k_spinlock_key_t guard=k_spin_lock(&lock);
    unsigned n=roster.opened+1;
    if (n>roster.seen) { k_spin_unlock(&lock,guard); return 0; }
    struct identity k=roster.pending[n-1];
    k_spin_unlock(&lock,guard);
    if (ant_channel_id_set(n,k.num,k.type,k.tx)) return 12;
    if (ant_channel_open(n)) return 13;
    roster.opened=n;
    return 0;
}

static void receive(const struct device *usb, void *ctx)
{
    ARG_UNUSED(ctx);
    static char line[48];
    static size_t used;
    uint8_t ch;
    if (!uart_irq_update(usb) || !uart_irq_rx_ready(usb)) return;
    while (uart_fifo_read(usb,&ch,1)==1) {
        if (ch=='\n') {
            if (used && used<sizeof(line)) {
                line[used]=0;
                k_msgq_put(&commands,line,K_NO_WAIT);
            }
            used=0;
        } else if (ch<32 || ch>126) used=sizeof(line);
        else if (used<sizeof(line)) line[used++]=ch;
    }
}

static bool parse_ids(const char *s,struct identity *a,struct identity *b,int count)
{
    unsigned v[4]={0};
    for (int i=0;i<count;i++) {
        while (*s>='0' && *s<='9') {
            v[i]=10*v[i]+(*s++-'0');
            if (v[i]>(i%2?255:65534)) return false;
        }
        if (!v[i] || *s!=(i==count-1?0:' ')) return false;
        if (i!=count-1) s++;
    }
    *a=(struct identity){v[0],11,v[1]};
    *b=(struct identity){v[2],11,v[3]};
    return a->num!=b->num;
}


#include "radio.inc"

#define LIVE IS_ENABLED(CONFIG_RADAR_LIVE)
#define DEMO IS_ENABLED(CONFIG_RADAR_DEMO)

#ifdef CONFIG_RADAR_DISCOVERY
static int elapsed_ms(int64_t end,int64_t t)
{
    return t<0?-1:(int)MIN(end-t,INT32_MAX);
}

static void print_meter(const struct frame *f,unsigned i)
{
    const struct bucket *b=&f->b[i];
    // Opened slots and approved identities are immutable for this session.
    char role=i>=roster.opened?'-':same_key(roster.pending[i],roster.approved[0])?'A':'B';
    printk(" d%u=%c,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d",
        i+1,role,b->rx,b->page,b->rx16,b->rx16?b->event16:-1,
        b->rx16?b->raw_w:-1,b->rx16?b->raw_rpm:-1,b->raw_zero,b->new_zero,
        b->dup,b->late,b->n[0],b->n[1],elapsed_ms(f->end,f->last[i]),
        elapsed_ms(f->end,f->stamp[i][0]),elapsed_ms(f->end,f->stamp[i][1]),
        f->value[i][0],f->value[i][1],f->value[i][2],b->quality);
}
#endif

int main(void)
{
    const struct device *usb=DEVICE_DT_GET(DT_CHOSEN(zephyr_console));
    if (!device_is_ready(usb) || uart_irq_callback_user_data_set(usb,receive,NULL)) return -1;
    uart_irq_rx_enable(usb);
    do { session=sys_rand32_get(); } while (!session);
    encode_status(info,session,LIVE);
    if (IS_ENABLED(CONFIG_RADAR_MAP)) info[0]=2;
    if (!LIVE) bind_pair(&radar,(struct identity){1,11,5},(struct identity){2,11,5});
    int ant=DEMO?0:start_scan();
    int ble=bt_enable(NULL);
    int64_t next=k_uptime_get()+1000;
    uint32_t seq=0;
    for (;;) {
        char line[48];
        if (!k_msgq_get(&commands,line,K_NO_WAIT)) {
            if (!strcmp(line,"AR-M0-ENTER-UF2")) {
                printk("AR M5 entering UF2\n");
                k_msleep(300);
                NRF_POWER->GPREGRET=0x57;
                sys_reboot(SYS_REBOOT_COLD);
            }
            struct identity a,b;
            if (DYNAMIC && !radar.bound && !ant && !strncmp(line,"ALLOW ",6) &&
                parse_ids(line+6,&a,&b,4)) {
                k_spinlock_key_t guard=k_spin_lock(&lock);
                authorize_pair(&roster,&radar,a,b);
                k_spin_unlock(&lock,guard);
            }
            if (!DYNAMIC && LIVE && !radar.bound && !ant && !strncmp(line,"BIND ",5) &&
                parse_ids(line+5,&a,&b,4)) {
                ant=configure_meters(a,b);
                if (!ant) {
                    k_spinlock_key_t guard=k_spin_lock(&lock);
                    bind_pair(&radar,a,b);
                    k_spin_unlock(&lock,guard);
                }
            }
        }
        if (DYNAMIC && radar.bound && !ant && roster.opened<2) ant=open_discovered();
        int64_t now=k_uptime_get();
        if (now<next) {
            if (!ble && radar.bound) radio_step(now,NULL,false,0);
            k_msleep(2);
            continue;
        }
        uint8_t state=0, ch[2]={0};
        bool ok=DEMO || (!ant && !atomic_get(&closed) && !ant_channel_status_get(0,&state)
            && (state&STATUS_CHANNEL_STATE_MASK)==STATUS_SEARCHING_CHANNEL);
        if (LIVE && radar.bound) {
            for (int i=0;i<2;i++) {
                if (DYNAMIC && (unsigned)i>=roster.opened) continue;
                if (ant_channel_status_get(i+1,&ch[i]) || ch[i]<STATUS_SEARCHING_CHANNEL) ok=false;
            }
        }
        k_spinlock_key_t guard=k_spin_lock(&lock);
        now=k_uptime_get();
        if (!LIVE) simulate(&radar,now,seq);
        if (now-next>=1000) radar.incomplete=true;
        next=now-next>=1000?now+1000:next+1000;
        const struct frame *f=radar.bound?finish_second(&radar,now,ok):NULL;
        k_spin_unlock(&lock,guard);
        if (!ble && f) radio_step(now,f,ok,seq);
        uint32_t dtr=0;
        uart_line_ctrl_get(usb,UART_LINE_CTRL_DTR,&dtr);
        if (dtr) {
            printk("AR M5 part=%x id=%08x%08x vtor=%08x seq=%u ms=%u mode=%s ant=%d state=%u ok=%d ble=%d sid=%u bound=%d link=%d sub=%d sent=%u err=%u ch=%u/%u counts=%d/%d/%d",
                NRF_FICR->INFO.PART,NRF_FICR->DEVICEID[1],NRF_FICR->DEVICEID[0],
                SCB->VTOR,seq,(uint32_t)now,DYNAMIC?"M7":LIVE?"LIVE":DEMO?"DEMO":"COEX",
                ant,state,ok,ble,session,radar.bound,(int)atomic_get(&linked),
                (int)atomic_get(&subscribed),sent,errors,ch[0],ch[1],
                f?f->visible:-1,f && !DYNAMIC?f->peers:-1,f?f->valid:-1);
#ifdef CONFIG_RADAR_DISCOVERY
            if (f) for (unsigned i=0;i<2;i++) print_meter(f,i);
#endif
            printk("\n");
        }
        seq++;
    }
}
