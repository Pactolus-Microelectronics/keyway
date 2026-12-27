#include "rail.h"

uint32_t rail_sum(const uint16_t reading[RAIL_SAMPLES]) {
    uint32_t sum = 0, low = reading[0], high = low;
    for (int i = 0; i < RAIL_SAMPLES; i++) {
        uint32_t r = reading[i];
        sum += r;
        if (r < low) low = r;
        if (r > high) high = r;
    }
    return low < RAIL_OPEN || high - low > RAIL_SPREAD ? 0 : sum;
}

uint32_t rail_from_adc(uint32_t pin, uint32_t vrefint, uint32_t calibration) {
    /* 1.18 to 1.24 V at 3.3 V are 1464 to 1539 steps. A little more room for the
       factory's own errors. Anything else isn't a calibration, for example 0xFFFF. */
    if (calibration < 1450 || calibration > 1550 || !vrefint) return 0;
    uint32_t vdda = (3300 * calibration * RAIL_SAMPLES + vrefint / 2) / vrefint;
    /* The chip works up to 3.6 V, and below 2.4 V the ADC has other limits
       (DS8626 Rev 12, table 67). From 2.4 V on, a pin at full scale is also
       far above RAIL_MAX, so a rail that is too high can't hide. */
    if (vdda < 2400 || vdda > 3600) return 0;
    return (vdda * pin + 4095 * RAIL_SAMPLES / 2) / (4095 * RAIL_SAMPLES);
}
uint32_t rail_both(uint32_t down, uint32_t up) {
    uint32_t low = down < up ? down : up, high = down < up ? up : down;
    return low && high - low <= RAIL_PULL ? high : 0;
}
int rail_ok(uint32_t mv) { return mv >= RAIL_MIN && mv <= RAIL_MAX; }
