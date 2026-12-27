/* Tests the button, the lights and the tones on a laptop, without a board.
   cc -std=c11 -Wall -Wextra -Werror -Ifirmware tests/ui_test.c firmware/ui.c -o ui_test && ./ui_test */
#include "ui.h"
#include <stdio.h>
#include <stdlib.h>

static int checks, failed;
#define CHECK(x) do { checks++; if (!(x)) { failed++; printf("%s:%d: wrong: %s\n", __FILE__, __LINE__, #x); } } while (0)

static uint32_t now;                       /* the clock of the test */
static struct ui_out out;                  /* what the lights and the piezo do right now */
static void pass(int pressed, uint32_t ms) { while (ms--) ui_tick(++now, pressed, &out); }
static void start(uint32_t at, int pressed) { now = at; ui_start(now, pressed); }
/* The contact jumps for ms milliseconds, a new random level each time. */
static void bounce(uint32_t ms) { while (ms--) ui_tick(++now, rand() & 1, &out); }

static void test_button(void) {
    start(0, 0);
    pass(0, 100); CHECK(ui_button() == 0); CHECK(!ui_held());

    /* A short press counts once, when it ends. */
    pass(1, 100); CHECK(ui_held()); CHECK(ui_button() == 0);
    pass(0, 100); CHECK(!ui_held()); CHECK(ui_button() == 1); CHECK(ui_button() == 0);

    /* A long press counts after one second, while it is still down, and only once. */
    pass(1, 990); CHECK(ui_button() == 0);
    pass(1, 20); CHECK(ui_button() == 2);
    pass(1, 5000); CHECK(ui_held()); CHECK(ui_button() == 0);
    pass(0, 100); CHECK(ui_button() == 0);

    /* The border: let go after 990 ms is short, even though we only believe it 25 ms later. */
    pass(1, 990); pass(0, 100); CHECK(ui_button() == 1); CHECK(ui_button() == 0);

    /* The same border with a bounce: the contact touches once more after it was let go. */
    for (uint32_t held = 970; held < 1000; held++) for (uint32_t gap = 1; gap < 20; gap++) {
        pass(1, held); pass(0, gap); pass(1, 1); pass(0, 100);
        CHECK(ui_button() == 1); CHECK(ui_button() == 0);
    }

    /* A spike of up to 24 ms isn't a press, and a gap of 24 ms doesn't end one. */
    pass(1, 24); pass(0, 100); CHECK(ui_button() == 0);
    pass(1, 100); pass(0, 24); pass(1, 100); CHECK(ui_held()); CHECK(ui_button() == 0);
    pass(0, 100); CHECK(ui_button() == 1); CHECK(ui_button() == 0);

    /* A pin that never rests, for example a broken wire, isn't a press. */
    for (int i = 0; i < 2000; i++) pass(i & 1, 10);
    CHECK(ui_button() == 0);
}

static void test_button_at_start(void) {
    /* Held at power-up: main.c can see it at once, and it is never a press. */
    start(0, 1); CHECK(ui_held());
    pass(1, 3000); CHECK(ui_held()); CHECK(ui_button() == 0);
    bounce(20); pass(0, 100); CHECK(!ui_held()); CHECK(ui_button() == 0);
    /* The next press counts again. */
    pass(1, 100); pass(0, 100); CHECK(ui_button() == 1);
    /* Pressed just after the start is a normal press. */
    start(0, 0); pass(1, 100); pass(0, 100); CHECK(ui_button() == 1);
}

static void test_button_waits(void) {
    /* A long command: nobody asks for 6 seconds, and nothing is lost or mixed up. */
    static const int want[8] = { 1, 2, 1, 1, 2, 1, 1, 1 };
    start(0, 0);
    for (int i = 0; i < 8; i++) { pass(1, want[i] == 2 ? 1500 : 80); pass(0, 80); }
    for (int i = 0; i < 8; i++) CHECK(ui_button() == want[i]);
    CHECK(ui_button() == 0);
    /* More than 8 waiting: the first 8 stay, and the button still works afterwards. */
    for (int i = 0; i < 20; i++) { pass(1, 80); pass(0, 80); }
    for (int i = 0; i < 8; i++) CHECK(ui_button() == 1);
    CHECK(ui_button() == 0);
    pass(1, 1500); CHECK(ui_button() == 2);
}

