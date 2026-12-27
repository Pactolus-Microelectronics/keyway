"""The first lock of the F-RAM: which voltages does build-hw.sh take from a person? Only 1.71 to 1.89 V.
The script runs in an empty folder. In place of the compiler, a small script shows what it was called with.
Needs bash. Run: python tests/test_typed.py"""
import os, pathlib, re, shutil, subprocess, tempfile, unittest

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "build-hw.sh"
TOOLS = "arm-none-eabi-gcc", "arm-none-eabi-size", "cargo", "python3"


class Typed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = pathlib.Path(folder.name)
        shutil.copy(SCRIPT, cls.folder)
        (cls.folder / "ffi").mkdir()
        (cls.folder / "bin").mkdir()
        for tool in TOOLS:
            (cls.folder / "bin" / tool).write_text('#!/bin/sh\necho "TOOL $0 $*"\n', newline="\n")
            (cls.folder / "bin" / tool).chmod(0o755)

    def build(self, *options):
        """Returns (did it end well, the voltage that the compiler got or None, all words)."""
        env = {**os.environ, "PATH": str(self.folder / "bin") + os.pathsep + os.environ["PATH"]}
        r = subprocess.run([shutil.which("bash"), "build-hw.sh", *options], cwd=self.folder, env=env, capture_output=True, text=True, timeout=30)
        text = r.stdout + r.stderr
        self.assertNotIn("Compiling", text, "this was the real compiler")
        got = re.search(r"-DFRAM_HAND_MV=(\S*)", text)
        return r.returncode == 0, got and got[1], text

    def test_good_voltages(self):
        for typed, mv in ("1.71", "1710"), ("1.80", "1800"), ("1.805", "1805"), ("1.89", "1890"):
            with self.subTest(typed):
                self.assertEqual(self.build("--i-measured", typed)[:2], (True, mv))

    def test_refused(self):
        for typed in "1.70 1.709 1.891 1.90 1.98 3.00 0 1.8 1,80 1.80V 01.80 1800 -1.80".split() + ["", "1.80 "]:
            with self.subTest(typed):
                good, mv, text = self.build("--i-measured", typed)
                self.assertEqual((good, mv, "TOOL" in text), (False, None, False), text)

    def test_no_voltage(self):
        """Without a typed voltage, and in the wire test, the first lock stays closed."""
        for options in (), ("--h6",):
            with self.subTest(options):
                self.assertEqual(self.build(*options)[:2], (True, None))


if __name__ == "__main__":
    unittest.main()
