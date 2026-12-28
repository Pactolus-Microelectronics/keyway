"""The first lock of the F-RAM: which voltages does build-hw.sh take from a person? Only 1.71 to 1.89 V. And does flash.sh
write exactly the firmware that this very run has built, also while another window builds one with an open lock?
And do all four build scripts use the Rust core, the cards and the folder of this run?
The scripts run in an empty folder. In place of the compiler, cargo and the programmer, small scripts write down what
they were called with, so nothing here can reach a board. Needs bash. Run: python tests/test_typed.py"""
import os, pathlib, re, shutil, subprocess, tempfile, unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
CORE = "target/thumbv7em-none-eabihf/release/libkw.a"
SAY = '#!/bin/sh\necho "TOOL $0 $*"\n'
COPY = SAY + 'for a; do [ "$before" != -o ] || out=$a; case $a in *kw*) [ "$before" = -o ] || in=$a;; esac; before=$a; done\ncat "$in" > "$out"\n'
TOOLS = {
    "arm-none-eabi-size": SAY,
    # make_cards.py: the "cards" are the name of their folder. In build-core.sh, it puts a frame around the core.
    "python3": SAY + 'case $1 in -) cat "$2" > "$3";; *make_cards.py) echo "cards of $KEYWAY_CARDS" > "$(dirname "$1")/firmware/cards.h";; esac\n',
    "wasm-opt": COPY, "wasm2js": COPY, "terser": COPY,
    # Its "firmware" is a text: the options, the cards beside main.c, and the Rust core that it found.
    "arm-none-eabi-gcc": SAY + f'[ -z "$BROKEN" ] || exit 1\nfor a; do [ "$before" != -o ] || out=$a; before=$a; done\n'
                               f'echo "$*" > "$out"\nfor a; do case $a in *main.c) cat "$(dirname "$a")/cards.h" >> "$out";; esac; done\n'
                               f'[ ! -f ffi/{CORE} ] || cat ffi/{CORE} >> "$out"\n',
    # Like the real one, it takes the folder from --target-dir, then from CARGO_TARGET_DIR, then target.
    # CARDS: meanwhile, somebody else builds with the cards of this folder.
    "cargo": SAY + 'dir=${CARGO_TARGET_DIR:-target}\nfor a; do [ "$before" != --target-dir ] || dir=$a; before=$a; done\n'
                   'for a in thumbv7em-none-eabihf/release/libkw.a wasm32v1-none/release/kw.wasm; do\n'
                   '  mkdir -p "$dir/$(dirname $a)"; echo "the core of today" > "$dir/$a"\ndone\n'
                   'if [ -n "$CARDS" ]; then cd ..; KEYWAY_CARDS=$CARDS CARDS= bash build-hw.sh >&2; fi\n',
    # The file named "chip" is the chip. OTHER: just before this one writes, somebody else starts flash.sh with these options.
    # It can also fail like the real one: it says so and ends with 0, or it has written everything and can't start the chip.
    # SIGNAL: Ctrl+C reaches all programs of the window, TERM and HUP only the script.
    "STM32_Programmer_CLI": SAY + '[ -z "$NOBOARD" ] || exit 1\n[ -z "$NOTARGET" ] || { echo "Error: No STM32 target found!"; exit 0; }\n'
                                  '[ "$SIGNAL" != INT ] || { kill -INT 0; sleep 5; }\n[ -z "$SIGNAL" ] || kill -$SIGNAL $PPID\nif [ -n "$OTHER" ]; then with=$OTHER; OTHER= bash flash.sh $with; fi\n'
                                  'for a; do case $a in *.elf) cat "$a" > chip || exit 1;; esac; done\necho "Download verified successfully"\n[ -z "$NORESET" ] || exit 1\n',
}


