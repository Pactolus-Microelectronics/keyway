#!/usr/bin/env bash
# Builds the firmware for the real board and writes it into the chip, over the
# USB cable in the ST-LINK socket. On Windows you can double-click flash.bat.
# It takes the same options as build-hw.sh.
set -e
unset CDPATH   # with it, cd can end in another clone
cd "$(dirname "$0")"

# Whatever goes wrong, a program that somebody wrote earlier can still be in the chip.
OUT=
trap 'code=$?
rm -rf "$OUT"
[ $code = 0 ] || echo "The chip may still hold the program from before, perhaps one that may use the F-RAM. So leave the F-RAM unconnected."
exit $code' EXIT
# After Ctrl+C, a closed window or kill, $? alone doesn't say that anything went wrong.
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

# This run builds into a folder of its own, and writes only that file into the chip. So another window can build at
# the same time, perhaps with another voltage. A path from here, because not every tool takes the ş of a user's name.
mkdir -p ffi/target
OUT=$(mktemp -d ffi/target/flash.XXXXXX)
. ./build-hw.sh   # read with a dot, so that "need" and the tools it found are known here

need STM32_Programmer_CLI "Install STM32CubeProgrammer from st.com. It is also a part of STM32CubeIDE." \
  "$CUBE.cubeprogrammer.*/tools/bin" "/c/Program Files/STMicroelectronics/STM32Cube/STM32CubeProgrammer/bin"

# mode=UR holds the chip in reset while it connects. This works even when the
# old program in the chip has turned the programmer's pins off.
# It can print an error and still end with 0. So we also look for the line that
# it prints after it has read the firmware back from the chip.
set -o pipefail
STM32_Programmer_CLI -c port=SWD mode=UR -w $ELF -v -rst 2>&1 | tee $OUT/log &&
  grep -q "Download verified successfully" $OUT/log || {
  echo
  echo "The firmware is not on the board. Is the USB cable in the ST-LINK socket, and is every other program that uses the ST-LINK closed?"
  exit 1
}
echo
if [ $H6 ]; then
  echo "This is the H6 wire test, NOT the show. The F-RAM must not be in its place."
  echo "Now look at the board: the green and the blue light shine, and they don't blink. That is step 0."
  echo "Press the blue button for the next step. The serial port (115200 baud) says what the multimeter must show."
  echo "Look at PC1 too. This test doesn't measure it: only the wire to the 1.8 V may be there, with or without a resistor of 4.7 kOhm in it, and no capacitor."
  echo "Back to the show: bash flash.sh"
  exit
fi
echo "Now look at the board: ONLY the green light LD4 blinks, once a second."
echo "A blinking green light alone doesn't prove that this program runs: an older one can blink in the same way."
echo "Only the board's answer to hello does (serial port, 115200 baud). It must say \"typed\":$MV."
echo "If all four lights blink, the old demo program is still in the chip."
echo "If no light blinks, press the black button once."
