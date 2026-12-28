/* Tests fram.c on a laptop, against a small model of the CY15V116QSN.
   cc -std=c11 -Wall -Wextra -Werror -DFRAM_HAND_MV=1800 -Ifirmware tests/fram_test.c firmware/fram.c firmware/rail.c -o fram_test && ./fram_test
   That is the build for which a person has typed the voltage. Run it again without the -D, and with
   -DFRAM_HAND_MV=1900: nobody has typed a good voltage then, and the pins must stay closed, whatever
   the board measures.

   The model is as strict as the datasheet (Infineon 002-26981 Rev. *F), and in one point
   stricter: the real chip stays write enabled after a memory write (pages 18 and 47), and
   the model can also forget it. fram.c has to work with both. */
#include "board.h"
#include "fram.h"
#include <setjmp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int checks, failed;
#define CHECK(x) do { checks++; if (!(x)) { failed++; printf("%s:%d: wrong: %s\n", __FILE__, __LINE__, #x); } } while (0)

/* ---- the model ---- */
enum { SIZE = 0x200000, NEVER = -1 };
#ifndef FRAM_HAND_MV
#define FRAM_HAND_MV 0
#endif
enum { TYPED = FRAM_HAND_MV >= 1710 && FRAM_HAND_MV <= 1890 };
static const uint8_t ID[8] = { 0x60, 0x51, 0x80, 0x06 };   /* page 108; the lowest byte comes first, page 80 */
static uint8_t cells[SIZE];
static struct {
    uint8_t id[8], idle;             /* its ID; what the wire says when the chip is silent */
    uint32_t mv, deaf_until;         /* the measured supply; the time of its first answer */
    uint32_t good;                   /* when somebody first saw a good supply. 0: not yet */
    int forgets, power;              /* does it forget the write enable after a write? */
    int cut;                         /* so many more bytes arrive, then the power goes */
    int good_bytes, loose_bytes;     /* so many more bytes arrive, then the data wire is loose for so many */
    int good_again, loose_again;     /* and then the same once more. 0: no */
    int good_looks, bad_looks;       /* so many more times it says its ID right, then so many times with a wrong bit */
    int bad_byte, bad_now;           /* in this byte; is it this time? */
    int flip;                        /* so many more bytes come out right, then one has a wrong bit. 0: all are right */
    int bad_read;                    /* so many reads (03h) from now, one arrives as a write (02h): one wrong bit. 0: none */
    int reset;                       /* so many more steps on the wire, then only the STM32 starts anew. 0: never */
    int noise_in, noise_for;         /* so many good measurements, then so many wrong ones. The supply itself is fine */
    uint32_t noise_mv;
    int noise_flips;                 /* after that every second one is wrong, for ever */
    uint32_t us, dip_at, dip_us;     /* the time; the supply really goes away at dip_at, for dip_us. 0: never */
    uint32_t dip_again;              /* and once more, so long after that. 0: no */
    int dip_seen;                    /* a measurement that sees only a part of it says: 1 bad, 0 good */
    int in_a_row, bad_seen;          /* good measurements in a row; was the last one bad? */
    uint32_t highest;                /* of all measurements. rail_max() says it, and "hello" prints it: tests/ui_hw_test.c, main_test.c */
    int pins, selected, enabled;
    uint32_t n, at;                  /* bytes in this conversation; the next cell */
    uint8_t op;
    int broken;                      /* rules that fram.c broke */
    uint32_t opened, bytes, measured, looks;   /* how often the pins opened; all bytes on the wire; all measurements; all questions for the ID */
} chip;
static uint32_t now = 1;
static int stands;                   /* the clock stands still, as in board_emu.c */

/* Is the supply away between these two moments, for some time (all = 0) or for the whole time (1)? */
static int dip(uint32_t from, uint32_t to, uint32_t longer, int all) {
    uint32_t at = chip.dip_at;
    for (int i = chip.dip_us ? chip.dip_again ? 2 : 1 : 0; i; i--) {
        uint32_t end = at + chip.dip_us + longer;
        if (all ? from >= at && to <= end : to > at && from < end) return 1;
        at += chip.dip_us + chip.dip_again;
    }
    return 0;
}
/* Time passes. Without its supply, and 450 us after that (page 107), the chip hears nothing and forgets everything but its cells. */
static void pass(uint32_t us) {
    chip.us += us;
    if (dip(chip.us - us, chip.us, 450, 0)) { chip.enabled = 0; chip.op = 0; chip.n = 1; }
}
/* The rule after a bad measurement: let go of the pins, and do nothing before that. */
static void after_bad(void) { if (chip.bad_seen && chip.pins) chip.broken++; }

uint32_t millis(void) {
    static uint32_t asked;
    after_bad();
    if (stands) {
        if (++asked > 100000000) { printf("a wait never ends\n"); exit(1); }
        return now;
    }
    pass(1000);
    return now++;
}
static int supply_fine(void) { return chip.mv >= 1710 && chip.mv <= 1890; }
static uint32_t unseen, longest;         /* bytes since the last measurement; the most of them */
/* One measurement takes about 1 ms. */
uint32_t rail_mv(void) {
    uint32_t from = chip.us, mv = chip.mv;
    int fine;
    after_bad();
    unseen = 0;
    chip.measured++;
    pass(1000);
    if (dip(from, chip.us, 0, !chip.dip_seen)) mv = 1;
    if (chip.noise_in) chip.noise_in--;
    else if (chip.noise_for) { chip.noise_for--; mv = chip.noise_mv; }
    else if (chip.noise_flips && chip.noise_flips++ % 2) mv = chip.noise_mv;
    fine = mv >= 1710 && mv <= 1890;
    chip.in_a_row = fine ? chip.in_a_row + 1 : 0;
    chip.bad_seen = !fine;
    if (mv > chip.highest) chip.highest = mv;
    if (!fine) chip.good = 0;
    else if (!chip.good) chip.good = now;
    return mv;
}

