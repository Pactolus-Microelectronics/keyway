/* What main.c needs from the board. board_emu.c implements it for the
   emulator. board_hw.c and its drivers implement it for the real parts.
   A part that isn't there must never stop the others: its functions return at
   once, and board_real() doesn't list its week. */
#ifndef BOARD_H
#define BOARD_H
#include <stdint.h>
void board_init(void);
const char *board_real(void);                 /* which parts are real here, as a JSON list */
uint32_t fram_id(void);
void fram_read(uint32_t at, uint8_t *to, uint32_t n);
void fram_write(uint32_t at, const uint8_t *from, uint32_t n);
int fram_real(void);                          /* 1: all that was written is in the F-RAM, and stays without power. 0: normal memory has it */
void fram_idle(void);                         /* looks after the F-RAM's supply, see fram.h. As often as you like */
void lights(uint32_t mask);                   /* one light per healthy block */
void tone(uint32_t hz);                       /* starts a short note and returns at once */
uint32_t millis(void);                        /* since start */
int button(void);                             /* since the last call: 0 nothing, 1 short press, 2 long press (1 s) */
int button_held(void);                        /* is it down right now? */
uint32_t rail_mv(void);                       /* the F-RAM's supply in mV, measured against VREFINT; 0 = not measured */
uint32_t rail_max(void);                      /* the highest result of rail_mv() since the start, so never less than the last one */
void screen(const char *top, const char *big);  /* a small line and a large line on the OLED */
void board_test(void);                        /* starts a self-test of 20 seconds for the eyes and returns at once */
void board_idle(void);                        /* main.c calls it when it has nothing to do. 6 ms at most for the screen. Up to 9 more every 100 ms for the F-RAM's supply, if somebody typed a voltage, and 9 once in the self-test */
int stick_read(uint32_t at, uint8_t *to, uint32_t n);          /* the played RAM stick over I2C; 0 = done */
int stick_write(uint32_t at, const uint8_t *from, uint32_t n); /* 0 = done, anything else = no answer */

/* uart.c: USART2 on PA2 and PA3, 115200 baud, receive by interrupt */
void uart_init(void);
int uart_line(char *to, int cap);             /* 1 when a full line has arrived */
void uart_put(char c);
extern volatile uint32_t uart_interrupts;
#endif
