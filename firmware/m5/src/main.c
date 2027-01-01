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
BUILD_ASSERT(CONFIG_ANT_TOTAL_CHANNELS_ALLOCATED >= METER_LIMIT+1);
static struct discovery roster;
#ifdef CONFIG_RADAR_RECYCLE
#include "recycle.h"
static struct pool channels;
static char slot_role[METER_LIMIT];
#endif
#ifdef CONFIG_RADAR_BEHAVIOR
#include "behavior_board.h"
static struct m9_board behavior;
#endif
#ifdef CONFIG_RADAR_RANKING
#include "ranking.h"
static struct m9_ranking ranking;
#endif

static struct radar radar;
static struct k_spinlock lock;
static atomic_t closed;
K_MSGQ_DEFINE(commands, 48, 4, 1);

static void radio_event(ant_evt_t *e)
{
    if (e->channel>METER_LIMIT) return;
    if (!e->channel && (e->event==EVENT_CHANNEL_CLOSED || e->event==EVENT_RX_SEARCH_TIMEOUT))
        atomic_set(&closed,1);
    if (!IS_ENABLED(CONFIG_RADAR_LIVE) || e->event!=EVENT_RX) return;
    uint8_t id=e->message.ANT_MESSAGE_ucMesgID;
    if (id!=MESG_BROADCAST_DATA_ID && id!=MESG_ACKNOWLEDGED_DATA_ID) return;
    uint8_t size=e->message.ANT_MESSAGE_ucSize;
    k_spinlock_key_t key=k_spin_lock(&lock);
    if (size<14 || !e->message.ANT_MESSAGE_stExtMesgBF.bANTDeviceID) {
#ifdef CONFIG_RADAR_BEHAVIOR
        if (e->channel) m9_malformed(&behavior,&radar,e->channel-1);
#else
        if (e->channel) radar.incomplete=true;
#endif

    } else {
        const uint8_t *x=e->message.ANT_MESSAGE_aucExtData;
        struct packet p={.ms=k_uptime_get(),.key={x[0]+256*x[1],x[2]&127,x[3]},.rssi=256};
        if (radar.bound && e->channel) {
            if (size>=17 && e->message.ANT_MESSAGE_stExtMesgBF.bANTRssi && x[4]==RSSI_DBM_TYPE)
                p.rssi=(int8_t)x[5];
            memcpy(p.data,e->message.ANT_MESSAGE_aucPayload,8);
#ifdef CONFIG_RADAR_BEHAVIOR
            m9_receive(&behavior,&channels,&radar,e->channel-1,&p);
#elif defined(CONFIG_RADAR_RECYCLE)
            receive_meter(&channels,&radar,e->channel-1,&p);
#else
            struct meter *m=&radar.m[e->channel-1];
            if (same_key(m->key,p.key)) ingest(&radar,&p);
            else m->conflict=true;
#endif
        } else if (DYNAMIC) {
#ifdef CONFIG_RADAR_RECYCLE
            observe_meter(&channels,&radar,p.key,p.ms);
#else
            discover(&roster,&radar,p.key);
#endif
        } else if (radar.bound && p.key.type==11 && p.key.num) {
            for (int i=0;i<METER_LIMIT;i++) {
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
    for (int n=0;n<=METER_LIMIT;n++) {
        ch.channel_number=search.channel_number=n;
        if (n) { ch.ext_assign=0; ch.channel_period=8182; }
        if (ant_channel_init(&ch)) return 5;
        if (ant_search_init(&search)) return 6;
    }
    if (!ant_channel_open(0)) return 0;
#ifdef CONFIG_RADAR_RANKING
    atomic_set(&closed,1); // Configured, retry open in the main loop.
    return 0;
#else
    return 7;
#endif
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
#ifdef CONFIG_RADAR_RECYCLE
static void service_pool(void)
{
    k_spinlock_key_t guard=k_spin_lock(&lock);
    struct change c=next_change(&channels,&radar,k_uptime_get());
    k_spin_unlock(&lock,guard);
    if (!c.source) return;
    uint8_t n=c.slot+1, state=0;
    bool error=ant_channel_status_get(n,&state)!=0, done=false;
    state &= STATUS_CHANNEL_STATE_MASK;
    if (!error && c.op==OPENING) {
        error=state!=STATUS_ASSIGNED_CHANNEL ||
            ant_channel_id_set(n,c.key.num,c.key.type,c.key.tx) || ant_channel_open(n);
        done=!error;
    } else if (!error && state==STATUS_ASSIGNED_CHANNEL) {
        done=true;
    } else if (!error && !c.poll_only) {
        // Close is asynchronous. Only a later status poll can release the slot.
        error=state<STATUS_SEARCHING_CHANNEL || ant_channel_close(n)!=0;
    }
    guard=k_spin_lock(&lock);
    complete_change(&channels,&radar,c,k_uptime_get(),done,error);
    k_spin_unlock(&lock,guard);
}
#else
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
#endif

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

static unsigned parse_ids(const char *s,struct identity *keys,unsigned limit)
{
    for (unsigned i=0;i<limit;i++) {
        unsigned v[2]={0};
        for (unsigned j=0;j<2;j++) {
            while (*s>='0' && *s<='9') {
                v[j]=10*v[j]+(*s++-'0');
                if (v[j]>(j?255:65534)) return 0;
            }
            if (!v[j] || (!j && *s++!=' ')) return 0;
        }
        keys[i]=(struct identity){v[0],11,v[1]};
        for (unsigned j=0;j<i;j++) if (keys[i].num==keys[j].num) return 0;
        if (!*s) return i+1;
        if (*s++!=' ') return 0;
    }
    return 0;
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
#ifdef CONFIG_RADAR_RECYCLE
    char role=slot_role[i];
#else
    char role=i>=roster.opened?'-':roster.automatic?'P':'A'+member(&roster,roster.pending[i]);
#endif
    printk(" d%u=%c,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d,%d",
        i+1,role,b->rx,b->page,b->rx16,b->rx16?b->event16:-1,
        b->rx16?b->raw_w:-1,b->rx16?b->raw_rpm:-1,b->raw_zero,b->new_zero,
        b->dup,b->late,b->n[0],b->n[1],elapsed_ms(f->end,f->last[i]),
        elapsed_ms(f->end,f->stamp[i][0]),elapsed_ms(f->end,f->stamp[i][1]),
        f->value[i][0],f->value[i][1],f->value[i][2],b->quality);
}
#endif

#ifdef CONFIG_RADAR_RANKING
// Keep the one-shot guard across a warm reset. Never reinitialize a partial stack in place.
static __noinit volatile uint32_t boot_retry;
#ifdef CONFIG_RADAR_BLE_V5
static void publish_ranking(int64_t origin)
{
    ranking.group.scan_down=atomic_get(&closed)!=0;
    v5_publish(&ranking.group,origin);
}
#endif
#include "scan_recovery.inc"
#endif

int main(void)
{
    const struct device *usb=DEVICE_DT_GET(DT_CHOSEN(zephyr_console));
    bool console=device_is_ready(usb) && !uart_irq_callback_user_data_set(usb,receive,NULL);
    if (console) uart_irq_rx_enable(usb);
    else if (!IS_ENABLED(CONFIG_RADAR_STANDALONE)) return -1;
#ifdef CONFIG_RADAR_STANDALONE
    start_automatic(&roster,&radar);
#endif
    do { session=sys_rand32_get(); } while (!session);
#ifdef CONFIG_RADAR_BLE_V5
    v5_status(info,session);
#else
    encode_status(info,session,LIVE);
    if (IS_ENABLED(CONFIG_RADAR_MAP)) info[0]=MAP_VERSION;
#endif
    if (!LIVE) bind_pair(&radar,(struct identity){1,11,5},(struct identity){2,11,5});
    int ant=DEMO?0:start_scan();
#ifdef CONFIG_RADAR_OPEN
    set_receiver_name(NRF_FICR->DEVICEID[0],NRF_FICR->DEVICEID[1]);
#endif
    int ble=bt_enable(NULL);
#ifdef CONFIG_BT_APP_PASSKEY
    if (!ble) ble=secure_init();
#endif
#ifdef CONFIG_RADAR_RANKING
    if (!ant && !ble) boot_retry=0;
    else if (boot_retry!=0x41523939u) {
        boot_retry=0x41523939u;
        printk("AR init ant=%d ble=%d retry once\n",ant,ble);
        k_msleep(2000);
        sys_reboot(SYS_REBOOT_WARM);
    }
#endif
    int64_t next=k_uptime_get()+1000;
#ifdef CONFIG_RADAR_BLE_V5
    const int64_t origin=next-1000;
#endif
#ifdef CONFIG_RADAR_RANKING
    bool half_done=false, rank_ok=!ant;
#endif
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
#ifdef CONFIG_BT_APP_PASSKEY
            if (!ble && !strcmp(line,"AR-M82-FORGET-CONFIRM")) {
                bt_le_adv_stop();
                if (!bt_unpair(BT_ID_DEFAULT,BT_ADDR_LE_ANY)) sys_reboot(SYS_REBOOT_COLD);
                atomic_set(&advertise,1);
            }
#endif
            struct identity keys[METER_LIMIT];
            unsigned count;
            if (!IS_ENABLED(CONFIG_RADAR_STANDALONE) && DYNAMIC && !radar.bound && !ant && !strncmp(line,"ALLOW ",6) &&
                (count=parse_ids(line+6,keys,METER_LIMIT))>=2) {
                k_spinlock_key_t guard=k_spin_lock(&lock);
                authorize_list(&roster,&radar,keys,count);
                k_spin_unlock(&lock,guard);
            }
            if (!DYNAMIC && LIVE && !radar.bound && !ant && !strncmp(line,"BIND ",5) &&
                parse_ids(line+5,keys,2)==2) {
                ant=configure_meters(keys[0],keys[1]);
                if (!ant) {
                    k_spinlock_key_t guard=k_spin_lock(&lock);
                    bind_pair(&radar,keys[0],keys[1]);
                    k_spin_unlock(&lock,guard);
                }
            }
        }
#ifdef CONFIG_RADAR_RECYCLE
        if (!ant) service_pool();
#else
        if (DYNAMIC && radar.bound && !ant && roster.opened<roster.count) ant=open_discovered();
#endif
        int64_t now=k_uptime_get();
        if (now<next) {
#ifdef CONFIG_RADAR_BEHAVIOR
            static int64_t analysis_due;
#ifdef CONFIG_RADAR_RANKING
            bool half=!half_done && now>=next-500;
            if (half) analysis_due=now;
#endif
            if (now>=analysis_due) {
                k_spinlock_key_t g=k_spin_lock(&lock);
                struct m9_inbox *pending=m9_take(&behavior,&channels,&radar);
                now=k_uptime_get();
#ifdef CONFIG_RADAR_RANKING
                if (half) m9_capture(&ranking,&radar,&channels,now,rank_ok);
#endif
                k_spin_unlock(&lock,g);
                m9_process(&behavior,pending,NULL,now);
#ifdef CONFIG_RADAR_RANKING
                if (half) {
                    m9_rank(&ranking,&radar,&behavior);
#ifdef CONFIG_RADAR_BLE_V5
                    if (!ble) publish_ranking(origin);
#endif
                    half_done=true;
                }
#endif
                analysis_due=now+20;
            }
#endif
            if (!ble && radar.bound) radio_step(now,NULL,false,0);
            k_msleep(2);
            continue;
        }
        uint8_t state=0, ch[METER_LIMIT]={0};
#ifdef CONFIG_RADAR_RANKING
        if (!DEMO && !ant) check_scan(now,&state);
        bool ok=DEMO || !ant;
#else
        bool ok=DEMO || (!ant && !atomic_get(&closed) && !ant_channel_status_get(0,&state)
            && (state&STATUS_CHANNEL_STATE_MASK)==STATUS_SEARCHING_CHANNEL);
#endif
        if (LIVE && radar.bound) {
            for (int i=0;i<METER_LIMIT;i++) {
#ifdef CONFIG_RADAR_RECYCLE
                k_spinlock_key_t read_guard=k_spin_lock(&lock);
                enum lease_state phase=channels.slots[i].state;
                k_spin_unlock(&lock,read_guard);
                if (phase!=TRACKING && phase!=LOST) continue;
                if (ant_channel_status_get(i+1,&ch[i])) continue;
                if ((ch[i]&STATUS_CHANNEL_STATE_MASK)<STATUS_SEARCHING_CHANNEL) {
                    k_spinlock_key_t g=k_spin_lock(&lock);
                    channels.slots[i].state=CLOSING;
                    k_spin_unlock(&lock,g);
                }
#else
                if (DYNAMIC && (unsigned)i>=roster.opened) continue;
                if (ant_channel_status_get(i+1,&ch[i]) || ch[i]<STATUS_SEARCHING_CHANNEL) ok=false;
#endif
            }
        }
        k_spinlock_key_t guard=k_spin_lock(&lock);
        now=k_uptime_get();
        if (!LIVE) simulate(&radar,now,seq);
        if (now-next>=1000) radar.incomplete=true;
        next=now-next>=1000?now+1000:next+1000;
#ifdef CONFIG_RADAR_RECYCLE
#ifdef CONFIG_RADAR_BEHAVIOR
        bool incomplete=radar.incomplete || !ok;
#endif
        const struct frame *f=finish_pool(&channels,&radar,now,ok);
#ifdef CONFIG_RADAR_BEHAVIOR
        struct m9_inbox *batch=m9_take(&behavior,&channels,&radar);
        uint32_t malformed[METER_LIMIT];
        memcpy(malformed,behavior.malformed,sizeof malformed);
#ifdef CONFIG_RADAR_RANKING
        rank_ok=ok;
        half_done=false;
        m9_capture(&ranking,&radar,&channels,now,!incomplete);
#endif
        if (incomplete) {
            for (unsigned i=0;i<METER_LIMIT;i++) batch[i].bad=true;
        }
#endif
        unsigned waiting=channels.waiting;
        for (unsigned i=0;i<METER_LIMIT;i++) slot_role[i]="-OPLC"[channels.slots[i].state];
#else
        const struct frame *f=radar.bound?finish_second(&radar,now,ok):NULL;
#endif
        k_spin_unlock(&lock,guard);
#ifdef CONFIG_RADAR_BEHAVIOR
        m9_process(&behavior,batch,f,now);
#ifdef CONFIG_RADAR_RANKING
        m9_rank(&ranking,&radar,&behavior);
#ifdef CONFIG_RADAR_BLE_V5
        if (!ble) publish_ranking(origin);
#endif
#endif
#endif
        if (!ble && f) radio_step(now,f,ok,seq);
        uint32_t dtr=0;
        if (console) uart_line_ctrl_get(usb,UART_LINE_CTRL_DTR,&dtr);
        if (dtr) {
#ifdef CONFIG_RADAR_BLE_V5
            uint32_t sent=atomic_get(&tx_sent), errors=atomic_get(&tx_errors);
#endif
            printk("AR M5 part=%x id=%08x%08x vtor=%08x seq=%u ms=%u mode=%s ant=%d state=%u ok=%d ble=%d sid=%u bound=%d link=%d sub=%d sent=%u err=%u ch=%u/%u counts=%d/%d/%d",
                NRF_FICR->INFO.PART,NRF_FICR->DEVICEID[1],NRF_FICR->DEVICEID[0],
                SCB->VTOR,seq,(uint32_t)now,IS_ENABLED(CONFIG_RADAR_BLE_V5)?"M94":IS_ENABLED(CONFIG_RADAR_RANKING)?"M93":IS_ENABLED(CONFIG_RADAR_BEHAVIOR)?"M92":IS_ENABLED(CONFIG_RADAR_RECYCLE)?"M91":IS_ENABLED(CONFIG_RADAR_OPEN)?"M83":IS_ENABLED(CONFIG_BT_APP_PASSKEY)?"M82":METER_LIMIT==14?"M81":IS_ENABLED(CONFIG_RADAR_STANDALONE)?"M8":DYNAMIC?(METER_LIMIT==4?"M72":"M7"):LIVE?"LIVE":DEMO?"DEMO":"COEX",
                ant,state,ok,ble,session,radar.bound,(int)atomic_get(&linked),
                (int)atomic_get(&subscribed),sent,errors,ch[0],ch[1],
                f?f->visible:-1,f && !DYNAMIC?f->peers:-1,f?f->valid:-1);
#ifdef CONFIG_RADAR_DISCOVERY
#ifdef CONFIG_RADAR_FOUR
#ifdef CONFIG_RADAR_STANDALONE
            printk(" extra=%u",ch[2]);
            for (unsigned i=3;i<METER_LIMIT;i++) printk("/%u",ch[i]);
            printk(" auto=%u",METER_LIMIT);
#ifdef CONFIG_RADAR_RECYCLE
            printk(" wait=%u freed=%u failures=%u ids=",waiting,channels.released,channels.failures);
            for (unsigned i=0;i<METER_LIMIT;i++) printk("%s%u",i?"/":"",channels.slots[i].source);
#ifdef CONFIG_RADAR_BEHAVIOR
            printk(" malformed=");
            for (unsigned i=0;i<METER_LIMIT;i++) printk("%s%u",i?"/":"",malformed[i]);
            printk(" badges=");
            for (unsigned i=0;i<METER_LIMIT;i++) printk("%s%u",i?"/":"",behavior.badge[i]);
#ifdef CONFIG_RADAR_RANKING
            const struct m9_group *group=&ranking.group;
            printk(" avg=%u/%u/%u valid=%u events=%u top=",group->watts,group->mean,
                   group->rpm,group->valid,group->events);
            for (unsigned i=0;i<M9_TOP;i++) printk("%s%u",i?"/":"",group->top[i].source);
#ifdef CONFIG_RADAR_BLE_V5
            printk(" replaced=%u expired=%u retries=%u scanDown=%d opens=%u",
                   (uint32_t)atomic_get(&tx_replaced),(uint32_t)atomic_get(&tx_expired),
                   (uint32_t)atomic_get(&tx_retries),(int)atomic_get(&closed),scan_attempts);
#endif
#endif
#endif
#endif
#ifdef CONFIG_BT_APP_PASSKEY
            bool saved=false;
            if (!ble) bt_foreach_bond(BT_ID_DEFAULT,found_bond,&saved);
            printk(" saved=%d auth=%d",saved,(int)atomic_get(&authenticated));
#endif
#else
            printk(" extra=%u/%u approved=%u",ch[2],ch[3],roster.count);
#endif
#endif
            if (f) for (unsigned i=0;i<METER_LIMIT;i++) print_meter(f,i);
#endif
            printk("\n");
        }
        seq++;
    }
}
