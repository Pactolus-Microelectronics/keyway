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
.thumb_func
Stop: b Stop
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
3: b 3b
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
