/* I2C1 on PB6 (clock) and PB9 (data), 100 kHz: the bus of the small screen. */
#ifndef I2C1_H
#define I2C1_H
#include <stdint.h>
/* Sends START, the address (7 bits, 0x3C for the screen), n bytes and STOP. 0 = every byte was acknowledged,
   anything else = not. It needs no start-up call.
   It gives up in time to be back after 2 ms, also when nobody answers, when the bus hangs, and in an emulator
   without I2C. Interrupts in its last 0.15 ms come on top. 17 bytes fit in that time; n is not checked.
   Other code, for example link.c, may move the two pins by hand between two calls: the next call takes them back.
   It looks at their mode, open drain and function, but not at the pull-ups and not at I2C1's own settings.
   After an error it frees the bus. Only a line that something holds low for good stays low.
   board_init() must have started the SysTick, which measures the time. Don't call this from an interrupt. */
int i2c1_send(uint8_t address, const uint8_t *bytes, uint32_t n);
#endif
