/* Tests the driver of the lights, the button and the voltage on a laptop.
   A small model of the chip answers in place of the registers: it knows the clocks, the pins, the
   lights' timer, the ADC with the charge on its capacitor, and time.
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
#define millis board_clock
#include "../firmware/ui_hw.c"
#undef oled_draw
#undef millis
void oled_draw(const char *small, const char *big);
static char texts[400]; static int pictures;   /* and how many */
void drawn(const char *small, const char *big) { pictures++; size_t n = strlen(texts); snprintf(texts + n, sizeof texts - n, "%s/%s ", small, big); oled_draw(small, big); }

static int checks, failed;
#define CHECK(x) do { checks++; if (!(x)) { failed++; printf("%s:%d: wrong: %s\n", __FILE__, __LINE__, #x); } } while (0)

/* ---- the model ---- */
enum { RC = 0x40023800, PA = 0x40020000, PC = 0x40020800, PD = 0x40020C00, T4 = 0x40000800, AD = 0x40012000 };
static uint32_t rcc[64], pa[16], pc[16], pd[16], t4[20], adc[256];
static double ns;                          /* the time */
static uint32_t clock_ms;
uint32_t board_clock(void) { return clock_ms; }
static int in_irq, sends;                  /* are we in the SysTick interrupt? transfers to the screen */
static int masked, strange;                /* interrupts off? how often was something wrong? */
static double masked_since, masked_longest;

/* The world around PC1, in volt, pF, uA and kOhm. */
static struct {
    int wire, loose, adc_dead, no_adc, dies_after, look;           /* look: cycles for one look at SR, 0 = 8 to 14 */
    enum { NONE, THERE, HANGS } screen;
    uint32_t disturbed[3]; int by;         /* these conversions are wrong by that many steps */
    double rail, vdda, drift, leak, pf, ohm, noise; uint32_t calibration;     /* drift: volt per ms of VDDA */
    double down, up;                       /* the resistors in the chip: 30 to 50 kOhm (DS8626, table 48) */
} w;
static double pin, cap;                    /* voltage of the pin and of the ADC's capacitor */
static double vref_on = -1, adc_on = -1, sampled = -1, done = -1;  /* when: VREFINT on, ADC on, end of sampling, end of conversion */
static uint32_t result, channel; static int calibration_read, starts, fresh;
static uint32_t used4[2];                  /* PSC and ARR that the timer really uses: only an update event takes them over */
/* Of an open pin: the highest reading, and the highest "lowest of the 16". Only the lowest counts (rail.c). */
static double lowest, open_lowest, open_single; static int in_row;
static double pulled_up;                   /* the highest voltage of the pin while the pull-up is on, compared with VDDA */
static int ups;                            /* readings with the pull-up in front of them */

/* PC1 hangs on the 1.8 V directly, without a resistor. As an output it would work against the supply, so it may never be one, not even
   for a moment: only input (0) and analog (3). And nobody gives it an output bit or an alternate function. No test sets these two back. */
static int never, analog;                  /* how often that was wrong, and how often it was analog: else this would prove nothing */
static void pc1(uint32_t offset, uint32_t v) {
    uint32_t m = v >> 2 & 3;
    if (offset == 0x00) { analog += m == 3; never += m == 1 || m == 2; }
    if (offset == 0x14) never += v >> 1 & 1;             /* ODR */
    if (offset == 0x18) never += (v >> 1 | v >> 17) & 1;   /* BSRR */
    if (offset == 0x20) never += (v >> 4 & 15) != 0;     /* AFRL */
}
static uint32_t mode(void) { return pc[0] >> 2 & 3; }                /* 0 input, 3 analog */
static uint32_t pull(void) { return pc[3] >> 2 & 3; }                /* 1 up, 2 down; in analog mode both are off */

