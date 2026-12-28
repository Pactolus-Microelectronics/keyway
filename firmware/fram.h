/* The F-RAM on the breadboard, CY15V116QSN. fram.c knows what to say to it and
   when to stay silent. It implements fram_id, fram_read and fram_write of board.h.
   It never touches a register: the three functions at the end do that. board_hw.c
   has them for the real pins, tests/fram_test.c has a model of the chip. */
#ifndef FRAM_H
#define FRAM_H
#include <stdint.h>

/* What a caller can trust: when fram_write returns, the bytes are in the F-RAM and
   were read back from there. If not, the F-RAM is out of use until the next start:
   fram_real() is 0, week 6 is missing in "hello", and no later write reaches it.
   So a mark that is written last never stands over wrong data. fram_read reads twice,
   and two different answers put the F-RAM out of use in the same way.

   One bad measurement of the supply is no reason to stop. The pins let go at once, and
   the F-RAM comes back after two good measurements in a row, out of 5. */

/* Once, after millis() runs and before the first fram_read. Without a good
   supply it takes at most 70 ms, and with one but no F-RAM at most 140 ms. With an F-RAM
   it takes about 0.4 s, because it reads the cards twice. */
void fram_start(void);
/* From board_idle() and for every letter that main.c sends, as often as you like. Every 100 ms it measures the
   supply once, and switches the level shifter off if the value is bad. So after the supply is gone, we drive
   the F-RAM's lines for about 0.1 s, plus the longest calculation or picture for the screen that comes just then.
   Nobody has measured that sum on the chip. A program that hangs without a fault never gets here.
   It goes on measuring when the pins are closed, also without an F-RAM: the memory stick still feeds the chip then, and
   rail_max() must hear of a voltage that is too high. But it never switches anything on: the next access does that, if it can.
   Without a good typed voltage it does nothing at all. */
void fram_idle(void);
int fram_real(void);             /* 1: the F-RAM holds the cards. 0: normal memory does */

/* 1: take the four pins, select line high first, then switch the level shifter on.
   0: switch it off, then let go of the four pins. Works at any time, also as the first call.
   The switch needs the wire from PB11 to OE. With OE at the shifter's VA, it is on with the 1.8 V, and only the pins let go. */
void fram_pins(int on);
void fram_select(int on);        /* the select line: 1 is low, a command begins; 0 is high, it ends */
uint8_t fram_swap(uint8_t out);  /* one byte goes out while another one comes in */
#endif
