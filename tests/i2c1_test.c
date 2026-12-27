/* firmware/i2c1.c on the laptop. Its registers are a model of I2C1, the two pins, the SysTick and a screen.
   The model follows RM0090 rev 23, sections 27.3.3 and 27.6, as far as i2c1.c uses them. It can't prove that the
   real chip does the same, and its times are only close: see "look".
   Run: cc -std=c11 -Wall -Wextra -Werror -O2 tests/i2c1_test.c -o i2c1_test && ./i2c1_test */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static volatile uint32_t *reg(uint32_t address);
#define REG(a) (*reg(a))
static void half_clock(void);
#define HALF_CLOCK() half_clock()
#include "../firmware/i2c1.c"

#define CHECK(x) do { if (!(x)) { printf("FAILED line %d: %s\n", __LINE__, #x); exit(1); } } while (0)

/* ---- what can go wrong ---- */
static int absent;              /* no I2C1 and no port B, as in an emulator: they read 0 */
static int systick_stopped;
static int refuse;              /* this byte gets no acknowledge: 0 the address, 1 the first byte ... -1 none */
static int hang;                /* at this byte the unit stops working until it is reset. -1 never */
static int hang_low;            /* and when it stops, a part holds the data line for 9 clocks */
static int busy_locked;         /* "busy" stays on until the unit is reset */
static int false_bus_error;     /* ES0182, 2.10.1 */
static int falls;               /* a part pulls the data line low for so many clocks, right after we looked at BUSY */
static int fight;               /* at this byte somebody else pulls the data line, and the unit notices it */
static int sda_low, scl_low;    /* something pulls the line: for so many clocks by hand. -1 for ever */
/* A part that lost us in the middle of a byte. It goes on where it was as soon as clocks come. */
static enum { QUIET, LISTENS, SENDS } part; static int part_bit, part_low; static uint8_t part_byte;
static void part_pulls(void) { part_low = part == LISTENS ? part_bit == 8 : part == SENDS && part_bit < 8 && !(part_byte >> (7 - part_bit) & 1); }

/* ---- the model ---- */
enum { BIT = 160 };             /* cycles at 100 kHz */
static uint32_t look, half;     /* cycles for one round of a waiting loop, on the chip 30 to 60, and for HALF_CLOCK(), 36 to 60 */
static uint32_t mem[16][12];
static uint32_t now, cr1, sr1, sr2, resets, hand_scl = 1, hand_sda = 1;
static uint32_t moved, bus_free, shift_end, buffer, buffer_full, saw_sr1;
static enum { OFF, STARTING, WAIT_ADDRESS, ADDRESS, WAIT_SR2, IDLE_TX, SENDING, STOPPING } state;
static uint8_t got[64], shifting; static int got_n, starts, stops, hand_stops, byte_no, dead;

static uint32_t *cell(uint32_t a) {
    uint32_t base = a >> 8 == 0x400238 ? 0 : a >> 8 == 0x400204 ? 1 : a >> 8 == 0x400054 ? 2 : 3;
    return &mem[base][(a & 0xFF) / 4 % 12];
}
static int by_hand(void) { return (mem[1][0] >> 12 & 3) == 1 && (mem[1][0] >> 18 & 3) == 1; }
static int scl(void) { return !scl_low && (!by_hand() || hand_scl); }
static int sda(void) { return !sda_low && !part_low && (!by_hand() || hand_sda); }
static void unit_reset(void) { cr1 = sr1 = 0; sr2 = sda() && scl() ? 0 : BUSY; state = OFF; buffer_full = 0; dead = busy_locked = 0; memset(mem[2], 0, sizeof mem[2]); }

