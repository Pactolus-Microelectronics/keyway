/* NOT THE SHOW. This is the test of the wires between the board and the F-RAM's place, step H6.
   Build and flash it with: bash flash.sh --h6        Back to the show: bash flash.sh

   The F-RAM must NOT be in yet. This program puts the wires high and low, one after the other,
   and stops at each step, so that a person can measure every contact with a multimeter. The blue
   button goes on. The lights show the number of the step, and USART2 says what must be there.

   It switches the level shifter on without a measured supply. The firmware of the show never
   does that. Here it is the test: is the supply right, and does the shifter protect the F-RAM's
   place when the supply is off? So this program must never run with an F-RAM in its place.
   OE, the shifter's switch, can hang on PB11 or on the stick's 1.8 V. With the 1.8 V, the shifter
   is always on while the stick is, and PB11 changes nothing. The other wires show the same.

   It can't talk to an F-RAM: the SPI has no clock, and PB14 stays an input at all times.
   The sources of the addresses are the same as in board_hw.c. */
#include "board.h"
#ifndef REG                                   /* tests/h6_test.c puts its model here */
#define REG(a) (*(volatile uint32_t *)(a))
#define DSB() __asm volatile ("dsb" ::: "memory")
#define CPUID REG(0xE000ED00)
static void PAUSE(uint32_t us) { us *= 6; __asm volatile ("1: subs %0, #1\n bne 1b" : "+l" (us) :: "cc"); }   /* at least so long */
#endif
#define RCC_AHB1ENR   REG(0x40023830)
#define GPIOA_IDR     REG(0x40020010)
#define GPIOB_MODER   REG(0x40020400)
#define GPIOB_OSPEEDR REG(0x40020408)
#define GPIOB_IDR     REG(0x40020410)
#define GPIOB_BSRR    REG(0x40020418)
#define GPIOD_MODER   REG(0x40020C00)
#define GPIOD_BSRR    REG(0x40020C18)
#define STK_CTRL      REG(0xE000E010)
#define STK_LOAD      REG(0xE000E014)
#define STK_VAL       REG(0xE000E018)

enum { OE = 1 << 11, SELECT = 1 << 12, CLOCK = 1 << 13, FROM_FRAM = 14, DATA = 1 << 15, ALL = SELECT | CLOCK | DATA };
enum { STEPS = 9, NOTHING = 0, LET_GO = 6, FOLLOW = 7 };

static const struct { uint16_t high; uint8_t lights; const char *text; } step[STEPS] = {
    { 0, 9, "Stick on. The board drives nothing. OE must show less than 0.15 V if its wire goes to PB11, and 1.71 to 1.89 V if it goes to the stick's 1.8 V. No contact of the F-RAM may show more than 1.89 V. And look at PC1: no capacitor may sit there." },
    { 0, 1, "Select, clock and data in are low. Each must show below 0.15 V at the F-RAM's place." },
    { SELECT, 2, "Only select is high: 1.71 to 1.89 V. Clock and data in: below 0.15 V." },
    { CLOCK, 3, "Only clock is high: 1.71 to 1.89 V. Select and data in: below 0.15 V." },
    { DATA, 4, "Only data in is high: 1.71 to 1.89 V. Select and clock: below 0.15 V." },
    { ALL, 5, "Select, clock and data in are high. Each must show 1.71 to 1.89 V." },
    { 0, 6, "The lines were low, and now the board has let go of them. Clock above 1.6 V: the shifter is a TXS0108E. Below 0.2 V: a TXB0108." },
    { SELECT, 7, "The blue light follows data out. Connect that contact to the F-RAM's 1.8 V: light on. To ground: light off." },
    { ALL, 8, "Now switch the stick OFF with its own switch, and leave USB in. Every contact of the F-RAM, also its supply, must show below 0.5 V. Then stick on, and press." },
};

static volatile uint32_t ms, presses;
static int at;                                /* the step */

