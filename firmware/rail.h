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
     can't switch it off, and we don't see short peaks. The multimeter comes first: without
     a typed voltage, fram.c never opens the pins, however good this measurement is.
   - A supply that stays closer than about 10 mV to an end is sometimes in and sometimes out,
     because of noise. Such a supply needs a repair, not a better measurement.
   - A slow swing of less than RAIL_SPREAD in one millisecond isn't noticed. Whoever asks once
     knows only this millisecond.
   - A resistor of 4.7 kOhm in the wire to the pin protects the pin a little, and the leak of
     1 uA makes 5 mV more error of it.
   - Not in these 26 mV, because the datasheet has no number for it: VREFINT may
     change a little with the supply.

   And without the wire? An open pin has no voltage of its own, so the ADC could show
   anything, also 1,800 mV. That's why ui_hw.c pulls the pin to 0 V before each single
   reading, and lets go of it only for the reading itself. A supply doesn't care:
   the resistor of 30 to 50 kOhm takes less than 0.1 mA. An open pin stays low. How low?
   Up to 1 uA leaks into it (DS8626 Rev 12, table 48) for 3.6 us at most, that is 3.6 pC. And
   the capacitor inside the ADC (4 pF, table 67) still holds the reading before.
   The 5 pF of the pin (table 48) start at 0.05 V, because the leak also runs through the
   resistor. This ends at (5 pF * 0.05 V + 3.6 pC + 4 pF * V) / 9 pF = V, so 0.77 V. A wire that
   hangs on the pin adds capacitance and makes it less. RAIL_OPEN is 0.85 V or more. Only 0.08 V
   lie between them, but they only decide between 0 and "a wrong voltage". Up to 1,710 mV it's
   0.9 V more.
   One case stays: a bad contact of 100 kOhm or more to a higher voltage can look like 1,800 mV. */
#ifndef RAIL_H
#define RAIL_H
#include <stdint.h>

enum {
    RAIL_MIN = 1710, RAIL_MAX = 1890,   /* mV. The F-RAM works between these */
    RAIL_SAMPLES = 16,                  /* readings that are added up, against noise */
    RAIL_OPEN = 1200,                   /* steps of the ADC, 0.88 V at 3 V and 0.85 V at 2.9 V */
    RAIL_SPREAD = 150                   /* steps, 0.11 V at 3 V. A good supply is steadier */
};

/* The sum of the readings of one pin, or 0. It is 0 if one of them is as low as an open
   pin: no wire, a loose wire or no voltage, and nobody can tell these apart from here. It is
   also 0 if they are too far apart: the mean of a supply that swings says nothing. */
uint32_t rail_sum(const uint16_t reading[RAIL_SAMPLES]);

/* pin, vrefint: the sum of RAIL_SAMPLES readings of 12 bits each. calibration:
   the 16 bits at 0x1FFF7A2A. Returns mV, or 0 if it can't be true: no calibration,
   no answer from the ADC, or a VDDA that this board can't have. When the rail is
   above VDDA the result is VDDA, which is always more than RAIL_MAX. */
uint32_t rail_from_adc(uint32_t pin, uint32_t vrefint, uint32_t calibration);

/* The last result of rail_mv(), without a new measurement. ui_hw.c has it, for board_real(). */
uint32_t rail_last(void);

/* Is this voltage right for the F-RAM? Not measured (0) means no. fram.c asks this for the measured
   voltage and for the one that a person has typed, and the F-RAM's pins open only after two times yes. */
int rail_ok(uint32_t mv);
#endif
