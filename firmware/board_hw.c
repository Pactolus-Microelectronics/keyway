/* The real board: an STM32F407G Discovery. This file starts it, counts the
   milliseconds, blinks the green light and holds the wires of the F-RAM.
   What goes over these wires, and when, is in fram.c. Without an F-RAM, 16 KB of
   normal memory take its place, so the whole show runs before anybody has
   soldered a wire.

   Sources, all public, from ST:
     addresses  stm32f407xx.h in cmsis-device-f4 v2.6.12
     RM0090     reference manual, rev 23
     PM0214     Cortex-M4 programming manual, rev 10
     UM1472     the Discovery board, rev 9
     ES0182     errata, rev 19
   and from TI, for the level shifter (its marking can't be read, so both kinds must work):
     SCES642L   TXS0108E
     SCES643L   TXB0108

   The chip starts at 16 MHz from its internal clock, with 0 wait states for the
   flash (RM0090, page 81). We leave both as they are: uart.c counts on 16 MHz. */
#include "board.h"
#include "fram.h"
#ifndef REG                                   /* tests/pins_model.h puts its model here */
#define REG(a) (*(volatile uint32_t *)(a))
#define DSB() __asm volatile ("dsb" ::: "memory")
/* At least this many microseconds: one turn of the loop takes 3 cycles or more. */
static void PAUSE(uint32_t us) { us *= 6; __asm volatile ("1: subs %0, #1\n bne 1b" : "+l" (us) :: "cc"); }
#endif
#define RCC_AHB1ENR REG(0x40023830)
#define RCC_APB1ENR REG(0x40023840)
#define GPIOA_PUPDR REG(0x4002000C)
#define GPIOB_MODER REG(0x40020400)
#define GPIOB_OSPEEDR REG(0x40020408)
#define GPIOB_BSRR  REG(0x40020418)
#define GPIOB_AFRH  REG(0x40020424)
#define GPIOD_MODER REG(0x40020C00)
#define GPIOD_BSRR  REG(0x40020C18)
#define SPI2_CR1    REG(0x40003800)
#define SPI2_SR     REG(0x40003808)
#define SPI2_DR     REG(0x4000380C)
#define STK_CTRL    REG(0xE000E010)
#define STK_LOAD    REG(0xE000E014)
#define STK_VAL     REG(0xE000E018)
#define LD4 12                                /* the green light is on PD12 (UM1472, table 7) */

/* A part that has no driver yet. When a driver file defines the same function,
   the linker takes that one, and nobody has to change this file. */
#define STUB __attribute__((weak))

static volatile uint32_t ms;

/* Until the driver of the lights is there, the green light blinks once a second.
   ui_board_ms() runs in the interrupt below, so it never holds up main.c, and it only
   says that the chip runs and had no fault: after a fault or a panic of the Rust core
   only the red light blinks, fast (Stop in startup.s). When main.c hangs, the green one goes
   on. Only an answer to "hello" proves that main.c is alive. BSRR changes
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

    fram_start();                             /* last: it needs millis(), and rail_mv(), whose ADC ui_board_start() has started */
}

/* Every millisecond. */
void SysTick_Handler(void) {
    uint32_t t = ms + 1;
    ms = t;
    ui_board_ms(t);
    DSB();                                    /* finish the write before we return (ES0182, 2.1.3) */
}
uint32_t millis(void) { return ms; }

/* The weeks of the course whose hardware is real right now. The page (console/app.js) shows
   these dark and the others light, and tests/hil.py tests only what is in this list:
      3 I/O          the four lights                          with ui_hw.c
      4 Button       the blue button on PA0                   with ui_hw.c
      5 USART        USART2 to the laptop                     always
      6 SPI, I2C     the F-RAM on SPI2                        while the F-RAM gives its ID
      7 ADC          the 1.8 V monitor                        while the last measurement gave a voltage
      8 Interrupts   the receive interrupt of USART2          always
      9 Timers       TIM4 for the lights                      with ui_hw.c
     10 PWM          the brightness of the lights             with ui_hw.c
     11 ARM Cortex   the processor                            always
     12 GPIO         PA2 and PA3 given to USART2              always
     13 PWM on ARM   the same lights                          with ui_hw.c
   Without ui_hw.c a light blinks too, but week 3 stays out: the page would then say that
   the four lights of the show are real. */
STUB int ui_real(void) { return 0; }          /* ui_hw.c says 1 */
STUB uint32_t rail_last(void) { return 0; }   /* the last result of rail_mv() in ui_hw.c, without a new measurement */

/* The text stays as it is until the next call. */
const char *board_real(void) {
    static char list[] = "[3,4,5,6,7,8,9,10,11,12,13]";   /* the longest one */
    uint32_t weeks = 1u << 5 | 1u << 8 | 1u << 11 | 1u << 12;
    char *p = list, sign = '[';
    if (fram_real()) weeks |= 1u << 6;
    if (rail_last()) weeks |= 1u << 7;
    if (ui_real()) weeks |= 1u << 3 | 1u << 4 | 1u << 9 | 1u << 10 | 1u << 13;
    for (int week = 3; week <= 13; week++) if (weeks >> week & 1) {
        *p++ = sign;
        sign = ',';
        if (week > 9) *p++ = '1';
        *p++ = (char)('0' + week % 10);
    }
    *p++ = ']';
    *p = 0;
    return list;
}

