# Changes

## 0.1.0, 30 December 2026

A draft for comments, like version 0.1.0 of [Open Fast Profile](https://github.com/Pactolus-Microelectronics/open-fast-profile).

- `core/` and `ffi/`: the repair in Rust, without a heap, and its C interface. `core/` has no unsafe code
- `firmware/`: the acts and the text protocol in C, for the STM32F407 Discovery board and for QEMU, without an operating system
- Drivers for the F-RAM (SPI), the small screen (I2C), the lights (PWM), the blue button, the voltage check (ADC) and the
  link to the laptop (USART)
- Two locks for the F-RAM: a person types the voltage that the multimeter shows, and the board measures it too
- `poke` reaches byte 991, so the board can store the [OFP profile on the card](https://github.com/Pactolus-Microelectronics/open-fast-profile/blob/main/CARD.md),
  draft 1. The board doesn't calculate it
- `console/` and `keyway.py`: a page for the browser and commands for the terminal. Both also work without a board
- `tests/hil.py`: does the real board work? On 29 December 2026, with the firmware of this version, it ended with 8 PASS and
  0 FAIL on our one board: 2,000 right answers of 2,000, and 500 healed blocks of 500

Not covered: a real memory stick, XMP profile 3 and the user profiles. No PC has started with a card made here.
