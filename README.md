# Keyway

[![CI](https://github.com/Pactolus-Microelectronics/keyway/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Pactolus-Microelectronics/keyway/actions/workflows/ci.yml)

A repair tool for the ID card (SPD) of DDR5 memory. It runs on an STM32F407 board, and the card is kept in an
F-RAM, a memory chip that is wired to the board. **No real memory stick is connected.** Keyway reads the fast
profiles (Intel XMP 3.0 and AMD EXPO), proves which blocks are healthy, heals a damaged block from its healthy
twin, and writes both formats from one small open text file.

The board decodes the card with [spdr](https://github.com/The-Open-Memory-Initiative-OMI/spdr), our own open-source
Rust library for DDR5 SPD data.

<img src="docs/keyway-board.jpg" width="360" alt="The board from above: the blue STM32F407 Discovery, a breadboard with the level shifter and a small screen that shows MERT, many wires, and the F-RAM on its own small board at the bottom right">

The presentation of 30 December 2026: [PDF](presentation/Keyway-presentation.pdf) and
[PowerPoint](presentation/Keyway-presentation.pptx). The PowerPoint has the films inside.

The format of the text file is [Open Fast Profile](https://github.com/Pactolus-Microelectronics/open-fast-profile)
(OFP). The desktop app [OFP Studio](https://github.com/Pactolus-Microelectronics/ofp-studio) works with this board too.

## Start

You need Python 3.9 or newer. Nothing else for the first two lines.

| What | Command | On Windows, double-click |
| --- | --- | --- |
| Open the console | `python keyway.py start` | `start.bat` |
| Break 5 random bytes | `python keyway.py break` | `break.bat` |
| Repair them | `python keyway.py heal` | `heal.bat` |
| Rebuild from the text file | `python keyway.py box` | |
| Save the card as an OFP file | `python keyway.py file --save my.ofp.toml` | |
| Write an OFP file as XMP and EXPO | `python keyway.py write my.ofp.toml` | |
| Make a card | `python keyway.py make "HOCAM" --speed 6000` | |
| Is the card on the stick healthy? | `python keyway.py check` | `check.bat` |
| Use the emulated ARM chip | `python keyway.py start --emu` (needs QEMU) | |
| Play the show again and again for 30 minutes, and count errors (a too high voltage is one) | `python keyway.py rehearse` (`--minutes 2`, `--emu`) | |
| Does the real board work? One table, one line to copy | `python tests/hil.py` (`--quick`, `--pull`, `--emu`) | |

Keep the first window open and run the other commands in a second one.

**The real board** needs `pip install pyserial`. `start` looks for the CP2102 adapter by itself and says which
port it took. Without one, the page plays the board; `--practice` asks for that. `--port COM5` names a port.
If a cable comes out, the page says so. Plug it in again, and Keyway goes on by itself.

## What is inside

| Folder | Content |
| --- | --- |
| `core/` | The Rust core that heals cards. It uses the crate `open-fast-profile`. No heap, no unsafe code |
| `ffi/` | Its C interface, described in `firmware/keyway.h` |
| `firmware/` | `main.c` (the acts), `uart.c` (USART2 with interrupts), `board.h`, and behind it `board_emu.c` or `board_hw.c` |
| `console/` | The page. `core.js` is the same Rust core, compiled for the browser |
| `keyway.py` | Connects the board, the page and the terminal |
| `make_cards.py` | Puts the cards into the firmware and the page |
| `keyway.bat` | Finds Python for the other `.bat` files |
| `tests/` | `compare.py`: does the chip answer exactly like the page? `hil.py`: does the real board work? `test_*`: do `hil.py`, `keyway.py`, the `.bat` files and the page notice planted faults? |

## Build the firmware

Keyway uses the crate of Open Fast Profile, so clone both repositories **side by side**:

```sh
git clone https://github.com/Pactolus-Microelectronics/open-fast-profile
git clone https://github.com/Pactolus-Microelectronics/keyway
```

You need Rust 1.88 or newer with the target `thumbv7em-none-eabihf`, and `arm-none-eabi-gcc`. On Windows, use Git Bash.

| What | Command |
| --- | --- |
| Build for the emulator | `bash build.sh` |
| Build for the STM32F407 Discovery | `bash build-hw.sh` |
| Build and write it on the board | `bash flash.sh`, or double-click `flash.bat` |
| The same, and the F-RAM may be used | `bash flash.sh --i-measured 1.80`, with the voltage that your multimeter shows today |
| Test the wires at the F-RAM's place, before the F-RAM is in | `bash flash.sh --h6` |
| Build the core for the page again, after a change in `core/` | `bash build-core.sh`; its first lines name the tools that it needs |

`firmware/board_hw.c` starts the real board. `ui_hw.c` drives the lights, the button and the
voltage meter, and `i2c1.c` the small screen. The screen gets its picture again every 2 seconds, so it comes back by
itself after a loose contact. The stick is still an empty function. A driver file that defines the same function
replaces the empty one.

More than 1.89 V can destroy the F-RAM, so it has two locks. A person measures its supply and types the value
(`--i-measured`), and from then on the board measures it too: at the start, around every access, and about every 0.1 s in
between. Without a typed value the F-RAM stays off, and the board measures only for its small screen and for `hello`.
If one of them says no, the board sends the F-RAM no signal, and 16 KB of ordinary memory take its place. The locks
can't switch off the F-RAM's own supply, so they can't protect it from a supply that is set too high. Only the person
with the multimeter can.

While a real board is connected, `keyway.py` asks it for this voltage about every four seconds, whenever nobody else
talks to it. The board also says the highest voltage that it has measured since its start, and with a typed value it
reports one above 1.89 V by itself. Then this order stands at the top of the page and in the window of `keyway.py`:

> Switch the 1.8 V off now: pull the board's Mini-USB cable, or switch the stick off.
>
> 1. Pull out the board's Mini-USB cable. The stick gets its power from the board, so its 1.8 V goes off too.
> 2. Lift the F-RAM out.
> 3. Plug USB in, switch the stick on, and set it to 1.8 V. Measure at the F-RAM's empty place with the multimeter.
> 4. Pull USB out again, and put the F-RAM back.
> 5. Plug USB in only if it was between 1.71 and 1.89 V there. If not, leave the F-RAM out.

No later number takes the order away, because a loose contact can make a high voltage look good. A person ends it with a
button, after measuring at the F-RAM's place. Until then the file `.keyway-alarm.json` keeps the alarm, also when Keyway
starts again. `tests/hil.py` sets the same alarm, and fails while one stands.
A rise that is shorter than 0.1 s, or one behind a contact that is always bad, stays unseen.

`board_real` returns the syllabus weeks whose hardware is real, and the page shows them as real. Week 7
is one of them only while the board measures a voltage on pin PC1.

## The text protocol (115200 baud, one line each)

| Send | Answer |
| --- | --- |
| `hello` | the processor, the F-RAM's ID, its supply in mV (0 = not measured), the highest supply since the start (`"max"`, 0 = none), the voltage that a person typed (0 = nobody), if this start wrote all cards anew (`"new":1`, always so without the F-RAM), and which parts are real |
| `map` | which cards the board holds |
| `dump 8` | the 1,024 bytes of a place in the F-RAM; 8 is the stick |
| `plug 3` | copies card 3 to the stick |
| `read` | the card, decoded by spdr |
| `check` | the four calculated and stored checksums |
| `poke 854 91` | writes one byte (640 to 991: XMP, EXPO and the OFP profile) |
| `heal` | what was broken, healed, and left |
| `src`, then `src speed = 6000` and so on | starts an OFP file, then adds one line at a time |
| `write` | writes that file on the stick, and says where each of the 320 bytes came from. `"stays":1` means that the card is in the F-RAM and stays without power |
| `make` | the same, on a new card without a maker or a serial number |
| `file` | the stick as an OFP file |
| `test` | starts a self-test of 20 seconds: each light alone, the voltage at pin PC1 (all lights on: between 1.71 and 1.89 V, blinking: outside, dark: not measured), then all lights follow the blue button |

Lines that start with `~` show the work: F-RAM access, checksums, lights, interrupts.
`~fram lost` means that the board has stopped using the F-RAM, and that ordinary memory stands in for it until the next start.
`~high 2600` belongs to no command. The board sends it by itself, between two commands: its F-RAM supply was 2,600 mV at the
highest. It comes at once and then every second until the board starts again, and only if somebody has typed a voltage.

The blue button works without a laptop. A short press puts the next card on the stick, a press of one
second breaks it, and the next long press heals it. The board then announces each command itself, for
example with `~press check`: everything up to and including the next JSON line belongs to the button,
and isn't the answer to a command from the laptop.

The cards are written to the F-RAM only at the first start. Hold the button while the board gets power
to write them again. A firmware with another number of cards also writes them again. Both erase a card made here and the
list of repairs.

## Tested, and not tested

- `core/`: 10 tests on Windows 11. Every possible change of a single byte in the 320 bytes is noticed in the right
  block, 20,000 randomly damaged cards never cause a crash, and in 10,000 more, healing twice never loses a profile
  without saying so.
- Firmware: 1,370 commands on QEMU's Cortex-M4 gave the same 5,270 lines as the browser version, apart from the
  processor's own ID. With five more cards, which we may not publish, it is 5,295 lines. Repeated on Windows 11.
- The drivers for the F-RAM, lights, button, voltage and screen (`firmware/*.c`): on a laptop, with the
  C tests in `tests/`. They run against models of the registers and of the F-RAM, which we wrote from the datasheets.
  A model can have the same mistake as the driver, so only the real board can prove them. What it has shown so far
  stands below.
- `keyway.py`, `hil.py` and the `.bat` files: 232 tests on Windows 11 with a fake serial port that is busy,
  silent, noisy, pulled out in the middle of a line, or restarts. The `.bat` files ran in `cmd`, also from
  folders with a space, `ş`, `%`, `^` and `&` in the name.
- The page: 58 tests in Microsoft Edge without a window (`node tests/test_page.js`, Node.js 22 or newer), on the same
  fake serial port: after a restart or a pulled cable, does it show the card that the board holds now? After every mix
  of damaged blocks, do its words fit the bytes?
- One real STM32F407 Discovery board with the real F-RAM and level shifter, on 28 December 2026: `python tests/hil.py`
  over a CP2102 on Windows 11 ended with 8 PASS, 0 FAIL and 0 NOT CONNECTED. That is 2,000 right answers of 2,000, and
  500 healed blocks of 500, in 161 seconds. A card made there was still in the F-RAM after both USB cables had been out:
  all 8,192 bytes of the eight card places were the same. In the self-test a person saw the lights, the button and the
  small screen do what they should.
- The whole show again and again on the same board and the same day, `python keyway.py rehearse` for 30 minutes: 358 shows,
  29,714 commands, 0 errors, 0 reconnects and 0 restarts. The F-RAM's supply was between 1,800 and 1,805 mV each time that
  the board said it (414 times).
- Both tests above were done with the firmware before `poke` reached byte 991. On 29 December 2026, `python tests/hil.py`
  ran again on the same board, with the firmware of version 0.1.0: 8 PASS and 0 FAIL, 2,000 right answers of 2,000, and
  500 healed blocks of 500.
- **Not tested:** the played stick, a second board, a run of more than 30 minutes on the real board, and a supply
  that is really too high.
  No PC has started with a card made here.
- Keyway doesn't know XMP profile 3 and the two user profiles. It calls a healthy card with XMP profile 3 damaged, and
  healing deletes that profile. It doesn't tell you about a user profile in bytes 960 to 1023. None of the six real
  cards that we have holds one of these.
- In the emulator the F-RAM is ordinary memory, and the lights do nothing.

## Licences

Code: Apache-2.0. `cards/teamgroup-6000.spd` comes from
[ddr5-spd-recovery](https://github.com/ubihazard/ddr5-spd-recovery) (MIT, copyright Ubihazard,
full text in [`LICENSES/MIT-ubihazard.txt`](LICENSES/MIT-ubihazard.txt)), with
the serial number and bytes 576 to 581 cleared. The maker's own notes, bytes 992 to 1022, are still
in it.

You can add cards of your own: put them in a folder outside the repository, name it in `KEYWAY_CARDS`,
and run `python make_cards.py`. They never enter git.
