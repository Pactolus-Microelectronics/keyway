/* Tests the button, the lights and the tones on a laptop, without a board.
   cc -std=c11 -Wall -Wextra -Werror -Ifirmware tests/ui_test.c firmware/ui.c -o ui_test && ./ui_test */
#include "ui.h"
#include <stdio.h>
#include <stdlib.h>

static int checks, failed;
#define CHECK(x) do { checks++; if (!(x)) { failed++; printf("%s:%d: wrong: %s\n", __FILE__, __LINE__, #x); } } while (0)

static uint32_t now;                       /* the clock of the test */
static void pass(int pressed, uint32_t ms) { while (ms--) ui_tick(++now, pressed); }
static void start(uint32_t at, int pressed) { now = at; ui_start(now, pressed); }
/* The contact jumps for ms milliseconds, a new random level each time. */
static void bounce(uint32_t ms) { while (ms--) ui_tick(++now, rand() & 1); }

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
        pass(1, is_long ? 1000u + (uint32_t)(rand() % 500) : 26u + (uint32_t)(rand() % 900));
        bounce((uint32_t)(rand() % 21));
        pass(0, 26u + (uint32_t)(rand() % 200));
        if (ui_button() != (is_long ? 2 : 1) || ui_button() != 0) bad++;
    }
    CHECK(bad == 0);
}

int main(void) {
    test_button();
    test_button_at_start();
    test_button_waits();
    test_button_clock();
    test_button_random();
    printf("ui: %d checks, %d failed\n", checks, failed);
    return failed != 0;
}
