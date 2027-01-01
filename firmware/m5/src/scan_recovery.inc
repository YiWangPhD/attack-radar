static unsigned scan_attempts;
static void check_scan(int64_t now,uint8_t *state)
{
    static int64_t retry_at;
    bool known=!ant_channel_status_get(0,state);
    if (known) *state&=STATUS_CHANNEL_STATE_MASK;
    if (known && *state==STATUS_SEARCHING_CHANNEL) {
        atomic_clear(&closed);
        scan_attempts=0;
        retry_at=0;
        return;
    }
    atomic_set(&closed,1);
    if (!known || *state!=STATUS_ASSIGNED_CHANNEL || now<retry_at) return;
    // An open request alone is not proof that discovery resumed.
    ant_channel_open(0);
    retry_at=now+(1000LL << MIN(scan_attempts,5u));
    scan_attempts++;
}