static void test_button_clock(void) {
    /* The clock starts again at 0 after 2^32 ms. Let it happen at every moment of a press. */
    for (uint32_t before = 0; before < 1400; before += 7) {
        start(0u - before, 0);
        pass(0, 50); pass(1, 200); pass(0, 50); CHECK(ui_button() == 1); CHECK(ui_button() == 0);
        start(0u - before, 0);
        pass(0, 50); pass(1, 1200); CHECK(ui_button() == 2); pass(0, 100); CHECK(ui_button() == 0);
        /* A spike is no press at that moment either, and a gap doesn't cut one in two. */
        start(0u - before, 0);
        pass(0, 50); pass(1, 24); pass(0, 50); CHECK(ui_button() == 0);
        pass(1, 60); pass(0, 24); pass(1, 60); pass(0, 50); CHECK(ui_button() == 1); CHECK(ui_button() == 0);
    }
    /* The interrupt was held off and the clock jumped: still one press. */
    start(0, 0); pass(1, 1); now += 300; pass(1, 1); now += 300; pass(0, 1); now += 300; pass(0, 1);
    CHECK(ui_button() == 1); CHECK(ui_button() == 0);
}

/* 3,000 random presses. Every edge bounces for up to 20 ms. The test knows how
   long each press was, and expects exactly that list. */
static void test_button_random(void) {
    int bad = 0;
    srand(1);
    start(0u - 1000000u, 0);              /* the clock starts again in the middle */
    for (int i = 0; i < 3000; i++) {
        int is_long = rand() % 4 == 0;
        bounce((uint32_t)(rand() % 21));
        pass(1, is_long ? 1001u + (uint32_t)(rand() % 500) : 26u + (uint32_t)(rand() % 900));
        bounce((uint32_t)(rand() % 21));
        pass(0, 26u + (uint32_t)(rand() % 200));
        if (ui_button() != (is_long ? 2 : 1) || ui_button() != 0) bad++;
    }
    CHECK(bad == 0);
}

static void test_light(void) {
    /* A healthy block: from dark to bright, never darker again, and it stays. */
    CHECK(ui_light(1, 0) == 0);
    CHECK(ui_light(1, UI_FADE / 2) > 0); CHECK(ui_light(1, UI_FADE / 2) < UI_BRIGHT / 2);
    for (uint32_t t = 0; t < 2 * UI_FADE; t++) CHECK(ui_light(1, t) <= ui_light(1, t + 1));
    CHECK(ui_light(1, UI_FADE) == UI_BRIGHT); CHECK(ui_light(1, 0xFFFFFFFFu) == UI_BRIGHT);
    /* A broken block: dark and bright by turns, and dark first. */
    CHECK(ui_light(0, 0) == 0); CHECK(ui_light(0, UI_BLINK - 1) == 0);
    CHECK(ui_light(0, UI_BLINK) == UI_BRIGHT); CHECK(ui_light(0, 2 * UI_BLINK - 1) == UI_BRIGHT);
    CHECK(ui_light(0, 2 * UI_BLINK) == 0);
}

