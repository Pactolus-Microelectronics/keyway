/* Tests the voltage formula on a laptop, without a board.
   cc -std=c11 -Wall -Wextra -Werror -Ifirmware tests/rail_test.c firmware/rail.c -o rail_test && ./rail_test */
#include "rail.h"
#include <stdio.h>

static int checks, failed;
#define CHECK(x) do { checks++; if (!(x)) { failed++; printf("%s:%d: wrong: %s\n", __FILE__, __LINE__, #x); } } while (0)

/* What the ADC says about a voltage: 12 bits, wrong by some steps, never below 0 or above 4095. */
static uint32_t adc(double volt, double vdda, int wrong) {
    double steps = volt / vdda * 4095 + .5 + wrong;
    return steps < 0 ? 0 : steps > 4095 ? 4095 : (uint32_t)steps;
}
/* The whole way: a factory with its own errors, then our board. */
struct world { double vdda, vrefint, factory_vdda, drift; int factory_wrong, pin_wrong, ref_wrong; };
static uint32_t measure(double rail, struct world w) {
    uint32_t calibration = adc(w.vrefint, w.factory_vdda, w.factory_wrong);
    return rail_from_adc(RAIL_SAMPLES * adc(rail, w.vdda, w.pin_wrong), RAIL_SAMPLES * adc(w.vrefint * (1 + w.drift), w.vdda, w.ref_wrong), calibration);
}
static const struct world ideal = { 3.0, 1.21, 3.3, 0, 0, 0, 0 };

static void test_formula(void) {
    /* By hand: calibration 1502, VREFINT reads 1652, so VDDA = 3300 * 1502 / 1652 = 3000 mV.
       The pin reads 2457, so the rail is 3000 * 2457 / 4095 = 1800 mV. */
    CHECK(rail_from_adc(2457 * RAIL_SAMPLES, 1652 * RAIL_SAMPLES, 1502) == 1800);
    /* A pin at full scale is VDDA itself. The second one is 2998.5 before the rounding. */
    CHECK(rail_from_adc(4095 * RAIL_SAMPLES, 1652 * RAIL_SAMPLES, 1502) == 3000);
    CHECK(rail_from_adc(4095 * RAIL_SAMPLES, 1653 * RAIL_SAMPLES, 1502) == 2999);
    /* VDDA doesn't matter: the same rail, seen from different supplies. */
    for (double vdda = 2.5; vdda < 3.6; vdda += .1) {
        struct world w = ideal; w.vdda = vdda;
        uint32_t mv = measure(1.8, w);
        CHECK(mv >= 1797 && mv <= 1803);
    }
}

static void test_window(void) {
    CHECK(!rail_ok(1709)); CHECK(rail_ok(1710)); CHECK(rail_ok(1800)); CHECK(rail_ok(1890)); CHECK(!rail_ok(1891));
    CHECK(!rail_ok(0)); CHECK(!rail_ok(0xFFFFFFFFu));
    /* From the ADC's side: just inside and just outside. */
    CHECK(rail_ok(measure(1.714, ideal))); CHECK(!rail_ok(measure(1.706, ideal)));
    CHECK(rail_ok(measure(1.886, ideal))); CHECK(!rail_ok(measure(1.894, ideal)));
    /* The mistakes that really happen: the switch on 3.3 V or 5 V, or no supply. */
    CHECK(!rail_ok(measure(2.4, ideal))); CHECK(!rail_ok(measure(3.3, ideal))); CHECK(!rail_ok(measure(5.0, ideal))); CHECK(!rail_ok(measure(0, ideal)));
}

static void test_missing(void) {
    uint32_t pin = 2457 * RAIL_SAMPLES, ref = 1652 * RAIL_SAMPLES;
    CHECK(rail_from_adc(pin, ref, 0xFFFF) == 0);     /* flash that was never written */
    CHECK(rail_from_adc(pin, ref, 0) == 0);
    CHECK(rail_from_adc(pin, ref, 1440) == 0); CHECK(rail_from_adc(pin, ref, 1560) == 0);
    CHECK(rail_from_adc(pin, 0, 1502) == 0);         /* no division by 0 */
    CHECK(rail_from_adc(0, ref, 1502) == 0);
    CHECK(rail_from_adc(0, 0, 0) == 0);
    CHECK(rail_from_adc(pin, 4095 * RAIL_SAMPLES, 1502) == 0);   /* VDDA would be 1.2 V */
    CHECK(rail_from_adc(pin, 100 * RAIL_SAMPLES, 1502) == 0);    /* VDDA would be 50 V */
    /* A full scale reading can never look like a good rail, whatever VREFINT says. */
    for (uint32_t r = 0; r <= 4095; r++) for (uint32_t c = 1440; c <= 1560; c += 5)
        if (rail_ok(rail_from_adc(4095 * RAIL_SAMPLES, r * RAIL_SAMPLES, c))) { CHECK(!"full scale"); return; }
}

/* Every error at its limit, in every direction. The limits are explained in rail.h. */
static void test_error(void) {
    double worst = 0;
    for (int corner = 0; corner < 1 << 7; corner++) for (int mv = 1700; mv <= 1900; mv++) {
#define SIDE(bit, low, high) (corner >> (bit) & 1 ? (high) : (low))
        struct world w = { SIDE(0, 2.9, 3.1), SIDE(1, 1.18, 1.24), SIDE(2, 3.29, 3.31), SIDE(3, -1, 1) * 50e-6 * 30, SIDE(4, -5, 5), SIDE(5, -5, 5), SIDE(6, -5, 5) };
        uint32_t got = measure(mv / 1000., w);
        double e = (double)got - mv;
        if (e < 0) e = -e;
        if (e > worst) worst = e;
        if (mv >= RAIL_MIN + 30 && mv <= RAIL_MAX - 30) CHECK(rail_ok(got));   /* a good rail is never refused */
        CHECK(!rail_ok(measure((mv + 220) / 1000., w)));                       /* 1.92 V and more always is */
    }
    printf("rail: at most %.0f mV wrong between 1.70 and 1.90 V\n", worst);
    CHECK(worst < 30);
}

