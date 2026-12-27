/* The emulated board: the F-RAM is plain memory, and there are no lights, no
   piezo, no button, no screen and no I2C stick. The processor, USART2 and its interrupt are the emulator's. */
#include "board.h"
static uint8_t memory[16 * 1024];
void board_init(void) { }
const char *board_real(void) { return "[]"; }
uint32_t fram_id(void) { return 0; }
void fram_read(uint32_t at, uint8_t *to, uint32_t n) { while (n--) *to++ = memory[at++ % sizeof memory]; }
void fram_write(uint32_t at, const uint8_t *from, uint32_t n) { while (n--) memory[at++ % sizeof memory] = *from++; }
int fram_real(void) { return 0; }
void fram_idle(void) { }
void lights(uint32_t mask) { (void)mask; }
void tone(uint32_t hz) { (void)hz; }
uint32_t millis(void) { return 0; }
int button(void) { return 0; }
int button_held(void) { return 0; }
uint32_t rail_mv(void) { return 0; }
uint32_t rail_max(void) { return 0; }
void screen(const char *top, const char *big) { (void)top; (void)big; }
void board_test(void) { }
void board_idle(void) { }
int stick_read(uint32_t at, uint8_t *to, uint32_t n) { (void)at; (void)to; (void)n; return -1; }
int stick_write(uint32_t at, const uint8_t *from, uint32_t n) { (void)at; (void)from; (void)n; return -1; }
