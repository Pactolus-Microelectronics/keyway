/* Tests the driver of the lights, the piezo, the button and the voltage on a laptop.
   A small model of the chip answers in place of the registers: it knows the clocks, the pins, the
   two timers, the ADC with the charge on its capacitor, and time.
   cc -std=c11 -Wall -Wextra -Werror -Ifirmware tests/ui_hw_test.c firmware/ui.c firmware/rail.c firmware/oled.c -o ui_hw_test && ./ui_hw_test */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static uint32_t chip_get(uint32_t a);
static void chip_set(uint32_t a, uint32_t v);
static void chip_pause(uint32_t us);
static uint32_t chip_mask(void);
static void chip_unmask(uint32_t was);
#define REG_GET chip_get
#define REG_SET chip_set
#define PAUSE chip_pause
#define IRQ_OFF chip_mask
#define IRQ_BACK chip_unmask
#define oled_draw drawn                    /* the texts for the screen end here */
#include "../firmware/ui_hw.c"
#undef oled_draw
static char texts[400];
void drawn(const char *small, const char *big) { size_t n = strlen(texts); snprintf(texts + n, sizeof texts - n, "%s/%s ", small, big); }

static int checks, failed;
#define CHECK(x) do { checks++; if (!(x)) { failed++; printf("%s:%d: wrong: %s\n", __FILE__, __LINE__, #x); } } while (0)

/* ---- the model ---- */
enum { RC = 0x40023800, PA = 0x40020000, PC = 0x40020800, PD = 0x40020C00, T3 = 0x40000400, T4 = 0x40000800, AD = 0x40012000 };
static uint32_t rcc[64], pa[16], pc[16], pd[16], t3[20], t4[20], adc[256];
static double ns;                          /* the time */
static int masked, strange;                /* interrupts off? how often was something wrong? */
static double masked_since, masked_longest;

/* The world around PC1, in volt, pF, uA and kOhm. */
static struct { int wire, loose, adc_dead, no_adc, dies_after, asleep; uint32_t disturbed[3]; int by; double rail, vdda, leak, pf, noise; uint32_t calibration; } w;
static double pin, cap;                    /* voltage of the pin and of the ADC's capacitor */
static double vref_on = -1, adc_on = -1, done = -1; static uint32_t result; static int calibration_read;
static int starts;                         /* conversions so far */
static uint32_t used3[2], used4[2];        /* PSC and ARR that the timers really use: only an update event takes them over */
static double lowest, open_reads; static int in_row;   /* of the 16 readings of one measurement; and the highest of these for an open pin */

static uint32_t mode(void) { return pc[0] >> 2 & 3; }                /* 0 input, 3 analog */
static uint32_t pull(void) { return pc[3] >> 2 & 3; }                /* 1 up, 2 down */
/* The pin during dt nanoseconds. together: the ADC's capacitor hangs on it. */
static void pin_live(double dt, int together) {
    double pf = w.pf + (together ? 4 : 0);
    int touches = w.wire && (!w.loose || rand() % 2);
    if (touches) pin = w.rail;
    else {
        pin += w.leak * dt / 1000 / pf;
        if (mode() == 0 && pull() == 2) for (double t = 0; t < dt; t += 100) pin -= pin * 100 / (50 * pf);  /* 50 kOhm; in analog mode it's off */
        if (mode() == 0 && pull() == 1) pin = w.vdda;
        if (pin < 0) pin = 0;
        if (pin > w.vdda) pin = w.vdda;
    }
    if (together) cap = pin;
}
static void pass(double dt) { ns += dt; pin_live(dt, 0); }
/* An interrupt may come between any two steps, unless they are off. */
static void step(void) { pass(125); if (!masked && rand() % 20 == 0) pass(1000 + rand() % 20000); }
static void chip_pause(uint32_t us) { pass(us * 1000.); step(); }
static uint32_t chip_mask(void) { uint32_t was = masked; if (!masked) { masked = 1; masked_since = ns; } return was; }
static void chip_unmask(uint32_t was) { if (!was) { masked = 0; if (ns - masked_since > masked_longest) masked_longest = ns - masked_since; } }