/* The pin during dt nanoseconds. While the ADC samples it, its capacitor of 4 pF hangs on the pin too. */
static void pin_live(double dt, int together) {
    static int off;                        /* a loose wire: open right now? */
    double pf = w.pf + (together ? 4 : 0), g = 0, mA = w.leak / 1000;
    if (w.loose && rand() % 200 == 0) off = !off;
    if (w.wire && !(w.loose && off)) { double k = w.ohm > .05 ? w.ohm : .05; g += 1 / k; mA += w.rail / k; }
    if (mode() == 0 && pull() == 2) g += 1 / w.down;
    if (mode() == 0 && pull() == 1) { g += 1 / w.up; mA += w.vdda / w.up; }
    pin = (pin + mA * dt / pf) / (1 + g * dt / pf);                  /* mA * ns = pC, and kOhm * pF = ns */
    if (pin < 0) pin = 0;
    double top = w.wire && w.rail > w.vdda ? w.rail : w.vdda;        /* only a wire can lift it above VDDA */
    if (pin > top) pin = top;
    if (mode() == 0 && pull() == 1 && pin - w.vdda > pulled_up) pulled_up = pin - w.vdda;
    if (together) { cap = pin; if (mode() != 3) strange++; }
}
static void end_of_sampling(void) {
    double volt = channel == 11 ? cap : 1.21;
    cap = volt; sampled = -1;
    if (channel == 11) {
        if (!in_row++ || volt < lowest) lowest = volt;
        if (!w.wire && volt > open_single) open_single = volt;
    } else { if (in_row && !w.wire && lowest > open_lowest) open_lowest = lowest; in_row = 0; }
    int32_t v = (int32_t)(volt / w.vdda * 4095 + .5 + (rand() % 201 - 100) / 100. * w.noise);
    for (int i = 0; i < 3; i++) if (w.disturbed[i] == (uint32_t)starts) v += w.by;      /* a spike on the wire, just now */
    result = v < 0 ? 0 : v > 4095 ? 4095 : (uint32_t)v;
    done = ns + 12 * 125;
}
static void pass(double dt) {
    while (dt > 0) {
        double d = dt < 125 ? dt : 125;
        pin_live(d, sampled >= 0 && channel == 11);
        ns += d; dt -= d; w.vdda += w.drift * d / 1e6;
        if (sampled >= 0 && ns >= sampled) end_of_sampling();
    }
}
/* An interrupt may come between any two steps, unless they are off. The SysTick needs about 31 us. */
static void step(void) { pass(125); if (!masked && rand() % 20 == 0) pass(1000 + rand() % 30000); }
static void chip_pause(uint32_t us) { pass(us * 1000.); step(); }
static uint32_t chip_mask(void) { uint32_t was = (uint32_t)masked; if (!masked) { masked = 1; masked_since = ns; } return was; }
static void chip_unmask(uint32_t was) { if (!was) { masked = 0; if (ns - masked_since > masked_longest) masked_longest = ns - masked_since; } }

static uint32_t *find(uint32_t a) {
    uint32_t ahb = rcc[12], apb1 = rcc[16], apb2 = rcc[17], page = a & ~0x3FFu, off = (a & 0x3FF) / 4;
    int on = 1; uint32_t *r = 0;
    if (page == RC) r = &rcc[off];
    else if (page == PA) r = &pa[off], on = ahb & 1;
    else if (page == PC) r = &pc[off], on = ahb >> 2 & 1;
    else if (page == PD) r = &pd[off], on = ahb >> 3 & 1;
    else if (page == T4) r = &t4[off], on = apb1 >> 2 & 1;
    else if (page == AD) r = &adc[off], on = apb2 >> 8 & 1;
    if (page != RC && fresh) { fresh = 0; strange++; printf("%08X too early: a new clock needs two cycles (ES0182, 2.2.13)\n", (unsigned)a); }
    if (!r || !on || a % 4) { strange++; printf("access to %08X without a clock, or to nothing\n", (unsigned)a); static uint32_t none; return &none; }
    return r;
}
static void sample(void) {
    static const int cycles[8] = { 3, 15, 28, 56, 84, 112, 144, 480 };
    channel = adc[13] & 31;
    double t = 125. * (channel >= 10 ? cycles[adc[3] >> 3 * (channel - 10) & 7] : cycles[adc[4] >> 3 * channel & 7]);
    if (adc_on < 0 || ns - adc_on < 3000 || done >= 0 || sampled >= 0) strange++;        /* start-up 3 us; one after the other */
    if (channel == 11) ups += pull() == 1;
    if (channel == 11) pin = cap = (pin * w.pf + cap * 4) / (w.pf + 4);                  /* both share their charge */
    else if (channel != 17 || vref_on < 0 || ns - vref_on < 10000 || t < 10000) strange++;   /* start-up 10 us, sampling 10 us */
    sampled = ns + t;
}
static uint32_t chip_get(uint32_t a) {
    step();
    if (a == 0x1FFF7A28) { calibration_read++; return w.calibration << 16 | 0x5A5A; }
    uint32_t *r = find(a);
    if ((a & ~0x3FFu) == RC) fresh = 0;    /* reading back waits until the clock has arrived */
    if (r == &adc[0]) pass(((w.look ? w.look : 8 + rand() % 7) - 2) * 62.5);             /* the rest of one turn of the loop */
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
    if ((a & ~0x3FFu) == PC) pc1(a & 0x3FF, v);
    if (r == &rcc[12] || r == &rcc[16] || r == &rcc[17]) fresh = 1;
    if (r == &adc[0]) { if (!(v & 2)) done = -1; *r = 0; }
    if (r == &adc[2]) {
        if (v & 1 && !(was & 1)) adc_on = ns;
        if (v >> 30 & 1) { *r &= ~(1u << 30); if (++starts == w.dies_after) w.adc_dead = 1; if (!w.adc_dead) sample(); }
    }
    if (r == &t4[5] && v & 1) used4[0] = t4[10], used4[1] = t4[11];
    if (r == &adc[193] && v >> 23 & 1 && !(was >> 23 & 1)) vref_on = ns;
}

