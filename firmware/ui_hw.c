/* The lights, the piezo, the blue button, the voltage and the small screen on the real
   board. This file only moves values between the registers and ui.c, rail.c and oled.c,
   which hold the thinking. tests/ui_hw_test.c runs it against a model of the registers.

       PD12 to PD15   the four lights     TIM4, channels 1 to 4
       PC6            the piezo           TIM3, channel 1
       PA0            the blue button     read once per millisecond, high when pressed
       PC1            the F-RAM's supply  ADC1, channel 11
       PB6, PB9       the small screen    I2C1, in i2c1.c

   Sources, all public, from ST:
     addresses  stm32f407xx.h in cmsis-device-f4 v2.6.12
     RM0090     reference manual, rev 23
     DS8626     datasheet of the STM32F405/407, rev 12
     UM1472     the Discovery board, rev 9
     ES0182     errata, rev 19

   Everything runs at 16 MHz, the clock after a reset. The buses aren't divided, so the
   timers and the ADC get 16 MHz too (RM0090, 7.2, page 218). Chapter 7 is the one for the
   STM32F407; chapter 6 looks the same, but belongs to the STM32F42x. */
#include "board.h"
#include "i2c1.h"
#include "oled.h"
#include "rail.h"
#include "ui.h"

#ifndef REG_GET        /* the test puts its model here */
#define REG_GET(a)    (*(volatile uint32_t *)(a))
#define REG_SET(a, v) (*(volatile uint32_t *)(a) = (v))
/* At least this many microseconds: one turn of the loop takes 3 cycles or more. */
static void PAUSE(uint32_t us) { us *= 6; __asm volatile ("1: subs %0, #1\n bne 1b" : "+l" (us) :: "cc"); }
/* Interrupts off, and back to how they were. */
static uint32_t IRQ_OFF(void) { uint32_t was; __asm volatile ("mrs %0, primask\n cpsid i" : "=r" (was) :: "memory"); return was; }
static void IRQ_BACK(uint32_t was) { __asm volatile ("msr primask, %0" :: "r" (was) : "memory"); }
#endif

#define RCC(x)   (0x40023800u + (x))
#define GPIOA(x) (0x40020000u + (x))
#define GPIOC(x) (0x40020800u + (x))
#define GPIOD(x) (0x40020C00u + (x))
#define TIM3(x)  (0x40000400u + (x))
#define TIM4(x)  (0x40000800u + (x))
#define ADC1(x)  (0x40012000u + (x))
enum { AHB1ENR = 0x30, APB1ENR = 0x40, APB2ENR = 0x44 };                                       /* RCC */
enum { MODER = 0x00, PUPDR = 0x0C, IDR = 0x10, AFRL = 0x20, AFRH = 0x24 };                     /* GPIO */
enum { CR1 = 0x00, EGR = 0x14, CCMR1 = 0x18, CCMR2 = 0x1C, CCER = 0x20, PSC = 0x28, ARR = 0x2C, CCR1 = 0x34 };   /* timers */
enum { SR = 0x00, CR2 = 0x08, SMPR1 = 0x0C, SQR3 = 0x34, DR = 0x4C, CCR = 0x304 };             /* ADC */

/* Changes only the bits in mask. The other pins belong to somebody else. */
static void change(uint32_t a, uint32_t mask, uint32_t bits) { REG_SET(a, (REG_GET(a) & ~mask) | bits); }

/* ---- the timers ---- */
/* Both count 1 us steps from 0 to ARR. In PWM mode 1 the pin is high while the counter is below
   CCRx: with 0 never, and with more than ARR always (RM0090, 18.3.9). The new values of ARR and CCRx
   wait for the end of the running period, so a light doesn't flicker and a note doesn't crack. */