static uint32_t *find(uint32_t a) {
    uint32_t ahb = rcc[12], apb1 = rcc[16], apb2 = rcc[17], page = a & ~0x3FFu, off = (a & 0x3FF) / 4;
    int on = 1; uint32_t *r = 0;
    if (page == RC) r = &rcc[off];
    else if (page == PA) r = &pa[off], on = ahb & 1;
    else if (page == PC) r = &pc[off], on = ahb >> 2 & 1;
    else if (page == PD) r = &pd[off], on = ahb >> 3 & 1;
    else if (page == T3) r = &t3[off], on = apb1 >> 1 & 1;
    else if (page == T4) r = &t4[off], on = apb1 >> 2 & 1;
    else if (page == AD) r = &adc[off], on = apb2 >> 8 & 1;
    if (w.asleep && r && !on) { static uint32_t zero; zero = 0; return &zero; }   /* without its clock a part reads as 0 */
    if (!r || !on || a % 4) { strange++; printf("access to %08X without a clock, or to nothing\n", (unsigned)a); static uint32_t none; return &none; }
    return r;
}
static void sample(void) {
    static const int cycles[8] = { 3, 15, 28, 56, 84, 112, 144, 480 };
    uint32_t channel = adc[13] & 31;
    int smp = channel >= 10 ? cycles[adc[3] >> 3 * (channel - 10) & 7] : cycles[adc[4] >> 3 * channel & 7];
    double t = smp * 125., volt = 0;
    if (adc_on < 0 || ns - adc_on < 3000 || done >= 0) strange++;        /* start-up 3 us; one after the other */
    if (channel == 11) {
        if (mode() != 3) strange++;                                  /* the pin must be analog */
        double all = pin * w.pf + cap * 4;                               /* both share their charge */
        pin = cap = all / (w.pf + 4);
        for (double i = 0; i < t; i += 125) pin_live(125, 1);
        volt = cap;
        if (in_row == 0) lowest = 9; else if (volt < lowest) lowest = volt;   /* the first one after VREFINT is thrown away */
        in_row++;
    } else if (channel == 17) {
        if (in_row && !w.wire && lowest > open_reads) open_reads = lowest;
        in_row = 0;
        if (vref_on < 0 || ns - vref_on < 10000 || t < 10000) strange++;  /* start-up 10 us, sampling 10 us */
        volt = cap = 1.21;
        pass(t);
    } else strange++;
    int32_t v = (int32_t)(volt / w.vdda * 4095 + .5 + (rand() % 201 - 100) / 100. * w.noise);
    for (int i = 0; i < 3; i++) if (w.disturbed[i] == (uint32_t)starts) v += w.by;      /* a spike on the wire, just now */
    result = v < 0 ? 0 : v > 4095 ? 4095 : (uint32_t)v;
    done = ns + 12 * 125;
}
static uint32_t chip_get(uint32_t a) {
    step();
    if (a == 0x1FFF7A28) { calibration_read++; return w.calibration << 16 | 0x5A5A; }
    uint32_t *r = find(a);
    if (w.no_adc && (a & ~0x3FFu) == AD) return 0;
    if (r == &pa[4]) return *r;
    if (r == &adc[0]) return done >= 0 && ns >= done && !w.adc_dead ? 2 | *r : *r & ~2u;
    if (r == &adc[19]) { if (!w.adc_dead && done >= 0 && ns < done) strange++; done = -1; return result; }
    return *r;
}
static void chip_set(uint32_t a, uint32_t v) {
    step();
    uint32_t *r = find(a), was = *r;
    if (w.no_adc && (a & ~0x3FFu) == AD) return;
    *r = v;
    if (r == &adc[0]) { if (!(v & 2)) done = -1; *r = 0; }
    if (r == &adc[2]) {
        if (v & 1 && !(was & 1)) adc_on = ns;
        if (v >> 30 & 1) { *r &= ~(1u << 30); if (++starts == w.dies_after) w.adc_dead = 1; if (!w.adc_dead) sample(); }
    }
    if (r == &t3[5] && v & 1) used3[0] = t3[10], used3[1] = t3[11];
    if (r == &t4[5] && v & 1) used4[0] = t4[10], used4[1] = t4[11];
    if (r == &adc[193] && v >> 23 & 1 && !(was >> 23 & 1)) vref_on = ns;
}

