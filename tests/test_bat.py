#!/usr/bin/env python3
"""Do the .bat files work by double-click? They run from cmd, in a folder with a space, an ş, an & and
brackets in its name, with a fake serial port. Windows only. Run: python tests/test_bat.py"""
import http.client
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SYSTEM = os.path.join(os.environ.get("SystemRoot", ""), "System32")
STORE = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WindowsApps")  # python.exe and python3.exe here only open the Store
PYTHON = str(pathlib.Path(sys.executable).parent)


@unittest.skipUnless(os.name == "nt", "the .bat files are for Windows")
class DoubleClick(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = pathlib.Path(tempfile.mkdtemp())
        cls.folder = cls.temp / "Keyway ş & co (1)"
        # only what git knows: the builds next to it can hold private cards
        for name in subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\n"):
            if name and (ROOT / name).is_file():
                (cls.folder / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / name, cls.folder / name)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.temp, ignore_errors=True)

    def setUp(self):
        """A new free port right before each test: Windows gives these numbers to other programs too."""
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]

    def env(self, fake="COM3=bluetooth COM5=cp2102", path=None):
        env = {**os.environ, "PYTHONPATH": str(self.folder / "tests" / "fake"), "KW_FAKE": fake, "PYTHONIOENCODING": "utf-8"}
        if path is not None:
            env["PATH"] = os.pathsep.join([SYSTEM, *path])
        return env

    def line(self, bat, args=""):
        """What Windows does for a double-click."""
        return f'cmd /s /c ""{self.folder / bat}" {args}"'

    def click(self, bat, args="", **env):
        r = subprocess.run(self.line(bat, args), stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=60, env=self.env(**env), cwd=self.temp)
        return r.returncode, r.stdout + r.stderr

    def start(self, **env):
        p = subprocess.Popen(self.line("start.bat", f"--quiet --http {self.port}"), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", env=self.env(**env), cwd=self.temp)

        def stop():
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
            p.stdout.close()
            p.wait()
        self.addCleanup(stop)
        said = []
        for line in p.stdout:
            said.append(line)
            if line.startswith("Now try this"):
                return "".join(said)
        self.fail("start.bat ended: " + "".join(said))

    def test_the_whole_show(self):
        said = self.start()
        self.assertIn("Found the CP2102 on COM5.", said)
        self.assertIn("real board on COM5", said)
        where = f"--http {self.port}"
        code, said = self.click("break.bat", where)
        self.assertEqual((code, said.count(" -> ")), (0, 5), said)
        self.assertIn("DOES NOT FIT", said)
        code, said = self.click("heal.bat", where)
        self.assertIn("Repaired: EXPO", said)
        code, said = self.click("check.bat", where)
        self.assertEqual((code, said.count("  fits")), (0, 4), said)

    def test_odd_folder_names(self):
        for name in "100% Keyway", "50% off 20% more", "a^b", "wow! it's {new}":
            folder = self.temp / name
            folder.mkdir()
            for bat in "keyway.bat", "start.bat", "break.bat", "heal.bat", "check.bat":
                shutil.copy(self.folder / bat, folder)
            (folder / "keyway.py").write_text("import sys; print('here:', *sys.argv[1:])")
            for bat in "start.bat", "break.bat", "heal.bat", "check.bat":
                code, said = self.click(f"../{name}/{bat}", "--http 1234")
                self.assertEqual(code, 0, said)
                self.assertRegex(said, "here: " + bat[:-4] + " .*--http 1234")

    def test_heal_before_start(self):
        code, said = self.click("heal.bat", f"--http {self.port}")
        self.assertEqual(code, 1)
        self.assertIn("Keyway isn't running. Start it first", said)

    def test_port_busy(self):
        code, said = self.click("start.bat", f"--quiet --http {self.port}", fake="COM5=busy")
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", said)

    def test_without_pyserial_the_page_plays_the_board(self):
        said = self.start(fake="missing")
        self.assertIn("-m pip install pyserial", said)
        self.assertIn("practice board", said)
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/")
        self.assertEqual(c.getresponse().status, 200)
        c.close()

    def test_python_without_the_launcher(self):
        code, said = self.click("check.bat", f"--http {self.port}", path=[PYTHON, STORE])
        self.assertIn("Keyway isn't running", said)

    def test_a_python_that_is_a_bat_file(self):
        """pyenv-win puts a python.bat first on the path. Without call, cmd never comes back from another .bat file."""
        shim = self.temp / "shims"
        shim.mkdir()
        (shim / "python.bat").write_text(f'@echo off\n"{sys.executable}" %*\n')
        for name in "Keyway", "100% Keyway", "a^b", "c & d (1)", "wow! it's {new}":
            folder = self.temp / ("shim " + name)
            folder.mkdir()
            for bat in "keyway.bat", "heal.bat":
                shutil.copy(self.folder / bat, folder)
            (folder / "keyway.py").write_text("import sys; print('here:', *sys.argv[1:]); sys.exit(3)")
            with self.subTest(name):
                code, said = self.click(f"../{folder.name}/heal.bat", "--http 1234", path=[str(shim), STORE])
                self.assertIn("here: heal --http 1234", said)
                self.assertRegex(said, r"(?s)here: .*\n.+")  # the window waits: pause has its line after ours
                self.assertEqual(code, 3, said)

    def test_only_the_store(self):
        start = time.monotonic()
        code, said = self.click("check.bat", path=[STORE])
        self.assertEqual(code, 1)
        self.assertIn("Please install Python 3.9 or newer from python.org", said)
        self.assertNotIn("Microsoft Store", said)
        self.assertLess(time.monotonic() - start, 20)


if __name__ == "__main__":
    unittest.main(warnings="ignore")
