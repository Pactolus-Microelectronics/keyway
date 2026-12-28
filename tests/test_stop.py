"""What does the board do when its program breaks? A fault, a panic of the Rust core or an unknown interrupt must
switch the F-RAM's level shifter off (OE, PB11), because nobody measures the supply any more. And it must not look alive.
The real start code and drivers run in QEMU, which writes down every access to a port.
Needs QEMU, arm-none-eabi-gcc, and build.sh once, for the Rust core. Run: python tests/test_stop.py"""
import pathlib, re, struct, subprocess, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
CORE = ROOT / "ffi/target/thumbv7em-none-eabihf/release/libkw.a"
PARTS = "startup.s uart.c board_hw.c fram.c ui.c ui_hw.c rail.c oled.c i2c1.c".split()  # as in build-hw.sh, without main.c
FLAGS = ("-mcpu=cortex-m4 -mthumb -mfloat-abi=hard -mfpu=fpv4-sp-d16 -Os -Wall -Wextra -Werror -ffunction-sections -fno-builtin "
         "-nostdlib -nostartfiles -Wl,--gc-sections,-z,noexecstack").split()
ON, OFF = 1 << 11, 1 << 27  # what switches OE on and off in port B's BSRR
WAYS = {1: "an undefined instruction", 2: "a bad address", 3: "ARM code", 4: "a lost stack", 5: "an unknown interrupt",
        6: "a Rust panic", 7: "main() returns"}


def tool(*words):
    done = subprocess.run(words, capture_output=True, text=True, cwd=ROOT)
    if done.returncode:
        raise AssertionError(f"{words[0]} failed:\n{done.stderr}")
    return done.stdout


class Stop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        # Every panic of the Rust core goes through panic_fmt. It is private there, so this copy of the library shows it.
        cls.panic = re.search(r" t (\S*panicking9panic_fmt)\b", tool("arm-none-eabi-nm", str(CORE)))[1]
        cls.core = str(pathlib.Path(cls.folder.name) / "libkw.a")
        tool("arm-none-eabi-objcopy", f"--globalize-symbol={cls.panic}", str(CORE), cls.core)

    def build(self, way):
        elf = pathlib.Path(self.folder.name) / f"{way}.elf"
        tool("arm-none-eabi-gcc", *FLAGS, f"-DBREAK={way}", "-T", "firmware/link.ld", "-I", "firmware", "tests/stop_main.c",
             *(f"firmware/{p}" for p in PARTS), self.core, f"-Drust_panic={self.panic}", "-lgcc", "-o", str(elf))
        return elf

    def writes(self, way):
        """Runs it for 1.5 seconds. Returns every access to a port: (port, read or write, offset, value)."""
        elf, log = self.build(way), pathlib.Path(self.folder.name) / f"{way}.log"
        q = subprocess.Popen(["qemu-system-arm", "-M", "netduinoplus2", "-kernel", str(elf), "-display", "none", "-monitor", "none",
                              "-serial", "null", "-serial", "null", "-d", "unimp,trace:stm32_rcc_write", "-D", str(log)])
        try:
            q.wait(1.5)
        except subprocess.TimeoutExpired:
            q.kill()
            q.wait()
        self.log = log.read_text()
        found = re.findall(r"GPIO(\w): unimplemented device (read|write) +\(size 4, offset 0x(\w+)(?:, value 0x(\w+))?\)", self.log)
        return [(port, what, int(at, 16), int(value or "0", 16)) for port, what, at, value in found]

    def test_nothing_breaks(self):
        """The test itself: without a fault the shifter stays on, and the interrupt goes on reading the button."""
        did = self.writes(0)
        oe = [v for p, w, at, v in did if (p, w, at) == ("B", "write", 0x18) and v & (ON | OFF)]
        self.assertEqual(oe[-1], ON)
        self.assertGreater(did[did.index(("B", "write", 0x18, ON)):].count(("A", "read", 0x10, 0)), 100)
        # Nobody uses PC6: it stays the input that it is after a reset, and its function is never chosen.
        self.assertFalse([a for a in did if a[:2] == ("C", "write") and (a[2] == 0x20 or a[2] == 0 and a[3] & 3 << 12)])

    def test_every_way_to_break(self):
        for way, name in WAYS.items():
            with self.subTest(name):
                did = self.writes(way)
                last_on = max(i for i, a in enumerate(did) if a == ("B", "write", 0x18, ON))
                after = did[last_on + 1:]
                off = [i for i, a in enumerate(after) if a == ("B", "write", 0x18, OFF)]
                self.assertTrue(off, "the level shifter is still on")
                rest = after[off[0] + 1:]
                self.assertFalse([a for a in rest if a[0] == "B"], "somebody goes on with port B")
                self.assertFalse([a for a in rest if a[0] == "A"], "the interrupt goes on, and it looks alive")
                self.assertFalse([a for a in rest if a[0] == "C"], "nothing is left to do in port C")
                # The lights are outputs, and only the red one, PD14, blinks.
                self.assertIn(("D", "write", 0, 0x55000000), rest)
                lights = [v for p, w, at, v in rest if (p, w, at) == ("D", "write", 0x18)]
                self.assertEqual(lights[0], 1 << 14 | 0xB000 << 16)
                self.assertGreater(len(lights), 5)
                self.assertEqual(set(lights[1:]), {1 << 14, 1 << 30})

    def test_a_fault_before_any_port_has_its_clock(self):
        """Without its clock a port may not listen. So Stop gives port B and D their clocks first."""
        did = self.writes(8)
        self.assertEqual(did[0], ("B", "write", 0x18, OFF))
        self.assertIn(("D", "write", 0x18, 1 << 14), did)
        # AHB1ENR. A newer QEMU has a model of this register and traces it, an older one calls it unimplemented like the ports.
        clocks = re.search(r"(?:stm32_rcc_write .*addr: 0x30 val:|RCC: unimplemented device write .*offset 0x0*30, value) 0x(\w+)", self.log[:self.log.index("GPIOB")])
        self.assertTrue(clocks and int(clocks[1], 16) & 0b1010 == 0b1010, "port B or D has no clock")

    def test_the_table(self):
        """Every entry of the vector table that isn't one of our handlers leads to Stop."""
        elf = self.build(0)
        names = {n: int(a, 16) for a, n in re.findall(r"^(\w+) \w (\w+)$", tool("arm-none-eabi-nm", str(elf)), re.M)}
        image = elf.with_suffix(".bin")
        tool("arm-none-eabi-objcopy", "-O", "binary", str(elf), str(image))
        table = struct.unpack("<98I", image.read_bytes()[:98 * 4])
        self.assertEqual(table[:2], (0x20020000, names["Reset_Handler"] | 1))
        ours = {15: "SysTick_Handler", 16 + 38: "USART2_IRQHandler"}
        for i, address in enumerate(table[2:], 2):
            self.assertEqual(address, names[ours.get(i, "Stop")] | 1, f"entry {i}")


if __name__ == "__main__":
    unittest.main()
