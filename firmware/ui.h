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
    UI_STABLE = 25,     /* ms without a change until we believe the button. It may bounce for 20 ms */
    UI_LONG = 1000      /* ms of a long press */
};

/* Once, before the first ui_tick(). pressed: is the button down right now? */
void ui_start(uint32_t now, int pressed);

/* Every millisecond. now: millis(). pressed: the pin of the button, as it is. */
void ui_tick(uint32_t now, int pressed);

/* The next press since the start, oldest first: 0 nothing, 1 short, 2 long. A
   long press counts as soon as the second is over, a short one when the button
   is let go. Up to 8 presses wait here while a command runs. */
int ui_button(void);

/* Is the button down right now? True from the very start if it was held then. */
int ui_held(void);
#endif
