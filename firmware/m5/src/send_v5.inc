#include "wire_v5.h"

// Only the system worker submits notifications. Never wait for BLE buffers
// in the ANT callback, the ranking loop or while holding either spinlock.
static struct v5_queue v5_tx;
static struct k_spinlock tx_lock;
static uint32_t tx_generation;
static atomic_t tx_sent, tx_errors, tx_replaced, tx_expired, tx_retries;
static void v5_send(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(v5_work,v5_send);

static void v5_subscription(bool enabled)
{
    k_spinlock_key_t key=k_spin_lock(&tx_lock);
    tx_generation++;
    v5_tx=(struct v5_queue){0};
    atomic_set(&subscribed,enabled);
    k_spin_unlock(&tx_lock,key);
}

static void v5_publish(const struct m9_group *group,int64_t origin)
{
    static int64_t last_slot;
    uint16_t seq;
    struct m9_group current=*group;
    current.ms-=origin;
    if (!v5_tick(current.ms,&last_slot,&seq) || !atomic_get(&subscribed)) return;
    struct v5_frame snapshot;
    v5_encode(&snapshot,&current,session,seq);
    snapshot.captured=group->ms;
    k_spinlock_key_t key=k_spin_lock(&tx_lock);
    if (atomic_get(&subscribed) && v5_offer(&v5_tx,&snapshot)) atomic_inc(&tx_replaced);
    k_spin_unlock(&tx_lock,key);
    k_work_schedule(&v5_work,K_NO_WAIT);
}

static void v5_send(struct k_work *work)
{
    ARG_UNUSED(work);
    static int64_t due;
    int64_t now=k_uptime_get();
    if (now<due) {
        k_work_schedule(&v5_work,K_MSEC(due-now));
        return;
    }
    uint8_t packet[V5_PACKET];
    k_spinlock_key_t key=k_spin_lock(&tx_lock);
    uint32_t generation=tx_generation;
    bool status=atomic_cas(&status_pending,1,0);
    // Also discard an expired waiting frame promoted by the first abort.
    while (v5_tx.active.total && now-v5_tx.active.captured>=V5_PERIOD_MS) {
        v5_advance(&v5_tx,true);
        atomic_inc(&tx_expired);
    }
    if (!status && !v5_tx.active.total) {
        k_spin_unlock(&tx_lock,key);
        return;
    }
    if (!status) memcpy(packet,v5_tx.active.part[v5_tx.index],sizeof(packet));
    k_spin_unlock(&tx_lock,key);

    int rc=status ? bt_gatt_notify(NULL,&gatt_radar.attrs[2],info,sizeof(info))
                  : bt_gatt_notify(NULL,&gatt_radar.attrs[5],packet,sizeof(packet));
    due=k_uptime_get()+V5_PACE_MS;
    key=k_spin_lock(&tx_lock);
    if (generation==tx_generation || status) {
        if (rc==-ENOMEM || rc==-EAGAIN) {
            atomic_inc(&tx_retries);
            if (status && atomic_get(&linked)) atomic_set(&status_pending,1);
        } else {
            if (rc) atomic_inc(&tx_errors);
            if (!status && v5_advance(&v5_tx,rc!=0) && !rc) atomic_inc(&tx_sent);
        }
    }
    bool more=v5_tx.active.total || atomic_get(&status_pending);
    k_spin_unlock(&tx_lock,key);
    if (more) k_work_schedule(&v5_work,K_MSEC(V5_PACE_MS));
}
