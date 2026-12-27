"""The first lock of the F-RAM: which voltages does build-hw.sh take from a person? Only 1.71 to 1.89 V. And does flash.sh
write exactly the firmware that this very run has built, also while another window builds one with an open lock?
The scripts run in an empty folder. In place of the compiler, cargo and the programmer, small scripts write down what
they were called with, so nothing here can reach a board. Needs bash. Run: python tests/test_typed.py"""
import os, pathlib, re, shutil, subprocess, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
CORE = "target/thumbv7em-none-eabihf/release/libkw.a"
SAY = '#!/bin/sh\necho "TOOL $0 $*"\n'
TOOLS = {
    "arm-none-eabi-size": SAY, "python3": SAY,
    # Its "firmware" is a text: the options, and the Rust core that it found.
    "arm-none-eabi-gcc": SAY + f'[ -z "$BROKEN" ] || exit 1\nfor a; do [ "$before" != -o ] || out=$a; before=$a; done\n'
                               f'echo "$*" > "$out"; [ ! -f ffi/{CORE} ] || cat ffi/{CORE} >> "$out"\n',
    # Like the real one, it takes the folder from --target-dir, then from CARGO_TARGET_DIR, then target.
    "cargo": SAY + 'dir=${CARGO_TARGET_DIR:-target}\nfor a; do [ "$before" != --target-dir ] || dir=$a; before=$a; done\n'
                   'mkdir -p "$dir/thumbv7em-none-eabihf/release"\necho "the core of today" > "$dir/thumbv7em-none-eabihf/release/libkw.a"\n',
    # The file named "chip" is the chip. OTHER: just before this one writes, somebody else starts flash.sh with these options.
    "STM32_Programmer_CLI": SAY + '[ -z "$NOBOARD" ] || exit 1\nif [ -n "$OTHER" ]; then with=$OTHER; OTHER= bash flash.sh $with; fi\n'
                                  'for a; do case $a in *.elf) cat "$a" > chip || exit 1;; esac; done\necho "Download verified successfully"\n',
}


