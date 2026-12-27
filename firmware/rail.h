/* The F-RAM's supply in millivolts, from two readings of the ADC. No register
   here; tests/rail_test.c runs it on a laptop.

   The ADC measures against VDDA, and nobody knows VDDA well: on this board it is
   about 3 V. So we also measure VREFINT, a source of about 1.21 V inside the chip.
   ST measured it in the factory at VDDA = 3.3 V and left the result in the chip:
       VDDA = 3300 mV * calibration / reading of VREFINT
       rail = VDDA * reading of the pin / 4095

   Sources: STM32F405xx/407xx datasheet DS8626 Rev 12, table 73 (the calibration
   value VREFIN_CAL: address 0x1FFF7A2A, 30 C, VDDA 3.3 V), table 72 (VREFINT is
   1.18 to 1.24 V, 50 ppm per C at most, read it for 10 us or longer) and table 68
   (ADC error of 5 steps at most, at 30 MHz). The datasheet gives no tolerance for
   those 3.3 V. ST's header stm32f4xx_ll_adc.h (STM32CubeF4 1.28.3) does: 10 mV
   and 5 C.

   How wrong can it be? If every one of these errors is at its limit and all
   point the same way: 26 mV around 1,800 mV. That is for 5 to 55 C and a VDDA of 2.9 to
   3.1 V (the board's supply is called "3 V" in UM1472 Rev 9, section 7.4, without
   a tolerance). tests/rail_test.c tries all the corners. We count with 30 mV:
   - It's good enough to keep the F-RAM away from its absolute maximum of 2.4 V
     (CY15V116QSN, Infineon 002-36628 Rev. **, page 95). That is 510 mV above our
     limit, 17 times the error.
   - It can't decide the last 30 mV at each end of the window. A result from 1,740
     to 1,860 mV is surely inside. Closer to the ends only a multimeter knows.
   - It can't protect by itself. The F-RAM has the voltage before we measure it, we
     can't switch it off, and we don't see short peaks. The multimeter comes first.
   - Not in these 26 mV, because the datasheet has no number for it: VREFINT may
     change a little with the supply. */
#ifndef RAIL_H
#define RAIL_H
#include <stdint.h>

enum {
    RAIL_MIN = 1710, RAIL_MAX = 1890,   /* mV. The F-RAM works between these */
    RAIL_SAMPLES = 16                   /* readings that are added up, against noise */
};

/* One measurement is 2 x 16 readings of about 12 us, so less than 1 ms: main.c
   may ask at any time.
   pin, vrefint: the sum of RAIL_SAMPLES readings of 12 bits each. calibration:
   the 16 bits at 0x1FFF7A2A. Returns mV, or 0 if it can't be true: no calibration,
   no answer from the ADC, or a VDDA that this board can't have. When the rail is
   above VDDA the result is VDDA, which is always more than RAIL_MAX. */
uint32_t rail_from_adc(uint32_t pin, uint32_t vrefint, uint32_t calibration);

/* May we talk to the F-RAM? Not measured (0) means no. */
int rail_ok(uint32_t mv);
#endif