class Typed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = pathlib.Path(folder.name) / "Keyway ş (1)"
        for name in "ffi", "bin", "firmware", "console", "cards":
            (cls.folder / name).mkdir(parents=True)
        for script in "build-hw.sh", "flash.sh", "flash.bat", "build.sh", "build-core.sh":
            shutil.copy(ROOT / script, cls.folder)
        for file in "make_cards.py", "firmware/main.c":
            (cls.folder / file).touch()
        for tool, text in TOOLS.items():
            (cls.folder / "bin" / tool).write_text(text, newline="\n")
            (cls.folder / "bin" / tool).chmod(0o755)

    def run_it(self, *words, cwd=None, **more):
        env = {k: v for k, v in os.environ.items() if k not in ("CARGO_TARGET_DIR", "KEYWAY_CARDS", "CDPATH", "OUT", "MV")}
        env.update(dict.fromkeys(("BROKEN", "NOBOARD", "NOTARGET", "NORESET", "SIGNAL", "OTHER", "CARDS"), ""))
        env.update(more, PATH=str(self.folder / "bin") + os.pathsep + os.environ["PATH"])
        r = subprocess.run(words[0] if len(words) == 1 else words, cwd=cwd or self.folder, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        return r.returncode == 0, r.stdout + r.stderr

    def build(self, *options, **more):
        """Returns (did it end well, the voltage that the compiler got or None, all words)."""
        good, text = self.run_it(shutil.which("bash"), "build-hw.sh", *options, **more)
        self.assertNotIn("Compiling", text, "this was the real compiler")
        got = re.search(r"-DFRAM_HAND_MV=(\S*)", text)
        return good, got and got[1], text

    def only_the_fake(self, bash):
        """Before every start of flash.sh: a real board can be plugged into this computer."""
        _, first = self.run_it(bash, "-c", 'head -c 9 "$(command -v STM32_Programmer_CLI)"')
        self.assertEqual(first, "#!/bin/sh", "this would be the real programmer")
        return bash

    def flash(self, *options, start=None, **more):
        """Returns (did it end well, what is in the chip or None, all words)."""
        bash = self.only_the_fake(start or shutil.which("bash"))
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

    def test_too_high(self):
        """The person has just measured this at the F-RAM. So the danger comes first, and not how to type."""
        for typed in "1.891 1.8901 1.9 1.95 2.60 3.3 3.30 5 5.0 05.0 12 2,60 1,95 2.6V 2600 1891".split() + ["2.60 ", "3.30 V"]:
            with self.subTest(typed):
                good, mv, text = self.build("--i-measured", typed)
                self.assertEqual((good, mv, "TOOL" in text), (False, None, False), text)
                self.assertRegex(text, r"(?s)^SWITCH THE 1\.8 V OFF NOW: pull the board's Mini-USB cable, or switch the stick off\. .*destroy the F-RAM\.\n1\. Pull out the board's Mini-USB cable\..*\n"
                                       r"2\. Lift the F-RAM out\.\n3\. Plug USB in, .*\n4\. Pull USB out again, .*\n5\. Plug USB in only if .*\nNothing was built")
                self.assertNotIn("n't help", text)
                self.assertNotIn("type the volts", text)
        for words in ("--i-measured", "2.60", "V"), ("2.60",), ("--i-measured=2.60",):
            self.assertIn("SWITCH THE 1.8 V OFF NOW", self.build(*words)[2], words)
        for typed in "1.70 1.709 0 1.8 1,80 1800 1.80V -2.60".split() + ["", "abc"]:
            with self.subTest(typed):
                self.assertNotIn("OFF NOW", self.build("--i-measured", typed)[2])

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
        for script, result in ("build.sh", "firmware/keyway-emu.elf"), ("build-core.sh", "console/core.js"):
            for old in self.folder.glob("ffi/target/*/release/*"):
                old.write_text("an old core")
            good, text = self.run_it(shutil.which("bash"), script, CARGO_TARGET_DIR="elsewhere")
            self.assertTrue(good, text)
            self.assertTrue((self.folder / result).read_text().endswith("the core of today\n"), script)

    def test_another_clone_on_the_cdpath(self):
        """With CDPATH set, cd can end in a folder of the same name somewhere else, for example in another clone."""
        bash = self.only_the_fake(shutil.which("bash"))
        with tempfile.TemporaryDirectory() as other:
            shutil.copytree(self.folder, pathlib.Path(other) / self.folder.name)
            inside = os.path.relpath(pathlib.Path(other) / self.folder.name, self.folder).replace(os.sep, "/")
            beside = os.path.relpath(other, self.folder.parent).replace(os.sep, "/")
            before = sorted(pathlib.Path(other).rglob("*"))
            for script in "flash.sh", "build-hw.sh", "build.sh", "build-core.sh":
                for start, cdpath, where in (f"{self.folder.name}/{script}", beside, self.folder.parent), (script, inside, self.folder):
                    with self.subTest(start=start):
                        for old in self.folder.glob("ffi/target/*/release/*"):
                            old.write_text("an old core")
                        good, text = self.run_it(bash, start, cwd=where, CDPATH=cdpath)
                        self.assertTrue(good, text)
                        self.assertEqual(sorted(pathlib.Path(other).rglob("*")), before)
                        self.assertIn("the core of today\n", [f.read_text() for f in self.folder.glob("ffi/target/*/release/*")])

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

    def test_another_window_with_other_cards(self):
        """The other window makes its cards after this one, and before this one compiles main.c."""
        for ours, wanted in {"ours": "ours", None: "../private-cards"}.items():
            good, chip, text = self.flash(CARDS="theirs", **({"KEYWAY_CARDS": ours} if ours else {}))
            self.assertTrue(good, text)
            self.assertEqual(re.findall("cards of (.*)", chip), [wanted])
            self.assertEqual((self.folder / "firmware" / "cards.h").read_text(), "cards of theirs\n")

    def test_after_a_failure(self):
        """Whatever went wrong, the chip still has the program from before, and that one can have an open lock."""
        for options, more in ((), {"BROKEN": "1"}), ((), {"NOBOARD": "1"}), ((), {"NOTARGET": "1"}), (("--h6",), {"NOBOARD": "1"}), (("--i-measured", "1.95"), {}), (("--what",), {}):
            with self.subTest(options=options, **more):
                self.old_files()
                good, chip, text = self.flash(*options, **more)
                self.assertEqual((good, chip), (False, None), text)
                self.assertRegex(text.strip().splitlines()[-1], "program from before.*F-RAM unconnected")
                self.assertNotIn("green light", text)
                self.assertEqual(list(self.folder.glob("ffi/target/flash*")), [])

    def test_written_but_not_started(self):
        """The programmer has read the firmware back, and then something goes wrong. The old program can still run."""
        good, chip, text = self.flash(NORESET="1")
        self.assertFalse(good, text)
        self.assertNotIn("green light", text)
        self.assertRegex(text.strip().splitlines()[-1], "program from before.*F-RAM unconnected")

    def test_stopped_by_a_person(self):
        """Ctrl+C, a closed window, or kill, while the programmer works."""
        for signal, number in ("INT", 130), ("TERM", 143), ("HUP", 129):
            with self.subTest(signal):
                bash = self.only_the_fake(shutil.which("bash"))
                # set -m gives flash.sh a group of its own, as a window does, so that INT doesn't hit this test
                _, text = self.run_it(bash, "-c", 'set -m; bash flash.sh; echo "ended with $?"', SIGNAL=signal)
                self.assertRegex(text, rf"(?s)program from before[^\n]*F-RAM unconnected.*ended with {number}")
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
