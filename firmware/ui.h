/* What the lights, the piezo and the blue button do, without any register.
   All of it runs on a laptop: tests/ui_test.c.

   ui_tick() runs once per millisecond in the SysTick interrupt and does the
   work, so a light, a note or a press never waits for a long command. The other
   functions belong to main.c's side. They only leave a word for ui_tick(), or
   take one from it, and return at once. */
#ifndef UI_H
#define UI_H
#include <stdint.h>

enum {
    UI_BRIGHT = 1000,   /* a light at full power: the timer counts 1,000 steps */
    UI_FADE = 400,      /* ms from dark to bright */
    UI_BLINK = 250,     /* ms dark, then the same time bright */
    UI_NOTE = 150,      /* ms of sound */
    UI_GAP = 30,        /* ms of silence after it, so that two equal notes stay two */
    UI_STABLE = 25,     /* ms without a change until we believe the button. It may bounce for 20 ms */
    UI_LONG = 1000      /* ms of a long press */
};

/* What the timers have to do right now. */
struct ui_out {
    uint16_t light[4];  /* 0 to UI_BRIGHT, one per block */
    uint16_t period;    /* of the note, in steps of 1 us; 0 is silence */
};

/* Once, before the first ui_tick(). pressed: is the button down right now? */
void ui_start(uint32_t now, int pressed);

/* Every millisecond. now: millis(). pressed: the pin of the button, as it is. */
void ui_tick(uint32_t now, int pressed, struct ui_out *out);

/* One bit per healthy block, bit 0 is the first light. A healthy block fades in,
   a broken one blinks. Before the first call only the first light blinks, once a
   second: the chip runs, and no card was checked yet. The check act
   calls this once per block, so with every check the lights 2 to 4 go dark and
   come back. We keep that: everybody sees that the check has run. */
void ui_lights(uint32_t mask);

/* One light, ms after its block became healthy or broken. */
uint16_t ui_light(int healthy, uint32_t ms);

/* One note. If another one still sounds, it waits for its turn: check asks for
   four notes within about 15 ms, and all four should be heard. When 8 wait, a new
   one is dropped. */
void ui_tone(uint32_t hz);

/* The period of a note in steps of 1 us, or 0 below 16 Hz (more than the 16 bits
   of the timer) and above 20 kHz (nobody hears it). */
uint16_t ui_period(uint32_t hz);

/* The next press since the start, oldest first: 0 nothing, 1 short, 2 long. A
   long press counts as soon as the second is over, a short one when the button
   is let go. The second starts when the button stops to bounce. Up to 8 presses
   wait here while a command runs. */
int ui_button(void);

/* Is the button down right now? True from the very start if it was held then. */
int ui_held(void);

/* The self-test, 20 seconds for a person who looks at the board:
       0 to  8 s   light 1, 2, 3, 4, each alone for 2 s and with a note of its own
       8 to 12 s   the voltage: all on = good, all blink = wrong, all dark = not measured
      12 to 20 s   the button: all lights are faint, and bright while it is down
   Presses during the test don't reach ui_button(). ui_lights() ends the test, because
   real work comes first. */
void ui_test(void);

/* Where is the test? 0 no test, 1 to 4 that light, 5 the voltage, 6 waits for the
   button, 7 the button is down. */
int ui_test_step(void);

/* The voltage for step 5: 0 not measured, 1 good, 2 wrong. */
void ui_test_supply(int found);
/* 1: ui_hw.c is linked, so the lights, the piezo's pin and the button are the real ones. For board_real(). A
   weak function in board_hw.c says 0 without it. Nobody can know here if a piezo is connected. */
int ui_real(void);
#endif
