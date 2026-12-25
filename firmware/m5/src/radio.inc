#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/random/random.h>


#define AR_UUID(x) BT_UUID_128_ENCODE(x,0xf44c,0x49d1,0x9a7d,0xb84970d97812)
#define AR_SERVICE AR_UUID(0x2fe89324)
static uint8_t info[12];
static atomic_t advertise = ATOMIC_INIT(1);
static atomic_t subscribed, status_pending;
static uint16_t session;
static uint32_t sent, errors;
static atomic_t linked;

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
    atomic_set(&subscribed, v == BT_GATT_CCC_NOTIFY);
}
BT_GATT_SERVICE_DEFINE(gatt_radar,
    BT_GATT_PRIMARY_SERVICE(BT_UUID_DECLARE_128(AR_SERVICE)),
    BT_GATT_CHARACTERISTIC(BT_UUID_DECLARE_128(AR_UUID(0x2fe89325)),
        BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY, BT_GATT_PERM_READ, read_status, NULL, NULL),
    BT_GATT_CCC(enable_status, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
    BT_GATT_CHARACTERISTIC(BT_UUID_DECLARE_128(AR_UUID(0x2fe89326)),
        BT_GATT_CHRC_NOTIFY, BT_GATT_PERM_NONE, NULL, NULL, NULL),
    BT_GATT_CCC(enable_frames, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE)
);
static const struct bt_data ad[] = {
    BT_DATA_BYTES(BT_DATA_FLAGS, BT_LE_AD_GENERAL | BT_LE_AD_NO_BREDR),
    BT_DATA_BYTES(BT_DATA_UUID128_ALL, AR_SERVICE),
    BT_DATA(BT_DATA_NAME_COMPLETE, "AR-M5", 5)
};
static void disconnected(struct bt_conn *conn, uint8_t reason)
{
    atomic_clear(&linked);
    atomic_clear(&subscribed);
    atomic_clear(&status_pending);
    atomic_set(&advertise, 1);
}
static void connected(struct bt_conn *conn, uint8_t err)
{
    if (err) { atomic_set(&advertise, 1); } else { atomic_set(&linked,1); }
}
BT_CONN_CB_DEFINE(callbacks) = { .disconnected = disconnected, .connected = connected };

static void radio_step(int64_t now, const struct frame *f, bool healthy, uint16_t seq)
{
    static int64_t retry, pace;
    static uint16_t sending;
    static uint8_t index, total;
    static uint8_t body[84];
    if (atomic_get(&advertise) && now >= retry) {
        atomic_clear(&advertise);
        if (bt_le_adv_start(BT_LE_ADV_CONN_FAST_1, ad, ARRAY_SIZE(ad), NULL, 0)) {
            atomic_set(&advertise, 1);
            retry = now + 500;
        }
    }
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
        total = atomic_get(&subscribed) ? body[0] + 2*body[6] : 0;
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
}
