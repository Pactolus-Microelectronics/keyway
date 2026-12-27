#!/usr/bin/env bash
# Builds the firmware for the real STM32F407 Discovery: firmware/keyway-hw.elf
# The same as build.sh, with board_hw.c in place of board_emu.c.
# That file holds your cards. It stays on this computer; git ignores it.
#
# --i-measured 1.80: for a board that can't measure the F-RAM's supply itself.
# Without it, such a board never drives the F-RAM's pins. Give the value that
# your multimeter shows at the F-RAM. More than 1.89 V can destroy it.
# This option goes away as soon as ui_hw.c is in the list of files below.
set -e
cd "$(dirname "${BASH_SOURCE[0]}")"   # not $0: flash.sh reads this file too
SUPPLY=
if [ $# -gt 0 ]; then
  [ "$1" = --i-measured ] && [ $# -le 2 ] || { echo "I don't know \"$*\". The only option is --i-measured, with a value: --i-measured 1.80"; exit 1; }
  [[ ${2-} =~ ^1\.[0-9]{2,3}$ ]] || { echo "After --i-measured, type the volts that your multimeter shows at the F-RAM, with two or three digits after a point, for example 1.80"; exit 1; }
  MV=${2/./}; [ ${#MV} = 4 ] || MV=${MV}0   # 1.80 V are 1800 mV
  [ $MV -ge 1710 ] && [ $MV -le 1890 ] || { echo "$2 V is wrong for the F-RAM: it needs 1.71 to 1.89 V. Nothing was built. Keep the F-RAM out until the voltage is right."; exit 1; }
  SUPPLY=-DFRAM_HAND_MV=$MV
fi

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
  [ -z "$SUPPLY" ] || echo "If you read \"multiple definition of rail_mv\" above: this firmware measures the supply itself. Leave --i-measured out."
  exit 1
}
arm-none-eabi-size firmware/keyway-hw.elf
[ -z "$SUPPLY" ] || echo "ATTENTION: this firmware can't measure. It believes you that the F-RAM has $2 V, also when that changes later."
