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
   starts again at 0 after 2^32 ms. */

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
    /* raw too: a button that has just been let go must not become long while we wait to believe it. */
    if (down && raw && counts && now - pressed_at >= UI_LONG) { counts = 0; put(&presses, 2); }
}
int ui_button(void) { return take(&presses); }
int ui_held(void) { return down; }

/* ---- together ---- */
void ui_start(uint32_t now, int pressed) {
    presses.in = presses.out = 0;
    raw = down = !!pressed;           /* held at power-up: true at once, but it doesn't count as a press */
    counts = 0;
    changed = now;
}
void ui_tick(uint32_t now, int pressed) {
    button_tick(now, pressed);
}
