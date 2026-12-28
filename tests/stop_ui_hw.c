/* For tests/test_stop.py: firmware/ui_hw.c with an ADC that answers. QEMU's own one never says that it is ready, so rail_mv()
   would give up before it touches PC1. Here it shows 1,800 mV at PC1 and a VDDA of 3 V. Every other access goes to QEMU. */
#include <stdint.h>
static uint32_t REG_GET(uint32_t a) {
    if (a == 0x40012000u) return 2;                                                       /* SR: EOC */
    if (a == 0x4001204Cu) return *(volatile uint32_t *)0x40012034u == 17 ? 1652 : 2457;   /* DR. SQR3 says of which channel */
    if (a == 0x1FFF7A28u) return 1502u << 16;                                             /* ST's calibration of VREFINT. QEMU has nothing at this address */
    return *(volatile uint32_t *)a;
}
#define REG_GET REG_GET
/* The rest is the same as in ui_hw.c. */
#define REG_SET(a, v) (*(volatile uint32_t *)(a) = (v))
static void PAUSE(uint32_t us) { us *= 6; __asm volatile ("1: subs %0, #1\n bne 1b" : "+l" (us) :: "cc"); }
static uint32_t IRQ_OFF(void) { uint32_t was; __asm volatile ("mrs %0, primask\n cpsid i" : "=r" (was) :: "memory"); return was; }
static void IRQ_BACK(uint32_t was) { __asm volatile ("msr primask, %0" :: "r" (was) : "memory"); }
#include "../firmware/ui_hw.c"