/* ---- the wires of the F-RAM: PB12 select, PB13 clock, PB14 in, PB15 out ----
   A level shifter stands between them and the chip, and PB11 is its switch (OE). While
   OE is low, no signal passes. TI wants it low until both supplies are stable (SCES642L,
   8.3). A resistor to ground holds it low during a reset, and from the start on we do.
   That needs the wire from PB11 to OE. With OE at the shifter's VA, the shifter is on with the
   1.8 V, PB11 switches nothing, and "off" means only that our four pins let go. The order below
   counts even more then: select is high before the clock moves. While our pins let go, a TXS0108E
   holds select high with a pull-up of its own (SCES642L, 7.3.5). With a TXB0108, only a resistor
   at the F-RAM can.

   On:  select is high, the other pins are ready, then OE goes high.
   Off: OE goes low, then the pins let go.
   Only fram.c calls this, and with 1 only when a person has typed a good voltage and the board
   measures a good one. The chip works up to 1.89 V and can break above 2.4 V.

   Port B also holds PB3 and PB4, two pins of the programmer, and the wires of the
   audio chip. So only our own bits change. There are no pull resistors here,
   because they would work against some kinds of level shifters. */
enum { OE = 11, SELECT = 12 };
void fram_pins(int on) {
    RCC_AHB1ENR |= 1u << 1;                   /* clock for port B */
    RCC_APB1ENR |= 1u << 14;                  /* clock for SPI2 (RM0090, page 186) */
    (void)RCC_APB1ENR;                        /* wait until both have arrived (ES0182, 2.2.13) */

    /* Speed 01 for PB11, 12, 13 and 15. A TXS0108E wants edges of at most 10 ns/V, also on OE
       (SCES642L, page 6). After a reset an edge may take 100 ns for its 2.4 V, which is 42 ns/V.
       With 01 it is 10 ns, so 4 ns/V (DS8626 rev 12, table 50, page 119: 50 pF, from 10 to 90 % of 3 V). */
    GPIOB_OSPEEDR = (GPIOB_OSPEEDR & ~(3u << 22 | 3u << 24 | 3u << 26 | 3u << 30))
                  | 1u << 22 | 1u << 24 | 1u << 26 | 1u << 30;

    GPIOB_BSRR = 1u << (OE + 16);             /* off, also when we are about to go on */
    GPIOB_MODER = (GPIOB_MODER & ~(3u << 2 * OE)) | 1u << 2 * OE;
    PAUSE(1);                                 /* it takes up to 0.41 us (SCES642L, page 10; SCES643L, page 10) */
    if (!on) {
        GPIOB_MODER &= ~(0xFFu << 24);        /* four inputs first, then the SPI off */
        SPI2_CR1 = 0;
        return;
    }

    GPIOB_BSRR = 1u << SELECT;                /* select is high BEFORE it becomes an output: no false command */
    GPIOB_MODER = (GPIOB_MODER & ~(3u << 2 * SELECT)) | 1u << 2 * SELECT;

    /* RM0090, pages 912 and 913: we are the master (bit 2), the clock is 16 MHz / 16 = 1 MHz
       (bits 3 to 5 = 3), our own select pin (8, 9), on (6). Bits 0 and 1 stay 0: mode 0. */
    SPI2_CR1 = 1u << 9 | 1u << 8 | 1u << 6 | 3u << 3 | 1u << 2;
    GPIOB_AFRH = (GPIOB_AFRH & ~(0xFFFu << 20)) | 0x555u << 20;   /* 5 = SPI2 (DS8626 rev 12, table 9, page 65) */
    GPIOB_MODER = (GPIOB_MODER & ~(0x3Fu << 26)) | 0x2Au << 26;   /* and now the SPI gets its three pins */

    GPIOB_BSRR = 1u << OE;                    /* last of all */
    PAUSE(1);                                 /* a TXB0108 needs up to 1 us (SCES643L, page 10) */
}
void fram_select(int on) {
    /* The last bit is still on the wire when its byte has arrived (RM0090, page 888). */
    for (uint32_t tries = 1000; SPI2_SR & 1u << 7 && tries; tries--) { }
    GPIOB_BSRR = on ? 1u << (SELECT + 16) : 1u << SELECT;
}
/* A byte takes 8 us. The limit is only there so that nothing can stop the board. */
uint8_t fram_swap(uint8_t out) {
    SPI2_DR = out;
    for (uint32_t tries = 1000; !(SPI2_SR & 1) && tries; tries--) { }
    return (uint8_t)SPI2_DR;
}

STUB void lights(uint32_t mask) { (void)mask; }
STUB int button(void) { return 0; }
STUB int button_held(void) { return 0; }
STUB uint32_t rail_mv(void) { return 0; }     /* not measured, so the F-RAM stays off: see fram.c */
STUB uint32_t rail_max(void) { return 0; }
STUB void board_test(void) { }
STUB void screen(const char *top, const char *big) { (void)top; (void)big; }
STUB void board_idle(void) { fram_idle(); }   /* a driver that has its own must call fram_idle() too */
STUB int stick_read(uint32_t at, uint8_t *to, uint32_t n) { (void)at; (void)to; (void)n; return -1; }
STUB int stick_write(uint32_t at, const uint8_t *from, uint32_t n) { (void)at; (void)from; (void)n; return -1; }