static uint32_t highest;                   /* of all results of rail_mv() since the start */
/* A board after the reset. The bits of the others are set, to see that they survive. */
static void power_up(void) {
    memset(rcc, 0, sizeof rcc); memset(pa, 0, sizeof pa); memset(pc, 0, sizeof pc); memset(pd, 0, sizeof pd);
    memset(t4, 0, sizeof t4); memset(adc, 0, sizeof adc);
    rcc[12] = 0x00100000 | 1 | 1 << 3;     /* AHB1ENR after a reset, with ports A and D from board_init() */
    rcc[16] = 1u << 17;                    /* USART2 */
    pa[0] = 0xA8000000 | 0xA0; pa[3] = 0x64000040;  /* the programmer's pins and USART2 */
    pc[0] = 1u << 0 | 1u << 12 | 2u << 18; pc[3] = 2u << 12 | 1u << 18; pc[8] = 0x59000005; pd[0] = 1u << 4; pd[3] = 1u << 4; pd[9] = 0x00001234;
    t4[11] = 0xFFFF;
    memset(&w, 0, sizeof w); w.vdda = 3; w.pf = 15; w.calibration = 1502; w.noise = 2; w.down = 50; w.up = 40;
    ns = 0; masked = strange = 0; masked_longest = 0; pin = cap = 0; vref_on = adc_on = sampled = done = -1; calibration_read = starts = in_row = fresh = sends = 0;
    sent_at = 0; ready = 0; last_mv = max_mv = highest = 0; clock_ms = 0; ups = 0; pulled_up = -9;
    used4[0] = 0; used4[1] = 0xFFFF;
}
static void board(void) { power_up(); ui_board_start(); pass(1e6); }
static void tick(uint32_t now) { clock_ms = now; in_irq = 1; ui_board_ms(now); in_irq = 0; }
/* The show, millisecond by millisecond: all four lights. */
static uint32_t show[24000];
static void next_ms(void) {
    pa[4] = clock_ms > 15000 && clock_ms < 16000;
    tick(clock_ms + 1);
    uint32_t h = 0;
    for (int i = 0; i < 4; i++) h = h * 1009 + t4[13 + i];
    if (clock_ms < 24000) show[clock_ms] = h;
}
/* fram.c looks after the F-RAM's supply here. With a typed voltage it measures every 100 ms, for as long as the board runs.
   main.c's side waits for that, and the interrupts go on. */
enum { COUNTED = 9 };                      /* ms for one rail_mv() with a bad contact: ui_hw.c counts the machine code, this model only the registers */
static int fram_idles, steady;
void fram_idle(void) {
    static uint32_t last;
    fram_idles++;
    if (!steady || clock_ms - last < 100) return;
    last = clock_ms;
    rail_mv();
    for (int i = 0; i < COUNTED; i++) next_ms();
}
/* i2c1.c has a test of its own. It needs the SysTick, and the main loop: never from an interrupt. */
int i2c1_send(uint8_t address, const uint8_t *bytes, uint32_t n) {
    (void)bytes;
    CHECK(!in_irq); CHECK(address == 0x3C || address == 0x3D); CHECK(n <= 17);
    sends++;
    if (w.screen == HANGS) { next_ms(); next_ms(); }              /* 2 ms are lost for main.c, but the interrupts go on */
    return w.screen == THERE ? 0 : -1;
}

/* ---- the tests ---- */
/* Every measurement of these tests goes through here. rail_max() must be the highest result since the start: a lower
   one doesn't take it back, and a reading that was no result (0) doesn't raise it. */
static uint32_t measured(void) {
    uint32_t mv = rail_mv(), before = (uint32_t)starts;
    if (mv > highest) highest = mv;
    CHECK(rail_max() == highest); CHECK(rail_max() == highest);   /* asking changes nothing, and measures nothing */
    CHECK((uint32_t)starts == before);
    return mv;
}
#define rail_mv measured

static void test_start(void) {
    board(); CHECK(ui_real());
    CHECK(strange == 0); CHECK(!masked);
    CHECK(rcc[12] == (0x00100000 | 1 | 1 << 2 | 1 << 3)); CHECK(rcc[16] == (1u << 17 | 1 << 2)); CHECK(rcc[17] == 1 << 8);
    /* Port A belongs to the programmer and USART2. Not one bit changes. */
    CHECK(pa[0] == (0xA8000000 | 0xA0)); CHECK(pa[3] == 0x64000040);
    CHECK(sends == 0);                     /* the screen needs the SysTick, and board_init() starts it after us */
    /* PD12 to PD15: alternate function 2. The other pins stay, and PC1 rests as an input: in
       analog mode it isn't 5 V tolerant (RM0090, 8.3.12). PC6 has no job here, so its bits stay too. TIM3 has
       no clock, and this model doesn't know it: any access to it would be strange. */
    CHECK(pd[0] == (0xAA000000 | 1u << 4)); CHECK(pd[3] == 1u << 4); CHECK(pd[9] == 0x22221234);
    CHECK(pc[0] == (1u << 0 | 1u << 12 | 2u << 18)); CHECK(pc[3] == (2u << 12 | 1u << 18)); CHECK(pc[8] == 0x59000005);
    /* The timer counts 1 us steps, up, with preload, in PWM mode 1, and runs. */
    CHECK(t4[10] == 15); CHECK(t4[11] == 999); CHECK(t4[6] == 0x6868); CHECK(t4[7] == 0x6868); CHECK(t4[8] == 0x1111); CHECK(t4[0] == 0x81);
    CHECK(used4[0] == 15); CHECK(used4[1] == 999);   /* from the very first period. ARR is 65,535 after a reset */
    CHECK(adc[193] == 1u << 23);           /* the ADC runs at 8 MHz, all times are calculated for that */
}

