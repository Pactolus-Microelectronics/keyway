/* USART2 at 115200 8N1. Every incoming byte raises an interrupt that puts it
   in a ring buffer, so main.c never misses one. */
#include "board.h"
#define REG(a) (*(volatile uint32_t *)(a))
#define RCC_AHB1ENR REG(0x40023830)
#define RCC_APB1ENR REG(0x40023840)
#define GPIOA_MODER REG(0x40020000)
#define GPIOA_AFRL  REG(0x40020020)
#define USART2_SR   REG(0x40004400)
#define USART2_DR   REG(0x40004404)
#define USART2_BRR  REG(0x40004408)
#define USART2_CR1  REG(0x4000440C)
#define NVIC_ISER1  REG(0xE000E104)

static volatile uint8_t ring[256];
static volatile uint8_t head, tail;
volatile uint32_t uart_interrupts;

void uart_init(void) {
    RCC_AHB1ENR |= 1u << 0;                               /* clock for port A */
    RCC_APB1ENR |= 1u << 17;                              /* clock for USART2 */
    GPIOA_MODER = (GPIOA_MODER & ~0xF0u) | 0xA0u;         /* PA2, PA3: alternate function */
    GPIOA_AFRL = (GPIOA_AFRL & ~0xFF00u) | 0x7700u;       /* function 7 is USART2 */
    USART2_BRR = 139;                                     /* 16 MHz / 115200 */
    USART2_CR1 = 1u << 13 | 1u << 5 | 1u << 3 | 1u << 2;  /* on, receive interrupt, TX, RX */
    NVIC_ISER1 = 1u << (38 - 32);                         /* USART2 is interrupt 38 */
}
void USART2_IRQHandler(void) {
    uart_interrupts++;
    uint32_t sr = USART2_SR;
    uint8_t c = (uint8_t)USART2_DR;                       /* always read it: that also clears an overrun, which would call us forever */
    if (sr & 1u << 5) ring[head++] = c;
}
void uart_put(char c) {
    while (!(USART2_SR & 1u << 7)) { }
    USART2_DR = (uint8_t)c;
}
int uart_line(char *to, int cap) {
    static int n;
    while (tail != head) {
        char c = (char)ring[tail++];
        if (c == '\r' || c == 0) continue;                   /* 0: the wire was low for a moment, for example at power-up */
        if (c == '\n') { to[n < cap ? n : cap - 1] = 0; n = 0; return 1; }
        if (n < cap - 1) to[n++] = c;
    }
    return 0;
}
