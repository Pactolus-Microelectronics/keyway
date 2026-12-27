#!/usr/bin/env bash
# Builds the firmware for the real board and writes it into the chip, over the
# USB cable in the ST-LINK socket. On Windows you can double-click flash.bat.
# It takes the same option as build-hw.sh.
set -e
cd "$(dirname "$0")"
. ./build-hw.sh   # read with a dot, so that "need" and the tools it found are known here

need STM32_Programmer_CLI "Install STM32CubeProgrammer from st.com. It is also a part of STM32CubeIDE." \
  "$CUBE.cubeprogrammer.*/tools/bin" "/c/Program Files/STMicroelectronics/STM32Cube/STM32CubeProgrammer/bin"

# mode=UR holds the chip in reset while it connects. This works even when the
# old program in the chip has turned the programmer's pins off.
# It can print an error and still end with 0. So we also look for the line that
# it prints after it has read the firmware back from the chip.
set -o pipefail
log=$(mktemp); trap 'rm -f "$log"' EXIT
STM32_Programmer_CLI -c port=SWD mode=UR -w firmware/keyway-hw.elf -v -rst 2>&1 | tee "$log" &&
  grep -q "Download verified successfully" "$log" || {
  echo
  echo "The firmware is not on the board. Is the USB cable in the ST-LINK socket, and is every other program that uses the ST-LINK closed?"
  exit 1
}
echo
echo "Now look at the board: ONLY the green light LD4 blinks, once a second."
echo "If all four lights blink, the old demo program is still in the chip."
echo "If no light blinks, press the black button once."
