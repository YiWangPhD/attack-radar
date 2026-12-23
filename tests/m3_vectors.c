#include <stdio.h>
#include "../firmware/m3/src/demo.h"
static void show(uint8_t *b, int n) {
    for (int i=0; i<n; ++i) printf("%02x", b[i]);
    puts("");
}
static void emit(uint8_t *b, int seq) {
    uint8_t p[20];
    for (int i=0; i<=2*b[6]; i++) {
        fragment(p,b,7,seq,i);
        show(p,20);
    }
}
int main(void) {
    uint8_t b[MAX_BODY];
    status_encode(b,0x01020304,7);
    show(b,12);
    header(b,42000,0);
    emit(b,42);
    header(b,42000,2);
    record(b+14,1,204,86,-41,255);
    record(b+42,2,0,255,-68,0);
    emit(b,42);
    for (int t=0; t<600; t++) {
        generate(b,(t+1)*1000,t);
        emit(b,t);
    }
    return 0;
}