static struct ui_out expect(uint32_t now) { struct ui_out o; (void)now; for (int i = 0; i < 4; i++) o.light[i] = (uint16_t)t4[13 + i]; return o; }
static void test_lights(void) {
    board();
    uint32_t now = 1;
    tick(now); CHECK(expect(now).light[0] == UI_BRIGHT); CHECK(expect(now).light[1] == 0);
    lights(7);
    int between = 0;
    for (int i = 0; i < 1000; i++) {
        tick(++now);
        struct ui_out o = expect(now);
        between += o.light[1] > 0 && o.light[1] < UI_BRIGHT;
        CHECK(o.light[0] == o.light[1]); CHECK(o.light[3] == 0 || o.light[3] == UI_BRIGHT);
    }
    CHECK(between > 300); CHECK(expect(now).light[2] == UI_BRIGHT); CHECK(strange == 0);
}

static void test_button(void) {
    power_up(); pa[4] = 1; ui_board_start();
    CHECK(button_held());                  /* main.c asks before the first millisecond is over */
    uint32_t now = 0;
    pa[4] = 0; for (int i = 0; i < 100; i++) tick(++now);
    CHECK(!button_held()); CHECK(button() == 0);
    pa[4] = 0xFFFE; for (int i = 0; i < 100; i++) tick(++now);   /* other pins of port A */
    CHECK(!button_held());
    pa[4] = 1; for (int i = 0; i < 100; i++) tick(++now);
    CHECK(button_held()); pa[4] = 0; for (int i = 0; i < 100; i++) tick(++now);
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
    CHECK(mode() == 0); CHECK(pull() == 0);   /* it rests as an input again */
    /* A resistor of 4.7 kOhm in a long wire, with the largest leak: 1 uA makes 4.7 mV of it. */
    for (int leak = -1; leak <= 1; leak++) {
        w.vdda = 3; w.ohm = 4.7; w.pf = 100; w.leak = leak;
        { int mv = (int)rail_mv(); CHECK(mv > 1794 + 5 * leak && mv < 1806 + 5 * leak); }
    }
    w.ohm = w.leak = 0; w.pf = 15;
    /* VDDA moves while we measure: up or down by 40 mV in a millisecond. */
    for (int up = -1; up <= 1; up += 2) {
        w.vdda = 3; w.drift = .04 * up; { uint32_t mv = rail_mv(); CHECK(mv > 1795 && mv < 1805); } w.drift = 0; w.vdda = 3;
    }
    /* However fast or slow the loop runs that waits for the ADC. */
    for (w.look = 8; w.look <= 14; w.look++) CHECK(rail_ok(rail_mv()));
    w.look = 0;
    double t = ns; rail_mv(); CHECK(ns - t < 3e6);
    /* board_real() asks for the last value, and doesn't measure again. */
    starts = ups = 0; { uint32_t mv = rail_mv(); CHECK(rail_last() == mv); CHECK(mv > 0); } CHECK(starts == 4 * RAIL_SAMPLES); CHECK(ups == RAIL_SAMPLES);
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
    enum { ONE = 2 * RAIL_SAMPLES };   /* conversions of one measurement. A good voltage takes two: pull-down, pull-up */
    static const int by[6] = { -4095, -300, -100, 100, 300, 4095 };
    for (uint32_t k = 1; k <= 2 * ONE; k++) for (int i = 0; i < 6; i++) {
        board(); w.wire = 1; w.rail = 1.8; w.disturbed[0] = k; w.by = by[i];
        uint32_t mv = rail_mv();
        CHECK(mv >= 1790 && mv <= 1810); CHECK(rail_last() == mv); CHECK(starts <= (k <= ONE ? 3 : 4) * ONE); CHECK(strange == 0);
    }
    /* Two measurements in a row may fail, three are a real problem. */
    board(); w.wire = 1; w.rail = 1.8; w.by = 1000; w.disturbed[0] = 5; w.disturbed[1] = ONE + 7;
    { uint32_t mv = rail_mv(); CHECK(mv >= 1795 && mv <= 1805); CHECK(starts == 4 * ONE); }
    board(); w.wire = 1; w.rail = 1.8; w.by = 1000; w.disturbed[0] = 5; w.disturbed[1] = ONE + 10; w.disturbed[2] = 2 * ONE + 25;
    { double t = ns; CHECK(rail_mv() == 0); CHECK(starts == 3 * ONE); CHECK(ns - t < 5e6); }
    board(); w.wire = 1; w.rail = 1.8; w.by = 1000; w.disturbed[0] = ONE + 10; w.disturbed[1] = 3 * ONE + 10; w.disturbed[2] = 5 * ONE + 10;
    { double t = ns; CHECK(rail_mv() == 0); CHECK(starts == 6 * ONE); CHECK(ns - t < 9e6); }
    /* A clean measurement of a wrong voltage is the truth. Nobody asks again until a better answer comes. */
    for (int mv = 1000; mv < 2900; mv += 100) if (!rail_ok((uint32_t)mv)) {
        board(); w.wire = 1; w.rail = mv / 1000.;
        CHECK(!rail_ok(rail_mv())); CHECK(rail_last() > 0); CHECK(starts == ONE);
    }
    /* A mistake in the order of the start gives no permission. */
    power_up(); w.wire = 1; w.rail = 1.8;
    CHECK(rail_mv() == 0); CHECK(starts == 0); CHECK(calibration_read == 0); CHECK(!masked); CHECK(strange == 0);
}

