#pragma once
#include <stdint.h>
#include <string.h>

/* Local test alias, deliberately unrelated to any hardware serial. */
#define AR_BOARD 0x41520301u
#define MAX_SOURCES 20
#define MAX_BODY (14 + 28 * MAX_SOURCES)

static void le16(uint8_t *p, uint16_t x) { p[0] = x; p[1] = x >> 8; }
static void le32(uint8_t *p, uint32_t x) { le16(p, x); le16(p+2, x >> 16); }

static void status_encode(uint8_t *p, uint32_t board, uint16_t session)
{
    p[0] = 1; p[1] = 1;
    le32(p+2, board);
    le16(p+6, session);
    p[8] = 0; p[9] = MAX_SOURCES; p[10] = 7; p[11] = 0;
}

/* Synthetic events occur 100 ms before the bucket closes. */
static void record(uint8_t *p, uint8_t id, uint16_t w, uint8_t rpm,
                   int8_t dbm, uint8_t event)
{
    int valid = rpm != 255;
    memset(p, 0, 28);
    p[0] = id;
    p[1] = (id == 1 ? 1 : 2) | 4 | 8 | 32 | (valid ? 16 : 0);
    le16(p+2, w);
    p[4] = valid ? rpm : 0;
    p[5] = dbm;
    p[6] = p[7] = p[9] = 1;
    p[8] = valid ? 1 : 255;
    p[10] = valid ? 0 : 2;
    le32(p+12, w);
    le16(p+16, p[4]);
    le16(p+18, dbm);
    p[20] = p[22] = p[23] = p[24] = 1;
    p[21] = valid;
    p[25] = 16; p[26] = event; p[27] = valid ? 3 : 1;
}

static void header(uint8_t *p, uint32_t ms, uint8_t n)
{
    p[0] = p[1] = 1;
    le32(p+2, ms);
    p[6] = p[7] = p[9] = n;
    p[8] = n ? n-1 : 0;
    le16(p+10, 0);
    le16(p+12, 3000);
}

static void fragment(uint8_t *out, const uint8_t *body, uint16_t session,
                     uint16_t seq, uint8_t index)
{
    le16(out, session); le16(out+2, seq);
    out[4] = index; out[5] = 1 + 2 * body[6];
    memcpy(out+6, body+14*index, 14);
}

static void generate(uint8_t *body, uint32_t ms, uint32_t tick)
{
    static const uint8_t scale[] = {2, 20, 0, 1};
    uint8_t n = scale[(tick / 30) % 4];
    header(body, ms, n);
    for (uint8_t id = 1; id <= n; id++) {
        uint16_t w = (id == 2 && tick % 10 == 9) ? 0 : 130 + 4*id + tick%40;
        record(body+14+28*(id-1), id, w, 72+id, -40-id, tick);
    }
}