class Typed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = pathlib.Path(folder.name) / "Keyway ş (1)"
        for name in "ffi", "bin", "firmware":
            (cls.folder / name).mkdir(parents=True)
        for script in "build-hw.sh", "flash.sh", "flash.bat":
            shutil.copy(ROOT / script, cls.folder)
        for tool, text in TOOLS.items():
            (cls.folder / "bin" / tool).write_text(text, newline="\n")
            (cls.folder / "bin" / tool).chmod(0o755)

    def run_it(self, *words, **more):
        env = {k: v for k, v in os.environ.items() if k not in ("BROKEN", "NOBOARD", "OTHER", "CARGO_TARGET_DIR", "OUT", "MV")}
        env.update(more, PATH=str(self.folder / "bin") + os.pathsep + os.environ["PATH"])
        r = subprocess.run(words[0] if len(words) == 1 else words, cwd=self.folder, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        return r.returncode == 0, r.stdout + r.stderr

    def build(self, *options, **more):
        """Returns (did it end well, the voltage that the compiler got or None, all words)."""
        good, text = self.run_it(shutil.which("bash"), "build-hw.sh", *options, **more)
        self.assertNotIn("Compiling", text, "this was the real compiler")
        got = re.search(r"-DFRAM_HAND_MV=(\S*)", text)
        return good, got and got[1], text

    def flash(self, *options, start=None, **more):
        """Returns (did it end well, what is in the chip or None, all words)."""
        bash = start or shutil.which("bash")
        _, first = self.run_it(bash, "-c", 'head -c 9 "$(command -v STM32_Programmer_CLI)"')
        self.assertEqual(first, "#!/bin/sh", "this would be the real programmer")
        chip = self.folder / "chip"
        chip.unlink(missing_ok=True)
        good, text = self.run_it(*([f'cmd /s /c ""{self.folder / "flash.bat"}" {" ".join(options)}"'] if start else [bash, "flash.sh", *options]), **more)
        return good, chip.read_text() if chip.exists() else None, text

    def old_files(self):
        """What a build of yesterday left behind."""
        files = [self.folder / "firmware" / name for name in ("keyway-hw.elf", "h6.elf")]
        for f in files:
            f.write_text("yesterday, -DFRAM_HAND_MV=1800")
        return files

    def test_good_voltages(self):
        for typed, mv in ("1.71", "1710"), ("1.80", "1800"), ("1.805", "1805"), ("1.89", "1890"):
            with self.subTest(typed):
                self.assertEqual(self.build("--i-measured", typed)[:2], (True, mv))

    def test_refused(self):
        for typed in "1.70 1.709 1.891 1.90 1.98 3.00 0 1.8 1,80 1.80V 01.80 1800 -1.80".split() + ["", "1.80 "]:
            with self.subTest(typed):
                old = self.old_files()
                good, mv, text = self.build("--i-measured", typed)
                self.assertEqual((good, mv, "TOOL" in text), (False, None, False), text)
                self.assertFalse(any(f.exists() for f in old), "somebody could take yesterday's file for the new one")

    def test_no_voltage(self):
        """Without a typed voltage, and in the wire test, the first lock stays closed."""
        for options in (), ("--h6",):
            with self.subTest(options):
                self.assertEqual(self.build(*options)[:2], (True, None))

    def test_a_failed_build_leaves_no_firmware(self):
        for options in (), ("--i-measured", "1.80"), ("--h6",):
            with self.subTest(options):
                old = self.old_files()
                self.assertFalse(self.build(*options, BROKEN="1")[0])
                self.assertFalse(any(f.exists() for f in old))

    def test_the_rust_core_of_this_run(self):
        """With CARGO_TARGET_DIR set, cargo puts its result somewhere else, and an old one can still be in the usual place."""
        old = self.folder / "ffi" / CORE
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_text("an old core")
        self.assertTrue(self.build(CARGO_TARGET_DIR="elsewhere")[0])
        firmware = (self.folder / "firmware" / "keyway-hw.elf").read_text()
        self.assertTrue(firmware.endswith("the core of today\n"), firmware)

    def test_flash(self):
        for options, mv in ((), None), (("--i-measured", "1.80"), "1800"), (("--h6",), None):
            with self.subTest(options):
                old = self.old_files()
                good, chip, text = self.flash(*options)
                self.assertTrue(good, text)
                self.assertNotIn("yesterday", chip)
                self.assertEqual(re.findall(r"-DFRAM_HAND_MV=(\S*)", chip), [mv] if mv else [])
                self.assertEqual("h6.c" in chip, options == ("--h6",))
                self.assertNotIn("from before", text)
                self.assertTrue(all(f.read_text().startswith("yesterday") for f in old), "those belong to build-hw.sh")
                self.assertEqual(list(self.folder.glob("ffi/target/flash*")), [])
                self.assertEqual("no capacitor" in text, "--h6" in options)
                if "--h6" not in options:  # the light looks the same with every program, the answer doesn't
                    self.assertRegex(text, rf'(?s)green light.*Only .* hello .*"typed":{mv or 0}\b')

    def test_another_window_at_the_same_time(self):
        """The other window builds and writes a firmware with an open lock, just before this one writes its own."""
        good, chip, text = self.flash(OTHER="--i-measured 1.80")
        self.assertTrue(good, text)
        self.assertIn("-DFRAM_HAND_MV=1800", text)
        self.assertNotIn("FRAM_HAND_MV", chip)
        good, chip, text = self.flash("--i-measured", "1.75", OTHER="--h6")
        self.assertIn("-DFRAM_HAND_MV=1750", chip)

    def test_after_a_failure(self):
        """Whatever went wrong, the chip still has the program from before, and that one can have an open lock."""
        for options, more in ((), {"BROKEN": "1"}), ((), {"NOBOARD": "1"}), (("--h6",), {"NOBOARD": "1"}), (("--i-measured", "1.95"), {}), (("--what",), {}):
            with self.subTest(options=options, **more):
                self.old_files()
                good, chip, text = self.flash(*options, **more)
                self.assertEqual((good, chip), (False, None), text)
                self.assertRegex(text.strip().splitlines()[-1], "program from before.*F-RAM unconnected")
                self.assertNotIn("green light", text)
                self.assertEqual(list(self.folder.glob("ffi/target/flash*")), [])

    if os.name == "nt":
        def test_a_double_click(self):
            bash = os.path.expandvars(r"%ProgramFiles%\Git\bin\bash.exe")  # as in flash.bat
            good, chip, text = self.flash(start=bash)
            self.assertTrue(good, text)
            self.assertNotIn("FRAM_HAND_MV", chip)
            good, chip, text = self.flash("--i-measured", "1.95", start=bash)
            self.assertEqual((good, chip), (False, None), text)


if __name__ == "__main__":
    unittest.main()
