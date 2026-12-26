#pragma once
#include <stdint.h>

// Eight bytes leave room for flags and the complete service UUID in legacy advertising.
// This public identifier is for selection only, never authentication.
static inline void radar_name(char out[9], uint32_t lo, uint32_t hi)
{
    uint32_t tag=2166136261u;
    for (unsigned i=0; i<8; i++) {
        uint8_t byte=(i<4 ? lo : hi) >> ((i%4)*8);
        tag=(tag^byte)*16777619u;
    }
    out[0]='A';
    out[1]='R';
    for (unsigned i=0; i<6; i++) out[7-i]="0123456789ABCDEF"[(tag>>(i*4))&15];
    out[8]=0;
}
