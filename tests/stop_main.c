/* For tests/test_stop.py. In place of main.c: everything is on, and then the program breaks.
   BREAK says how. Afterwards nobody measures the F-RAM's supply any more. */
#include "board.h"
#include "fram.h"
#define REG(a) (*(volatile uint32_t *)(a))
void rust_panic(void);                       /* where every panic of the Rust core ends; test_stop.py finds its real name */

static void pause(uint32_t ms) { for (uint32_t t = millis(); millis() - t < ms; ) { } }
int main(void) {
#if BREAK == 8
    __asm volatile ("udf #0");               /* before any port has its clock */
#endif
    board_init();
    uart_init();
    lights(15);                              /* a healthy card, */
    if (rail_mv() != 1800) for (;;) { }      /* the board has measured once: stop_ui_hw.c. If not, nothing below happens, and the test fails */
    fram_pins(1);                            /* and the level shifter is on */
    pause(20);
#if BREAK == 1
    __asm volatile ("udf #0");               /* not an instruction */
#elif BREAK == 2
    (void)REG(0xC0000000);                   /* nobody lives at this address */
#elif BREAK == 3
    __asm volatile ("bx %0" :: "r" (0x08000100));   /* an even address means ARM code, which this processor can't run */
#elif BREAK == 4
    __asm volatile ("msr msp, %0\n push {r0}" :: "r" (0x100));   /* the stack is gone, so nothing can be stored for a handler */
#elif BREAK == 5
    REG(0xE000E100) = 1;                     /* an interrupt that has no handler: number 0 */
    REG(0xE000E200) = 1;
#elif BREAK == 6
    rust_panic();
#elif BREAK == 7
    return 0;                                /* main() must not return */
#endif
    for (;;) { }                             /* 0: nothing breaks */
}