/* A board after the reset. The bits of the others are set, to see that they survive. */
static void power_up(void) {
    memset(rcc, 0, sizeof rcc); memset(pa, 0, sizeof pa); memset(pc, 0, sizeof pc); memset(pd, 0, sizeof pd);
    memset(t3, 0, sizeof t3); memset(t4, 0, sizeof t4); memset(adc, 0, sizeof adc);
    rcc[12] = 0x00100000 | 1 | 1 << 3;     /* AHB1ENR after a reset, with ports A and D from board_init() */
    rcc[16] = 1u << 17;                    /* USART2 */
    pa[0] = 0xA8000000 | 0xA0; pa[3] = 0x64000040;  /* the programmer's pins and USART2 */
    pc[0] = 1u << 0 | 2u << 18; pc[3] = 1u << 18; pc[8] = 0x50000005; pd[0] = 1u << 4; pd[3] = 1u << 4; pd[9] = 0x00001234;
    t3[11] = t4[11] = 0xFFFF;
    memset(&w, 0, sizeof w); w.vdda = 3; w.pf = 15; w.calibration = 1502; w.noise = 2;
    ns = 0; masked = strange = 0; masked_longest = 0; pin = cap = 0; vref_on = adc_on = done = -1; calibration_read = starts = in_row = 0;
    used3[0] = used4[0] = 0; used3[1] = used4[1] = 0xFFFF;
}
static void board(void) { power_up(); ui_board_start(); pass(1e6); }

/* ---- the tests ---- */
static void test_start(void) {
    board();
    CHECK(strange == 0); CHECK(!masked);
    CHECK(rcc[12] == (0x00100000 | 1 | 1 << 2 | 1 << 3)); CHECK(rcc[16] == (1u << 17 | 1 << 1 | 1 << 2)); CHECK(rcc[17] == 1 << 8);
    /* Port A belongs to the programmer and USART2. Not one bit changes. */
    CHECK(pa[0] == (0xA8000000 | 0xA0)); CHECK(pa[3] == 0x64000040);
    /* PD12 to PD15: alternate function 2. PC6 too, PC1 analog with the pull-down ready. The other pins stay. */
    CHECK(pd[0] == (0xAA000000 | 1u << 4)); CHECK(pd[3] == 1u << 4); CHECK(pd[9] == 0x22221234);
    CHECK(pc[0] == (1u << 0 | 2u << 18 | 3u << 2 | 2u << 12)); CHECK(pc[3] == (1u << 18 | 2u << 2)); CHECK(pc[8] == 0x52000005);
    /* Both timers count 1 us steps, up, with preload, in PWM mode 1, and run. */
    CHECK(t4[10] == 15); CHECK(t4[11] == 999); CHECK(t4[6] == 0x6868); CHECK(t4[7] == 0x6868); CHECK(t4[8] == 0x1111); CHECK(t4[0] == 0x81);
    CHECK(t3[10] == 15); CHECK((t3[6] & 0xFF) == 0x68); CHECK((t3[8] & 0xF) == 1); CHECK(t3[0] == 0x81);
    CHECK(t3[13] == 0);                    /* no note */
    CHECK(used4[0] == 15); CHECK(used4[1] == 999); CHECK(used3[0] == 15);   /* from the very first period */
}

static struct ui_out expect(uint32_t now) { struct ui_out o; (void)now; for (int i = 0; i < 4; i++) o.light[i] = (uint16_t)t4[13 + i]; o.period = (uint16_t)(t3[13] ? t3[11] + 1 : 0); return o; }
static void test_lights_and_notes(void) {
    board();
    uint32_t now = 1;
    ui_board_ms(now); CHECK(expect(now).light[0] == UI_BRIGHT); CHECK(expect(now).light[1] == 0);
    lights(7); tone(440);
    int between = 0;
    for (int i = 0; i < 1000; i++) {
        ui_board_ms(++now);
        struct ui_out o = expect(now);
        if (i < UI_NOTE) { CHECK(o.period == ui_period(440)); CHECK(t3[13] == o.period / 2u); } else CHECK(t3[13] == 0);
        between += o.light[1] > 0 && o.light[1] < UI_BRIGHT;
        CHECK(o.light[0] == o.light[1]); CHECK(o.light[3] == 0 || o.light[3] == UI_BRIGHT);
    }
    CHECK(between > 300); CHECK(expect(now).light[2] == UI_BRIGHT); CHECK(strange == 0);
}

static void test_button(void) {
    power_up(); pa[4] = 1; ui_board_start();
    CHECK(button_held());                  /* main.c asks before the first millisecond is over */
    uint32_t now = 0;
    pa[4] = 0; for (int i = 0; i < 100; i++) ui_board_ms(++now);
    CHECK(!button_held()); CHECK(button() == 0);
    pa[4] = 0xFFFE; for (int i = 0; i < 100; i++) ui_board_ms(++now);   /* other pins of port A */
    CHECK(!button_held());
    pa[4] = 1; for (int i = 0; i < 100; i++) ui_board_ms(++now);
    CHECK(button_held()); pa[4] = 0; for (int i = 0; i < 100; i++) ui_board_ms(++now);
    CHECK(button() == 1); CHECK(button() == 0);
}

