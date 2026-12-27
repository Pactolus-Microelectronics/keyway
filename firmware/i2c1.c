/* I2C1 as the only controller on its bus. See i2c1.h. PB6 and PB9 also go to the board's audio chip
   (UM1472 rev 9, table 7). We never send to its address.

   Sources, all public, from ST:
     addresses  stm32f407xx.h in cmsis-device-f4
     RM0090     reference manual, rev 23. "p." is its printed page
     DS8626     datasheet, rev 12
     ES0182     errata, rev 19
   What the errata say about I2C, and what it means here:
     2.10.1     a bus error (BERR) can appear without a reason, and the transfer goes on: we ignore it
     2.10.3     after a stop in the wrong place no start may come out: the time limit, then a reset of the unit
     2.10.4     a repeated start can come too early above 88 kHz: we never send one
     2.10.6     the lines may not be pulled above (VDD + 0.3 V) / 0.7, at 3 V that is 4.7 V: a screen with its own
                pull-ups gets 3 V, not 5 V
     2.10.2 and 2.10.5 are about SMBus and target mode: not used here */
#include "i2c1.h"
#ifndef REG                                   /* tests/i2c1_test.c puts a model here */
#define REG(a) (*(volatile uint32_t *)(a))
/* For moving the pins by hand: 12 rounds of 3 to 5 cycles, so more than 2 us at 16 MHz. The screen needs 2.5 us
   for a whole clock and 0.6 us before a STOP (SSD1306, rev 1.1, table 13-6, p. 54). In assembler, so that
   its length doesn't depend on the compiler. */
#define HALF_CLOCK() __asm volatile ("movs r3, #12\n1: subs r3, #1\n bne 1b" ::: "r3", "cc")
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
    /* Cycles at 16 MHz, 1.82 ms. 17 bytes with their address need 1.66 ms, and freeing the bus after an
       error up to 0.15 ms. Both numbers come from counting the machine code, nobody has measured them yet. */
    LIMIT = 29100,
    REST = 80           /* 5 us between a STOP and the next START */
};

/* ---- time: cycles since i2c1_send() began, from the SysTick, which counts down from STK_LOAD ---- */
static uint8_t started;
static uint32_t before, cycles;
static uint32_t elapsed(void) {
    uint32_t now = STK_VAL;
    if (now == before) cycles += 60;                             /* it stands still: count our own loops, so that we never wait for ever */
    else cycles += now < before ? before - now : before + STK_LOAD + 1 - now;
    before = now;
    return cycles;
}

/* ---- the two pins by hand, then a fresh I2C unit. For the first start and after every error ---- */
static void pins(uint32_t mode) {                                /* 1 = by hand, 2 = I2C1 (p. 283) */
    GPIOB_MODER = (GPIOB_MODER & ~(3u << 12 | 3u << 18)) | mode << 12 | mode << 18;
}
static int pins_ours(void) {                                     /* and still open drain, and connected to I2C1? */
    return (GPIOB_MODER & (3u << 12 | 3u << 18)) == (2u << 12 | 2u << 18) && (GPIOB_OTYPER & (SCL | SDA)) == (SCL | SDA)
        && (GPIOB_AFRL & 15u << 24) == 4u << 24 && (GPIOB_AFRH & 15u << 4) == 4u << 4;
}
static void put(uint32_t change) { GPIOB_BSRR = change; HALF_CLOCK(); }      /* PIN = let go, PIN << 16 = pull down (p. 286) */
static int lines_free(void) { return (GPIOB_IDR & (SCL | SDA)) == (SCL | SDA); }