static void put(const char *s) { while (*s) uart_put(*s++); }
static void say(void) {
    put("~H6 step ");
    uart_put((char)('0' + at));
    put(": ");
    put(step[at].text);
    put(" The F-RAM must NOT be in.\n");
}

/* The shifter goes off, the lines get their new levels, and the shifter goes on again. */
static void go(int n) {
    at = n;
    GPIOB_BSRR = (uint32_t)OE << 16;
    GPIOB_MODER = (GPIOB_MODER & ~(3u << 22)) | 1u << 22;
    PAUSE(1);                                 /* 0.41 us to go off, 1 us to go on: see board_hw.c */
    GPIOB_BSRR = step[n].high | (uint32_t)(ALL & ~step[n].high) << 16;
    GPIOB_MODER = (GPIOB_MODER & ~(3u << 24 | 3u << 26 | 3u << 30)) | (n == NOTHING ? 0 : 1u << 24 | 1u << 26 | 1u << 30);
    if (n == NOTHING) GPIOB_MODER &= ~(3u << 22);   /* now PB11 holds nothing: only a resistor to ground keeps OE low, if OE hangs on PB11 */
    else {
        GPIOB_BSRR = OE;
        PAUSE(1);
    }
    if (n == LET_GO) GPIOB_MODER &= ~(3u << 24 | 3u << 26 | 3u << 30);
    GPIOD_BSRR = (uint32_t)step[n].lights << 12 | (15u & ~(uint32_t)step[n].lights) << 28;
    say();
}

/* Every millisecond. A button counts when it is down for 30 ms after it was up for 30 ms. */
void SysTick_Handler(void) {
    static int down = 1, same;                /* down: a button that is held at the start doesn't count */
    ms++;
    if ((int)(GPIOA_IDR & 1) == down) same = 0;
    else if (++same == 30) { down = !down; same = 0; presses += (uint32_t)down; }
    DSB();                                    /* finish before we return (ES0182, 2.1.3) */
}

static void h6_start(void) {
    RCC_AHB1ENR |= 1u << 0 | 1u << 1 | 1u << 3;     /* clocks for port A, B and D */
    (void)RCC_AHB1ENR;
    uart_init();
    GPIOD_MODER = (GPIOD_MODER & ~(0xFFu << 24)) | 0x55u << 24;     /* PD12 to PD15: the four lights */
    GPIOB_OSPEEDR = (GPIOB_OSPEEDR & ~(3u << 22 | 3u << 24 | 3u << 26 | 3u << 30))
                  | 1u << 22 | 1u << 24 | 1u << 26 | 1u << 30;      /* the same edges as in the show */
    STK_LOAD = 16000 - 1;
    STK_VAL = 0;
    STK_CTRL = 7;
    put("~H6 wire test, NOT the show. Is the F-RAM in its place? Then switch everything off now, and take it out.\n");
    go(NOTHING);
}

static void turn(void) {
    static uint32_t done, last;
    static char line[80];
    if (presses != done) { done++; go((at + 1) % STEPS); last = ms; }
    if (uart_line(line, sizeof line)) {       /* whatever the laptop asks, the answer is: this is H6 */
        put("{\"r\":\"hello\",\"fw\":\"H6 wire test, NOT the show\",\"cpu\":\"");
        for (int i = 28; i >= 0; i -= 4) uart_put("0123456789ABCDEF"[CPUID >> i & 15]);
        put("\",\"fram\":\"00000000\",\"mv\":0,\"real\":[]}\n");
        say();
    }
    if (ms - last >= 5000) { last = ms; say(); }    /* again and again: the terminal may open late */
    if (at == FOLLOW) GPIOD_BSRR = GPIOB_IDR >> FROM_FRAM & 1 ? 1u << 15 : 1u << 31;
}

int main(void) {
    h6_start();
    for (;;) turn();
}
