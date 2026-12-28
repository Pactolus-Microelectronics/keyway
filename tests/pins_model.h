/* Port B, SPI2 and the level shifter, in place of the registers. A test puts this file in front of
   ../firmware/board_hw.c, so the real driver runs on a laptop, and every single write is judged:

     - the shifter (OE, PB11) goes on last and off first, and never without a good supply
     - select (PB12) is high whenever the shifter goes on or off
     - OE can also sit at the shifter's own supply (VA). Then the shifter is always on, and PB11 switches
       nothing. So PB12 is never a low output outside of a command, and PB13 and PB15 are never
       driven before PB12 is an output
     - the shifter gets 1 us for each change: a TXB0108 needs that to go on, and a TXS0108E
       410 ns to go off (TI SCES643L, page 10; SCES642L, page 10)
     - the outputs have the speed that the shifter needs, before they become outputs
     - nobody drives PB14, and nobody changes a pin that belongs to somebody else
     - nobody touches a register that isn't in this file

   The test says what is behind the shifter: the four functions wire_...() below. */
#include <stdint.h>
#include <stdio.h>

static int wire_supply_ok(void);         /* is the supply right at this moment? */
static int wire_allowed(void);           /* was the last measurement of it good? */
static void wire_select(int on);         /* the F-RAM's select line: 1 is low */
static uint8_t wire_byte(uint8_t out);

static struct {
    uint32_t ahb, apb1, moder, odr, ospeedr, pupdr, afrh, cr1, sr, dr, bsrr, other;   /* registers */
    uint32_t a_pupdr, d_moder, d_bsrr, stk_ctrl, stk_load, stk_val;
    uint32_t last;                       /* the address of the last access: a write shows only at the next one */
    int busy, arrived, oe, low, waited; uint8_t in;
    int taken;                           /* does the STM32 drive one of the four pins? */
    int broken, raised;                  /* broken rules; how often the shifter went on */
    const char *why; int line;           /* the first broken rule */
} port;
#define RULE(x) do { if (!(x) && !port.broken++) { port.why = #x; port.line = __LINE__; } } while (0)

/* The values after a reset: RM0090 rev 23, section 8.4. PB3 and PB4 belong to the programmer. */
static void port_reset(void) {
    port.ahb = 0x00100000; port.apb1 = 0; port.moder = 0x280; port.odr = 0; port.ospeedr = 0xC0; port.pupdr = 0x100;
    port.a_pupdr = 0x64000000; port.d_moder = 0; port.stk_ctrl = port.stk_load = 0;                     /* PA13 to PA15 are the programmer's */
    port.afrh = 0; port.cr1 = 0; port.bsrr = 0; port.last = 0; port.busy = port.arrived = 0;
    if (port.low) wire_select(0);        /* one wiring: OE at PB11, and a resistor pulls select up. Without them nothing holds it now */
    port.oe = port.low = 0; port.waited = 1;
}
static uint32_t mode(int pin) { return port.moder >> 2 * pin & 3; }      /* 0 input, 1 output, 2 SPI */
static int fast(int pin) { return port.ospeedr >> 2 * pin & 3; }         /* 0 is too slow: 100 ns for 2.4 V */
#define FRESH 0xABCD0000u                /* what a read of DR shows above the byte. A write changes it */