static void test_voltage(void) {
    board(); w.wire = 1;
    for (int mv = 1000; mv <= 2900; mv += 50) {
        w.rail = mv / 1000.;
        uint32_t got = rail_mv();
        CHECK((int)got > mv - 5 && (int)got < mv + 5);
    }
    w.rail = 2.4; CHECK(rail_mv() >= 2390);
    w.rail = 1.8; w.vdda = 2.95; { uint32_t mv = rail_mv(); CHECK(mv > 1795 && mv < 1805); }
    CHECK(strange == 0); CHECK(!masked);
    /* The UART brings a byte every 87 us. The interrupts are off for much less, and the whole thing is short. */
    CHECK(masked_longest < 20000);
    double t = ns; rail_mv(); CHECK(ns - t < 3e6);
    /* board_real() asks for the last value, and doesn't measure again. */
    starts = 0; { uint32_t mv = rail_mv(); CHECK(rail_last() == mv); CHECK(mv > 0); } CHECK(starts == 1 + 2 * RAIL_SAMPLES);
    /* An old answer from a conversion that came too late is never taken for a new one. */
    result = 4095; done = ns; { uint32_t mv = rail_mv(); CHECK(mv > 1795 && mv < 1805); } CHECK(strange == 0);
    /* At once after the start. */
    power_up(); w.wire = 1; w.rail = 1.8; ui_board_start(); { uint32_t mv = rail_mv(); CHECK(mv > 1795 && mv < 1805); } CHECK(strange == 0);
    /* Nobody has written the calibration. */
    w.calibration = 0xFFFF; CHECK(rail_mv() == 0);
}

/* fram.c asks before and after every access, and a single 0 or wrong value puts the F-RAM out of use until
   the next start. So one disturbed reading must not decide anything, whichever it is and however far off. */
static void test_noise(void) {
    enum { ONE = 1 + 2 * RAIL_SAMPLES };   /* conversions of one measurement */
    static const int by[6] = { -4095, -300, -100, 100, 300, 4095 };
    for (uint32_t k = 1; k <= ONE; k++) for (int i = 0; i < 6; i++) {
        board(); w.wire = 1; w.rail = 1.8; w.disturbed[0] = k; w.by = by[i];
        uint32_t mv = rail_mv();
        CHECK(mv >= 1790 && mv <= 1810); CHECK(rail_last() == mv); CHECK(starts <= 2 * ONE); CHECK(strange == 0);
    }
    /* Two measurements in a row may fail, three are a real problem. */
    board(); w.wire = 1; w.rail = 1.8; w.by = 1000; w.disturbed[0] = 5; w.disturbed[1] = ONE + 7;
    { uint32_t mv = rail_mv(); CHECK(mv >= 1795 && mv <= 1805); CHECK(starts == 3 * ONE); }
    board(); w.wire = 1; w.rail = 1.8; w.by = 1000; w.disturbed[0] = 5; w.disturbed[1] = ONE + 7; w.disturbed[2] = 2 * ONE + 9;
    { double t = ns; CHECK(rail_mv() == 0); CHECK(starts == 3 * ONE); CHECK(ns - t < 5e6); }
    /* A clean measurement of a wrong voltage is the truth. Nobody asks again until a better answer comes. */
    for (int mv = 1000; mv < 2900; mv += 100) if (!rail_ok((uint32_t)mv)) {
        board(); w.wire = 1; w.rail = mv / 1000.;
        CHECK(!rail_ok(rail_mv())); CHECK(rail_last() > 0); CHECK(starts == ONE);
    }
    /* A mistake in the order of the start gives no permission. */
    power_up(); w.asleep = 1; w.wire = 1; w.rail = 1.8;
    CHECK(rail_mv() == 0); CHECK(calibration_read == 0); CHECK(!masked);
}

/* Without a wire: every leak that the datasheet allows, both signs, a bare pin or a long wire that hangs in
   the air, and each time with the charge of an earlier measurement. */