/* The reset button of the STM32, in the middle of whatever it did. */
static jmp_buf reset_button;
static void step(void) { if (chip.reset && !--chip.reset) longjmp(reset_button, 1); }

/* The select line goes high, and the chip looks at what it got. 0: that was no whole command. */
static int select_up(void) {
    int whole = 1;
    if (!chip.power) return 1;
    if (chip.op == 0x06) { if (chip.n == 1) chip.enabled = 1; else whole = 0; }      /* page 32 */
    if (chip.op == 0x04) { if (chip.n == 1) chip.enabled = 0; else whole = 0; }      /* page 33 */
    if (chip.op == 0x02 && chip.forgets) chip.enabled = 0;
    if (chip.op == 0x9F && chip.n > 9) whole = 0;                                    /* undefined data, page 80 */
    return whole;
}
void fram_pins(int on) {
    if (on && (!TYPED || !supply_fine() || chip.in_a_row < 2)) chip.broken++;   /* a typed value and two good measurements in a row, or stay out */
    if (chip.selected) chip.broken++;
    if (on) chip.opened++;
    chip.pins = on;
}
void fram_select(int on) {
    step();
    pass(1);
    after_bad();
    if (!chip.pins || on == chip.selected) chip.broken++;
    chip.selected = on;
    if (on) chip.n = 0;
    else if (!select_up()) chip.broken++;
}
uint8_t fram_swap(uint8_t out) {
    uint8_t in = chip.idle;
    int loose = 0;
    step();
    pass(8);
    after_bad();
    if (!chip.pins || !chip.selected || !supply_fine()) chip.broken++;
    if (!stands && now - chip.good < 2) chip.broken++;     /* silence for 450 us (pages 14 and 107). Only 2 ticks are surely 1 ms */
    chip.bytes++;
    if (++unseen > longest) longest = unseen;
    if (chip.good_bytes) chip.good_bytes--;
    else if (chip.loose_bytes) { chip.loose_bytes--; loose = 1; out = 0xFF; }
    if (!chip.good_bytes && !chip.loose_bytes) { chip.good_bytes = chip.good_again; chip.loose_bytes = chip.loose_again; chip.good_again = chip.loose_again = 0; }
    if (!chip.cut) chip.power = chip.enabled = 0;
    else if (chip.cut > 0) chip.cut--;
    if (!chip.power || now < chip.deaf_until) { chip.op = 0; return in; }
    if (chip.n == 0) {
        if (out == 0x03 && chip.bad_read && !--chip.bad_read) out = 0x02;
        chip.op = out;
        chip.at = 0;
        if (out == 0x9F) { chip.looks++; chip.bad_now = !chip.good_looks && chip.bad_looks; if (chip.good_looks) chip.good_looks--; else if (chip.bad_looks) chip.bad_looks--; }
        if (!loose && out != 0x06 && out != 0x04 && out != 0x02 && out != 0x03 && out != 0x9F) chip.broken++;   /* reserved: page 11 */
    } else if (chip.op == 0x9F) {
        in = chip.n <= 8 ? chip.id[chip.n - 1] : 0xEE;
        if (chip.bad_now && (int)chip.n - 1 == chip.bad_byte) in ^= 8;
    }
    else if (chip.n <= 3) chip.at = (chip.at << 8 | out) % SIZE;                       /* A23 to A21 don't count */
    else {
        if (chip.op == 0x03) in = cells[chip.at];
        if (chip.op == 0x03 && chip.flip && !--chip.flip) in ^= 0x10;
        if (chip.op == 0x02 && chip.enabled) cells[chip.at] = out;
        chip.at = (chip.at + 1) % SIZE;                                                /* pages 47 and 58 */
    }
    chip.n++;
    return in;
}

/* ---- helpers ---- */
static uint32_t dice = 1;
static uint32_t roll(uint32_t below) { dice = dice * 1664525u + 1013904223u; return (dice >> 8) % below; }
static void fill(uint8_t *p, uint32_t n) { while (n--) *p++ = (uint8_t)roll(256); }

/* A healthy chip with random cells. The board isn't started yet. */
static void fresh(int forgets) {
    memset(&chip, 0, sizeof chip);
    memcpy(chip.id, ID, 8);
    chip.power = 1; chip.cut = NEVER; chip.mv = 1800; chip.idle = 0xFF; chip.forgets = forgets;
    fill(cells, SIZE);
}
/* Only the STM32 starts anew: its reset button, or the USB cable out and in. The memory stick feeds the
   F-RAM all the time, so the chip forgets nothing, also not that it is write enabled. This is one wiring:
   the level shifter goes off with PB11, and a resistor at the F-RAM pulls the select line up. With OE at VA,
   a TXS0108E holds the line with a pull-up of its own (SCES642L, 7.3.5). A TXB0108 without that resistor doesn't,
   and no test here shows what the chip does then. */
