#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/random/random.h>


#define AR_UUID(x) BT_UUID_128_ENCODE(x,0xf44c,0x49d1,0x9a7d,0xb84970d97812)
#define AR_SERVICE AR_UUID(0x2fe89324)
static uint8_t info[12];
static atomic_t advertise = ATOMIC_INIT(1);
static atomic_t subscribed, status_pending;
static uint16_t session;
#ifndef CONFIG_RADAR_BLE_V5
static uint32_t sent, errors;
#else
static void v5_subscription(bool enabled);
#endif
static atomic_t linked;

#ifdef CONFIG_BT_APP_PASSKEY
#include <zephyr/settings/settings.h>
#include "../../../.local/radar82.h"
BUILD_ASSERT(CONFIG_BT_MAX_PAIRED == 1 && CONFIG_BT_MAX_CONN == 1);
BUILD_ASSERT(IS_ENABLED(CONFIG_BT_SMP_SC_ONLY) && IS_ENABLED(CONFIG_BT_BONDING_REQUIRED));
BUILD_ASSERT(!IS_ENABLED(CONFIG_BT_KEYS_OVERWRITE_OLDEST));
BUILD_ASSERT(RADAR_PIN >= 100000 && RADAR_PIN <= 999999 && sizeof(RADAR_TAG)==8);
BUILD_ASSERT(DT_REG_ADDR(DT_NODELABEL(storage_partition)) == 0xa9000);
#define READ_ACCESS BT_GATT_PERM_READ_AUTHEN
#define CCC_ACCESS (READ_ACCESS | BT_GATT_PERM_WRITE_AUTHEN)
static atomic_t authenticated, connected_ms;
static void expire_unauthenticated(struct bt_conn *c, void *unused)
{
    if (bt_conn_get_security(c)<BT_SECURITY_L4)
        bt_conn_disconnect(c,BT_HCI_ERR_REMOTE_USER_TERM_CONN);
}
static uint32_t passkey(struct bt_conn *c) { return RADAR_PIN; }
static void found_bond(const struct bt_bond_info *b,void *data) { *(bool *)data=true; }
static enum bt_security_err accept_pair(struct bt_conn *c, const struct bt_conn_pairing_feat *feat)
{
    bool saved=false;
    bt_foreach_bond(BT_ID_DEFAULT,found_bond,&saved);
    return saved ? BT_SECURITY_ERR_PAIR_NOT_ALLOWED : BT_SECURITY_ERR_SUCCESS;
}
static const struct bt_conn_auth_cb auth={ .app_passkey=passkey,.pairing_accept=accept_pair };
static int secure_init(void)
{
    int rc=bt_conn_auth_cb_register(&auth);
    return rc ? rc : settings_load();
}
static void security_changed(struct bt_conn *c,bt_security_t level,enum bt_security_err err)
{
    bool ok=!err && level==BT_SECURITY_L4;
    atomic_set(&authenticated,ok);
    if (!ok) bt_conn_disconnect(c,BT_HCI_ERR_AUTH_FAIL);
}
#else
#ifdef CONFIG_RADAR_OPEN
#include "receiver_name.h"
static char receiver_name[9];
#define RADAR_TAG receiver_name
#define set_receiver_name(lo,hi) radar_name(receiver_name,lo,hi)
#else
#define RADAR_TAG "AR-M5"
#endif
#define READ_ACCESS BT_GATT_PERM_READ
#define CCC_ACCESS (READ_ACCESS | BT_GATT_PERM_WRITE)
#endif

