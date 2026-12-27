/* Runs the real driver of the F-RAM's wires (firmware/board_hw.c) on a laptop, together with
   fram.c. pins_model.h stands in for the registers and judges every write.
   cc -std=c11 -Wall -Wextra -Werror -Ifirmware tests/pins_test.c firmware/fram.c firmware/rail.c -o pins_test && ./pins_test */
#include "pins_model.h"
#include <string.h>
#define millis board_millis                  /* the test has its own clock and its own supply */
#define rail_mv board_rail_mv
#include "../firmware/board_hw.c"
#undef millis
#undef rail_mv

static int checks, failed;
#define CHECK(x) do { checks++; if (!(x)) { failed++; printf("%s:%d: wrong: %s\n", __FILE__, __LINE__, #x); } } while (0)
#define CHECK_RULES() do { settle(); CHECK(!port.broken); if (port.broken) printf("   pins_model.h:%d: broken %d times, first: %s\n", port.line, port.broken, port.why); } while (0)

/* ---- behind the shifter: a small F-RAM that does everything right ---- */
static uint8_t cells[16 * 1024];
static uint32_t now, mv, seen, bytes, n, at;
static int enabled; static uint8_t op;
uint32_t millis(void) { return now++; }
uint32_t rail_mv(void) { return seen = mv; }
static int good(uint32_t v) { return v >= 1710 && v <= 1890; }
static int wire_supply_ok(void) { return good(mv); }
static int wire_allowed(void) { return good(seen); }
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
static void test_no_supply(void) {
    static const uint32_t t[] = { 0, 1, 1709, 1891, 1950, 3000, 0xFFFFFFFF };
    uint8_t b[4];
    for (unsigned i = 0; i < sizeof t / sizeof *t; i++) {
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
    fram_read(0, b, 4);
    CHECK(!memcmp(b, cells, 4));
    CHECK_RULES();
    check_released();
}

int main(void) {
    test_no_supply();
    test_good_supply();
    test_supply_lost();
    printf("pins: %d checks, %d wrong\n", checks, failed);
    return failed != 0;
}
