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
   - With a good wire and no capacitor, it's good enough to keep the F-RAM away from its absolute maximum of 2.4 V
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

   A BAD CONTACT hides a wrong voltage. The pull-down has emptied the pin, and through 47 kOhm it doesn't fill
   up again in the 1.9 us of a reading: 1.95 V look like 1.88 V. With 100 pF at the pin, 12 kOhm are enough. So
   ui_hw.c measures twice, first with the pull-down and then with the pull-up. The first reading is
   too low and the second too high, so the truth lies between them. More than RAIL_PULL apart means no
   good contact, and the answer is 0. With 4.7 kOhm or less and up to 100 pF they are less than 10 mV
   apart, for 30 and for 50 kOhm in the chip (table 48). tests/ui_hw_test.c tries contacts up to 1 MOhm with up
   to 100 nF, also five measurements in a row, as fram.c makes them: a voltage that looks good is at most 1.95 V, before
   the 26 mV from above. With only a little more than 100 nF that is not true, see below.
   A result below 1,710 mV, or 0, doesn't prove a low voltage. In the same model, 2.6 V through 100 to 470 kOhm gave 0,
   or a value from 870 mV up. So the multimeter comes before anybody turns the stick's voltage up.
   The pull-up comes only after a good first result. So it feeds no dead supply (it could give 0.1 mA), and it
   never lifts the pin above VDDA.

   What still looks good, or bad, and only a person can find:
   - A missing ground wire between the memory stick and the board, or a bad one. All voltages here count from
     the board's ground, and the F-RAM's from its own.
   - The wire is at another point with 1.8 V, and not at the F-RAM's supply pin.
   - A capacitor at PC1. NONE MAY SIT THERE, also not a small one against noise, because the pin can't follow the
     pull resistors then. From 0.3 nF on the two readings are too far apart. So a good supply looks wrong, and the
     F-RAM stays off. With more it gets dangerous, together with a bad contact: the capacitor keeps its charge
     from one measurement to the next, the pin creeps through the window, and two values in a row look good. In our
     model that begins suddenly, between 102 and 104 nF, and up to 4.5 V look good there. A part with "100 nF" on it
     can have 110 nF or more, so it is dangerous too. With 200 nF and 100 kOhm, up to 2.6 and 3.3 V look good in two
     models, and with 300 nF 3.1 and 2.9 V. fram_idle() measures all the time: that doesn't move the limit, but above
     it a few more wrong voltages look good. So the board can't protect the F-RAM from that. The multimeter can, at
     the F-RAM's own contacts.

   A WIRE WITH 3.3 OR 5 V AT PC1. While the ADC reads the pin, it isn't five-volt tolerant (note 5, page 63). Then its
   absolute limit is 4.0 V (table 11, page 80), and 3.3 V stay below that. 5 V don't: a direct wire puts them on the
   pin already in the first measurement, and through a very bad contact the second one can lift the pin to about
   4.5 V. Only a resistor in the wire limits the current then, and a direct wire has none. ST also wants the pull resistors off above
   VDD + 0.3 V (note 5, page 117), and we can't know the voltage before we measure. So: never 5 V at this pin. */
#ifndef RAIL_H
#define RAIL_H
#include <stdint.h>

enum {
    RAIL_MIN = 1710, RAIL_MAX = 1890,   /* mV. The F-RAM works between these */
    RAIL_SAMPLES = 16,                  /* readings that are added up, against noise */
    RAIL_OPEN = 1200,                   /* steps of the ADC, 0.88 V at 3 V and 0.85 V at 2.9 V */
    RAIL_SPREAD = 150,                  /* steps, 0.11 V at 3 V. A good supply is steadier */
    RAIL_PULL = 30                      /* mV. With a good wire, the two pull resistors make less difference */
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

/* The same pin, measured with the pull-down and with the pull-up. Returns the higher one, which is nearer to
   the danger, or 0 if they are more than RAIL_PULL apart: then there is no good contact. */
uint32_t rail_both(uint32_t down, uint32_t up);

/* The last result of rail_mv(), without a new measurement. ui_hw.c has it, for board_real(). */
uint32_t rail_last(void);

/* Is this voltage right for the F-RAM? Not measured (0) means no. fram.c asks this for the measured
   voltage and for the one that a person has typed, and the F-RAM's pins open only after two times yes. */
int rail_ok(uint32_t mv);
#endif
