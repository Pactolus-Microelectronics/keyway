#!/usr/bin/env bash
# Builds the firmware for the real STM32F407 Discovery: firmware/keyway-hw.elf
# The same as build.sh, with board_hw.c in place of board_emu.c.
# That file holds your cards. It stays on this computer; git ignores it.
#
# --i-measured-1v8: for a board that can't measure the F-RAM's supply itself.
# Without it, such a board never drives the F-RAM's pins. Give it only after a
# multimeter showed 1.71 to 1.89 V at the F-RAM. More can destroy it.
set -e
cd "$(dirname "${BASH_SOURCE[0]}")"   # not $0: flash.sh reads this file too
SUPPLY=
for option in "$@"; do
  [ "$option" = --i-measured-1v8 ] || { echo "I don't know \"$option\". The only option is --i-measured-1v8"; exit 1; }
  SUPPLY=-DFRAM_SUPPLY_BY_HAND
done

# need TOOL HINT PLACE...: finds a tool on the PATH, or in the newest PLACE.
# A double-click on Windows starts without the tools on the PATH.
need() {
  local tool=$1 hint=$2 dir; shift 2
  command -v "$tool" >/dev/null && return
  dir=$(for place in "$@"; do compgen -G "$place" || true; done | sort -V | tail -1)
  PATH="$PATH:$dir"
  command -v "$tool" >/dev/null || { echo "I can't find $tool. $hint"; exit 1; }
}
CUBE="/c/ST/STM32CubeIDE_*/STM32CubeIDE/plugins/com.st.stm32cube.ide.mcu.externaltools"
need cargo "Install Rust from https://rustup.rs, then run: rustup target add thumbv7em-none-eabihf" "$HOME/.cargo/bin"
need arm-none-eabi-gcc "Install STM32CubeIDE from st.com, or the Arm GNU toolchain." "$CUBE.gnu-tools-for-stm32.*/tools/bin"

# On Windows, python3 can be a link to the Microsoft Store, so we try it before we use it.
PY=python3; $PY -c "" 2>/dev/null || PY=python
$PY make_cards.py
(cd ffi && cargo rustc --release --target thumbv7em-none-eabihf --crate-type staticlib $KW_STD)
F="-mcpu=cortex-m4 -mthumb -mfloat-abi=hard -mfpu=fpv4-sp-d16"
arm-none-eabi-gcc $F -Os -Wall -Wextra -Werror -ffunction-sections -fno-builtin $SUPPLY -nostdlib -nostartfiles -T firmware/link.ld -Wl,--gc-sections,-z,noexecstack \
  firmware/startup.s firmware/main.c firmware/uart.c firmware/board_hw.c firmware/fram.c firmware/rail.c ffi/target/thumbv7em-none-eabihf/release/libkw.a -lgcc -o firmware/keyway-hw.elf || {
  [ -z "$SUPPLY" ] || echo "If you read \"multiple definition of rail_mv\" above: this firmware measures the supply itself. Leave --i-measured-1v8 out."
  exit 1
}
arm-none-eabi-size firmware/keyway-hw.elf
[ -z "$SUPPLY" ] || echo "ATTENTION: this firmware drives the F-RAM's pins without measuring. You say that a multimeter showed 1.71 to 1.89 V."
