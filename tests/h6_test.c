/* Runs firmware/h6.c on a laptop, step by step, with a model of its registers.
   cc -std=c11 -Wall -Wextra -Werror -Ifirmware tests/h6_test.c -o h6_test && ./h6_test */
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static int checks, failed;
#define CHECK(x) do { checks++; if (!(x)) { failed++; printf("%s:%d: wrong: %s\n", __FILE__, __LINE__, #x); } } while (0)

/* ---- the model ---- */
static struct { uint32_t ahb, a_idr, b_moder, b_ospeedr, b_idr, b_odr, d_moder, d_odr, bsrr, stk[3], last, other; int waited; } r;
static int broken, why;                      /* broken rules, and the line of the first one */
#define RULE(x) do { if (!(x) && !broken++) why = __LINE__; } while (0)
static uint32_t mode(int pin) { return r.b_moder >> 2 * pin & 3; }
static int high(int pin) { return r.b_odr >> pin & 1; }
static void settle(void) {
    static int was_on, was; static uint32_t odr;
    int on, lines, moved;
    if (r.last == 0x40020418) r.b_odr = (r.b_odr & ~(r.bsrr >> 16)) | (r.bsrr & 0xFFFF);
    if (r.last == 0x40020C18) r.d_odr = (r.d_odr & ~(r.bsrr >> 16)) | (r.bsrr & 0xFFFF);
    r.last = 0;
    on = mode(11) == 1 && high(11);
    lines = (int)(r.b_moder >> 24);
    RULE(mode(14) == 0);                                     /* nobody drives the F-RAM's output */
    for (int pin = 11; pin < 16; pin++) RULE(mode(pin) <= 1);   /* and no pin belongs to the SPI */
    RULE((r.b_moder & 0x3FFFFF) == 0x280 && (r.b_ospeedr & 0x3FFFFF) == 0xC0 && !(r.b_odr & 0x7FF));   /* the neighbours */
    RULE(!(r.d_moder & 0xFFFFFF) && !(r.d_odr & 0xFFF));
    /* It gets 1 us for each change before a line moves (0.41 us to go off, 1 us to go on: see board_hw.c). */
    moved = (r.b_odr & 0xB000) != odr || lines != was;
    if (moved) RULE(r.waited);
    if (on != was_on) r.waited = 0;
    /* While the shifter is on, no line changes. Only step 6 lets go of all of them. */
    if (on && was_on) RULE((r.b_odr & 0xB000) == odr && (lines == was || lines == 0));
    was_on = on; was = lines; odr = r.b_odr & 0xB000;
}
static volatile uint32_t *reg(uint32_t a) {
    settle();
    r.last = a;
    RULE(a >> 10 != 0x40020800 >> 10 && !(r.ahb >> 2 & 1));   /* never port C: PC1 hangs on the 1.8 V directly, and stays the input that it is after a reset */
    switch (a) {
    case 0x40023830: return &r.ahb;
    case 0x40020010: return &r.a_idr;
    case 0x40020400: return &r.b_moder;
    case 0x40020408: return &r.b_ospeedr;
    case 0x40020410: return &r.b_idr;
    case 0x40020C00: return &r.d_moder;
    case 0x40020418: case 0x40020C18: RULE(r.ahb >> 1 & r.ahb >> 3 & 1); r.bsrr = 0; return &r.bsrr;
    }
    if (a >= 0xE000E010 && a <= 0xE000E018) return &r.stk[(a - 0xE000E010) / 4];
    RULE(!"SysTick, and nothing else: no SPI, no other clock");
    r.other = 0;
    return &r.other;
}
#define REG(a) (*reg(a))
#define DSB() ((void)0)
#define PAUSE(us) do { settle(); if ((us) >= 1) r.waited = 1; } while (0)
#define CPUID 0x410FC241u

static char said[4000]; static const char *line_in;
#include "board.h"
void uart_init(void) { r.ahb |= 1; }
void uart_put(char c) { size_t n = strlen(said); if (n < sizeof said - 1) { said[n] = c; said[n + 1] = 0; } }
int uart_line(char *to, int cap) { if (!line_in) return 0; snprintf(to, (size_t)cap, "%s", line_in); line_in = 0; return 1; }