static void test_lights(void) {
    /* Nothing was checked yet: only the first light blinks, on at once, once a second. flash.sh tells people to look for it. */
    start(0u - 500u, 0);
    int wrong = 0;
    for (int ms = 1; ms <= 3000; ms++) {
        pass(0, 1);
        wrong += out.light[0] != (ms % 1000 < 500 ? UI_BRIGHT : 0);
        for (int k = 1; k < 4; k++) wrong += out.light[k] != 0;
    }
    CHECK(wrong == 0);

    /* The check act tells one block after the other, about 4 ms apart. Block 2 is broken. */
    static const uint32_t step[4] = { 1, 3, 3, 11 };
    for (int i = 0; i < 4; i++) { ui_lights(step[i]); pass(0, 4); for (int k = 0; k < 4; k++) CHECK(out.light[k] < 10); }
    pass(0, UI_FADE);
    CHECK(out.light[0] == UI_BRIGHT); CHECK(out.light[1] == UI_BRIGHT); CHECK(out.light[3] == UI_BRIGHT);
    int bright = 0, dark = 0;
    for (int i = 0; i < 1000; i++) { pass(0, 1); bright += out.light[2] == UI_BRIGHT; dark += out.light[2] == 0; }
    CHECK(bright == 500); CHECK(dark == 500);

    /* The same news again changes nothing. */
    ui_lights(11); pass(0, 1); CHECK(out.light[0] == UI_BRIGHT);
    /* Healed: block 2 fades in, the others stay. Bits above the four lights don't matter. */
    ui_lights(0xFFFFFFFFu); pass(0, 1); CHECK(out.light[2] == 0); CHECK(out.light[0] == UI_BRIGHT);
    pass(0, UI_FADE); CHECK(out.light[2] == UI_BRIGHT);
    /* A second check of a healthy card: lights 1 to 3 go dark and fade in again, so everybody sees that it ran. */
    for (uint32_t m = 1; m < 16; m = 2 * m + 1) { ui_lights(m); pass(0, 4); }
    CHECK(out.light[0] == UI_BRIGHT);
    for (int k = 1; k < 4; k++) CHECK(out.light[k] < 10);
    pass(0, UI_FADE);
    for (int k = 0; k < 4; k++) CHECK(out.light[k] == UI_BRIGHT);
    /* Blocks that break one after the other still blink together. */
    ui_lights(14); pass(0, 77); ui_lights(12); pass(0, 101); ui_lights(0);
    int apart = 0;
    for (int i = 0; i < 2000; i++) { pass(0, 1); for (int k = 1; k < 4; k++) apart += out.light[k] != out.light[0]; }
    CHECK(apart == 0);
}

static void test_period(void) {
    /* Timer steps of 1 us. The real pitch, 1000000 / period, is less than 0.1 % away for our five notes. */
    static const uint32_t note[5] = { 110, 523, 659, 784, 1047 };
    for (int i = 0; i < 5; i++) {
        uint32_t p = ui_period(note[i]), got = 1000000000u / p, want = note[i] * 1000u;
        CHECK((got > want ? got - want : want - got) * 1000u < want);
    }
    CHECK(ui_period(110) == 9091); CHECK(ui_period(1000) == 1000);
    /* Outside of what the 16-bit timer and an ear can do: silence, never a division by 0. */
    CHECK(ui_period(0) == 0); CHECK(ui_period(15) == 0); CHECK(ui_period(16) == 62500);
    CHECK(ui_period(20000) == 50); CHECK(ui_period(20001) == 0); CHECK(ui_period(0xFFFFFFFFu) == 0);
}

/* Counts the ms that a note sounds and the silence after it. */
static void hear(uint32_t hz, uint32_t *on, uint32_t *off) {
    for (*on = 0; *on < 1000 && out.period == ui_period(hz); ++*on) pass(0, 1);
    for (*off = 0; *off < 1000 && out.period == 0; ++*off) pass(0, 1);
}
static void test_tone(void) {
    uint32_t on, off;
    start(0u - 100u, 0);                  /* the clock starts again during the first note */
    pass(0, 10); CHECK(out.period == 0);
    ui_tone(440); pass(0, 1); hear(440, &on, &off);
    CHECK(on == UI_NOTE); CHECK(off == 1000);

    /* The check act asks for four notes within 15 ms. All four are heard, one after the other. */
    static const uint32_t note[4] = { 523, 110, 110, 1047 };
    for (int i = 0; i < 4; i++) { ui_tone(note[i]); pass(0, 1); }
    hear(523, &on, &off); CHECK(on == UI_NOTE - 3); CHECK(off == UI_GAP);
    hear(110, &on, &off); CHECK(on == UI_NOTE); CHECK(off == UI_GAP);
    hear(110, &on, &off); CHECK(on == UI_NOTE); CHECK(off == UI_GAP);   /* two equal notes are two notes */
    hear(1047, &on, &off); CHECK(on == UI_NOTE); CHECK(off == 1000);

    /* A new start forgets the notes that wait. */
    for (int i = 0; i < 4; i++) ui_tone(784);
    start(0, 0); pass(0, 1); CHECK(out.period == 0);

    /* No pitch, no note, and no waiting for it. */
    ui_tone(0); ui_tone(5); ui_tone(660); pass(0, 1); CHECK(out.period == ui_period(660));
    pass(0, 1000); CHECK(out.period == 0);

    /* A script that checks without a pause: the sound never runs behind for more than 9 notes. */
    for (int i = 0; i < 1000; i++) { ui_tone(784); pass(0, 1); }
    pass(0, 9 * (UI_NOTE + UI_GAP)); CHECK(out.period == 0);
}