static void restart(void) {
    if (chip.selected) select_up();
    chip.pins = chip.selected = 0; chip.good = 0;
    fram_start();
}
/* The supply of the F-RAM was gone too: the cells stay, everything else starts anew. */
static void reboot(void) {
    chip.power = 1; chip.cut = NEVER; chip.enabled = chip.selected = 0;
    restart();
}
/* The board works, on normal memory, and leaves the chip alone. */
static void check_stand_in(void) {
    static uint8_t a[1024], b[1024];
    uint32_t bytes = chip.bytes;
    CHECK(!fram_real());
    CHECK(!chip.pins);
    fill(a, sizeof a);
    fram_write(8 * 1024, a, sizeof a);
    fram_read(8 * 1024, b, sizeof b);
    CHECK(!memcmp(a, b, sizeof a));
    fram_write(16 * 1024 - 3, a, 6);      /* it wraps after 16 KB, like the emulator */
    fram_read(0, b, 3);
    CHECK(!memcmp(a + 3, b, 3));
    fram_id();
    CHECK(chip.bytes == bytes);
    CHECK(!chip.broken);
}

/* ---- the tests ---- */
static void test_supply(void) {
    static const struct { uint32_t mv; int talk; } t[] = {
        { 0, 0 }, { 1, 0 }, { 1709, 0 }, { 1710, TYPED }, { 1800, TYPED }, { 1890, TYPED }, { 1891, 0 }, { 3000, 0 }, { 0xFFFFFFFF, 0 } };
    for (unsigned i = 0; i < sizeof t / sizeof *t; i++) {
        fresh(1);
        chip.mv = t[i].mv;
        fram_start();
        CHECK(fram_real() == t[i].talk);
        CHECK(!chip.broken);
        if (t[i].talk) { CHECK(fram_id() == 0x06805160); continue; }
        CHECK(!chip.opened && !chip.bytes);          /* the pins stayed closed */
        CHECK(fram_id() == 0);
        check_stand_in();
        CHECK(!chip.opened);
    }
}
static void test_id(void) {
    static const struct { uint8_t id[8]; int right; uint32_t says; } t[] = {
        { { 0x60, 0x51, 0x80, 0x06 }, 1, 0x06805160 },
        { { 0x63, 0x51, 0x80, 0x06 }, 1, 0x06805163 },                          /* a later revision of the chip, page 80 */
        { { 0 }, 0, 0 },
        { { 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF }, 0, 0xFFFFFFFF },
        { { 0x60, 0x51, 0x82, 0x06 }, 0, 0x06825160 },                          /* its 3 V sister, CY15B116QSN */
        { { 0x30, 0x28, 0xC0, 0x03 }, 0, 0x03C02830 },                          /* one clock too late: every bit moved */
        { { 0xC0, 0xA3, 0x00, 0x0C }, 0, 0x0C00A3C0 },                          /* one clock too early */
        { { 0x60, 0x51, 0x80, 0x06, 0, 0, 0, 1 }, 0, 0x06805160 },
        { { 0, 0, 0, 0, 0x60, 0x51, 0x80, 0x06 }, 0, 0x06805160 } };            /* four bytes late */
    for (unsigned i = 0; i < sizeof t / sizeof *t; i++) {
        fresh(1);
        memcpy(chip.id, t[i].id, 8);
        fram_start();
        CHECK(fram_real() == t[i].right);
        CHECK(fram_id() == t[i].says);               /* hil.py tells "nothing there" from "wrong ID" by it */
        CHECK(!chip.broken);
        if (!t[i].right) check_stand_in();
    }
    for (int idle = 0; idle < 256; idle += 255) {    /* no chip at all: the wire is always low, or always high */
        fresh(1);
        chip.power = 0; chip.idle = (uint8_t)idle;
        fram_start();
        check_stand_in();
    }
}
static void test_late_start(void) {
    uint32_t start;
    fresh(1);                                        /* a little late: the first try fails, a later one doesn't */
    chip.deaf_until = now + 22;
    fram_start();
    CHECK(fram_real() && chip.opened > 1);
    fresh(1);                                        /* much too late: memory takes over, for good */
    chip.deaf_until = now + 1000;
    start = now;
    fram_start();
    CHECK(now - start <= 40);                        /* and it doesn't hold up the show. Our clock runs a bit fast: every look costs 1 ms */
    check_stand_in();
    now += 2000;
    check_stand_in();
}
/* Somebody switches the stick on after the board. Shortly after is fine. Later, the board has shown
   other cards already, so it stays with normal memory until the next start. */
static void test_late_supply(void) {
    fresh(1);
    chip.dip_us = 20000;                             /* no supply for the first 20 ms */
    fram_start();
    CHECK(fram_real() && !chip.broken);
    for (int seen = 0; seen < 2; seen++) {
        fresh(1);
        chip.dip_us = 60000; chip.dip_seen = seen;
        fram_start();
        CHECK(!fram_real() && !chip.opened && !chip.bytes);
        now += 1000; chip.us += 1000000;             /* the supply is perfect now */
        check_stand_in();
        CHECK(!chip.opened);
        restart();                                   /* the black button */
        CHECK(fram_real());
    }
}
/* 1,000 random blocks at three places, one of them across the end. A second copy
   of the whole chip says what must be in every cell. */