enum { PWM1 = 0x68, ENABLE = 0x81 };          /* OCxM = 110 with OCxPE (RM0090, 18.4.7); ARPE and CEN (18.4.1) */
static void timers(void) {
    REG_SET(TIM4(PSC), 16 - 1);               /* 16 MHz / 16 */
    REG_SET(TIM4(ARR), UI_BRIGHT - 1);        /* 1,000 steps are 1 ms: 1 kHz, too fast for the eye */
    REG_SET(TIM4(CCMR1), PWM1 << 8 | PWM1);   /* channels 2 and 1 */
    REG_SET(TIM4(CCMR2), PWM1 << 8 | PWM1);   /* channels 4 and 3 */
    REG_SET(TIM4(CCER), 0x1111);              /* all four outputs on (18.4.9) */
    REG_SET(TIM3(PSC), 16 - 1);
    REG_SET(TIM3(ARR), UI_BRIGHT - 1);        /* silence, but short: after a reset it is 65,535, and the first note would wait 65 ms */
    REG_SET(TIM3(CCMR1), PWM1);
    REG_SET(TIM3(CCER), 1);
    REG_SET(TIM4(EGR), 1);                    /* take over all of it before the start (18.3.9) */
    REG_SET(TIM3(EGR), 1);
    REG_SET(TIM4(CR1), ENABLE);
    REG_SET(TIM3(CR1), ENABLE);
}

/* ---- the voltage ---- */
enum { PIN = 11, VREFINT = 17 };              /* channels of ADC1 (DS8626, table 7; RM0090, 13.3.3) */

static void adc_start(void) {
    /* Longer sampling for VREFINT, 112 cycles of 8 MHz are 14 us, because it needs 10 us (DS8626,
       table 72). Short sampling for the pin, 15 cycles are 1.9 us, so that an open one has no time to drift
       (rail.h). That is long enough for a wire, also with a resistor of 4.7 kOhm in it. */
    REG_SET(ADC1(SMPR1), 5u << 21 | 1u << 3); /* SMP17 and SMP11 (RM0090, 13.13.4) */
    REG_SET(ADC1(CCR), 1u << 23);             /* VREFINT on; the ADC gets 16 MHz / 2 (RM0090, 13.13.16) */
    REG_SET(ADC1(CR2), 1);                    /* ADON */
    PAUSE(12);                                /* the ADC is ready after 3 us, VREFINT after 10 us (DS8626, tables 67 and 72) */
}

/* One reading, or -1 when no answer comes. A conversion of VREFINT takes 124 cycles of 8 MHz, that is
   15.5 us. One look at SR takes 8 to 14 cycles, so 50 looks are 25 to 44 us: long enough for a real ADC. For
   one that never answers, this and one SysTick interrupt (31 us) are still shorter than a byte of the UART, 87 us. */
static int convert(uint32_t channel) {
    REG_SET(ADC1(SQR3), channel);             /* a sequence of one; SQR1 is 0 */
    REG_SET(ADC1(SR), 0);
    REG_SET(ADC1(CR2), 1u << 30 | 1);         /* SWSTART */
    for (int i = 0; i < 50; i++) if (REG_GET(ADC1(SR)) & 2) return (int)(REG_GET(ADC1(DR)) & 4095);   /* EOC */
    return -1;
}

/* In analog mode the pull-down is off (RM0090, 8.3.12). So: input mode, wait until the pull-down has emptied
   the pin, then analog mode and read at once. No interrupt may come between these two, an open pin would
   drift. That takes about 6 us.
   Then back to input mode, because in analog mode the pin isn't 5 V tolerant (8.3.12). That makes a mixed-up
   wire less dangerous, not harmless: with a typed voltage we measure ten times a second. A resistor in the wire helps more. */
static int convert_pin(void) {
    PAUSE(25);                                /* 50 kOhm and 100 pF are 5 us. More than that is reserve, and it spreads
                                                 the 16 readings over half a millisecond, so that a swing shows */
    uint32_t was = IRQ_OFF();
    change(GPIOC(MODER), 3u << 2, 3u << 2);
    int r = convert(PIN);
    change(GPIOC(MODER), 3u << 2, 0);
    IRQ_BACK(was);
    return r;
}

/* One whole measurement, with this pull resistor before each reading. Returns 0 if the ADC doesn't answer.
   *mv is 0 if the readings are no steady voltage.
   Half of VREFINT comes before the pin and half after it. So when VDDA moves in this millisecond, both see
   the same mean of it. */
