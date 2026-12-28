/* Runs the real firmware/board_hw.c on a laptop, together with fram.c: the F-RAM's wires, and the
   list of what is real. pins_model.h stands in for the registers and judges every write.
   cc -std=c11 -Wall -Wextra -Werror -DFRAM_HAND_MV=1800 -Ifirmware tests/pins_test.c firmware/fram.c firmware/rail.c -o pins_test && ./pins_test
   Run it again without the -D: nobody has typed a voltage then, and the shifter never goes on. */
#ifndef FRAM_HAND_MV
#define FRAM_HAND_MV 0
#endif
#include "pins_model.h"
#include <string.h>
#define millis board_millis                  /* the test has its own clock and its own supply */
#define rail_mv board_rail_mv
/* board_hw.c has a weak version of these two, and it also calls them. A driver file replaces the weak
   version when the firmware is linked. Here its name becomes ..._void, and the calls go to ..._ below. */
#define rail_last(x) rail_last_##x(x)
#define ui_real(x) ui_real_##x(x)
uint32_t rail_last_(void);
int ui_real_(void);
#include "../firmware/board_hw.c"
#undef millis
#undef rail_mv
#undef rail_last
#undef ui_real

static int checks, failed;
#define CHECK(x) do { checks++; if (!(x)) { failed++; printf("%s:%d: wrong: %s\n", __FILE__, __LINE__, #x); } } while (0)
#define CHECK_RULES() do { settle(); CHECK(!port.broken); if (port.broken) printf("   pins_model.h:%d: broken %d times, first: %s\n", port.line, port.broken, port.why); } while (0)

/* ---- behind the shifter: a small F-RAM that does everything right ---- */
static uint8_t cells[16 * 1024];
static uint32_t now, mv, seen, bytes, n, at;
static int enabled; static uint8_t op;
uint32_t millis(void) { return now++; }
uint32_t rail_mv(void) { return seen = mv; }
static uint32_t last; static int ui;         /* what the driver of lights, button, piezo and voltage says */
uint32_t rail_last_(void) { return last; }
int ui_real_(void) { return ui; }
static int good(uint32_t v) { return v >= 1710 && v <= 1890; }
static int wire_supply_ok(void) { return good(mv); }
static int wire_allowed(void) { return good(FRAM_HAND_MV) && good(seen); }
static void wire_select(int on) {
    if (on) { n = 0; op = 0; return; }
    if (op == 0x06) enabled = 1;
    if (op == 0x04) enabled = 0;
}
static uint8_t wire_byte(uint8_t out) {
    static const uint8_t id[8] = { 0x60, 0x51, 0x80, 0x06 };
    uint8_t in = 0xFF;
    bytes++;
    if (n == 0) { op = out; at = 0; }
    else if (op == 0x9F) in = n <= 8 ? id[n - 1] : 0xEE;
    else if (n <= 3) at = at << 8 | out;
    else {
        if (op == 0x03) in = cells[at % sizeof cells];
        if (op == 0x02 && enabled) cells[at % sizeof cells] = out;
        at++;
    }
    n++;
    return in;
}