static void test_blocks(int forgets) {
    enum { ROOM = 4096 };
    static const uint32_t place[3] = { 0, SIZE / 2 - 77, SIZE - ROOM / 2 };
    static uint8_t want[SIZE];
    int bad = 0, across = 0;
    fresh(forgets);
    memcpy(want, cells, SIZE);
    fram_start();
    for (int i = 0; i < 1000; i++) {
        uint8_t a[1024], b[1024];
        uint32_t n = 1 + roll(1024), at = place[roll(3)] + roll(ROOM - n + 1);
        fill(a, n);
        fram_write(at % SIZE, a, n);
        for (uint32_t k = 0; k < n; k++) want[(at + k) % SIZE] = a[k];
        across += at < SIZE && at + n > SIZE;
        n = 1 + roll(1024); at = place[roll(3)] + roll(ROOM - n + 1);
        fram_read(at % SIZE, b, n);
        for (uint32_t k = 0; k < n; k++) bad += b[k] != want[(at + k) % SIZE];
    }
    CHECK(!bad);
    CHECK(across > 20);                              /* the end was really tried */
    CHECK(!memcmp(want, cells, SIZE));               /* and nothing else was touched */
    CHECK(fram_real() && !chip.broken);
}
/* The start reads all 16 KB, which takes 0.3 s. In that time too, somebody looks after the supply: at least after
   every 1 KB and the few bytes of a command, 8 ms. */
static void test_long_start(void) {
    fresh(0);
    longest = 0;
    restart();
    CHECK(fram_real() && chip.bytes > 2 * 16 * 1024 && longest <= 1024 + 32);
    /* The supply goes away in the middle. Then the pins are off after 8 ms. */
    fresh(0);
    chip.dip_at = 200000; chip.dip_us = 100000000;
    longest = 0;
    restart();
    CHECK(!fram_real() && !chip.pins && longest <= 1024 + 32);
}
static void test_wrap(void) {
    static const uint8_t a[8] = { 1, 2, 3, 4, 5, 6, 7, 8 };
    uint8_t b[8];
    fresh(1);
    fram_start();
    fram_write(SIZE - 3, a, 8);
    CHECK(!memcmp(cells + SIZE - 3, a, 3) && !memcmp(cells, a + 3, 5));
    fram_read(SIZE - 3, b, 8);
    CHECK(!memcmp(a, b, 8));
    fram_read(0, b, 0);                              /* nothing is also a length */
    fram_write(0, a + 7, 0);
    CHECK(cells[0] == 4 && !chip.broken);
}
/* A card, then a mark that says "the card is complete". The power goes after every possible byte. */
static void test_power_cut(int forgets) {
    enum { AT = 2048, N = 100, MARK = 0 };
    static uint8_t old[SIZE], a[N], b[N];
    static const uint8_t mark = 0xA5;
    int cuts = 0, half = 0;
    fresh(forgets);
    cells[MARK] = 0;
    memcpy(old, cells, SIZE);
    fill(a, N);
    for (int cut = 0; !cuts; cut++) {
        uint32_t done = 0;
        memcpy(cells, old, SIZE);
        reboot();
        chip.cut = cut;
        fram_write(AT, a, N);
        fram_write(MARK, &mark, 1);
        if (chip.power) cuts = cut;                  /* everything fitted: this was the last round */
        reboot();
        CHECK(fram_real());
        fram_read(AT, b, N);
        while (done < N && b[done] == a[done]) done++;
        half += done && done < N;
        CHECK(!memcmp(b + done, old + AT + done, N - done));      /* finished bytes are new, all others are old */
        CHECK(cells[MARK] != mark || done == N);                  /* the mark never lies */
        cells[MARK] = old[MARK]; memcpy(cells + AT, old + AT, N);
        CHECK(!memcmp(cells, old, SIZE));
        CHECK(!chip.broken);
        if (failed) return;
    }
    CHECK(cuts > N && half > N / 2);
}
/* The same, but only the STM32 starts anew, after every possible step. The chip may still be
   write enabled then. So the first command after the start must lock it: otherwise one wrong
   bit in the first read of the cards turns it into a write, and that erases a card. */
