/* I2C1 as the only controller on its bus. See i2c1.h.

   Sources, all public, from ST:
     addresses  stm32f407xx.h in cmsis-device-f4
     RM0090     reference manual, rev 23. "p." is its printed page
     DS8626     datasheet, rev 12
     ES0182     errata, rev 19
   What the errata say about I2C, and what it means here:
     2.10.1     a bus error (BERR) can appear without a reason, and the transfer goes on: we ignore it
     2.10.3     after a stop in the wrong place no start may come out: the time limit, then a reset of the unit
     2.10.4     a repeated start can come too early above 88 kHz: we never send one
     2.10.2, 2.10.5 and 2.10.6 are about SMBus, target mode and a bus voltage above 5.14 V: not used here */
#include "i2c1.h"
#ifndef REG                                   /* tests/i2c1_test.c puts a model here */
#define REG(a) (*(volatile uint32_t *)(a))
#endif
#define RCC_AHB1ENR  REG(0x40023830)
#define RCC_APB1ENR  REG(0x40023840)
#define RCC_APB1RSTR REG(0x40023820)
#define GPIOB_MODER  REG(0x40020400)
#define GPIOB_OTYPER REG(0x40020404)
#define GPIOB_PUPDR  REG(0x4002040C)
#define GPIOB_IDR    REG(0x40020410)
#define GPIOB_BSRR   REG(0x40020418)
#define GPIOB_AFRL   REG(0x40020420)
#define GPIOB_AFRH   REG(0x40020424)
#define I2C1_CR1     REG(0x40005400)
#define I2C1_CR2     REG(0x40005404)
#define I2C1_OAR1    REG(0x40005408)
#define I2C1_DR      REG(0x40005410)
#define I2C1_SR1     REG(0x40005414)
#define I2C1_SR2     REG(0x40005418)
#define I2C1_CCR     REG(0x4000541C)
#define I2C1_TRISE   REG(0x40005420)
#define STK_LOAD     REG(0xE000E014)
#define STK_VAL      REG(0xE000E018)

enum {
    SCL = 1 << 6, SDA = 1 << 9,                                  /* PB6 and PB9 */
    PE = 1 << 0, START = 1 << 8, STOP = 1 << 9,                  /* CR1, p. 855 to 857 */
    SB = 1 << 0, ADDR = 1 << 1, BTF = 1 << 2, TXE = 1 << 7, ARLO = 1 << 9, AF = 1 << 10,    /* SR1, p. 860 to 863 */
    BUSY = 1 << 1,                                               /* SR2, p. 864 */
    /* Cycles at 16 MHz. A restart takes up to 0.12 ms, 17 bytes with their address 1.7 ms. So a restart, a
       transfer and one more restart fit in 2 ms, if the transfer has to be over 1.84 ms after the beginning. */
    LIMIT = 29440,
    HALF = 40,          /* 2.5 us: half a clock when we move the pins by hand, 200 kHz */
    REST = 80           /* 5 us between a STOP and the next START */
};

/* ---- time: cycles since i2c1_send() began, from the SysTick, which counts down from STK_LOAD ---- */
static uint32_t before, cycles;
static uint32_t elapsed(void) {
    uint32_t now = STK_VAL;
    if (now == before) cycles += 30;                             /* it stands still: count our own loop, so that we never wait for ever */
    else cycles += now < before ? before - now : before + STK_LOAD + 1 - now;
    before = now;
    return cycles;
}
static void pause(uint32_t n) { uint32_t end = elapsed() + n; while (elapsed() < end) { } }

/* ---- the two pins by hand, then a fresh I2C unit. For the first start and after every error ---- */
static void pins(uint32_t mode) {                                /* 1 = by hand, 2 = I2C1 (p. 283) */
    GPIOB_MODER = (GPIOB_MODER & ~(3u << 12 | 3u << 18)) | mode << 12 | mode << 18;
}
static void put(uint32_t change) { GPIOB_BSRR = change; pause(HALF); }      /* PIN = let go, PIN << 16 = pull down (p. 286) */
static int lines_free(void) { return (GPIOB_IDR & (SCL | SDA)) == (SCL | SDA); }