static void written(uint32_t a, uint32_t v) {       /* i2c1.c wrote v */
    if (absent) return;
    switch (a) {
    case 0x40020418: {
        uint32_t c = scl(), d = sda(), was = hand_scl << 1 | hand_sda;
        if (v & SCL) hand_scl = 1; else if (v & SCL << 16) hand_scl = 0;
        if (v & SDA) hand_sda = 1; else if (v & SDA << 16) hand_sda = 0;
        /* 2.2 us between two changes, only the data line may follow a falling clock at once */
        if (was != (hand_scl << 1 | hand_sda)) { CHECK(!by_hand() || now - moved >= 36 || v == SDA << 16); moved = now; }
        if (c && !hand_scl && sda_low > 0) sda_low--;
        if (c && scl() && !d && sda()) { hand_stops++; bus_free = now; }
        CHECK(!(c && scl() && d && !sda()));        /* a start by hand would wake up every part */
        if (c && scl() && d != (uint32_t)sda()) part = QUIET;
        else if (c && !scl()) part_bit = (part_bit + 1) % 9;
        else if (!c && scl() && part == SENDS && part_bit == 8 && sda()) part = QUIET;     /* nobody acknowledged */
        part_pulls();
        break; }
    case 0x40023820:
        if (v & 1u << 21) { unit_reset(); resets++; }
        else CHECK(!by_hand() && now - moved >= 36);        /* p. 855: the lines are free before the reset ends */
        break;
    case 0x40020400:                                /* the old unit may still hold the clock (p. 844, note 1) */
        if ((v >> 12 & 3) == 2) CHECK(mem[0][8] & 1u << 21);
        if ((v >> 12 & 3) == 1) CHECK(hand_scl && hand_sda);        /* no pin may pull down when it becomes an output */
        moved = now;
        break;
    case 0x40005400:
        CHECK(!(cr1 & (START | STOP)));             /* p. 857: no write while one of them is pending */
        if ((v & PE) && !(cr1 & PE)) CHECK(mem[2][7] == 80 && mem[2][8] == 17 && mem[2][1] == 16);
        CHECK(v & PE || !(cr1 & PE));
        cr1 = v &= 0xFFFF;
        if (v & START && resets) CHECK(now - bus_free >= 75);       /* 4.7 us between a stop and a start */
        if (v & START && !dead) { if (sr2 & BUSY) break; state = STARTING; shift_end = now + BIT; }
        if (v & STOP && !dead) { state = STOPPING; shift_end = now + BIT; }
        break;
    case 0x4000541C: case 0x40005420: CHECK(!(cr1 & PE)); break;        /* p. 865, 866 */
    case 0x40005410:
        if (state == WAIT_ADDRESS && saw_sr1) { sr1 &= ~SB; state = ADDRESS; shifting = (uint8_t)v; shift_end = now + 9 * BIT; }
        else if (state == IDLE_TX) { shifting = (uint8_t)v; sr1 = (sr1 | TXE) & ~BTF; state = SENDING; shift_end = now + 9 * BIT; }
        else if (state == SENDING) { CHECK(!buffer_full); buffer = v; buffer_full = 1; sr1 &= ~TXE; }
        else CHECK(!"DR written at the wrong time");
        break;
    }
}
static void step(uint32_t cost) {                   /* time goes on */
    now += cost;
    if (!systick_stopped) mem[3][6] = 15999 - now % 16000;
    if (state != OFF && state != STOPPING && hang >= 0 && byte_no == hang && !dead) { dead = 1; if (hang_low) sda_low = 9; }
    if (state != OFF && byte_no == fight) { sda_low = 3; fight = -1; }
    if (dead || absent || now < shift_end) return;
    if (state != OFF && !sda()) { sr1 |= ARLO; state = OFF; return; }
    if (!scl()) return;                             /* the clock is held: nothing moves */
    int refused = byte_no == refuse;
    switch (state) {
    case STARTING: cr1 &= ~START; sr1 |= SB; sr2 |= BUSY; state = WAIT_ADDRESS; starts++; saw_sr1 = 0; if (false_bus_error) sr1 |= 1 << 8; break;
    case ADDRESS:
        byte_no++;
        if (refused || shifting != 0x3C << 1) { sr1 |= AF; state = OFF; } else { sr1 |= ADDR; state = WAIT_SR2; saw_sr1 = 0; }
        break;
    case SENDING:
        byte_no++;
        if (refused) { sr1 |= AF; sr1 &= ~TXE; state = OFF; break; }
        got[got_n++ % 64] = shifting;
        if (buffer_full) { shifting = (uint8_t)buffer; buffer_full = 0; sr1 |= TXE; shift_end = now + 9 * BIT; }
        else { sr1 |= TXE | BTF; state = IDLE_TX; }
        break;
    case STOPPING: cr1 &= ~STOP; sr1 &= ~(TXE | BTF); sr2 &= ~BUSY; state = OFF; stops++; bus_free = now; break;
    default: break;
    }
}
static volatile uint32_t *reg(uint32_t a) {
    static uint32_t last_a, given; static uint32_t slot;
    /* The access before this one may have been a write. For DR, BSRR and CR1 every write counts, even of the same value. */
    if (last_a && slot != given) {
        if (!absent && last_a != 0x40020418 && last_a != 0x40005410) *cell(last_a) = slot;
        written(last_a, slot);
    }
    step(a == 0xE000E018 || a == 0x40005414 ? look / 2 : 5);
    last_a = a;
    if (a == 0xE000E018) { slot = mem[3][6]; last_a = 0; return &slot; }
    if (a == 0xE000E014) { slot = 15999; last_a = 0; return &slot; }
    if (absent) slot = 0;
    else if (a == 0x40020410) slot = (scl() ? SCL : 0u) | (sda() ? SDA : 0u);
    else if (a == 0x40005414) { slot = sr1; saw_sr1 = 1; }
    else if (a == 0x40005418) {
        if (!sda() || !scl()) sr2 |= BUSY;
        slot = sr2 | (busy_locked ? BUSY : 0u);
        if (falls && state == OFF) { sda_low = falls; falls = 0; }
        if (state == WAIT_SR2 && saw_sr1) { sr1 = (sr1 & ~ADDR) | TXE; state = IDLE_TX; }
    } else if (a == 0x40005400) slot = cr1 | 1u << 31;                    /* so that every write counts */
    else if (a == 0x40005410 || a == 0x40020418) slot = 0xFFFFFFFF;         /* only written, and never this value */
    else slot = *cell(a);
    given = slot;
    return &slot;
}