static void test_open(void) {
    open_reads = 0;
    for (int round = 0; round < 400; round++) {
        board();
        w.leak = (rand() % 201 - 100) / 100.; w.pf = 5 + rand() % 60; w.vdda = 2.9 + rand() % 21 / 100.;
        pin = cap = w.vdda * (rand() % 101) / 100;
        if (round < 8) { w.leak = round & 1 ? 1 : -1; w.pf = 5; w.vdda = round & 2 ? 2.9 : 3.1; pin = cap = round & 4 ? w.vdda : 0; }   /* the corners */
        CHECK(rail_mv() == 0); CHECK(rail_mv() == 0);
        CHECK(calibration_read == 0);      /* nothing to calculate, so nothing to read */
        CHECK(strange == 0);
    }
    printf("ui_hw: the lowest of 16 readings of an open pin is %.2f V at most\n", open_reads);
    CHECK(open_reads > .3 && open_reads < .6);   /* rail.h says below 0.6 V, and RAIL_OPEN is 0.88 V */
    /* A wire that touches only now and then. Seldom it touches for every reading by chance, and then the value is real. */
    int good = 0;
    for (int round = 0; round < 300; round++) { board(); w.wire = w.loose = 1; w.leak = 1; w.pf = 5; w.rail = 2.4 + rand() % 7 / 10.; good += rail_ok(rail_mv()); }
    CHECK(good == 0);
    /* No voltage on the wire. */
    board(); w.wire = 1; w.rail = 0; CHECK(rail_mv() == 0); w.rail = .6; CHECK(rail_mv() == 0);
}

/* An emulator, or a broken chip: no end of a conversion ever comes. */
static void test_dead(void) {
    for (int kind = 0; kind < 2; kind++) {
        board(); w.wire = 1; w.rail = 1.8; if (kind) w.adc_dead = 1; else w.no_adc = 1;
        double t = ns;
        CHECK(rail_mv() == 0); CHECK(ns - t < 1e6); CHECK(masked_longest < 87000); CHECK(!masked);
        CHECK(calibration_read == 0);      /* this address doesn't exist in every emulator */
    }
    /* Or the ADC stops somewhere in the middle. */
    for (int k = 1; k <= 1 + 2 * RAIL_SAMPLES; k++) {
        board(); w.wire = 1; w.rail = 1.8; w.dies_after = k;
        CHECK(rail_mv() == 0); CHECK(calibration_read == 0); CHECK(starts == k); CHECK(!masked);
    }
}

/* The self-test needs no screen, and measures the voltage once. */
static void test_selftest(void) {
    board(); w.wire = 1; w.rail = 1.8;
    uint32_t now = 0;
    lights(15); for (int i = 0; i < 1000; i++) { ui_board_ms(++now); board_idle(); }
    board_test(); starts = 0;
    for (int i = 0; i < 8200; i++) { ui_board_ms(++now); board_idle(); }
    CHECK(starts == 1 + 2 * RAIL_SAMPLES);
    CHECK(ui_test_step() == 5); for (int i = 0; i < 4; i++) CHECK(t4[13 + i] == UI_BRIGHT);
    w.rail = 0; board_test();
    for (int i = 0; i < 8300; i++) { ui_board_ms(++now); board_idle(); CHECK(i < 8100 || t4[13] == 0); }
    w.rail = 2.5; board_test();
    int on = 0; for (int i = 0; i < 9001; i++) { ui_board_ms(++now); board_idle(); on += i > 8000 && t4[13] == UI_BRIGHT; }
    CHECK(on > 400 && on < 600);

    /* What the screen shows, once each, and at the end again what main.c wanted. */
    board(); w.wire = 1; w.rail = 2.4; w.noise = 0; now = 0;
    screen("TG-6000", "6000"); board_test(); texts[0] = 0;
    for (int i = 0; i < 21000; i++) { pa[4] = i > 15000 && i < 16000; ui_board_ms(++now); board_idle(); }
    CHECK(!strcmp(texts, "LIGHT/GREEN LIGHT/ORANGE LIGHT/RED LIGHT/BLUE SUPPLY mV/2400 PRESS BLUE/UP PRESS BLUE/DOWN PRESS BLUE/UP TG-6000/6000 "));
    w.rail = 0; texts[0] = 0; board_test();
    for (int i = 0; i < 9000; i++) { ui_board_ms(++now); board_idle(); }
    CHECK(strstr(texts, "BLUE NO VOLTAGE/- ") != 0);
    /* A command in the middle ends the test: its lights and its text count. A text that is too long is cut. */
    texts[0] = 0; lights(3); screen("a line that is much longer than the screen", "OK");
    ui_board_ms(++now); board_idle(); ui_board_ms(++now); board_idle();
    CHECK(!strcmp(texts, "a line that is much longer than the screen/OK a line that is much l/OK "));
}

int main(void) {
    test_start();
    test_lights_and_notes();
    test_button();
    test_voltage();
    test_noise();
    test_open();
    test_dead();
    test_selftest();
    printf("ui_hw: %d checks, %d failed\n", checks, failed);
    return failed != 0;
}