static uint8_t new_card[100];
static void save_card(void) {
    static const uint8_t mark = 0xA5;
    fram_write(2048, new_card, sizeof new_card);
    fram_write(0, &mark, 1);
}
static int reset_during(void (*work)(void), int steps) {
    chip.reset = steps;
    if (setjmp(reset_button)) return 1;
    work();
    chip.reset = 0;
    return 0;
}
static void test_only_the_stm32_restarts(int forgets) {
    enum { AT = 2048, N = sizeof new_card };
    static uint8_t old[SIZE];
    int half = 0, unlocked = 0, steps = 1, again = 1;
    fresh(forgets);
    cells[0] = 0;
    memcpy(old, cells, SIZE);
    fill(new_card, N);
    for (; again; steps++) {
        uint32_t done = 0;
        memcpy(cells, old, 4096);
        reboot();
        again = reset_during(save_card, steps);
        unlocked += chip.enabled;
        chip.bad_read = 1 + steps % 2;               /* the worst that can come now */
        restart();
        CHECK(!chip.bad_read && !chip.enabled && !chip.broken);
        while (done < N && cells[AT + done] == new_card[done]) done++;
        half += done && done < N;
        CHECK(!memcmp(cells + AT + done, old + AT + done, N - done));
        CHECK(cells[0] != 0xA5 || done == N);
        cells[0] = 0; memcpy(cells + AT, old + AT, N);
        CHECK(!memcmp(cells, old, 32 * 1024));
        restart();
        CHECK(fram_real());
        if (failed) return;
    }
    CHECK(steps > 2 * N && half > N / 2 && unlocked > N);
}
/* One bad measurement, at every possible moment. The supply is fine, so the F-RAM must stay in use. */
static uint8_t blank[1024];
static void one_show(int *good) {
    uint8_t a[64], b[64];
    fram_start();
    for (int i = 0; i < 3; i++) {
        fill(a, sizeof a);
        fram_write(3000, a, sizeof a);
        fram_read(3000, b, sizeof b);
        *good &= !memcmp(a, b, sizeof a);
        *good &= fram_id() == 0x06805160 && fram_real() && !memcmp(cells + 3000, a, sizeof a);
    }
}
static void test_noise(void) {
    static const uint32_t wrong[] = { 1950, 900, 0 };
    int all, good = 1;
    fresh(1);
    chip.noise_in = 1000;                            /* how many measurements are there? */
    one_show(&good);
    all = 1000 - chip.noise_in;
    CHECK(good && all > 15);
    for (int w = 0; w < 3; w++) for (int length = 1; length <= 4; length++) for (int at = 0; at < all; at++) {
        if (at + length > 3 && at < 2) continue;     /* the start has 5 tries for two good ones in a row, and no more */
        good = 1;
        chip.noise_in = at; chip.noise_for = length; chip.noise_mv = wrong[w];
        one_show(&good);
        CHECK(good && !chip.noise_for && !chip.broken);
        if (failed) { printf("   %d bad, %u mV, after %d good ones\n", length, (unsigned)wrong[w], at); return; }
    }
    /* Five in a row are no noise any more, and neither is every second one. */
    for (int flips = 0; flips < 2; flips++) {
        uint32_t bytes;
        fram_start();
        CHECK(fram_real());
        chip.noise_for = flips ? 0 : 5; chip.noise_flips = flips; chip.noise_mv = 1950;
        bytes = chip.bytes;
        fram_read(0, blank, 8);
        CHECK(!fram_real() && !chip.pins && !chip.broken && chip.bytes == bytes);
        CHECK(!memcmp(blank, cells, 8));             /* our copy helps out */
        chip.noise_flips = 0;
        check_stand_in();                            /* and it is final until the next start */
        fram_start();
        CHECK(fram_real());
        /* The same at the start: no byte, and no pin. */
        bytes = chip.bytes; chip.opened = 0;
        chip.noise_for = flips ? 0 : 4; chip.noise_flips = flips;
        fram_start();
        CHECK(!fram_real() && !chip.opened && chip.bytes == bytes && !chip.broken);
        chip.noise_flips = 0;
    }
}
/* One wrong bit in the ID, in each question of the show and in each byte. The chip is there, so it must stay in use:
   Keyway asks for the ID every 4 seconds, so in an hour of the show a rare wrong bit is no longer rare. */
static void test_a_wrong_bit_in_the_id(void) {
    int good = 1, all;
    fresh(1);
    one_show(&good);
    all = (int)chip.looks;
    CHECK(good && all > 30);
    for (chip.bad_byte = 0; chip.bad_byte < 8; chip.bad_byte++) for (int at = 0; at < all; at++) {
        good = 1;
        chip.good_looks = at; chip.bad_looks = 1;
        one_show(&good);
        CHECK(good && !chip.bad_looks && !chip.broken);
        if (failed) { printf("   byte %d of the ID, question %d\n", chip.bad_byte, at); return; }
    }
    /* The same right after a supply that was gone for a moment. */
    chip.bad_byte = 2;
    for (int bad = 0; bad < 2; bad++) {
        uint32_t opened = chip.opened;
        fram_start();
        chip.noise_for = 1; chip.noise_mv = 1950; chip.bad_looks = bad;
        CHECK(fram_id() == 0x06805160 && fram_real() && !chip.noise_for && !chip.bad_looks && !chip.broken);
        CHECK(chip.opened == opened + 2);            /* the pins did let go in between */
    }
    /* A chip that never says its name again is another matter: two questions, and it is over until the next start. */
    for (int supply = 0; supply < 2; supply++) {
        uint32_t start;
        fram_start();
        CHECK(fram_real());
        chip.noise_for = supply; chip.bad_looks = 1000; chip.looks = 0; start = now;
        CHECK(fram_id() == 0x06885160 && !fram_real() && !chip.pins);
        CHECK(chip.looks == 2 && now - start <= 40);
        chip.bad_looks = 0;                          /* now it does, but its cards are old */
        check_stand_in();
    }
}
/* The rule for every access says: go over the wire, look, go over the wire again. The second look at the ID must not
   weaken it. The data wire is loose twice: from somewhere in the write until into the look, and again while fram.c reads
   what it wrote. The wire rests high and the data is all ones, so a silent chip seems to say "I have them". */
static void test_two_gaps(void) {
    enum { AT = 2048, N = 8, WRITE = 9 + 1 + 4 + N + 1, LOOK = 9 };   /* the bytes until the look, with one look before them */
    uint8_t ones[N], b[N];
    int told = 0, stays = 0;
    fresh(1);
    fram_start();
    memset(ones, 0xFF, N);
    for (int first = 9; first < WRITE; first++) for (int end = WRITE + 1; end <= WRITE + LOOK; end++) for (int pause = 0; pause <= 2 * LOOK; pause += 3) {
        if (!fram_real()) fram_start();
        memset(cells + AT, 0, N);
        chip.good_bytes = first; chip.loose_bytes = end - first;
        chip.good_again = WRITE + LOOK - end + pause; chip.loose_again = 4 + N + LOOK;
        fram_write(AT, ones, N);
        chip.good_bytes = chip.loose_bytes = chip.good_again = chip.loose_again = 0;   /* and the wire is fine again */
        told += fram_real() && memcmp(cells + AT, ones, N);
        stays += fram_real();
        fram_read(AT, b, N);
        CHECK(!memcmp(b, ones, N) && !chip.broken);
    }
    CHECK(!told);                                    /* it never says "written" when it isn't */
    CHECK(stays > 0);
}
/* The supply really goes away for a moment, and comes back. A dead chip answers with all 0 or all 1,
   twice the same. Nobody may take that for a card, or think that a write has worked. */