#define main h6_main
#include "../firmware/h6.c"
#undef main

/* ---- the tests ---- */
static void run(int ms_, int button) { r.a_idr = (uint32_t)button; for (; ms_; ms_--) { SysTick_Handler(); turn(); } settle(); }
static void press(void) { said[0] = 0; run(5, 1); run(3, 0); run(100, 1); run(4, 0); run(3, 1); run(100, 0); }   /* a real button bounces */
static uint32_t shine(void) { return r.d_odr >> 12 & 15; }

/* What must be on the wires: 0 low, 1 high, Z: nobody drives it. */
static const struct { char oe, select, clock, data; uint32_t lights; const char *word; } want[9] = {
    { 'Z', 'Z', 'Z', 'Z', 9, "OE" },
    { '1', '0', '0', '0', 1, "below 0.15 V" },
    { '1', '1', '0', '0', 2, "select" },
    { '1', '0', '1', '0', 3, "clock" },
    { '1', '0', '0', '1', 4, "data in" },
    { '1', '1', '1', '1', 5, "1.71 to 1.89 V" },
    { '1', 'Z', 'Z', 'Z', 6, "TXS0108E" },
    { '1', '1', '0', '0', 7, "data out" },
    { '1', '1', '1', '1', 8, "0.5 V" } };
static char wire(int pin) { return mode(pin) == 1 ? high(pin) ? '1' : '0' : 'Z'; }
static void check_step(int n) {
    char title[20];
    snprintf(title, sizeof title, "~H6 step %d: ", n);
    CHECK(wire(11) == want[n].oe && wire(12) == want[n].select && wire(13) == want[n].clock && wire(15) == want[n].data);
    CHECK((shine() & (n == 7 ? 7 : 15)) == want[n].lights);
    CHECK(!strncmp(said, title, strlen(title)) && strstr(said, want[n].word) && strstr(said, "F-RAM must NOT be in"));
    CHECK(n || (strstr(said, "PC1") && strstr(said, "no capacitor")));   /* it can hide a voltage that is too high: rail.h */
    CHECK(n || (strstr(said, "OE must show less than 0.15 V if its wire goes to PB11") && strstr(said, "1.71 to 1.89 V if it goes to the stick's 1.8 V")));
    CHECK(n != 8 || strstr(said, "with its own switch"));   /* pulling USB would switch it off too, and then this step shows nothing */
    CHECK(!broken);
    if (broken) printf("   rule in line %d, step %d\n", why, n);
}
int main(void) {
    r.b_moder = 0x280; r.b_ospeedr = 0xC0; r.a_idr = 1;      /* the values after a reset; and somebody holds the button */
    h6_start();
    {   /* the very first line */
        static const char title[] = "~H6 wire test, NOT the show. Is the F-RAM in its place? Then switch everything off now, and take it out.\n";
        CHECK(!strncmp(said, title, sizeof title - 1));
        memmove(said, said + sizeof title - 1, strlen(said + sizeof title - 1) + 1);
    }
    CHECK(r.stk[0] == 7 && r.stk[1] == 15999);               /* 1 ms at 16 MHz, with the interrupt */
    run(200, 1);
    check_step(0);
    run(200, 0);
    for (int round = 0; round < 2; round++) for (int n = 0; n < 9; n++) {
        if (n || round) press();
        check_step(n);
        said[0] = 0;
        run(6000, 0);                                        /* the sentence comes again: the terminal may open late */
        check_step(n);
        if (n == 7) for (int i = 0; i < 6; i++) {            /* the blue light follows PB14 */
            r.b_idr = (uint32_t)(i & 1) << 14;
            run(2, 0);
            CHECK(shine() == (i & 1 ? 15u : 7u));
        }
        said[0] = 0;
        line_in = "hello";
        turn();
        CHECK(strstr(said, "{\"r\":\"hello\",\"fw\":\"H6") == said && strstr(said, "\"real\":[]}\n") && !strstr(said, "keyway"));
        CHECK(strstr(said, "~H6 step"));
    }
    printf("h6: %d checks, %d wrong\n", checks, failed);
    return failed != 0;
}