static ssize_t read_status(struct bt_conn *conn, const struct bt_gatt_attr *attr,
                           void *buf, uint16_t len, uint16_t offset)
{
    return bt_gatt_attr_read(conn, attr, buf, len, offset, info, sizeof(info));
}
static void enable_status(const struct bt_gatt_attr *attr, uint16_t v)
{
    atomic_set(&status_pending, v == BT_GATT_CCC_NOTIFY);
}
static void enable_frames(const struct bt_gatt_attr *attr, uint16_t v)
{
#ifdef CONFIG_RADAR_BLE_V5
    v5_subscription(v==BT_GATT_CCC_NOTIFY);
#else
    atomic_set(&subscribed, v == BT_GATT_CCC_NOTIFY);
#endif
}
BT_GATT_SERVICE_DEFINE(gatt_radar,
    BT_GATT_PRIMARY_SERVICE(BT_UUID_DECLARE_128(AR_SERVICE)),
    BT_GATT_CHARACTERISTIC(BT_UUID_DECLARE_128(AR_UUID(0x2fe89325)),
        BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY, READ_ACCESS, read_status, NULL, NULL),
    BT_GATT_CCC(enable_status, CCC_ACCESS),
    BT_GATT_CHARACTERISTIC(BT_UUID_DECLARE_128(AR_UUID(0x2fe89326)),
        BT_GATT_CHRC_NOTIFY, BT_GATT_PERM_NONE, NULL, NULL, NULL),
    BT_GATT_CCC(enable_frames, CCC_ACCESS)
);
static const struct bt_data ad[] = {
    BT_DATA_BYTES(BT_DATA_FLAGS, BT_LE_AD_GENERAL | BT_LE_AD_NO_BREDR),
    BT_DATA_BYTES(BT_DATA_UUID128_ALL, AR_SERVICE),
    BT_DATA(BT_DATA_NAME_COMPLETE, RADAR_TAG, sizeof(RADAR_TAG)-1)
};
#ifdef CONFIG_RADAR_BLE_V5
#include "send_v5.inc"
#endif
static void disconnected(struct bt_conn *conn, uint8_t reason)
{
#ifdef CONFIG_BT_APP_PASSKEY
    atomic_clear(&authenticated);
#endif
    atomic_clear(&linked);
#ifdef CONFIG_RADAR_BLE_V5
    v5_subscription(false);
#else
    atomic_clear(&subscribed);
#endif
    atomic_clear(&status_pending);
    atomic_set(&advertise, 1);
}
static void connected(struct bt_conn *conn, uint8_t err)
{
#ifdef CONFIG_BT_APP_PASSKEY
    atomic_set(&connected_ms,k_uptime_get_32());
#endif
    if (err) { atomic_set(&advertise, 1); } else { atomic_set(&linked,1); }
}
BT_CONN_CB_DEFINE(callbacks) = {
#ifdef CONFIG_BT_APP_PASSKEY
    .security_changed=security_changed,
#endif
    .disconnected = disconnected, .connected = connected
};

static void radio_step(int64_t now, const struct frame *f, bool healthy, uint16_t seq)
{
    static int64_t retry;
#ifndef CONFIG_RADAR_BLE_V5
    static int64_t pace;
    static uint16_t sending;
    static uint8_t index, total;
    static uint8_t body[BODY_SIZE];
#endif
    if (atomic_get(&advertise) && now >= retry) {
        atomic_clear(&advertise);
        if (bt_le_adv_start(BT_LE_ADV_CONN_FAST_1, ad, ARRAY_SIZE(ad), NULL, 0)) {
            atomic_set(&advertise, 1);
            retry = now + 500;
        }
    }
#ifdef CONFIG_BT_APP_PASSKEY
    if (!atomic_get(&authenticated)) {
        total=0;
        if (atomic_get(&linked) && (uint32_t)now-(uint32_t)atomic_get(&connected_ms)>65000U) {
            atomic_set(&connected_ms,(uint32_t)now);
            bt_conn_foreach(BT_CONN_TYPE_LE,expire_unauthenticated,NULL);
        }
        return;
    }
#endif
#ifdef CONFIG_RADAR_BLE_V5
    if (atomic_get(&status_pending)) k_work_schedule(&v5_work,K_NO_WAIT);
#else
    if (atomic_cas(&status_pending, 1, 0)) {
        bt_gatt_notify(NULL, &gatt_radar.attrs[2], info, sizeof(info));
    }
    if (!atomic_get(&subscribed)) { total = 0; }
    if (f) {
        if (index < total) { errors++; }
        encode_snapshot(body, f, healthy);
        if (IS_ENABLED(CONFIG_RADAR_MAP)) append_map(body, &radar, session);
        if (DYNAMIC) neutral_roles(body);
        sending = seq;
        index = 0;
        total = atomic_get(&subscribed) ? fragment_count(body) : 0;
    }
    if (index < total && now >= pace) {
        uint8_t packet[20];
        fragment(packet, body, session, sending, index);
        int rc = bt_gatt_notify(NULL, &gatt_radar.attrs[5], packet, sizeof(packet));
        if (!rc) {
            if (++index == total) { sent++; }
        } else if (rc != -ENOMEM && rc != -EAGAIN) {
            errors++;
            total = 0;
        }
        pace = now + 15;
    }
#endif
}