static int stayed, gave_up;
static void one_dip(int what, uint32_t at, uint32_t length, uint32_t again) {
    enum { AT = 2048, N = 8, MARK = 0 };
    static const uint8_t mark = 0xA5;
    uint8_t old[N], a[N], b[N];
    chip.dip_us = 0;
    if (!fram_real()) fram_start();
    fill(old, N);
    cells[MARK] = 0;
    fram_write(AT, old, N);
    fill(a, N);
    if (what > 1) memset(a, what == 2 ? 0 : 0xFF, N);
    chip.dip_at = chip.us + at; chip.dip_us = length; chip.dip_again = again;
    if (what) fram_write(AT, a, N); else memcpy(a, old, N);     /* 0: only read. 1: write random bytes. 2: only 0. 3: only 1 */
    fram_read(AT, b, N);
    CHECK(!memcmp(a, b, N));
    fram_write(MARK, &mark, 1);
    CHECK(cells[MARK] != mark || !memcmp(cells + AT, a, N));
    CHECK(!chip.broken);
    if (fram_real()) { stayed++; CHECK(cells[MARK] == mark); } else gave_up++;
    if (failed) printf("   what %d, dip of %u us after %u us, again after %u, idle %d, seen %d\n", what, (unsigned)length, (unsigned)at, (unsigned)again, chip.idle, chip.dip_seen);
}
static void test_dip(int seen, int idle) {
    static const uint16_t length[] = { 5, 60, 200, 700, 1100, 2500, 5000 };
    fresh(1);
    chip.idle = (uint8_t)idle; chip.dip_seen = seen;
    fram_start();
    stayed = gave_up = 0;
    for (int what = 0; what < 4 && !failed; what++)
        for (unsigned l = 0; l < sizeof length / sizeof *length; l++) for (uint32_t at = 0; at < 3000 && !failed; at += 23) one_dip(what, at, length[l], 0);
    CHECK(stayed > 300 && gave_up > 30);
    /* Somebody wiggles the stick: two gaps. The first one spoils the first pass and is seen,
       the second one comes right after we took the pins again. */
    stayed = gave_up = 0;
    for (int what = 0; what < 4 && !failed; what += 1 + !!what)
        for (uint32_t again = 3000; again < 14000 && !failed; again += 80) one_dip(what ? idle ? 3 : 2 : 0, 1050, 1300, again);
    CHECK(gave_up > 5);
}
/* Nobody uses the F-RAM, and somebody pulls the stick. main.c has nothing to do and calls fram_idle()
   again and again. It switches off. From then on it only measures: the next access decides how it goes on. */
static void idle_for(uint32_t time) { for (uint32_t t = now; now - t < time; millis()) fram_idle(); }
static void test_idle(void) {
    uint8_t a[64], b[64];
    uint32_t bytes, start;
    for (int again = 0; again < 2; again++) {        /* 1: the supply comes back */
        fresh(1);
        fram_start();
        fill(a, sizeof a);
        fram_write(3000, a, sizeof a);
        bytes = chip.bytes; chip.measured = chip.opened = 0;
        idle_for(1000);
        CHECK(chip.measured >= 9 && chip.measured <= 11 && chip.pins);
        chip.mv = 1950;
        start = now;
        while (chip.pins && now - start < 1000) fram_idle();
        CHECK(!chip.pins && now - start <= 110);
        chip.measured = 0;
        idle_for(1000);
        if (again) chip.mv = 1800;
        idle_for(1000);
        CHECK(chip.measured >= 18 && chip.measured <= 22 && !chip.opened && !chip.pins && chip.bytes == bytes && !chip.broken);
        chip.in_a_row = 0; chip.good = 0;            /* what fram_idle() has seen is no permission: the access needs two good ones of its own */
        fram_read(3000, b, sizeof b);
        CHECK(!memcmp(a, b, sizeof a) && fram_real() == again && chip.pins == again && !chip.broken);
    }
    fram_start();
    chip.mv = 1950;
    fram_start();                                    /* without an F-RAM it still measures, for "max", and opens nothing */
    chip.measured = chip.opened = 0;
    idle_for(1000);
    CHECK(chip.measured >= 9 && chip.measured <= 11 && !chip.opened && !chip.broken);
}
/* The stick stays on after we have let go, and too much voltage breaks the F-RAM then too. So somebody must see it: a
   contact reads 0, the supply rises to 2,600 mV between two questions of the laptop, and falls again.
   All ways to closed pins: 0 a bad measurement, 1 the F-RAM went silent, 2 it was never there, 3 nor was its supply. */