static void restart(void) {
    RCC_AHB1ENR |= 1u << 1;                                      /* clock for port B */
    RCC_APB1ENR |= 1u << 21;                                     /* and for I2C1 (p. 247) */
    (void)RCC_APB1ENR;                                           /* reading back waits until the clock runs (ES0182, 2.2.13) */
    GPIOB_OTYPER |= SCL | SDA;                                   /* open drain (p. 283) */
    GPIOB_PUPDR = (GPIOB_PUPDR & ~(3u << 12 | 3u << 18)) | 1u << 12 | 1u << 18;     /* weak pull-ups: no wire, no noise */
    GPIOB_BSRR = SCL | SDA;
    pins(1);
    pause(HALF);
    /* A part that was sending holds the data line low until it gets the rest of its clocks: 9 are enough. */
    for (int i = 0; i < 9 && !(GPIOB_IDR & SDA); i++) { put(SCL << 16); put(SCL); }
    put(SCL << 16); put(SDA << 16); put(SCL); put(SDA);          /* STOP: data goes up while the clock is up */

    GPIOB_AFRL = (GPIOB_AFRL & ~(15u << 24)) | 4u << 24;         /* 4 = I2C1 (DS8626, table 9, page 65) */
    GPIOB_AFRH = (GPIOB_AFRH & ~(15u << 4)) | 4u << 4;
    pins(2);                                                     /* before the reset: the unit must see both lines high, or it stays "busy" */
    RCC_APB1RSTR |= 1u << 21;                                    /* reset I2C1 (p. 239) */
    RCC_APB1RSTR &= ~(1u << 21);
    I2C1_CR2 = 16;                                               /* its clock is 16 MHz (p. 858) */
    I2C1_OAR1 = 1u << 14;                                        /* "should always be kept at 1" (p. 859) */
    I2C1_CCR = 80;                                               /* 80 cycles high, 80 low: 100 kHz (p. 865) */
    I2C1_TRISE = 17;                                             /* 1000 ns are 16 cycles, plus 1 (p. 866) */
    I2C1_CR1 = PE;                                               /* on, but only after CCR and TRISE */
    pause(REST);
}

/* ---- one transfer, in the order of figure 243, p. 844 ---- */
static int wait(uint32_t flag) {
    do {
        uint32_t s = I2C1_SR1;
        if (s & (AF | ARLO)) return -1;                          /* not acknowledged, or somebody else pulls the data line */
        if (s & flag) return 0;
    } while (elapsed() < LIMIT);
    return -1;
}
static int transfer(uint8_t address, const uint8_t *bytes, uint32_t n) {
    I2C1_CR1 = PE | START;
    if (wait(SB)) return -1;
    I2C1_DR = (uint32_t)address << 1;                            /* the last bit 0 = we write */
    if (wait(ADDR)) return -1;
    (void)I2C1_SR2;                                              /* reading SR1, then SR2 clears ADDR (p. 863) */
    for (uint32_t i = 0; i < n; i++) {
        if (wait(TXE)) return -1;
        I2C1_DR = bytes[i];
    }
    if (n && wait(BTF)) return -1;                               /* all bytes are out, and the last one was acknowledged (p. 863) */
    I2C1_CR1 = PE | STOP;
    while (I2C1_CR1 & STOP) if (elapsed() >= LIMIT) return -1;   /* the unit clears it when the STOP is out (p. 856) */
    pause(REST);                                                 /* also before the next call */
    return 0;
}

int i2c1_send(uint8_t address, const uint8_t *bytes, uint32_t n) {
    static uint8_t started;
    before = STK_VAL;
    cycles = 0;
    if (!started || I2C1_SR2 & BUSY || !lines_free()) {
        restart();
        started = 1;
        if (!lines_free()) return -1;                            /* still low: don't wait for it now */
    }
    if (!transfer(address, bytes, n)) return 0;
    restart();
    return -1;
}
