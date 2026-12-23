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
#include "meter.h"

static struct radar radar;
static struct k_spinlock lock;
static atomic_t closed;
static int channel_error;
static int64_t probe_end;
static struct identity candidate;
static bool ambiguous;
static uint32_t session;
K_MSGQ_DEFINE(commands, 48, 4, 1);

static void radio_event(ant_evt_t *e)
{
    if (e->channel>2) return;
    if (!e->channel && (e->event==EVENT_CHANNEL_CLOSED || e->event==EVENT_RX_SEARCH_TIMEOUT))
        atomic_set(&closed,1);
    if (e->event!=EVENT_RX) return;
    uint8_t id=e->message.ANT_MESSAGE_ucMesgID;
    if (id!=MESG_BROADCAST_DATA_ID && id!=MESG_ACKNOWLEDGED_DATA_ID) return;
    uint8_t size=e->message.ANT_MESSAGE_ucSize;
    k_spinlock_key_t key=k_spin_lock(&lock);
    if (size<14 || !e->message.ANT_MESSAGE_stExtMesgBF.bANTDeviceID) {
        if (e->channel) radar.incomplete=true;
        ambiguous=true;
    } else {
        const uint8_t *x=e->message.ANT_MESSAGE_aucExtData;
        struct packet p={.ms=k_uptime_get(),.key={x[0]+256*x[1],x[2]&127,x[3]},.rssi=256};
        if (!e->channel && p.ms<probe_end && allowed(p.key) &&
            !(radar.bound && same_key(p.key,radar.m[0].key))) {
            if (!candidate.num) candidate=p.key;
            else if (!same_key(candidate,p.key)) ambiguous=true;
        }
        if (radar.bound && e->channel) {
            if (size>=17 && e->message.ANT_MESSAGE_stExtMesgBF.bANTRssi && x[4]==RSSI_DBM_TYPE)
                p.rssi=(int8_t)x[5];
            memcpy(p.data,e->message.ANT_MESSAGE_aucPayload,8);
            struct meter *m=&radar.m[e->channel-1];
            if (same_key(m->key,p.key)) ingest(&radar,&p);
            else m->conflict=true;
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

static void command(const char *line)
{
    if (!strcmp(line,"AR-M0-ENTER-UF2")) {
        printk("AR M4 entering UF2\n");
        k_msleep(300);
        NRF_POWER->GPREGRET=0x57;
        sys_reboot(SYS_REBOOT_COLD);
    }
    struct identity a={0},b={0};
    bool bind=!strncmp(line,"BIND ",5) && parse_ids(line+5,&a,&b,4);
    bool single=!strncmp(line,"SELF ",5) && parse_ids(line+5,&a,&b,2);
    bool reset=!strcmp(line,"PROBE") || !strcmp(line,"CLEAR") || bind || single;
    if (reset) {
        k_spinlock_key_t guard=k_spin_lock(&lock);
        radar.bound=false;
        k_spin_unlock(&lock,guard);
        channel_error=configure_meters(a,b);
    }
    k_spinlock_key_t key=k_spin_lock(&lock);
    if (reset) {
        if (!strcmp(line,"PROBE") || !strcmp(line,"CLEAR")) memset(&radar,0,sizeof(radar));
        candidate=(struct identity){0};
        ambiguous=false;
        probe_end=!strcmp(line,"PROBE")?k_uptime_get()+10000:0;
        if (bind) bind_pair(&radar,a,b);
        if (single) bind_sources(&radar,a,b);
    } else if (!strcmp(line,"SECOND") && radar.bound && !radar.m[1].key.num) {
        candidate=(struct identity){0};
        ambiguous=false;
        probe_end=k_uptime_get()+10000;
    }
    k_spin_unlock(&lock,key);
}

static void report(const struct frame *f,int i)
{
    const struct bucket *b=&f->b[i];
    char pages[65];
    for (int j=0;j<32;j++) snprintk(pages+2*j,3,"%02x",b->pages[j]);
    printk(" %c=%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%s",
        'A'+i,b->rx,b->samples,b->page,b->event,b->quality,
        f->value[i][0],f->value[i][1],f->value[i][2],
        (int)f->last[i],(int)f->stamp[i][0],(int)f->stamp[i][1],(int)f->stamp[i][2],
        b->sum[0],b->n[0],b->sum[1],b->n[1],pages);
    printk(",%d,%d",b->sum[2],b->n[2]);
}

int main(void)
{
    const struct device *usb=DEVICE_DT_GET(DT_CHOSEN(zephyr_console));
    if (!device_is_ready(usb) || uart_irq_callback_user_data_set(usb,receive,NULL)) return -1;
    uart_irq_rx_enable(usb);
    do { session=sys_rand32_get(); } while (!session);
    int rc=start_scan();
    int64_t next=k_uptime_get()+1000;
    uint32_t seq=0;
    for (;;) {
        char line[48];
        if (!k_msgq_get(&commands,line,K_NO_WAIT)) command(line);
        if (k_uptime_get()<next) { k_msleep(2); continue; }
        uint32_t dtr=0;
        uart_line_ctrl_get(usb,UART_LINE_CTRL_DTR,&dtr);
        uint8_t status=0;
        bool ok=!rc && !channel_error && !atomic_get(&closed) && !ant_channel_status_get(0,&status)
            && (status&STATUS_CHANNEL_STATE_MASK)==STATUS_SEARCHING_CHANNEL;
        uint8_t tracking[2]={0};
        for (int i=0;i<2;i++) {
            if (radar.bound && radar.m[i].key.num &&
                (ant_channel_status_get(i+1,&tracking[i]) || tracking[i]<STATUS_SEARCHING_CHANNEL))
                ok=false;
        }
        k_spinlock_key_t key=k_spin_lock(&lock);
        int64_t now=k_uptime_get();
        if (now-next>=1000) radar.incomplete=true;
        next=now-next>=1000?now+1000:next+1000;
        bool bound=radar.bound;
        struct frame *f=bound?finish_second(&radar,now,ok):NULL;
        bool done=probe_end && now>=probe_end;
        struct identity result=candidate;
        bool reject=ambiguous || !ok;
        if (done) { probe_end=0; candidate=(struct identity){0}; }
        k_spin_unlock(&lock,key);
        seq++;
        if (!dtr) continue;
        printk("AR M4 part=%x id=%08x%08x vtor=%08x seq=%u ms=%u ant=%d state=%u ok=%d sid=%u bound=%d",
            NRF_FICR->INFO.PART,NRF_FICR->DEVICEID[1],NRF_FICR->DEVICEID[0],
            SCB->VTOR,seq,(uint32_t)now,rc?rc:channel_error,status,ok,session,bound);
        if (done) {
            if (reject) printk(" probe=ambiguous");
            else if (!result.num) printk(" probe=none");
            else printk(" probe=%u,11,%u",result.num,result.tx);
        }
        if (bound) {
            printk(" channels=%u/%u scope=%u counts=%d/%d/%d mask=%d",tracking[0],tracking[1],radar.m[1].key.num?2:1,
                   f->visible,f->peers,f->valid,f->mask);
            report(f,0);
            report(f,1);
        }
        printk("\n");
    }
}
