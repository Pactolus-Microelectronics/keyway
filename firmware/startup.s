.syntax unified
.cpu cortex-m4
.fpu fpv4-sp-d16
.thumb
.section .isr,"a"
/* The first two entries, 14 system handlers and 82 interrupts of the STM32F407.
   A driver only has to define the function with the right name. */
.word _estack
.word Reset_Handler
.rept 13
.word Stop
.endr
.word SysTick_Handler
.rept 6
.word Stop
.endr
.word EXTI0_IRQHandler
.rept 24
.word Stop
.endr
.word I2C1_EV_IRQHandler
.word I2C1_ER_IRQHandler
.rept 5
.word Stop
.endr
.word USART2_IRQHandler
.rept 33
.word Stop
.endr
.word I2C3_EV_IRQHandler
.word I2C3_ER_IRQHandler
.rept 8
.word Stop
.endr
.weak SysTick_Handler
.thumb_set SysTick_Handler, Stop
.weak EXTI0_IRQHandler
.thumb_set EXTI0_IRQHandler, Stop
.weak I2C1_EV_IRQHandler
.thumb_set I2C1_EV_IRQHandler, Stop
.weak I2C1_ER_IRQHandler
.thumb_set I2C1_ER_IRQHandler, Stop
.weak USART2_IRQHandler
.thumb_set USART2_IRQHandler, Stop
.weak I2C3_EV_IRQHandler
.thumb_set I2C3_EV_IRQHandler, Stop
.weak I2C3_ER_IRQHandler
.thumb_set I2C3_ER_IRQHandler, Stop
.text
/* EVERY FAULT ENDS HERE, and so do a panic of the Rust core and an interrupt without a handler.
   From now on nobody measures the F-RAM's supply. So its level shifter goes off (OE is PB11), as in
   fram_pins(0) of board_hw.c. That needs the wire from PB11 to OE. With OE at the shifter's VA, the shifter stays on
   with the 1.8 V, and PB12 to PB15 stay as they are: nobody lets go of them here.
   The timer would go on without us, with four steady lights that look healthy. So we
   take its pins away. Then only the red light, PD14, blinks fast, and no other state looks like that.
   No stack and no variable here, because they can be what broke. A fault can also come before the ports
   have their clocks, so they get them first. If PB11 isn't an output yet, the shifter was never on. */
.thumb_func
.global Stop
Stop:
 cpsid i
 ldr r0,=0x40023830     /* RCC_AHB1ENR */
 ldr r1,[r0]
 orr r1,r1,#0xA         /* the clocks of port B and D */
 str r1,[r0]
 ldr r1,[r0]            /* they need two cycles to wake up; reading back waits (ES0182 rev 19, 2.2.13) */
 ldr r0,=0x40020418     /* GPIOB_BSRR */
 mov r1,#(1<<27)        /* PB11 low */
 str r1,[r0]
 ldr r0,=0x40020C00     /* GPIOD_MODER, and BSRR 0x18 further on */
 ldr r1,=0xB0004000     /* PD12, 13 and 15 low, PD14 high */
 str r1,[r0,#0x18]
 ldr r1,[r0]
 bic r1,r1,#(0xFF<<24)
 orr r1,r1,#(0x55<<24)  /* ordinary outputs, no longer TIM4 */
 str r1,[r0]
 mov r1,#(1<<14)
6: str r1,[r0,#0x18]
 eor r1,r1,#0x40004000  /* the next time the other half: on is bit 14, off is bit 30 */
 mov r2,#(1<<19)        /* about 0.1 s at 16 MHz, 3 cycles for each turn */
7: subs r2,#1
 bne 7b
 b 6b
.thumb_func
.global Reset_Handler
Reset_Handler:
 ldr r0,=0xE000ED88
 ldr r1,[r0]
 orr r1,r1,#(0xF<<20)
 str r1,[r0]
 dsb
 isb
 ldr r0,=_sdata
 ldr r1,=_edata
 ldr r2,=_ldata
4: cmp r0,r1
 bhs 5f
 ldr r3,[r2],#4
 str r3,[r0],#4
 b 4b
5:
 ldr r0,=_sbss
 ldr r1,=_ebss
 movs r2,#0
1: cmp r0,r1
 bhs 2f
 str r2,[r0],#4
 b 1b
2: bl main
 b Stop
.thumb_func
.global memcpy
memcpy: mov r3,r0
1: subs r2,#1
 blo 2f
 ldrb r12,[r1],#1
 strb r12,[r3],#1
 b 1b
2: bx lr
.thumb_func
.global memset
memset: mov r3,r0
1: subs r2,#1
 blo 2f
 strb r1,[r3],#1
 b 1b
2: bx lr