/* 16 readings of one pin, each with its own voltage in mV, at VDDA = 3.0 V. */
static uint32_t sum16(const int mv[RAIL_SAMPLES]) {
    uint16_t r[RAIL_SAMPLES];
    for (int i = 0; i < RAIL_SAMPLES; i++) r[i] = (uint16_t)adc(mv[i] / 1000., 3.0, 0);
    return rail_sum(r);
}
static uint32_t flat(int mv) { int v[RAIL_SAMPLES]; for (int i = 0; i < RAIL_SAMPLES; i++) v[i] = mv; return sum16(v); }

static void test_sum(void) {
    /* A real supply: the plain sum, also with noise and ripple. */
    CHECK(flat(1800) == (uint32_t)RAIL_SAMPLES * adc(1.8, 3.0, 0));
    CHECK(rail_ok(rail_from_adc(flat(1715), 1652 * RAIL_SAMPLES, 1502)));
    CHECK(rail_ok(rail_from_adc(flat(1885), 1652 * RAIL_SAMPLES, 1502)));
    int v[RAIL_SAMPLES];
    for (int i = 0; i < RAIL_SAMPLES; i++) v[i] = i % 2 ? 1830 : 1770;
    CHECK(rail_ok(rail_from_adc(sum16(v), 1652 * RAIL_SAMPLES, 1502)));
    /* Too high is a result, not a missing one: the page must show it. */
    CHECK(rail_from_adc(flat(2400), 1652 * RAIL_SAMPLES, 1502) >= 2390);
    CHECK(rail_from_adc(flat(5000), 1652 * RAIL_SAMPLES, 1502) == 3000);

    /* An open wire. The pin was just pulled to 0 V, and the capacitor inside the ADC (4 pF) still holds the
       reading before. Both share their charge, and the worst leak of a pin, 1 uA, lifts them for about 3 us
       (rail.h has the sources). The very first reading comes after VREFINT; it is thrown away, but here it counts. */
    for (int start = 0; start <= 3000; start += 100) for (double leak = -1; leak <= 1; leak += .25) {
        double pf = 5 + 4, held = start;
        for (int i = 0; i < RAIL_SAMPLES; i++) {
            held = (4 * held + leak * 3 * 1000) / pf;          /* uA * us = pC, and pC / pF = V */
            if (held < 0) held = 0;
            v[i] = (int)held;
        }
        CHECK(sum16(v) == 0);
    }
    CHECK(flat(0) == 0);

    /* A loose wire: for some readings it touches a supply, for the others it is open. Whatever the supply is,
       and even if the mean looks like 1.8 V, this is no measurement. */
    for (int mv = 1500; mv <= 3000; mv += 100) for (int touch = 1; touch < RAIL_SAMPLES; touch++) {
        for (int i = 0; i < RAIL_SAMPLES; i++) v[i] = i < touch ? mv : 0;
        CHECK(sum16(v) == 0);
        for (int i = 0; i < RAIL_SAMPLES; i++) v[i] = i < touch ? 0 : mv;
        CHECK(sum16(v) == 0);
        for (int i = 0; i < RAIL_SAMPLES; i++) v[i] = i == touch ? 500 : mv;
        CHECK(sum16(v) == 0);
    }
    /* A supply that swings: the mean is 1.8 V, but the peaks are far too high. Also a single peak. */
    for (int i = 0; i < RAIL_SAMPLES; i++) v[i] = i % 2 ? 1500 : 2100;
    CHECK(sum16(v) == 0);
    for (int i = 0; i < RAIL_SAMPLES; i++) v[i] = i == 9 ? 2100 : 1800;
    CHECK(sum16(v) == 0);
    /* VREFINT goes through the same function. It must pass from the lowest to the highest supply of the chip. */
    uint16_t r[RAIL_SAMPLES];
    for (int i = 0; i < RAIL_SAMPLES; i++) r[i] = (uint16_t)adc(1.18, 3.6, -5);
    CHECK(rail_sum(r) == (uint32_t)RAIL_SAMPLES * adc(1.18, 3.6, -5));
}

/* With the pull-down and with the pull-up: nearly the same, or there is no good contact. */
static void test_both(void) {
    CHECK(rail_both(1800, 1800) == 1800); CHECK(rail_both(1790, 1820) == 1820); CHECK(rail_both(1820, 1790) == 1820);
    CHECK(rail_both(1790, 1821) == 0); CHECK(rail_both(1821, 1790) == 0);
    CHECK(rail_both(0, 1800) == 0); CHECK(rail_both(1800, 0) == 0); CHECK(rail_both(0, 0) == 0); CHECK(rail_both(0, 20) == 0);
    CHECK(!rail_ok(rail_both(1885, 1895)));                  /* one of the two is too high, and that one counts */
}

int main(void) {
    test_both();
    test_sum();
    test_formula();
    test_window();
    test_missing();
    test_error();
    printf("rail: %d checks, %d failed\n", checks, failed);
    return failed != 0;
}
