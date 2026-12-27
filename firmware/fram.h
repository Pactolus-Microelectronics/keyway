/* The F-RAM on the breadboard, CY15V116QSN. fram.c knows what to say to it and
   when to stay silent. It implements fram_id, fram_read and fram_write of board.h.
   It never touches a register: the three functions at the end do that. board_hw.c
   has them for the real pins, tests/fram_test.c has a model of the chip. */
#ifndef FRAM_H
#define FRAM_H
#include <stdint.h>

/* Once, after millis() runs and before the first fram_read. Takes at most 30 ms
   without an F-RAM, and about 0.2 s with one, because it copies the cards. */
void fram_start(void);
int fram_real(void);             /* 1: the F-RAM holds the cards. 0: normal memory does */

void fram_pins(int on);          /* 1: take the four pins, select line high first. 0: let go of all four */
void fram_select(int on);        /* the select line: 1 is low, a command begins; 0 is high, it ends */
uint8_t fram_swap(uint8_t out);  /* one byte goes out while another one comes in */
#endif