static void test_watch_goes_on(void) {
    static const uint32_t after[] = { 0, 1500, 1800 };   /* what the contact says after the rise */
    uint8_t a[64];
    for (int way = 0; way < 4; way++) for (int i = 0; i < 3; i++) {
        fresh(1);
        if (way == 2) chip.power = 0;
        if (way == 3) chip.mv = 0;
        fram_start();
        if (way == 1) { chip.power = 0; fram_read(0, a, sizeof a); }
        CHECK(fram_real() == !way && chip.pins == !way);
        chip.mv = 0;
        idle_for(500 + 37 * (uint32_t)i);
        CHECK(!chip.pins && chip.highest <= 1890);
        uint32_t bytes = chip.bytes;
        chip.opened = 0;
        chip.mv = 2600; idle_for(200);
        chip.mv = after[i];
        chip.measured = 0;
        idle_for(60000);                             /* it goes on for as long as the board runs */
        CHECK(chip.highest == 2600 && chip.measured >= 590 && chip.measured <= 610);
        CHECK(!chip.opened && !chip.pins && chip.bytes == bytes && fram_real() == !way && !chip.broken);
        if (after[i] != 1800) continue;
        chip.in_a_row = 0; chip.good = 0;
        fram_read(0, a, sizeof a);                   /* and only now, if the F-RAM is still in use, the pins open again */
        CHECK(chip.pins == !way && fram_real() == !way && !chip.broken);
    }
}
/* A clock that stands still must not stop the board. */
static void test_no_clock(void) {
    fresh(1);
    stands = 1;
    fram_start();
    CHECK(fram_real() && !chip.broken);
    chip.mv = 1950;
    fram_id();
    CHECK(!fram_real() && !chip.pins && !chip.broken);
    fram_start();
    CHECK(!fram_real() && !chip.pins && !chip.broken);
    stands = 0;
}
/* The data wire to the chip is loose for a moment, at every possible byte. A mark that
   is written last must never stand over wrong data. main.c trusts this at its start. */
static void test_loose_wire(void) {
    enum { AT = 2048, N = 40, MARK = 0 };
    static const uint8_t mark = 0xA5;
    uint8_t a[N], b[N];
    int unhurt = 0, lost = 0;
    for (int length = 1; length <= 4; length += 3) for (int first = 0; !unhurt || first < unhurt; first++) {
        memset(&chip, 0, sizeof chip);
        memcpy(chip.id, ID, 8);
        chip.mv = 1800; chip.idle = 0xFF; chip.forgets = first & 1;
        memset(cells, 0, 16 * 1024);
        reboot();
        fill(a, N);
        chip.good_bytes = first; chip.loose_bytes = length;
        fram_write(AT, a, N);
        if (chip.loose_bytes == length) unhurt = first;           /* it came after the write: the last round */
        chip.loose_bytes = 0;                                     /* the wire is fine again */
        fram_write(MARK, &mark, 1);
        CHECK(cells[MARK] != mark || !memcmp(cells + AT, a, N));
        CHECK(fram_real() == (cells[MARK] == mark));              /* and everybody can see it */
        lost += !fram_real();
        fram_read(AT, b, N);
        CHECK(!memcmp(a, b, N));                                  /* the show goes on with the right data */
        fram_read(MARK, b, 1);
        CHECK(b[0] == mark && !chip.broken);
        if (failed) return;
    }
    CHECK(lost > 2 * N);
}
/* The power of the chip goes while its cards are copied at the start. Half a copy
   is worse than none: it could hold the mark, but not the cards. */
static void test_half_copy(void) {
    uint8_t b[1024];
    int left = 0;
    fresh(1);
    chip.power = 1; chip.good = 0; chip.cut = 5000;
    fram_start();
    CHECK(!fram_real());
    for (uint32_t at = 0; at < 16 * 1024; at += sizeof b) { fram_read(at, b, sizeof b); for (unsigned i = 0; i < sizeof b; i++) left += b[i] != 0; }
    CHECK(!left);
    check_stand_in();
}
/* The chip goes away in the middle of a read. The caller still gets the right card. */
static void test_lost_in_a_read(void) {
    uint8_t b[1024];
    enum { ALL = 9 + 2 * (4 + 1024) + 9 };           /* the ID, the card twice with its command, the ID again */
    for (int cut = 0; cut < ALL + 53; cut += cut < 16 ? 1 : 53) {
        fresh(1);
        fram_start();
        chip.cut = cut;
        fram_read(3 * 1024, b, sizeof b);
        CHECK(!memcmp(b, cells + 3 * 1024, sizeof b));
        CHECK(fram_real() == (cut >= ALL) && !chip.broken);
    }
}
/* One wrong bit while the cards are copied at the start, for example from a level shifter that is
   too slow. main.c would not see its mark and write all cards anew, also over a card that somebody
   made. So the board must not use the F-RAM then, and what is in it stays as it is. */
static void test_wrong_bit(void) {
    static uint8_t before[SIZE], b[16 * 1024];
    static const int place[] = { 1, 8, 1024, 9999, 16 * 1024, 16 * 1024 + 1, 20000, 32 * 1024 };
    for (unsigned i = 0; i < sizeof place / sizeof *place; i++) {
        int left = 0;
        fresh(1);
        memcpy(before, cells, SIZE);
        chip.flip = place[i];
        fram_start();
        CHECK(!chip.flip);                           /* it really happened */
        CHECK(!fram_real() && !chip.pins);
        fram_read(0, b, sizeof b);
        for (unsigned k = 0; k < sizeof b; k++) left += b[k] != 0;
        CHECK(!left);                                /* so main.c finds no mark, and fills normal memory */
        check_stand_in();
        CHECK(!memcmp(before, cells, SIZE));
        reboot();
        CHECK(fram_real());                          /* the next start is a new chance */
    }
    /* The same when main.c asks for its mark, after a good start: it must see the right bytes. */
    for (int flip = 1; flip <= 16; flip++) {
        fresh(1);
        memcpy(before, cells, SIZE);
        fram_start();
        chip.flip = flip;
        fram_read(0, b, 8);
        CHECK(!chip.flip && !memcmp(b, before, 8));
        CHECK(!fram_real());
        fram_write(0, b + 8, 8);                     /* and whatever it writes now can't hurt a card */
        CHECK(!memcmp(before, cells, SIZE) && !chip.broken);
    }
}
/* One wrong bit turns a read (03h) into a write (02h), and a read sends zeros. The real chip stays
   write enabled after a write, so it would erase a card. It must be locked again before the next read. */