enum { UP = 1, DOWN = 2 };
static int measure(uint32_t pull, uint32_t *mv) {
    enum { HALF = RAIL_SAMPLES / 2 };
    uint16_t pin[RAIL_SAMPLES], ref[RAIL_SAMPLES];
    *mv = 0;
    change(GPIOC(PUPDR), 3u << 2, pull << 2);
    for (int i = -HALF; i < RAIL_SAMPLES + HALF; i++) {
        int is_pin = i >= 0 && i < RAIL_SAMPLES, r = is_pin ? convert_pin() : convert(VREFINT);
        if (r < 0) return 0;
        *(is_pin ? &pin[i] : &ref[i < 0 ? i + HALF : i - HALF]) = (uint16_t)r;
    }
    uint32_t p = rail_sum(pin), v = rail_sum(ref);
    /* ST's calibration value is the upper half of this word: 0x1FFF7A2A (DS8626, table 73). We read
       it last, because an emulator may not have this address. */
    if (p && v) *mv = rail_from_adc(p, v, REG_GET(0x1FFF7A28u) >> 16);
    return 1;
}

/* For main.c's side, at any time, but never from an interrupt: the ADC has no lock. Before ui_board_start()
   the answer is 0.

   fram.c asks around every access. After one 0 or one wrong voltage it lets go of the F-RAM and asks
   again. A single spike on the wire makes a measurement useless (rail_sum), so we try up to three
   times. A clean but wrong voltage gets no second chance here: it is the truth.

   A good voltage gets a second measurement, with the pull-up in place of the pull-down: rail.h says why. Only
   a good one, because the pull-up must not feed a supply that is off.

   How long? By counting the machine code at 16 MHz: one reading of the pin takes 570 to 920 cycles, most of them
   for the pull resistor, and one of VREFINT 290 to 320. With 16 of each, the arithmetic and the SysTick
   interrupt, that is 0.9 to 1.4 ms for a wrong voltage, and 1.8 to 2.8 ms for a good one. Without a steady voltage
   it's about 4 ms, and with a bad contact up to 9 ms. If the ADC never answers, less than 0.1 ms.

   With a typed voltage, fram_idle() does this every 100 ms, also in the middle of a long answer. A card needs 0.2 s to the
   laptop, so there are two at most in it, and each one makes it 2 to 3 ms longer, or up to 9 with a bad contact.
   No byte from the laptop gets lost: the interrupts are off for about 6 us at a time, and the ring in uart.c is full only
   after 22 ms. A line of up to 254 letters fits into it, however long we are away, and the laptop sends the next line only
   after our answer. */
static uint32_t last_mv, max_mv;
static int ready;
uint32_t rail_mv(void) {
    if (!ready) return 0;
    uint32_t down = 0, up = 0;
    last_mv = 0;
    for (int tries = 3; tries && !last_mv && measure(DOWN, &down); tries--) {
        if (rail_ok(down) && !measure(UP, &up)) break;
        last_mv = rail_ok(down) ? rail_both(down, up) : down;
    }
    change(GPIOC(PUPDR), 3u << 2, 0);         /* the resistors are on only while we measure */
    if (last_mv > max_mv) max_mv = last_mv;
    return last_mv;
}
uint32_t rail_last(void) { return last_mv; }
/* With a typed voltage, fram_idle() measures between two questions of the laptop. Without this, a voltage that is too high
   for a second would stay our secret. "Since the start" can't get lost with an answer, but only the black button ends it.
   Only results count. A voltage above RAIL_MAX is one after the first measurement already, with the pull-down. If only
   the pull-up shows a high one, the result is 0: that can come from our own resistor, behind a bad contact. */
uint32_t rail_max(void) { return max_mv; }

/* ---- the small screen ---- */
/* Only oled_step() calls this, and only board_idle() calls that: from main.c's loop, never from an interrupt,
   and after board_init() has started the SysTick, which i2c1_send() needs. */
int oled_send(uint8_t address, const uint8_t *bytes, uint32_t n) { return i2c1_send(address, bytes, n); }