static void half_clock(void) { (void)REG(0xE000E014); now += half; }      /* first the model sees the last write */

/* ---- the tests ---- */
static const uint8_t text[17] = { 0x40, 1, 2, 3, 3, 3, 7, 8, 9, 10, 11, 12, 13, 14, 15, 0, 255 };
static double worst;
static int send(uint8_t address, uint32_t n) {
    uint32_t t = now;
    got_n = starts = stops = hand_stops = byte_no = 0;
    int r = i2c1_send(address, text, n);
    (void)REG(0xE000E014);                          /* the model sees the last write */
    double ms = (now - t) / 16000.0;
    if (ms > worst) worst = ms;
    CHECK(ms <= 2.0);
    if (r == 0) CHECK(got_n == (int)n && !memcmp(got, text, n) && starts == 1 && stops == 1);
    return r;
}
static void healthy(void) { refuse = hang = fight = -1; hang_low = busy_locked = false_bus_error = sda_low = scl_low = absent = systick_stopped = 0; }
static void good(void) { CHECK(send(0x3C, 17) == 0); CHECK(sda() && scl() && !by_hand()); }

static void settings(void) {     /* our bits are right, and those of the others are as they were */
    CHECK(mem[0][0] == 0x0A && mem[0][4] == (1u << 17 | 1u << 21) && mem[0][8] == 0);
    CHECK(mem[1][0] == (0xAA000280u | 2u << 12 | 2u << 18) && mem[1][1] == (0x8000u | SCL | SDA));
    CHECK(mem[1][3] == (0x40000100u | 1u << 12 | 1u << 18));
    CHECK(mem[1][8] == (5u | 4u << 24) && mem[1][9] == (0x55550000u | 4u << 4));
    CHECK(mem[2][2] == 1u << 14);
}
static void all(void) {
    /* the first start. The other bits are SPI2, USART2 and pins of somebody else */
    memset(mem, 0, sizeof mem);
    started = 0; resets = 0;
    hand_scl = hand_sda = 0;                        /* the output register is 0 after a reset (p. 285) */
    mem[0][0] = 8; mem[0][4] = 1u << 17; mem[1][0] = 0xAA000280; mem[1][1] = 0x8000; mem[1][3] = 0x40000100; mem[1][8] = 5; mem[1][9] = 0x55550000;
    healthy(); worst = 0;
    good(); settings(); CHECK(resets == 1); good(); CHECK(resets == 1);          /* it sets itself up, and only once */
    printf("17 bytes: %.2f ms\n", worst);
    for (uint32_t n = 0; n < 17; n++) CHECK(send(0x3C, n) == 0);
    /* nobody answers */
    worst = 0; CHECK(send(0x3D, 17)); CHECK(hand_stops == 1); printf("nobody answers: %.2f ms\n", worst); CHECK(worst < 0.4); good();
    /* a byte without an acknowledge, the last one too */
    for (int k = 0; k <= 17; k++) { refuse = k; CHECK(send(0x3C, 17)); CHECK(hand_stops == 1); healthy(); good(); }
    /* somebody else pulls the data line: over at once, not only at the time limit */
    for (int k = 0; k <= 17; k++) { worst = 0; fight = k; CHECK(send(0x3C, 17)); CHECK(worst < 0.4 + 0.1 * k); healthy(); good(); }
    /* the unit stops in the middle. 18: before its STOP */
    worst = 0;
    for (int k = 0; k <= 18; k++) { hang = k; CHECK(send(0x3C, 17)); healthy(); good(); }
    for (int k = 0; k <= 18; k++) { sda_low = 9; hang = k; hang_low = 1; CHECK(send(0x3C, 17)); healthy(); good(); }   /* the longest way */
    printf("the unit hangs: %.2f ms at most\n", worst);
    busy_locked = 1; good();                                                    /* a wrong "busy" is repaired at once */
    /* somebody else used the pins by hand and left one or both of them so, for example link.c */
    for (int k = 1; k < 4; k++) {
        if (k & 1) mem[1][0] = (mem[1][0] & ~(3u << 12)) | 1u << 12;
        if (k & 2) mem[1][0] = (mem[1][0] & ~(3u << 18)) | 1u << 18;
        good(); settings();
    }
    mem[1][1] &= ~(uint32_t)SCL; good(); settings();                            /* or not open drain any more */
    mem[1][1] &= ~(uint32_t)SDA; good(); settings();
    mem[1][8] ^= 1u << 24; good(); settings();                                  /* or for another unit */
    mem[1][9] ^= 1u << 4; good(); settings();
    false_bus_error = 1; good(); healthy();
    /* a line is low before we start: a part waits for 1 to 9 clocks, or it is a short */
    worst = 0;
    for (int k = 1; k <= 9; k++) { sda_low = k; good(); }
    for (int k = 1; k <= 9; k++) { falls = k; good(); }
    /* our board was reset in the middle of a byte, and the part wasn't. It may listen or send, at any bit */
    for (int bit = 0; bit < 9; bit++) for (int byte = 0; byte < 256; byte++) {
        started = 0; part = LISTENS; part_bit = bit; part_pulls(); good(); CHECK(part == QUIET);
        started = 0; part = SENDS; part_byte = (uint8_t)byte; part_bit = bit; part_pulls(); good(); CHECK(part == QUIET);
    }
    printf("first free the bus, then 17 bytes: %.2f ms at most\n", worst);
    worst = 0;
    sda_low = -1; CHECK(send(0x3C, 17)); CHECK(send(0x3C, 17)); sda_low = 0; good();
    scl_low = -1; CHECK(send(0x3C, 17)); CHECK(send(0x3C, 17)); scl_low = 0; good();
    /* an emulator without I2C1, with and without a SysTick */
    double before_it = worst;
    worst = 0; absent = 1; CHECK(send(0x3C, 17)); CHECK(send(0x3C, 17)); absent = 0;
    CHECK(worst < 0.2);                             /* its pins read 0: no reason to wait */
    worst = before_it;
    systick_stopped = 1; absent = 1; CHECK(send(0x3C, 17)); absent = 0; hang = 3; CHECK(send(0x3C, 17)); healthy();
    printf("no I2C1 at all, or no SysTick: %.2f ms at most\n", worst);
    good();
}
int main(void) {
    for (look = 20, half = 36; look <= 60; look += 20, half += 12) { printf("-- %u cycles for a look at a flag, %u for a pin\n", (unsigned)look, (unsigned)half); all(); }
    puts("i2c1: ok");
    return 0;
}