/* ---- the tests ---- */
static void start(uint32_t supply) {
    memset(&port, 0, sizeof port);
    port_reset();
    mv = supply; seen = 0; bytes = 0;
    board_init();
    settle();
}
/* The shifter is off because somebody drives its OE low, and nobody holds the other four pins. */
static void check_released(void) {
    CHECK(mode(11) == 1 && !(port.odr >> 11 & 1) && !port.oe);
    CHECK(port.moder >> 24 == 0);
}
/* What every start does, with or without the F-RAM. */
static void test_start(void) {
    start(0);
    CHECK(port.stk_load == 15999 && port.stk_ctrl == 7);     /* 16,000 cycles at 16 MHz are 1 ms, with the interrupt */
    CHECK(port.a_pupdr == (0x64000000 | 1u << 6));           /* PA3 is pulled up, and the programmer's pins are as before */
    CHECK(port.d_moder == 1u << 24);                         /* the green light, and no other pin of port D */
    CHECK_RULES();
}
static void test_no_supply(void) {
    static const uint32_t t[] = { 0, 1, 1709, 1891, 1950, 3000, 0xFFFFFFFF, 1710, 1800, 1890 };
    uint8_t b[4];
    for (int i = 0; i < (good(FRAM_HAND_MV) ? 7 : 10); i++) {     /* nobody typed a voltage: the good ones open nothing either */
        start(t[i]);
        fram_id(); fram_read(0, b, 4); fram_write(0, b, 4);
        CHECK_RULES();
        check_released();
        CHECK(!port.raised && !bytes && !fram_real());
    }
}
static void test_good_supply(void) {
    uint8_t a[300], b[300];
    for (uint32_t v = 1710; v <= 1890; v += 90) {
        for (unsigned i = 0; i < sizeof cells; i++) cells[i] = (uint8_t)(i * 7 + v);
        start(v);
        CHECK(fram_real() && port.raised == 1 && port.oe);
        CHECK(fram_id() == 0x06805160);
        for (unsigned i = 0; i < sizeof a; i++) a[i] = (uint8_t)(i * 3 + 1);
        fram_write(5000, a, sizeof a);
        fram_read(5000, b, sizeof b);
        CHECK(!memcmp(a, b, sizeof a) && !memcmp(a, cells + 5000, sizeof a) && fram_real());
        CHECK_RULES();
    }
}
/* The supply goes away in the show: the shifter goes off, then the pins let go. */
static void test_supply_lost(void) {
    uint8_t b[4];
    start(1800);
    mv = 900;
    for (int i = 0; i < 200; i++) board_idle();      /* nobody uses it right now */
    CHECK_RULES();
    check_released();
    mv = 1800;
    fram_read(0, b, 4);
    CHECK(!memcmp(b, cells, 4) && fram_real() && port.oe);
    CHECK_RULES();
    start(1800);
    mv = 900;
    fram_read(0, b, 4);
    CHECK(!memcmp(b, cells, 4));
    CHECK_RULES();
    check_released();
}
/* The list of what is real, in every combination. The page and hil.py believe only this list. */
static void test_real(void) {
    static const char *const want[8] = {     /* 1: the F-RAM, 2: a measured voltage, 4: the driver ui_hw.c */
        "[5,8,11,12]", "[5,6,8,11,12]", "[5,7,8,11,12]", "[5,6,7,8,11,12]",
        "[3,4,5,8,9,10,11,12,13]", "[3,4,5,6,8,9,10,11,12,13]", "[3,4,5,7,8,9,10,11,12,13]", "[3,4,5,6,7,8,9,10,11,12,13]" };
    const char *text;
    char before[40];
    for (int i = 0; i < 8; i++) {
        if (i & 1 && !good(FRAM_HAND_MV)) continue;
        start(i & 1 ? 1800 : 0);
        last = i & 2 ? 1800 : 0;
        ui = i & 4;
        CHECK(!strcmp(board_real(), want[i]));
    }
    text = board_real();                     /* the full list. While somebody prints it, everything changes */
    strcpy(before, text);
    last = 0; mv = 0; ui = 0;
    fram_id();
    CHECK(!fram_real() && !strcmp(text, before));
    CHECK(!strcmp(board_real(), want[0]));   /* the voltage was there at the start, and is gone now */
    last = 3000;                             /* also a wrong voltage is a real measurement */
    CHECK(!strcmp(board_real(), want[2]));
    last = 0;
    CHECK(!ui_real_void() && !rail_last_void() && !board_rail_mv() && !rail_max());   /* without that driver nothing is real */
}

int main(void) {
    test_start();
    test_no_supply();
    if (good(FRAM_HAND_MV)) { test_good_supply(); test_supply_lost(); }
    test_real();
    printf("pins (typed: %d mV): %d checks, %d wrong\n", FRAM_HAND_MV, checks, failed);
    return failed != 0;
}
