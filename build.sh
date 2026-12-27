#!/usr/bin/env bash
# Builds the firmware for the emulated board, and the card files (make_cards.py).
# Needs: rustup target add thumbv7em-none-eabihf, and arm-none-eabi-gcc.
set -e
unset CDPATH   # with it, cd can end in another clone
cd "$(dirname "$0")"
# On Windows, python3 can be a link to the Microsoft Store, so we try it before we use it.
PY=python3; $PY -c "" 2>/dev/null || PY=python
$PY make_cards.py
# --target-dir, because CARGO_TARGET_DIR or cargo's settings can name another folder. Then we would link an old core below.
(cd ffi && cargo rustc --release --target-dir target --target thumbv7em-none-eabihf --crate-type staticlib $KW_STD)
F="-mcpu=cortex-m4 -mthumb -mfloat-abi=hard -mfpu=fpv4-sp-d16"
arm-none-eabi-gcc $F -Os -Wall -Wextra -Werror -ffunction-sections -fno-builtin -nostdlib -nostartfiles -T firmware/link.ld -Wl,--gc-sections,-z,noexecstack \
  firmware/startup.s firmware/main.c firmware/uart.c firmware/board_emu.c ffi/target/thumbv7em-none-eabihf/release/libkw.a -lgcc -o firmware/keyway-emu.elf
arm-none-eabi-size firmware/keyway-emu.elf