/* A resistance in the wire hides a wrong voltage: the pull-down has emptied the pin, and it doesn't fill up again in
   the 1.9 us of a reading. The second measurement, with the pull-up, comes from the other side. All corners of the
   two resistors, of VDDA and of the leak. */
static void test_contact(void) {
    static const double ohm[] = { 0, 1, 4.7, 10, 12, 22, 33, 47, 68, 100, 150, 220, 470, 1000 }, pf[] = { 5, 15, 30, 100, 300, 1000, 1e4, 1e5, 1e6 };
    double worst = 0, off = 0;
    for (int corner = 0; corner < 16; corner++) {
        double down = corner & 1 ? 50 : 30, up = corner & 2 ? 50 : 30, vdda = corner & 4 ? 3.1 : 2.9, leak = corner & 8 ? 1 : -1;
        /* A direct wire, or one with 4.7 kOhm, and up to 100 pF. Every allowed voltage is measured, and well. */
        for (int k = 0; k < 2; k++) for (int mv = 1710; mv <= 1890; mv += 20) for (int c = 0; c < 4; c++) {
            board(); w.wire = 1; w.down = down; w.up = up; w.vdda = vdda; w.leak = leak; w.ohm = 4.7 * k; w.pf = pf[c]; w.rail = mv / 1000.;
            double e = rail_mv() - (mv + 4.7 * k * leak); if (e < 0) e = -e;
            if (e > off) off = e;
            CHECK(pulled_up <= 0); CHECK(strange == 0); CHECK(pull() == 0);
        }
        /* One measurement through any contact, with any capacitor at the pin: a wrong voltage never looks good. The leak also
           runs through the contact. For more than one measurement see test_capacitor(). */
        for (unsigned r = 0; r < sizeof ohm / sizeof *ohm; r++) for (unsigned c = 0; c < sizeof pf / sizeof *pf; c++) for (int mv = 1900; mv <= 5000; mv += mv < 1990 ? 5 : mv < 3300 ? 131 : 1700) {
            board(); w.wire = 1; w.down = down; w.up = up; w.vdda = vdda; w.leak = leak; w.ohm = ohm[r]; w.pf = pf[c]; w.rail = mv / 1000.;
            pin = cap = w.rail;
            int good = rail_ok(rail_mv()); double hidden = mv - 1890;
            if (good && hidden > worst) worst = hidden;
            CHECK(!good || hidden < 80); CHECK(strange == 0);
            CHECK(pulled_up <= 0 || mv / 1000. > vdda);          /* only the wire can lift the pin above VDDA, never our resistor */
        }
    }
    CHECK(off <= 10);
    printf("ui_hw: with a direct wire or 4.7 kOhm, and 100 pF, the result is %.0f mV off at most. A voltage that looks good is %.0f mV too high at most\n", off, worst);
    /* The pull-up never feeds a supply that is off or wrong. */
    static const double bad[] = { 0, .5, .9, 1.2, 1.6, 1.68, 1.93, 2.5, 3.3, 5 };
    for (unsigned i = 0; i < sizeof bad / sizeof *bad; i++) { board(); w.wire = 1; w.ohm = 4.7; w.rail = bad[i]; rail_mv(); CHECK(ups == 0); }
}

/* What rail_max() keeps, one case after the other. hello says it, because between two questions fram_idle() sees a voltage
   that nobody else sees. */
static void test_max(void) {
    power_up(); CHECK(rail_max() == 0); CHECK(rail_mv() == 0);           /* before the start of the ADC, nobody has measured */
    board(); CHECK(rail_max() == 0);
    w.wire = 1; w.rail = 1.8; rail_mv(); CHECK(rail_ok(rail_max()));
    w.rail = 2.6; rail_mv(); CHECK(rail_max() > 2590 && rail_max() < 2610);   /* one measurement, with the pull-down only */
    static const double later[] = { 1.8, 1.4, 0, 2.2 };                       /* right again, a bad contact, the stick is off */
    for (int i = 0; i < 4; i++) { w.rail = later[i]; rail_mv(); CHECK(rail_max() > 2590 && rail_max() < 2610); }
    /* 1.88 V are allowed. Through a bad contact with a capacitor behind it, the pull-down shows 1.84 V, which is good too, and
       the pull-up 1.91 V. That comes from our own resistor, so it is no reason to call for the multimeter. */
    board(); w.wire = 1; w.rail = 1.88; w.ohm = 1; w.pf = 1e5; w.down = 50; w.up = 40; w.vdda = 3; pass(2e6);
    CHECK(rail_mv() == 0); CHECK(ups == 3 * RAIL_SAMPLES); CHECK(pulled_up + w.vdda > 1.9); CHECK(rail_max() == 0);
}