static void test_read_becomes_write(void) {
    enum { AT = 2048 };
    static uint8_t want[SIZE];
    uint8_t b[256];
    for (int which = 1; which <= 3; which++) {       /* the look after the write, then the two passes of a read */
        fresh(0);
        fram_start();
        fill(b, sizeof b);
        memcpy(want, cells, SIZE);
        memcpy(want + AT, b, sizeof b);
        chip.bad_read = which;
        fram_write(AT, b, sizeof b);
        fram_read(AT, b, sizeof b);
        CHECK(!chip.bad_read && !chip.broken);
        CHECK(!memcmp(want, cells, SIZE));
        CHECK(!memcmp(want + AT, b, sizeof b));
        CHECK(!fram_real());
    }
    for (int which = 1; which <= 2; which++) {       /* the reset button in the middle of a write: the chip keeps its power */
        fresh(0);
        chip.enabled = 1;
        chip.bad_read = which;
        memcpy(want, cells, SIZE);
        fram_start();
        CHECK(!chip.bad_read && !chip.broken && !fram_real());
        CHECK(!memcmp(want, cells, SIZE));
    }
}
/* The data is in the chip and not only in our copy, and it survives the cable. */
static void test_reboot(void) {
    uint8_t a[64], b[64];
    fresh(0);
    fram_start();
    fill(a, sizeof a);
    fram_write(7 * 1024, a, sizeof a);
    CHECK(!memcmp(cells + 7 * 1024, a, sizeof a));
    cells[7 * 1024 + 5] ^= 0xFF;                     /* only the chip knows this */
    a[5] ^= 0xFF;
    fram_read(7 * 1024, b, sizeof b);
    CHECK(!memcmp(a, b, sizeof a));
    for (int i = 0; i < 2; i++) {
        if (i) reboot(); else restart();
        fram_read(7 * 1024, b, sizeof b);
        CHECK(fram_real() && !memcmp(a, b, sizeof a));
    }
}
/* A wire comes loose, or the supply leaves its window, in the middle of the show. */
static void test_lost(uint32_t mv, uint8_t id) {
    static uint8_t want[16 * 1024], b[16 * 1024];
    uint32_t bytes;
    fresh(1);
    fram_start();
    fill(b, 3 * 1024);
    fram_write(8 * 1024, b, 1024);
    fram_write(SIZE - 500, b + 1024, 1024);          /* across the end: the second half lands in the first cells */
    fram_write(5 * sizeof want + 3000, b + 2048, 1024);   /* far away: must not land in our copy */
    memcpy(want, cells, sizeof want);
    chip.mv = mv; chip.id[2] = id;
    bytes = chip.bytes;
    fram_read(0, b, sizeof b);
    CHECK(!memcmp(want, b, sizeof b));               /* the same cards as before */
    CHECK(!fram_real() && !chip.pins && !chip.broken);
    CHECK(mv == 1800 || chip.bytes == bytes);        /* not one more byte with a wrong supply */
    CHECK(fram_id() == (mv == 1800 ? 0x06005160u | (uint32_t)id << 16 : 0));
    chip.mv = 1800; chip.id[2] = ID[2];              /* it comes back, but its cards are old now */
    check_stand_in();
    reboot();
    CHECK(fram_real());
}

/* Nobody typed a voltage. Then a perfect measurement opens nothing, not even after an hour, and fram.c doesn't measure at all. */
static void test_nobody_typed(void) {
    for (int noise = 0; noise < 2; noise++) {
        fresh(1);
        chip.noise_flips = noise; chip.noise_mv = 1950;
        for (int i = 0; i < 3; i++) {
            fram_start();
            idle_for(20000);
            check_stand_in();
            CHECK(!chip.opened && !chip.bytes && !fram_id());
            CHECK(!chip.measured);
            restart();
        }
    }
}
static int the_end(void) {
    printf("fram (typed: %d mV): %d checks, %d wrong\n", FRAM_HAND_MV, checks, failed);
    return failed != 0;
}

int main(void) {
    int somebody = TYPED;                            /* a variable, or Microsoft's compiler warns about an "if" that never changes */
    test_supply();
    if (!somebody) { test_nobody_typed(); return the_end(); }
    test_id();
    test_late_start();
    test_late_supply();
    for (int forgets = 0; forgets < 2; forgets++) { test_blocks(forgets); test_power_cut(forgets); test_only_the_stm32_restarts(forgets); }
    test_long_start();
    test_wrap();
    test_noise();
    test_a_wrong_bit_in_the_id();
    test_two_gaps();
    for (int i = 0; i < 4; i++) test_dip(i & 1, i & 2 ? 0xFF : 0);
    test_idle();
    test_watch_goes_on();
    test_no_clock();
    test_loose_wire();
    test_half_copy();
    test_wrong_bit();
    test_lost_in_a_read();
    test_read_becomes_write();
    test_reboot();
    test_lost(1800, 0x00);
    test_lost(1891, 0x80);
    test_lost(0, 0x80);
    return the_end();
}