static void restart(void) {
    RCC_AHB1ENR |= 1u << 1;                                      /* clock for port B */
    RCC_APB1ENR |= 1u << 21;                                     /* and for I2C1 (p. 247) */
    (void)RCC_APB1ENR;                                           /* reading back waits until the clock runs (ES0182, 2.2.13) */
    GPIOB_OTYPER |= SCL | SDA;                                   /* open drain (p. 283) */
    GPIOB_PUPDR = (GPIOB_PUPDR & ~(3u << 12 | 3u << 18)) | 1u << 12 | 1u << 18;     /* weak pull-ups: no wire, no noise */
    GPIOB_BSRR = SCL | SDA;
    pins(1);
    put(SCL | SDA);
    /* If we were reset in the middle of a byte, the screen still waits for the rest of it, and may hold the data
       line low. Every round is one clock with a STOP in it: data goes up while the clock is up. It counts only
       if data really went up. After 9 rounds every part has let go once.
       Data may fall right after the clock. If a part takes that for a START, the STOP ends that too. */
    for (int i = 0; i < 9; i++) {
        GPIOB_BSRR = SCL << 16;
        put(SDA << 16); put(SCL); put(SDA);
        if (GPIOB_IDR & SDA) break;
    }
    GPIOB_AFRL = (GPIOB_AFRL & ~(15u << 24)) | 4u << 24;         /* 4 = I2C1 (DS8626, table 9, page 65) */
    GPIOB_AFRH = (GPIOB_AFRH & ~(15u << 4)) | 4u << 4;
    /* The pins go back while the unit is in reset. Before it, the old transfer could still hold the clock low
       (p. 844), and at its end both lines must be high, or the unit stays "busy" (p. 855, 864). */
    RCC_APB1RSTR |= 1u << 21;                                    /* p. 239 */
    pins(2);
    put(SCL | SDA);
    RCC_APB1RSTR &= ~(1u << 21);
    I2C1_CR2 = 16;                                               /* its clock is 16 MHz (p. 858) */
    I2C1_OAR1 = 1u << 14;                                        /* "should always be kept at 1" (p. 859) */
    I2C1_CCR = 80;                                               /* 80 cycles high, 80 low: 100 kHz (p. 865) */
    I2C1_TRISE = 17;                                             /* 1000 ns are 16 cycles, plus 1 (p. 866) */
    I2C1_CR1 = PE;                                               /* on, but only after CCR and TRISE */
}

/* ---- one transfer, in the order of figure 243, p. 844 ---- */
static int wait_for(uint32_t flag) {
    do {
        uint32_t s = I2C1_SR1;
        if (s & (AF | ARLO)) return -1;                          /* not acknowledged, or somebody else pulls the data line */
        if (s & flag) return 0;
    } while (elapsed() < LIMIT);
    return -1;
}
static int transfer(uint8_t address, const uint8_t *bytes, uint32_t n) {
    I2C1_CR1 = PE | START;
    if (wait_for(SB)) return -1;
    I2C1_DR = (uint32_t)address << 1;                            /* the last bit 0 = we write */
    if (wait_for(ADDR)) return -1;
    (void)I2C1_SR2;                                              /* reading SR1, then SR2 clears ADDR (p. 863) */
    for (uint32_t i = 0; i < n; i++) {
        if (wait_for(TXE)) return -1;
        I2C1_DR = bytes[i];
    }
    if (n && wait_for(BTF)) return -1;                               /* all bytes are out, and the last one was acknowledged (p. 863) */
    I2C1_CR1 = PE | STOP;
    while (I2C1_CR1 & STOP) if (elapsed() >= LIMIT) return -1;   /* the unit clears it when the STOP is out (p. 856) */
    for (uint32_t end = elapsed() + REST; elapsed() < end; ) { }  /* also before the next call */
    return 0;
}

int i2c1_send(uint8_t address, const uint8_t *bytes, uint32_t n) {
    before = STK_VAL;
    cycles = 0;
    if (!started || !pins_ours() || I2C1_SR2 & BUSY || !lines_free()) {      /* link.c moves the same pins by hand */
        restart();
        started = 1;
        if (!lines_free()) return -1;                            /* still low: don't wait for it now */
    }
    if (!transfer(address, bytes, n)) return 0;
    restart();
    return -1;
}