/* fram.c measures up to five times, 2 ms apart, and two good values in a row are enough (supply_stays). A capacitor at
   the pin keeps its charge from one measurement to the next. */
static int looks_good(double volt, double kohm, double farad_p, int corner) {
    board(); w.wire = 1; w.down = corner & 1 ? 50 : 30; w.up = corner & 2 ? 50 : 30; w.vdda = corner & 4 ? 3.1 : 2.9; w.leak = corner & 8 ? 1 : -1;
    w.ohm = kohm; w.pf = farad_p; w.rail = volt; pin = cap = volt;
    int good = 0;
    for (int tries = 5; tries && good < 2; tries--) { pass(1.5e6); good = rail_ok(rail_mv()) ? good + 1 : 0; }
    CHECK(strange == 0);
    return good == 2;
}
static void test_capacitor(void) {
    static const double pf[] = { 15, 100, 1000, 1e4, 1e5 }, ohm[] = { 4.7, 47, 220, 1000 }, volt[] = { 1.96, 2.1, 2.5, 3.1, 4.2, 5 };
    for (int corner = 0; corner < 16; corner += 5) for (int c = 0; c < 5; c++) for (int r = 0; r < 4; r++) for (int v = 0; v < 6; v++)
        CHECK(!looks_good(volt[v], ohm[r], pf[c], corner));
    /* rail.h warns that a larger one makes a wrong voltage look good. If this fails, somebody has made it better: change rail.h. */
    int good = 0;
    for (int mv = 2500; mv <= 3300; mv += 50) good += looks_good(mv / 1000., 100, 2e5, 2);
    printf("ui_hw: with 200 nF and a bad contact, %d of 17 wrong voltages look good\n", good);
    CHECK(good > 0);
}

/* Without a wire: every leak that the datasheet allows, both signs, a bare pin or a long wire that hangs in
   the air, and each time with the charge of an earlier measurement. */
static void test_open(void) {
    open_single = open_lowest = 0;
    for (int round = 0; round < 400; round++) {
        board();
        w.leak = (rand() % 201 - 100) / 100.; w.pf = 5 + rand() % 96; w.vdda = 2.9 + rand() % 21 / 100.;
        pin = cap = w.vdda * (rand() % 101) / 100;
        if (round < 8) { w.leak = round & 1 ? 1 : -1; w.pf = 5; w.vdda = round & 2 ? 2.9 : 3.1; pin = cap = round & 4 ? w.vdda : 0; }   /* the corners */
        CHECK(rail_mv() == 0); CHECK(rail_mv() == 0); CHECK(rail_max() == 0);   /* the bare board on the stage: no false alarm */
        CHECK(calibration_read == 0);      /* nothing to calculate, so nothing to read */
        CHECK(strange == 0);
    }
    printf("ui_hw: an open pin reads %.2f V at most, and the lowest of 16 readings is %.2f V at most\n", open_single, open_lowest);
    CHECK(open_lowest > .3 && open_lowest < .78); CHECK(open_single < 1.1);   /* rail.h calculates 0.77 V, and RAIL_OPEN is 0.85 V or more */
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
        CHECK(rail_mv() == 0); CHECK(ns - t < 1e6); CHECK(masked_longest < 55000); CHECK(!masked);   /* with 31 us of SysTick still less than a byte, 87 us */
        CHECK(mode() == 0); CHECK(pull() == 0);
        CHECK(calibration_read == 0);      /* this address doesn't exist in every emulator */
    }
    /* Or the ADC stops somewhere in the middle. */
    for (int k = 1; k <= 4 * RAIL_SAMPLES; k++) {
        board(); w.wire = 1; w.rail = 1.8; w.dies_after = k;
        CHECK(rail_mv() == 0); CHECK(rail_last() == 0); CHECK(calibration_read == (k > 2 * RAIL_SAMPLES)); CHECK(starts == k); CHECK(!masked);
        CHECK(masked_longest < 55000); CHECK(mode() == 0); CHECK(pull() == 0);
    }
}