/* Takes the last write over, then looks at the pins. */
static void settle(void) {
    uint32_t a = port.last;
    int oe, low;
    port.last = 0;
    if (a >= 0x40020400 && a < 0x40020800) RULE(port.ahb & 1u << 1);     /* port B has its clock */
    if (a >= 0x40003800 && a < 0x40003C00) RULE(port.apb1 & 1u << 14);   /* SPI2 has its clock */
    if (a >= 0x40020000 && a < 0x40020400) RULE(port.ahb & 1u);          /* port A */
    if (a >= 0x40020C00 && a < 0x40021000) RULE(port.ahb & 1u << 3);     /* port D */
    if (a == 0x40020418) port.odr = (port.odr & ~(port.bsrr >> 16)) | (port.bsrr & 0xFFFF);
    if (a == 0x4000380C) {
        if (port.dr == (FRESH | port.in)) port.arrived = 0;              /* it was a read */
        else {
            RULE(port.oe && port.low && wire_allowed());
            port.in = wire_byte((uint8_t)port.dr);
            port.arrived = 1; port.busy = 3;
        }
    }
    oe = mode(11) == 1 && port.odr >> 11 & 1;
    low = mode(12) == 1 && !(port.odr >> 12 & 1);
    RULE(mode(11) <= 1 && mode(12) <= 1);
    RULE(mode(14) == 0 || mode(14) == 2);                                /* never an output */
    RULE((port.moder & 0x3FFFFF) == 0x280 && !(port.odr & 0x07FF) && !(port.afrh & 0xFFFF));   /* the neighbours */
    RULE((port.ospeedr & 0x3FFFFF) == 0xC0 && port.pupdr == 0x100);
    RULE((mode(11) != 1 || fast(11) == 1) && (mode(12) != 1 || fast(12) == 1));
    RULE((mode(13) != 2 || fast(13) == 1) && (mode(15) != 2 || fast(15) == 1));
    RULE(!low || (oe && port.oe));                                       /* a command: the shifter was on before it */
    RULE((!mode(13) && !mode(15)) || mode(12) == 1);                     /* no clock and no data without select */
    if (port.moder >> 24 && !port.taken) RULE(wire_allowed());
    port.taken = port.moder >> 24 != 0;
    if (oe) {
        RULE(mode(12) == 1 && port.moder >> 26 == 0x2A);                 /* all four pins are there */
        RULE((port.afrh & 0xFFFF0000u) == 0x55500000u);                  /* and belong to SPI2 (AF5) */
        RULE((port.cr1 & 0xFFFF) == 0x35C);                              /* 1 MHz, mode 0, master, on */
    } else if (!port.oe && !port.waited) RULE(port.moder >> 26 == 0x2A && mode(12) == 1);   /* it isn't off yet: hold the pins */
    if (oe && !port.oe) { RULE(!low && wire_supply_ok() && wire_allowed()); port.raised++; port.waited = 0; }
    if (!oe && port.oe) { RULE(!port.low && !port.busy); port.waited = 0; }
    if (oe && low != port.low) {
        RULE(port.waited && !port.busy);                                 /* it is really on, and the last bit has left */
        wire_select(low);
    }
    port.oe = oe;
    port.low = low && oe;
}
static volatile uint32_t *reg(uint32_t a) {
    settle();
    port.last = a;
    switch (a) {
    case 0x40023830: return &port.ahb;
    case 0x40023840: return &port.apb1;
    case 0x40020400: return &port.moder;
    case 0x40020408: return &port.ospeedr;
    case 0x4002040C: return &port.pupdr;
    case 0x40020418: port.bsrr = 0; return &port.bsrr;
    case 0x40020424: return &port.afrh;
    case 0x40003800: return &port.cr1;
    case 0x40003808: port.sr = 2u | (uint32_t)port.arrived | (port.busy ? 0x80u : 0); if (port.busy) port.busy--; return &port.sr;
    case 0x4000380C: port.dr = FRESH | port.in; return &port.dr;
    case 0x4002000C: return &port.a_pupdr;
    case 0x40020C00: return &port.d_moder;
    case 0x40020C18: return &port.d_bsrr;
    case 0xE000E010: return &port.stk_ctrl;
    case 0xE000E014: return &port.stk_load;
    case 0xE000E018: return &port.stk_val;
    }
    RULE(!"a register that nobody here needs");
    port.other = 0;
    return &port.other;
}
static void port_pause(uint32_t us) { settle(); if (us >= 1) port.waited = 1; }
#define REG(a) (*reg(a))
#define PAUSE(us) port_pause(us)
#define DSB() ((void)0)