static char kept[2][22];                      /* what main.c wants to show, for the time after the self-test */
static void keep(char *to, const char *text) { int i = 0; for (; i < 21 && text[i]; i++) to[i] = text[i]; to[i] = 0; }
void screen(const char *top, const char *big) {
    keep(kept[0], top); keep(kept[1], big);
    if (!ui_test_step()) oled_draw(kept[0], kept[1]);
}

/* What the self-test shows. Main.c's side only: the ADC and the screen have no lock. */
static int shown;
static void show_test(void) {
    static const char *const text[8][2] = { { 0, 0 }, { "LIGHT", "GREEN" }, { "LIGHT", "ORANGE" }, { "LIGHT", "RED" }, { "LIGHT", "BLUE" },
                                            { "NOT MEASURED", "-" }, { "PRESS BLUE", "UP" }, { "PRESS BLUE", "DOWN" } };
    int step = ui_test_step();
    if (step == shown) return;
    shown = step;
    if (step == 0) { oled_draw(kept[0], kept[1]); return; }
    uint32_t mv = step == 5 ? rail_mv() : 0;
    if (step == 5) ui_test_supply(rail_ok(mv) ? 1 : mv ? 2 : 0);
    if (mv) {
        char digits[5] = { (char)('0' + mv / 1000 % 10), (char)('0' + mv / 100 % 10), (char)('0' + mv / 10 % 10), (char)('0' + mv % 10), 0 };
        oled_draw("PIN PC1 mV", digits);
    } else oled_draw(text[step][0], text[step][1]);
}

/* ---- together ---- */
#define PRESSED ((int)(REG_GET(GPIOA(IDR)) & 1))   /* the button pulls PA0 up. The board pulls it down: ST's
                                                       example code for this board uses no resistor in the chip */

/* From board_init(), before the first interrupt. Ports A and D have their clock already. */
void ui_board_start(void) {
    change(RCC(AHB1ENR), 0, 1u << 2);         /* port C (RM0090, 7.3.10) */
    change(RCC(APB1ENR), 0, 1u << 1 | 1u << 2);   /* TIM3 and TIM4 (7.3.13) */
    change(RCC(APB2ENR), 0, 1u << 8);         /* ADC1 (7.3.14) */
    (void)REG_GET(RCC(APB2ENR));              /* they need two cycles to wake up; reading back waits (ES0182, 2.2.13) */

    timers();
    change(GPIOD(AFRH), 0xFFFF0000u, 0x22220000u);   /* PD12 to PD15: alternate function 2 is TIM4 (DS8626, table 9) */
    change(GPIOD(MODER), 0xFF000000u, 0xAA000000u);
    change(GPIOC(AFRL), 15u << 24, 2u << 24);        /* PC6: alternate function 2 is TIM3 */
    change(GPIOC(MODER), 3u << 12, 2u << 12);

    adc_start();                                     /* PC1 stays the input that it is after a reset */
    ready = 1;
    ui_start(0, PRESSED);
}

/* From the SysTick interrupt, every millisecond. */
void ui_board_ms(uint32_t now) {
    struct ui_out out;
    ui_tick(now, PRESSED, &out);
    for (uint32_t i = 0; i < 4; i++) REG_SET(TIM4(CCR1) + 4 * i, out.light[i]);
    if (out.period) REG_SET(TIM3(ARR), out.period - 1u);
    REG_SET(TIM3(CCR1), out.period / 2);      /* as long high as low; 0 is silence */
}

int ui_real(void) { return 1; }
void lights(uint32_t mask) { ui_lights(mask); }
void tone(uint32_t hz) { ui_tone(hz); }
int button(void) { return ui_button(); }
int button_held(void) { return ui_held(); }
void board_test(void) { shown = -1; ui_test(); }   /* -1: show whatever comes next */

/* fram.c looks after the F-RAM's supply here, and it has to, because this function takes the place of the
   one in board_hw.c. Weak: without fram.c in the build it's a null pointer. */
__attribute__((weak)) void fram_idle(void);
void board_idle(void) { if (fram_idle) fram_idle(); show_test(); oled_step(); }