/* The self-test needs no screen, and measures the voltage once. */
static void test_selftest(void) {
    board(); w.wire = 1; w.rail = 1.8;
    uint32_t now = 0;
    lights(15); for (int i = 0; i < 1000; i++) { tick(++now); board_idle(); }
    board_test(); starts = 0;
    for (int i = 0; i < 8200; i++) { tick(++now); board_idle(); }
    CHECK(starts == 4 * RAIL_SAMPLES);
    CHECK(ui_test_step() == 5); for (int i = 0; i < 4; i++) CHECK(t4[13 + i] == UI_BRIGHT);
    w.rail = 0; board_test();
    for (int i = 0; i < 8300; i++) { tick(++now); board_idle(); CHECK(i < 8100 || t4[13] == 0); }
    /* Started again while the voltage shows, and main.c is busy until it shows again: it still measures. */
    w.rail = 1.8; board_test(); starts = 0;
    for (int i = 0; i < 8500; i++) tick(++now);
    tick(++now); board_idle(); tick(++now); CHECK(starts == 4 * RAIL_SAMPLES); CHECK(t4[13] == UI_BRIGHT);
    w.rail = 2.5; board_test();
    int on = 0; for (int i = 0; i < 9001; i++) { tick(++now); board_idle(); on += i > 8000 && t4[13] == UI_BRIGHT; }
    CHECK(on > 400 && on < 600);

    /* What the screen shows, once each, and at the end again what main.c wanted. */
    board(); w.wire = 1; w.rail = 2.4; w.noise = 0; now = 0;
    screen("TG-6000", "6000"); board_test(); texts[0] = 0;
    for (int i = 0; i < 21000; i++) { pa[4] = i > 15000 && i < 16000; tick(++now); board_idle(); }
    CHECK(!strcmp(texts, "LIGHT/GREEN LIGHT/ORANGE LIGHT/RED LIGHT/BLUE PIN PC1 mV/2400 PRESS BLUE/UP PRESS BLUE/DOWN PRESS BLUE/UP TG-6000/6000 "));
    w.rail = 0; texts[0] = 0; board_test();
    for (int i = 0; i < 9000; i++) { tick(++now); board_idle(); }
    CHECK(strstr(texts, "BLUE NOT MEASURED/- ") != 0);
    /* A command without lights doesn't write over the test's text. */
    texts[0] = 0; screen("PLUGGED IN", "6000"); tick(++now); board_idle(); CHECK(texts[0] == 0);
    /* A command with lights ends the test, and its text appears once. A text that is too long is cut. */
    texts[0] = 0; lights(3); screen("a line that is much longer than the screen", "OK");
    tick(++now); board_idle(); tick(++now); board_idle();
    CHECK(!strcmp(texts, "a line that is much l/OK "));
}

/* The self-test ends at once, before main.c's side has shown anything of it. */
static void test_short_selftest(void) {
    board(); lights(15); tick(1); screen("OLD", "1"); board_idle(); texts[0] = 0;
    board_test(); tick(2); lights(3); screen("NEW", "2"); tick(3); board_idle();
    CHECK(!strcmp(texts, "NEW/2 "));
}

/* The screen is optional: without one, or with one that holds the bus, the lights are the same.
   Only the light for the voltage may come a few milliseconds later, because main.c's side measures it. */
static void test_screen(void) {
    static uint32_t with[24000];
    for (int kind = NONE; kind <= HANGS; kind++) {
        board(); w.wire = 1; w.rail = 1.8; w.noise = 0; w.screen = kind; memset(show, 0, sizeof show); pictures = 0;
        CHECK(sends == 0);
        lights(15); screen("CARD 1", "6000");
        int idles = 0; fram_idles = 0;
        while (clock_ms < 1000) { next_ms(); board_idle(); idles++; }
        board_test();
        while (clock_ms < 23000) { next_ms(); board_idle(); idles++; }
        CHECK(fram_idles == idles); CHECK(idles > 20000);    /* every time, with every kind of screen, also in the self-test */
        /* Ten pictures: main.c's, four lights, the voltage, the button up, down and up, and main.c's again. Each has its 67 pieces,
           or two tries if nobody is there. 11 more are the same ones again, at 2, 4 ... 22 seconds. */
        CHECK(pictures == 10); CHECK(sends == (kind == THERE ? 67 : 2) * (pictures + 11));
        if (kind == NONE) { memcpy(with, show, sizeof show); continue; }
        int late = 0, elsewhere = 0;
        for (int i = 1; i < 23000; i++) if (show[i] != with[i]) { late++; elsewhere += i < 9000 || i > 9100; }
        printf("ui_hw: the show with a screen that %s: %d of 23,000 ms differ\n", kind == HANGS ? "hangs" : "works", late);
        CHECK(late <= 8); CHECK(elsewhere == 0);
    }
}

/* A screen forgets everything when a contact is loose for a moment. So it gets the same picture again every 2 seconds, also in the
   self-test, and nobody draws it again. */
