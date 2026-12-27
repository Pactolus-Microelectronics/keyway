#include "ui.h"

/* A few numbers on their way between main.c and the interrupt. Only one side
   puts and only the other side takes, so no lock is needed. */
struct queue { volatile uint16_t slot[8]; volatile uint8_t in, out; };
static void put(struct queue *q, uint16_t v) {
    if ((uint8_t)(q->in - q->out) == 8) return;     /* full: what already waits is older, so it stays */
    q->slot[q->in % 8] = v;
    q->in++;
}
static uint16_t take(struct queue *q) {
    if (q->in == q->out) return 0;
    uint16_t v = q->slot[q->out % 8];
    q->out++;
    return v;
}

/* All times are compared as "now - then". That stays right when the clock
   starts again at 0 after 2^32 ms. (A light that burns for all of these 49 days
   fades in once more. We can live with that.) */

/* ---- the button ---- */
static struct queue presses;
static volatile uint8_t down;         /* what we believe */
static uint8_t raw, counts;           /* the last sample; is this press still waiting for its 1 or 2? */
static uint32_t changed, pressed_at;

static void button_tick(uint32_t now, int pressed) {
    if (raw != !!pressed) { raw = !!pressed; changed = now; }
    if (raw != down && now - changed >= UI_STABLE) {
        down = raw;
        if (down) { counts = 1; pressed_at = changed; }
        else if (counts) { counts = 0; put(&presses, 1); }
    }
    /* Only while the pin rests: one bounce of a button that was just let go must not make the press long. */
    if (down && raw && counts && now - changed >= UI_STABLE && now - pressed_at >= UI_LONG) { counts = 0; put(&presses, 2); }
}
int ui_button(void) { return take(&presses); }
int ui_held(void) { return down; }

/* ---- the lights ---- */
#define UNKNOWN (1u << 31)            /* no block was checked yet */
static volatile uint8_t test;         /* the self-test: 0 none, 1 it begins, 2 it runs */
static volatile uint32_t wanted;      /* from main.c, in one write */
static uint32_t shown, since[4], alive;

uint16_t ui_light(int healthy, uint32_t ms) {
    if (!healthy) return ms / UI_BLINK % 2 ? UI_BRIGHT : 0;
    /* The square, because the eye sees the first steps of a light much better than the last ones. */
    return ms >= UI_FADE ? UI_BRIGHT : (uint16_t)(ms * ms * UI_BRIGHT / (UI_FADE * UI_FADE));
}
void ui_lights(uint32_t mask) { wanted = mask & 15; test = 0; }

static void lights_tick(uint32_t now, struct ui_out *out) {
    uint32_t want = wanted, news = want ^ shown;
    for (int i = 0; i < 4; i++) {
        int healthy = want >> i & 1;
        /* With any news, all broken blocks start again, so that they blink together. */
        if (news & 1u << i || (news && !healthy)) since[i] = now;
        out->light[i] = ui_light(healthy, now - since[i]);
    }
    shown = want;
    if (want & UNKNOWN) {
        out->light[0] = (now - alive) / 500 % 2 ? 0 : UI_BRIGHT;
        out->light[1] = out->light[2] = out->light[3] = 0;
    }
}

/* ---- the notes ---- */
static struct queue notes;            /* the periods of the notes that wait */
static uint16_t note;                 /* the one that has its turn, or 0 */
static uint32_t note_at;

uint16_t ui_period(uint32_t hz) { return hz < 16 || hz > 20000 ? 0 : (uint16_t)((1000000 + hz / 2) / hz); }
void ui_tone(uint32_t hz) { uint16_t p = ui_period(hz); if (p) put(&notes, p); }

static void note_tick(uint32_t now, struct ui_out *out) {
    if (note && now - note_at >= UI_NOTE + UI_GAP) note = 0;
    if (!note) { note = take(&notes); note_at = now; }
    out->period = now - note_at < UI_NOTE ? note : 0;
}

/* ---- the self-test ---- */
static volatile uint8_t step, supply; /* where it is; what main.c's side has measured */
static uint32_t test_at;

void ui_test(void) { supply = 0; test = 1; }
int ui_test_step(void) { return step; }
void ui_test_supply(int found) { supply = (uint8_t)found; }

/* Runs last and takes over what the others have decided. */
static void test_tick(uint32_t now, struct ui_out *out) {
    static const uint16_t period[4] = { 1912, 1517, 1276, 955 };   /* the notes of the check act: 523, 659, 784 and 1,047 Hz */
    if (test == 1) { test = 2; test_at = now; }
    uint32_t t = now - test_at;
    if (t >= 20000) test = 0;
    if (!test) { step = 0; return; }
    counts = 0;                       /* this press belongs to the test */
    step = (uint8_t)(t < 8000 ? 1 + t / 2000 : t < 12000 ? 5u : 6u + down);
    for (int i = 0; i < 4; i++)
        out->light[i] = step < 5 ? (i == step - 1 ? ui_light(1, t % 2000) : 0)
                      : step > 5 ? (down ? UI_BRIGHT : UI_BRIGHT / 20)
                      : supply == 1 ? UI_BRIGHT : supply ? ui_light(0, t - 8000) : 0;
    out->period = step < 5 && t % 2000 < 500 ? period[step - 1] : 0;
}

/* ---- together ---- */
void ui_start(uint32_t now, int pressed) {
    presses.in = presses.out = notes.in = notes.out = 0;
    raw = down = !!pressed;           /* held at power-up: true at once, but it doesn't count as a press */
    counts = 0;
    changed = alive = now;
    test = 0;
    wanted = shown = UNKNOWN;
    note = 0;
}
void ui_tick(uint32_t now, int pressed, struct ui_out *out) {
    button_tick(now, pressed);
    lights_tick(now, out);
    note_tick(now, out);
    test_tick(now, out);
}
