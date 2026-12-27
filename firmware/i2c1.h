/* I2C1 on PB6 (clock) and PB9 (data), 100 kHz: the bus of the small screen. */
#ifndef I2C1_H
#define I2C1_H
#include <stdint.h>
/* Sends START, the address (7 bits, 0x3C for the screen), n bytes and STOP. 0 = every byte was acknowledged,
   anything else = not. It needs no start-up call. It never takes longer than 2 ms, also when nobody answers,
   when the bus hangs, and in an emulator without I2C. In 2 ms fit 17 bytes, and n is not checked.
   After an error the bus is free again, unless something holds a line low for good.
   board_init() must have started the SysTick, which measures the time. Don't call it from an interrupt. */
int i2c1_send(uint8_t address, const uint8_t *bytes, uint32_t n);
#endif