static void test_same_again(void) {
    static const uint32_t start[] = { 0, 5000, 0xFFFFFFFF - 7000 };   /* in the last one, millis() wraps around */
    for (int k = 0; k < 3; k++) {
        board(); w.screen = THERE; clock_ms = sent_at = start[k];
        lights(15); screen("CARD 1", "6000"); texts[0] = 0; pictures = 0;
        for (uint32_t t = 0; t < 21000; t++) {
            int before = sends;
            tick(clock_ms + 1); board_idle();
            CHECK(sends - before <= 1);                       /* one piece, and then main.c looks for a command */
            uint32_t since = (t + 1) % 2000;                  /* 67 ms of sending, and then nothing until the next time */
            CHECK(sends - before == (t < 67 || (t > 1000 && since < 67)));
        }
        CHECK(sends == 67 * 11); CHECK(!texts[0] && !pictures);
    }
    /* main.c draws a second time after 1,000 ms, for a screen that wakes up late. That one doesn't move the others. */
    board(); w.screen = THERE; lights(15); screen("CARD 1", "6000");
    while (clock_ms < 1000) { tick(clock_ms + 1); board_idle(); }
    CHECK(sends == 67); screen("CARD 1", "6000");
    while (clock_ms < 1999) { tick(clock_ms + 1); board_idle(); }
    CHECK(sends == 2 * 67);
    while (clock_ms < 2100) { tick(clock_ms + 1); board_idle(); }
    CHECK(sends == 3 * 67);
    /* A command keeps main.c busy for 7 seconds: one picture for all of them, and not four in a row. */
    clock_ms += 7000; int before = sends;
    for (int i = 0; i < 1900; i++) { tick(clock_ms + 1); board_idle(); }
    CHECK(sends == before + 67);
    /* In the self-test the picture of the test comes again, not the one of main.c, and no text is new because of it. */
    board(); w.wire = 1; w.rail = 1.8; w.noise = 0; w.screen = THERE; screen("CARD 1", "6000"); board_test(); texts[0] = 0; pictures = 0;
    while (clock_ms < 1900) { tick(clock_ms + 1); board_idle(); }
    before = sends; CHECK(!strcmp(texts, "LIGHT/GREEN "));
    while (clock_ms < 11900) { tick(clock_ms + 1); board_idle(); }
    CHECK(!strcmp(texts, "LIGHT/GREEN LIGHT/ORANGE LIGHT/RED LIGHT/BLUE PIN PC1 mV/1800 "));
    CHECK(pictures == 5); CHECK(sends - before == (4 + 5) * 67);     /* four new ones, and one again at 2, 4 ... 10 seconds */
}

/* A measurement every 100 ms, and each one as long as it can be: a bad contact that needs all three tries, and a screen
   that holds the bus. First a picture, then the self-test.
   The lights must not stutter, and no byte of the UART may get lost: its interrupt has to come in time, and
   main.c has to be back before the ring in uart.c is full, which holds 255 bytes. */
static void test_steady(void) {
    enum { BYTE = 86806, SYSTICK = 31000, WHOLE = 12 * RAIL_SAMPLES };   /* ns: 10 bits at 115,200 baud, the longest SysTick interrupt */
    static uint32_t calm[2][24000];
    double away[2] = { 0, 0 };             /* the longest time that main.c waits for board_idle(), in ms */
    int late[2] = { 0, 0 }, elsewhere = 0, all = 0;
    for (steady = 0; steady < 2; steady++) for (int test = 0; test < 2; test++) {
        board(); w.wire = 1; w.rail = 1.88; w.ohm = 1; w.pf = 1e5; w.noise = 0; w.screen = HANGS;
        memset(show, 0, sizeof show); starts = 0;
        screen("CARD 1", "6000");
        if (test) board_test(); else lights(15);
        while (clock_ms < 22000) {
            int sent = sends, before = starts;
            next_ms(); board_idle();
            if (!steady) continue;
            before = starts - before; all += before / WHOLE;
            double t = (before + WHOLE - 1) / WHOLE * COUNTED + (sends - sent) * 2;   /* i2c1_test.c allows no longer attempt, and counts up to 1.96 ms */
            if (t > away[test]) away[test] = t;
        }
        if (!steady) { memcpy(calm[test], show, sizeof show); continue; }
        for (int i = 1; i < 22000; i++) if (show[i] != calm[test][i]) { late[test]++; elsewhere += i < 8000 || i > 8100; }
        CHECK(strange == 0); CHECK(masked_longest < 20000 && 20000 + SYSTICK < BYTE);
    }
    steady = 0;
    printf("ui_hw: measuring all the time, %d times: main.c is away for %.1f ms at most, in the self-test for %.1f. Of 22,000 ms of the show, %d and %d differ\n",
           all, away[0], away[1], late[0], late[1]);
    CHECK(all > 400);                      /* nearly all of them took all three tries, each with the pull-up */
    CHECK(late[0] == 0 && elsewhere == 0 && late[1] <= 20);   /* only the light for the voltage, which main.c's side measures, comes a little later */
    CHECK(away[0] * 1e6 < 255. * BYTE);
}

int main(void) {
    test_start();
    test_lights();
    test_button();
    test_voltage();
    test_noise();
    test_contact();
    test_max();
    test_capacitor();
    test_open();
    test_dead();
    test_selftest();
    test_short_selftest();
    test_screen();
    test_same_again();
    test_steady();
    CHECK(never == 0); CHECK(analog > 1000);             /* PC1, in everything above */
    printf("ui_hw: %d checks, %d failed\n", checks, failed);
    return failed != 0;
}
