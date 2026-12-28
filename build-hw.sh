#!/usr/bin/env bash
# Builds the firmware for the real STM32F407 Discovery: firmware/keyway-hw.elf
# The same as build.sh, with board_hw.c in place of board_emu.c.
# That file holds your cards. It stays on this computer; git ignores it.
#
# --i-measured 1.80: the first of two locks in front of the F-RAM. Measure its
# supply with a multimeter today, and type the value. Without it, this firmware
# never opens the F-RAM's pins, whatever the board measures. The second lock is
# the board: it opens them only while it measures 1.71 to 1.89 V too.
#
# --h6: not the show, but the test of the wires at the F-RAM's place, step H6:
# firmware/h6.elf. Only for a board WITHOUT the F-RAM. See firmware/h6.c.
set -e
unset CDPATH   # with it, cd can end in another clone
cd "$(dirname "${BASH_SOURCE[0]}")"   # not $0: flash.sh reads this file too
# The firmware goes into the folder OUT. flash.sh has one of its own, so that no other window can change its file.
[ "${BASH_SOURCE[0]}" != "$0" ] || OUT=firmware
# The old files go first. If anything below fails, nobody can take yesterday's firmware for the new one.
rm -f $OUT/keyway-hw.elf $OUT/h6.elf
MV=0                                  # what a person has measured, in millivolts
SUPPLY=
ELF=$OUT/keyway-hw.elf
H6=
# Somebody has measured too much? Then the danger comes first, and not how to type: 2.60 and 2,60 V, and 2600 for millivolts.
for typed in "$@"; do
  typed=${typed#*=}
  if LC_ALL=C awk -v v="${typed/,/.}" 'BEGIN { v += 0; if (v >= 1000) v /= 1000; exit !(v > 1.89) }'; then
    echo "SWITCH THE 1.8 V OFF NOW: pull the board's Mini-USB cable, or switch the stick off. You typed $typed, and more than 1.89 V can destroy the F-RAM."
    # Nobody may set the stick while the F-RAM hangs on it. keyway.py, its page, tests/hil.py and README.md say the same words, and tests/test_hil.py compares them.
    echo "1. Pull out the board's Mini-USB cable. The stick gets its power from the board, so its 1.8 V goes off too."
    echo "2. Lift the F-RAM out."
    echo "3. Plug USB in, switch the stick on, and set it to 1.8 V. Measure at the F-RAM's empty place with the multimeter."
    echo "4. Pull USB out again, and put the F-RAM back."
    echo "5. Plug USB in only if it was between 1.71 and 1.89 V there. If not, leave the F-RAM out."
    echo "Nothing was built."
    exit 1
  fi
done
if [ "$*" = --h6 ]; then
  ELF=$OUT/h6.elf
  H6=yes
elif [ $# -gt 0 ]; then
  [ "$1" = --i-measured ] && [ $# -le 2 ] || { echo "I don't know \"$*\". Use one of these, or nothing: --i-measured 1.80 or --h6"; exit 1; }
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
need arm-none-eabi-gcc "Install STM32CubeIDE from st.com, or the Arm GNU toolchain." "$CUBE.gnu-tools-for-stm32.*/tools/bin"
F="-mcpu=cortex-m4 -mthumb -mfloat-abi=hard -mfpu=fpv4-sp-d16 -Os -Wall -Wextra -Werror -ffunction-sections -fno-builtin
  -nostdlib -nostartfiles -T firmware/link.ld -Wl,--gc-sections,-z,noexecstack"

if [ $H6 ]; then
  arm-none-eabi-gcc $F firmware/startup.s firmware/h6.c firmware/uart.c -lgcc -o $ELF
  arm-none-eabi-size $ELF
  echo "ATTENTION: this is the H6 wire test, NOT the show. The F-RAM must not be in its place."
else

need cargo "Install Rust from https://rustup.rs, then run: rustup target add thumbv7em-none-eabihf" "$HOME/.cargo/bin"
# On Windows, python3 can be a link to the Microsoft Store, so we try it before we use it.
PY=python3; $PY -c "" 2>/dev/null || PY=python
$PY make_cards.py
MAIN=firmware/main.c
if [ $OUT != firmware ]; then
  # Another window can write other cards into firmware/cards.h (KEYWAY_CARDS). main.c takes the cards.h beside it, so
  # flash.sh gets a copy of both.
  mkdir $OUT/firmware $OUT/console
  cp -r make_cards.py cards $OUT
  cp $MAIN $OUT/firmware
  MAIN=$OUT/$MAIN
  KEYWAY_CARDS=${KEYWAY_CARDS-../private-cards} $PY $OUT/make_cards.py >/dev/null
fi
# --target-dir, because CARGO_TARGET_DIR or cargo's settings can name another folder. Then we would link an old core below.
(cd ffi && cargo rustc --release --target-dir target --target thumbv7em-none-eabihf --crate-type staticlib $KW_STD)
arm-none-eabi-gcc $F $SUPPLY -Ifirmware \
  firmware/startup.s $MAIN firmware/uart.c firmware/board_hw.c firmware/fram.c \
  firmware/ui.c firmware/ui_hw.c firmware/rail.c firmware/oled.c firmware/i2c1.c ffi/target/thumbv7em-none-eabihf/release/libkw.a -lgcc -o $ELF
arm-none-eabi-size $ELF
if [ -n "$SUPPLY" ]; then
  echo "You typed $2 V, so the first lock of the F-RAM is open. That counts for today: on another day, measure again and type the new value."
else
  echo "Nobody typed a voltage, so the F-RAM stays locked, and normal memory takes its place."
fi
fi
