/* The real board: an STM32F407G Discovery. This file starts it, counts the
   milliseconds and blinks the green light. The F-RAM is still 16 KB of normal
   memory, so the whole show runs before anybody has soldered a wire.

   Sources, all public, from ST:
     addresses  stm32f407xx.h in cmsis-device-f4 v2.6.12
     RM0090     reference manual, rev 23
     PM0214     Cortex-M4 programming manual, rev 10
     UM1472     the Discovery board, rev 9
     ES0182     errata, rev 19

   The chip starts at 16 MHz from its internal clock, with 0 wait states for the
   flash (RM0090, page 81). We leave both as they are: uart.c counts on 16 MHz. */
#include "board.h"
#define REG(a) (*(volatile uint32_t *)(a))
#define RCC_AHB1ENR REG(0x40023830)
#define GPIOA_PUPDR REG(0x4002000C)
#define GPIOD_MODER REG(0x40020C00)
#define GPIOD_BSRR  REG(0x40020C18)
#define STK_CTRL    REG(0xE000E010)
#define STK_LOAD    REG(0xE000E014)
#define STK_VAL     REG(0xE000E018)
#define LD4 12                                /* the green light is on PD12 (UM1472, table 7) */

/* A part that has no driver yet. When a driver file defines the same function,
   the linker takes that one, and nobody has to change this file. */
#define STUB __attribute__((weak))

static uint8_t memory[16 * 1024];
static volatile uint32_t ms;

/* Until the driver of the lights is there, the green light blinks once a second.
   ui_board_ms() runs in the interrupt below, so it never holds up main.c, and it only
   says that the chip runs and had no fault: a fault stops this interrupt, and the
   light stands still. When main.c hangs, or Rust panics, the light goes on
   blinking. Only an answer to "hello" proves that main.c is alive. BSRR changes
   one pin and leaves the other lights alone. */
STUB void ui_board_start(void) {
    GPIOD_BSRR = 1u << LD4;                   /* on at once: the chip has started */
    GPIOD_MODER = (GPIOD_MODER & ~(3u << 2 * LD4)) | 1u << 2 * LD4;   /* output */
}
STUB void ui_board_ms(uint32_t t) {
    if (t % 500 == 0) GPIOD_BSRR = t % 1000 ? 1u << (LD4 + 16) : 1u << LD4;
}

void board_init(void) {
    RCC_AHB1ENR |= 1u << 0 | 1u << 3;         /* clocks for port A and port D */
    (void)RCC_AHB1ENR;                        /* a port needs two cycles to wake up; reading back waits (ES0182, 2.2.13) */

    /* Port A also holds the programmer's pins, PA13 and PA14. Always change
       single bits there, never write a whole register. */
    GPIOA_PUPDR = (GPIOA_PUPDR & ~(3u << 6)) | 1u << 6;   /* pull-up on PA3: without a wire, noise would look like letters */

    ui_board_start();                         /* before the first interrupt: it looks if the button is held */

    STK_LOAD = 16000 - 1;                     /* 16,000 cycles at 16 MHz are 1 ms (PM0214, 4.5.2) */
    STK_VAL = 0;
    STK_CTRL = 7;                             /* processor clock, interrupt, on (PM0214, 4.5.1) */
}

/* Every millisecond. */
void SysTick_Handler(void) {
    uint32_t t = ms + 1;
    ms = t;
    ui_board_ms(t);
    __asm volatile ("dsb" ::: "memory");      /* finish the write before we return (ES0182, 2.1.3) */
}
uint32_t millis(void) { return ms; }

/* The weeks of the course whose hardware is real right now. The page
   (console/app.js) shows these dark, and the others light. What it means by them:
      3 I/O          an access to the F-RAM, or a light       not yet
      4 Button       the blue button on PA0                   not yet
      5 USART        USART2 to the laptop                     real
      6 SPI, I2C     the F-RAM on SPI2                        not yet: normal memory
      7 ADC          the 1.8 V monitor                        not yet
      8 Interrupts   the receive interrupt of USART2          real
      9 Timers       TIM4 for the lights, TIM3 for the piezo  not yet
     10 PWM          the brightness of the lights             not yet
     11 ARM Cortex   the processor                            real
     12 GPIO         PA2 and PA3 given to USART2              real
     13 PWM on ARM   the same lights and piezo                not yet
   The blinking light alone doesn't make week 3 real: the page would then say
   that the F-RAM is real too. */
const char *board_real(void) { return "[5,8,11,12]"; }

uint32_t fram_id(void) { return 0; }          /* no F-RAM */
void fram_read(uint32_t at, uint8_t *to, uint32_t n) { while (n--) *to++ = memory[at++ % sizeof memory]; }
void fram_write(uint32_t at, const uint8_t *from, uint32_t n) { while (n--) memory[at++ % sizeof memory] = *from++; }

STUB void lights(uint32_t mask) { (void)mask; }
STUB void tone(uint32_t hz) { (void)hz; }
STUB int button(void) { return 0; }
STUB int button_held(void) { return 0; }
STUB uint32_t rail_mv(void) { return 0; }
STUB void screen(const char *top, const char *big) { (void)top; (void)big; }
STUB void board_idle(void) { }
STUB int stick_read(uint32_t at, uint8_t *to, uint32_t n) { (void)at; (void)to; (void)n; return -1; }
STUB int stick_write(uint32_t at, const uint8_t *from, uint32_t n) { (void)at; (void)from; (void)n; return -1; }