/* The self-test: 20 seconds that a person can follow. */
static int all(int v) { return out.light[0] == v && out.light[1] == v && out.light[2] == v && out.light[3] == v; }
static void test_selftest(void) {
    static const int supply[3][2] = { { 0, 0 }, { UI_BRIGHT, UI_BRIGHT }, { 0, UI_BRIGHT } };   /* the first and the second quarter of a second */
    for (int kind = 0; kind < 3; kind++) {
        start(0u - 9000u, 0);             /* the clock starts again in the middle */
        CHECK(ui_test_step() == 0);
        ui_lights(5); pass(0, 1000);
        ui_test();
        /* Four lights, one after the other, each alone and each with its own note. */
        uint32_t before = 0;
        for (int i = 0; i < 4; i++) {
            pass(0, 1); CHECK(ui_test_step() == i + 1);
            CHECK(out.period > 0); CHECK(out.period != before); before = out.period;
            pass(0, UI_FADE); CHECK(out.period == before);
            for (int k = 0; k < 4; k++) CHECK(out.light[k] == (k == i ? UI_BRIGHT : 0));
            pass(0, 1000); CHECK(out.period == 0);        /* the note ends before the light does */
            pass(0, 1999 - UI_FADE - 1000); CHECK(ui_test_step() == i + 1);
        }
        /* Four seconds for the voltage. Dark until main.c's side has measured. */
        pass(0, 1); CHECK(ui_test_step() == 5); CHECK(all(0)); CHECK(out.period == 0);
        ui_test_supply(kind);
        pass(0, 1); CHECK(all(supply[kind][0]));
        pass(0, UI_BLINK); CHECK(all(supply[kind][1]));
        pass(0, 3998 - UI_BLINK); CHECK(ui_test_step() == 5);
        /* Eight seconds for the button: a faint light, and full light while it's down. */
        pass(0, 1); CHECK(ui_test_step() == 6); CHECK(!all(0)); CHECK(out.light[0] < UI_BRIGHT / 10); CHECK(all(out.light[0]));
        pass(1, UI_STABLE + 1); CHECK(ui_test_step() == 7); CHECK(all(UI_BRIGHT));
        pass(1, 1500);          CHECK(all(UI_BRIGHT));
        pass(0, UI_STABLE + 1); CHECK(ui_test_step() == 6); CHECK(!all(UI_BRIGHT));
        pass(1, 100); pass(0, 100);
        pass(0, 8000 - 1 - 2 * (UI_STABLE + 1) - 1700); CHECK(ui_test_step() == 6);
        /* Over after 20 seconds: the lights show the card again, and no press reached main.c. */
        pass(0, 1); CHECK(ui_test_step() == 0); CHECK(out.light[0] == UI_BRIGHT); CHECK(out.light[2] == UI_BRIGHT);
        CHECK(ui_button() == 0);
    }
    /* A second test forgets the voltage of the first one. */
    ui_test(); pass(0, 8001); CHECK(ui_test_step() == 5); CHECK(all(0));
    /* Real work ends the test at once, also when the lights stay the same. */
    ui_lights(5); pass(0, 1); CHECK(ui_test_step() == 0); CHECK(out.light[0] == UI_BRIGHT); CHECK(out.period == 0);
    /* A press that began in the test never counts, even if it's still held when the test is over. */
    ui_test(); pass(0, 19900); pass(1, 3000); pass(0, 100); CHECK(ui_test_step() == 0); CHECK(ui_button() == 0);
    pass(1, 100); pass(0, 100); CHECK(ui_button() == 1);
    /* The start is a new start for the test too. */
    ui_test(); pass(0, 10); start(now, 0); pass(0, 1); CHECK(ui_test_step() == 0);
}

int main(void) {
    test_button();
    test_button_at_start();
    test_button_waits();
    test_button_clock();
    test_button_random();
    test_light();
    test_lights();
    test_period();
    test_tone();
    test_selftest();
    printf("ui: %d checks, %d failed\n", checks, failed);
    return failed != 0;
}
