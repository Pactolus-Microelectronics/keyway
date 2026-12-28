#!/usr/bin/env python3
"""Does keyway.py survive a bad day? A fake serial port does the harm: tests/fake/serial.
Needs Node.js, and no board. Run: python tests/test_keyway.py"""
import argparse
import atexit
import contextlib
import http.client
import http.server
import io
import json
import os
import pathlib
import queue
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
FAKE = ROOT / "tests" / "fake"
sys.path[:0] = [str(FAKE), str(ROOT), str(ROOT / "tests")]
import keyway  # noqa: E402
import serial  # noqa: E402
from side_by_side import main  # noqa: E402

assert pathlib.Path(serial.__file__).parent == FAKE / "serial", "these tests must never open a real port"
CARD = (ROOT / "cards" / "teamgroup-6000.spd").read_bytes()
LONG = 30  # seconds. Only a hang takes so long: a fresh computer on GitHub is slow at first
# An alarm of a test must never look like a real one, or end one. So the tests have a file of their own.
REAL_FILE, FOLDER = keyway.Supply.FILE, pathlib.Path(tempfile.mkdtemp())
keyway.Supply.FILE = FOLDER / "alarm.json"
atexit.register(shutil.rmtree, FOLDER, True)
LAPTOP = "COM3=bluetooth COM4=bluetooth COM5=cp2102 COM6=bluetooth"
NOW = "Switch the 1.8 V off now: pull the board's Mini-USB cable, or switch the stick off."


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def soon(true, seconds=3.0):
    """Waits until true() is true. Returns the seconds that it took, or fails."""
    start = time.monotonic()
    while not true():
        if time.monotonic() - start > seconds:
            raise AssertionError(f"this didn't happen within {seconds} s")
        time.sleep(0.005)
    return time.monotonic() - start


def real_file():
    return REAL_FILE.read_bytes() if REAL_FILE.is_file() else None


def setUpModule():
    global found
    found = real_file()


def tearDownModule():
    assert real_file() == found, "a test has changed the real file of the alarm"


class Page:
    """A page that listens. Like a browser, it opens the stream again when it ends."""

    def __init__(self, port):
        self.port, self.heard, self.streams, self.supply = port, [], 0, []
        threading.Thread(target=self.listen, daemon=True).start()
        soon(lambda: self.streams)

    def listen(self):
        while True:
            try:
                c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
                c.request("GET", "/api/events")
                r = c.getresponse()
                self.streams += 1
                for line in r:
                    if line.startswith(b"data: "):
                        message = json.loads(line[6:])
                        (self.supply if "supply" in message else self.heard).append(message)  # what is known about the voltage has its own tests
            except OSError:
                return
            time.sleep(0.1)


class Bench(unittest.TestCase):
    def setUp(self):
        keyway.Supply.FILE.unlink(missing_ok=True)

    def begin(self, ports=LAPTOP, **options):
        serial.world.__init__(ports)
        self.a = argparse.Namespace(**{"port": None, "emu": False, "practice": False, "http": free_port(), **options})
        self.said = io.StringIO()
        said = contextlib.redirect_stdout(self.said)
        said.__enter__()
        self.addCleanup(said.__exit__, None, None, None)
        self.hub, server = keyway.opened(self.a)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(self.hub.board.close)
        self.world = serial.world
        return self.world.board

    def ask(self, line):
        return keyway.post(self.a, line)

    def request(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.a.http, timeout=5)
        c.request(method, path, body, {k.replace("_", "-"): v for k, v in headers.items()})
        r = c.getresponse()
        return r.status, r.headers, r.read()

    def trouble(self, ports, **options):
        """The one sentence that ends the program."""
        with self.assertRaises(SystemExit) as e:
            self.begin(ports, **options)
        self.assertNotIn("\n", str(e.exception))
        return str(e.exception)

    def healthy(self):
        self.assertEqual(self.ask("plug 1"), {"r": "plug", "s": 1})
        self.assertEqual(bytes.fromhex(self.ask("dump 8")["hex"]), CARD)


class Finding(Bench):
    def test_takes_the_cp2102_and_never_touches_bluetooth(self):
        self.begin()
        self.healthy()
        self.assertIn("Found the CP2102 on COM5.", self.said.getvalue())
        self.assertEqual(set(self.world.opened), {"COM5"})

    def test_without_a_board_the_page_plays_it(self):
        self.begin("COM3=bluetooth COM4=bluetooth")
        self.assertEqual(self.hub.board.kind, "practice")
        self.assertIn("No CP2102 is plugged in", self.said.getvalue())
        self.assertEqual(self.world.opened, [])

    def test_practice_leaves_the_board_alone(self):
        self.begin(practice=True)
        self.assertEqual((self.hub.board.kind, self.world.opened), ("practice", []))

    def test_asks_when_there_are_several(self):
        for typed in "7", "com7", "COM7":
            with mock.patch("builtins.input", side_effect=["", "COM3", typed]):
                self.begin("COM3=bluetooth COM5=cp2102 COM7=cp2102")
            self.assertEqual(self.world.opened, ["COM7"])

    def test_several_and_nobody_to_ask(self):
        with mock.patch("builtins.input", side_effect=EOFError):
            self.assertIn("say which one is the board, for example --port COM5", self.trouble("COM5=cp2102 COM7=cp2102"))

    def test_one_plain_sentence_for_each_trouble(self):
        self.assertIn("COM5 is busy", self.trouble("COM5=busy", port="COM5"))
        self.assertIn("COM9 isn't there", self.trouble(LAPTOP, port="COM9"))
        self.assertIn("The board is silent", self.trouble("COM5=silent", port="COM5"))
        self.assertIn("it is rubbish", self.trouble("COM5=rubbish", port="COM5"))
        self.assertIn("it isn't Keyway", self.trouble("COM5=stranger", port="COM5"))
        self.assertEqual(serial.world.open, {})  # and the port is free again

    def test_a_driver_that_is_not_ready_is_not_busy(self):
        for number in 22, 31:  # the device doesn't know this command, and it isn't working
            self.assertIn("COM5 isn't ready", self.trouble(f"COM5={number}", port="COM5"))
        for number in 5, 32:  # access denied, and another program uses it
            self.assertIn("COM5 is busy", self.trouble(f"COM5={number}", port="COM5"))

    def test_without_pyserial(self):
        env = {**os.environ, "PYTHONPATH": str(FAKE), "KW_FAKE": "missing"}
        r = subprocess.run([sys.executable, str(ROOT / "keyway.py"), "start", "--port", "COM5", "--http", str(free_port())], env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual((r.returncode, r.stdout), (1, ""))
        self.assertRegex(r.stderr, r'^The real board needs pyserial. Please run this once: .*python.* -m pip install pyserial\n$')

    def test_a_second_keyway_on_the_same_page_port(self):
        self.begin()
        self.assertIn("already running", self.trouble(LAPTOP, http=self.a.http))


class Faults(Bench):
    def test_half_a_line_in_the_board_from_before(self):
        serial.world.__init__(LAPTOP)
        port = serial.Serial("COM5")
        port.write(b"poke 85")
        port.close()
        board = serial.world.board
        with mock.patch.object(serial.world, "__init__", lambda *_: None):
            self.begin()
        self.assertIs(self.world.board, board)
        self.healthy()

    def test_no_answer_waits_for_the_timeout_of_a_read(self):
        """On Windows, a read of 4,096 bytes holds an answer of 30 bytes back until its time is over."""
        self.begin()
        for i in range(20):
            self.ask("src")
        self.assertEqual(self.world.held_back, 0)

    def test_cable_pulled_in_the_middle_of_a_line(self):
        board = self.begin()
        page = Page(self.a.http)
        board.plan = [(b'"hex":"', "pull")]
        start = time.monotonic()
        r = self.ask("dump 8")
        self.assertLess(time.monotonic() - start, 1)
        self.assertEqual((r["r"], r["m"], r["lost"]), ("err", keyway.PULLED, "reconnects"))
        soon(lambda: any(m.get("lost") for m in page.heard))
        self.assertIn("lost", self.ask("check"))  # still out: an answer at once, in plain words
        streams = page.streams
        self.world.ports["COM5"] = "cp2102"
        soon(lambda: not self.hub.board.why)
        soon(lambda: page.streams > streams)  # a new stream: the page shows the board again
        self.healthy()
        self.assertEqual(self.hub.counts, {"reconnects": 1, "restarts": 0})

    def test_cable_pulled_while_nothing_happens(self):
        self.begin()
        page = Page(self.a.http)
        self.world.pull("COM5")
        soon(lambda: any(m.get("lost") for m in page.heard), 1)

    def test_a_page_that_opens_while_the_cable_is_out(self):
        self.begin()
        self.world.pull("COM5")
        soon(lambda: self.hub.board.why)
        page = Page(self.a.http)
        soon(lambda: any(m.get("lost") for m in page.heard), 1)

    def test_five_pulls(self):
        board = self.begin()
        for i in range(5):
            board.plan = [(b"~", "pull")]
            self.assertEqual(self.ask("check")["r"], "err")
            self.world.ports["COM5"] = "cp2102"
            soon(lambda: not self.hub.board.why)
        self.healthy()
        self.assertEqual(self.hub.counts["reconnects"], 5)

    def test_another_usb_socket_gives_another_number(self):
        self.begin("COM5=cp2102 COM9=cp2102", port="COM5")
        self.world.pull("COM5")
        with mock.patch.object(keyway, "cp2102", wraps=keyway.cp2102) as look:
            soon(lambda: look.call_count > 2, 10)  # Keyway has looked for the board again and again
        self.assertNotIn("COM9", self.world.opened)  # it was there before, so it is something else
        self.world.ports["COM7"] = "cp2102"
        soon(lambda: not self.hub.board.why)
        self.assertEqual(self.hub.board.name, "COM7")
        self.healthy()

    def test_restart_in_the_middle_of_an_answer(self):
        board = self.begin()
        self.ask("poke 854 00")
        board.plan = [(b"~crc 1", "restart")]
        r = self.ask("check")
        self.assertEqual((r["r"], r["m"], r["lost"]), ("err", keyway.RESTART, "restarts"))
        soon(lambda: not self.hub.board.why)
        self.healthy()
        self.assertEqual(self.hub.counts, {"reconnects": 0, "restarts": 1})


class Button(Bench):
    """The blue button: the board runs commands by itself, and says ~press before each one."""

    def test_a_press_just_before_a_command(self):
        self.begin()
        page = Page(self.a.http)
        self.world.open["COM5"].push(serial.PRESS)
        soon(lambda: len(page.heard) == 6)
        self.assertEqual([m["line"] for m in page.heard], serial.PRESS.decode().splitlines())  # the page hears all of it
        self.assertTrue(self.hub.answers.empty())
        self.assertEqual(self.ask("check")["ok"], 15)

    def test_a_press_between_a_command_and_its_answer(self):
        board = self.begin()
        for command in "check", "heal", "map":
            board.plan = [(b"", serial.PRESS)]
            answer = self.ask(command)
            self.assertEqual(answer["r"], command)
            self.assertNotEqual((answer.get("ok"), answer.get("repairs")), (11, None))
            self.assertNotEqual(answer.get("repairs"), 7)

    def test_half_a_press_before_a_restart(self):
        board = self.begin()
        board.plan = [(b"", b'~press heal\n~fram r 0020{"r":"boot"}\n')]
        self.assertEqual(self.ask("check")["m"], keyway.RESTART)
        soon(lambda: not self.hub.board.why)
        self.assertEqual(self.ask("check")["ok"], 15)

    def test_half_a_press_before_a_pulled_cable(self):
        self.begin()
        self.world.open["COM5"].push(b"~press heal\n~fram r 0020")
        soon(lambda: self.hub.pressed)
        self.world.pull("COM5")
        soon(lambda: self.hub.board.why)
        self.world.ports["COM5"] = "cp2102"
        soon(lambda: not self.hub.board.why)
        self.assertEqual(self.ask("check")["ok"], 15)

    def test_noise_in_a_press(self):
        """The page waits for the end of the press too. So it gets an end, and not half an answer."""
        self.begin()
        page = Page(self.a.http)
        self.world.open["COM5"].push(b'~press heal\n{"r":"heal","bro\xffken":4}\n')
        soon(lambda: len(page.heard) == 2)
        self.assertEqual(json.loads(page.heard[1]["line"])["r"], "err")
        self.assertTrue(self.hub.answers.empty())
        self.assertEqual(self.ask("check")["ok"], 15)


class Noise(Bench):
    def test_noise_in_the_first_hello(self):
        serial.world.__init__(LAPTOP)
        begin = serial.Board.__init__

        def noisy(board):
            begin(board)
            board.plan = [(b'{"r":"hello"', b"\xff")]
        with mock.patch.object(serial.Board, "__init__", noisy):
            self.begin()
        self.healthy()

    def test_a_window_that_stands_still(self):
        """In the old Windows console, a click into the window stops every print until the selection ends."""
        self.begin()
        free, window = threading.Event(), mock.Mock()
        window.write.side_effect = lambda _: free.wait(20) and None
        with contextlib.redirect_stdout(window):
            self.world.pull("COM5")
            soon(lambda: self.hub.board.why)
            self.world.ports["COM5"] = "cp2102"
            soon(lambda: not self.hub.board.why)
            self.healthy()
            free.set()

    def test_a_window_that_is_gone(self):
        self.begin()
        with contextlib.redirect_stdout(mock.Mock(write=mock.Mock(side_effect=OSError("closed")))):
            for _ in range(2):
                self.world.pull("COM5")
                soon(lambda: self.hub.board.why)
                self.world.ports["COM5"] = "cp2102"
                soon(lambda: not self.hub.board.why)
        self.healthy()

    def silent(self):
        self.world.board.plan = [(b'"ok"', "sleep")]
        self.assertIn("didn't answer", self.ask("check")["m"])

    def test_silent_because_the_board_has_no_power(self):
        """Its own cable was pulled, and the CP2102 stayed in. When the power is back, the board says boot."""
        board = self.begin()
        self.silent()
        write, starts = serial.Serial.write, [b'{"r":"boot"}\n']

        def with_power(port, data):
            if starts:  # it says boot once, whenever Keyway tries again
                port.push(starts.pop())
            return write(port, data)
        with mock.patch.object(serial.Serial, "write", with_power):
            board.asleep = False
            soon(lambda: not self.hub.board.why, 10)
        self.assertEqual(self.hub.counts, {"reconnects": 0, "restarts": 1})

    def test_silent_and_then_the_cable_is_pulled(self):
        board = self.begin()
        self.silent()
        self.world.pull("COM5")
        soon(lambda: self.hub.board.count, 10)  # Keyway has noticed that the port is gone
        board.asleep = False
        self.world.ports["COM5"] = "cp2102"
        soon(lambda: not self.hub.board.why, 5)
        self.assertEqual(self.hub.counts, {"reconnects": 1, "restarts": 0})

    def test_the_board_falls_asleep_and_wakes_up(self):
        board = self.begin()
        board.plan = [(b'"ok"', "sleep")]
        self.assertEqual(self.ask("check")["m"], "The board didn't answer within 3 seconds.")
        self.assertEqual(self.ask("check")["m"], keyway.SILENT)
        board.asleep = False
        soon(lambda: not self.hub.board.why, 5)
        self.healthy()

    def test_rubbish_in_a_line(self):
        board = self.begin()
        page = Page(self.a.http)
        for noise in b"\xff\xfe\x00\x80", b'"', b"\n", b"<script>alert(1)</script>\n", b"\r\n{\n":
            with self.subTest(noise):
                board.plan = [(b'{"r":"check","ok":15,"calc":[', noise)]
                self.assertEqual(self.ask("check")["r"], "err")
                soon(lambda: not self.hub.board.why, 5)
                self.healthy()
        for m in page.heard:
            if "line" in m and m["line"].startswith("{"):
                json.loads(m["line"])  # the page never sees a broken answer

    def test_a_line_that_no_parser_likes(self):
        board = self.begin()
        for noise in b"[" * 8000 + b"\n", b"\xff" * 30:
            board.plan = [(b'{"r":', noise)]
            start = time.monotonic()
            self.assertIn("broken line", self.ask("map")["m"])
            self.assertLess(time.monotonic() - start, 2)  # at once, not after a timeout
            self.healthy()

    def test_windows_stumbles_while_the_cable_comes_back(self):
        """While Windows sets up a new USB device, the list of the ports can fail."""
        self.begin()
        self.world.pull("COM5")
        soon(lambda: self.hub.board.why)
        with mock.patch("serial.tools.list_ports.comports", side_effect=OSError("no more data")) as look:
            soon(lambda: look.call_count > 1, 10)
            self.world.ports["COM5"] = "cp2102"
            soon(lambda: not self.hub.board.why)
        self.healthy()

    def test_windows_lists_the_board_before_it_has_a_name(self):
        self.begin()
        self.world.pull("COM5")
        soon(lambda: self.hub.board.why)
        half = [mock.Mock(device=x, vid=0x10C4, pid=0xEA60) for x in (None, "", "COM5")]
        with mock.patch("serial.tools.list_ports.comports", return_value=half) as look:
            soon(lambda: look.call_count > 1, 10)
        self.world.ports["COM5"] = "cp2102"
        soon(lambda: not self.hub.board.why)
        self.healthy()

    def test_the_port_is_closed_while_another_thread_reads(self):
        """Then pyserial can raise a TypeError, because its buffers are gone."""
        self.begin()
        with mock.patch.object(serial.Serial, "read", side_effect=TypeError("byref() argument must be a ctypes instance")):
            soon(lambda: self.hub.board.why)
        soon(lambda: not self.hub.board.why)
        self.healthy()

    def test_a_line_without_an_end(self):
        board = self.begin()
        board.plan = [(b'"calc":[', b"A" * 100_000)]
        self.assertEqual(self.ask("check")["m"], keyway.RUBBISH)
        soon(lambda: not self.hub.board.why, 6)
        self.healthy()

    def test_closing_ends_the_link_for_good(self):
        self.begin()
        self.hub.board.close()
        time.sleep(0.8)
        self.assertEqual((self.world.open, len(self.world.opened)), ({}, 1))


class Driver(Bench):
    """The driver of the CP2102 can hang. Then pyserial waits without a limit, in a read, in a write and in close."""

    def hangs(self, call, *more):
        board = self.begin()
        page = Page(self.a.http)
        with mock.patch.object(keyway.Wire, "HANGS", 5):
            self.world.stuck = {call, *more}
            begin = time.monotonic()
            self.assertEqual(self.ask("check")["r"], "err")
            self.assertEqual(self.ask("check")["r"], "err")
            self.assertLess(time.monotonic() - begin, 5)  # nobody waits for a driver that hangs
            if more:
                soon(lambda: page.heard[-1:] == [{"lost": True, "why": keyway.HUNG}], 9)
                self.assertIn("restart Keyway", self.ask("check")["m"])
            self.world.stuck = set()
            self.world.free.set()
            board.half = b""
            soon(lambda: not self.hub.board.why, 9)
        self.healthy()

    def test_a_write_that_never_comes_back(self):
        self.hangs("write")

    def test_a_write_and_a_close_that_never_come_back(self):
        self.hangs("write", "close")

    def test_a_read_that_never_comes_back(self):
        self.hangs("read", "close")

    def test_the_end_does_not_wait_for_the_driver(self):
        self.begin()
        self.world.stuck = {"close"}
        begin = time.monotonic()
        self.hub.board.close()
        self.assertLess(time.monotonic() - begin, 7)


class Chip(keyway.Emulator):
    """The class for QEMU, with the practice board in place of QEMU."""

    def __init__(self):
        self.s, there = socket.socketpair()
        self.s.settimeout(0.1)
        board = serial.Board()

        def kill():
            with contextlib.suppress(OSError):
                there.shutdown(socket.SHUT_RDWR)
        self.q = mock.Mock(kill=kill)

        def play():
            with contextlib.suppress(OSError):
                while data := there.recv(4096):
                    there.sendall(board.heard(data)[0])
            there.close()
            board.node.kill()
            board.node.wait()
        threading.Thread(target=play, daemon=True).start()


class Emulated(Bench):
    def begin(self):
        with mock.patch.object(keyway, "Emulator", Chip):
            return super().begin("", emu=True)

    def test_an_emulator_that_ends_is_not_a_cable(self):
        self.begin()
        page = Page(self.a.http)
        self.healthy()
        self.hub.board.link.q.kill()
        soon(lambda: page.heard and "lost" in page.heard[-1])
        self.assertEqual(page.heard[-1]["why"], "The emulator stopped: Keyway starts a new one by itself.")
        soon(lambda: not self.hub.board.why)
        self.healthy()
        self.assertEqual(self.hub.counts, {"reconnects": 0, "restarts": 1})
        self.assertNotIn("cable", self.said.getvalue())

    def test_a_rehearsal_with_an_emulator_that_ends(self):
        links, sent = [], []

        class Short(Chip):
            def __init__(self):
                super().__init__()
                links.append(self)

            def write(self, data):
                sent.append(data)
                if len(sent) == 100:  # in the second show: one has about 80 commands
                    self.q.kill()
                super().write(data)
        said = io.StringIO()
        with mock.patch.object(keyway, "Emulator", Short), contextlib.redirect_stdout(said), only(3):
            code = keyway.rehearse(argparse.Namespace(port=None, emu=True, practice=False, http=free_port(), minutes=10))
        self.assertEqual((code, len(links)), (0, 2), said.getvalue())
        self.assertRegex(said.getvalue(), r"0 errors \| 0 reconnects \| 1 restarts")
        self.assertNotRegex(said.getvalue(), "cable|reset|supply")


class Together(Bench):
    """The page, a script and another script want something at the same time."""

    def test_the_next_command_comes_after_the_last_answer(self):
        """The page gives each answer to the command before it. Here, the news for the page is slow."""
        self.begin()
        page, tell = Page(self.a.http), self.hub.tell

        def slow(message):
            time.sleep(0.05 if "{" in str(message.get("line")) else 0)
            tell(message)
        with mock.patch.object(self.hub, "tell", slow):
            both = [threading.Thread(target=lambda c=c: [self.ask(c) for _ in range(5)]) for c in ("map", "src")]
            [t.start() for t in both]
            [t.join() for t in both]
        soon(lambda: len([m for m in page.heard if "{" in str(m.get("line"))]) == 10)
        order = [m.get("cmd") or json.loads(m["line"])["r"] for m in page.heard if "cmd" in m or m["line"].startswith("{")]
        self.assertEqual(order[::2], order[1::2])

    def files(self, n, how):
        """Two files at once, n times: both must arrive whole, one after the other."""
        self.begin()
        for i in range(n):
            one = ['ofp = "0.1"', "[[profile]]", 'name = "ONE%05d"' % i, "speed = 6000", "cl = 38", "trcd = 38", "trp = 38", "tras = 78", "vdd_mv = 1250"]
            two = [x.replace("ONE", "TWO").replace("6000", "5600").replace("= 38", "= 40").replace("78", "84") for x in one]
            errors, cards = [], []

            def send(put, lines):
                try:
                    put(lines)
                except BaseException as e:
                    errors.append(repr(e))
            both = [threading.Thread(target=send, args=x) for x in ((self.script, one), (how, two))]
            [t.start() for t in both]
            [t.join() for t in both]
            self.assertEqual(errors, [])
            cards = self.ask("file")["text"].replace(" ", "")
            for x in one, two:
                if x[2].replace(" ", "") in cards:
                    self.assertTrue(all(line.replace(" ", "") in cards for line in x), cards)
                    break
            else:
                self.fail(cards)

    def script(self, lines):
        keyway.put_file(self.a, "\n".join(lines), "write")

    def page(self, lines):
        """As sendFile in console/app.js does it."""
        c = http.client.HTTPConnection("127.0.0.1", self.a.http, timeout=10)
        c.request("POST", "/api/cmd", "\n".join(["src", *("src " + x for x in lines), "write"]), {"Origin": f"http://localhost:{self.a.http}"})
        r = json.loads(c.getresponse().read())
        c.close()
        self.assertEqual((r["r"], r.get("err")), ("write", 0), r)

    def test_two_scripts_send_a_file(self):
        self.files(15, self.script)

    def test_the_page_and_a_script_send_a_file(self):
        self.files(15, self.page)

    def test_a_very_large_file(self):
        """The server takes 100,000 bytes at most, and the board 2,048. The board says it better."""
        self.begin()
        with self.assertRaises(SystemExit) as e:
            keyway.put_file(self.a, "\n".join(["x" * 100] * 3000), "write")
        self.assertIn("too long for the board", str(e.exception))

    def test_a_file_stops_at_the_first_error(self):
        """What comes after it would make another file."""
        board = self.begin()
        long = "\n".join(["src", *["src " + "x" * 400] * 9, "write"])
        self.assertIn("too long", self.ask(long)["m"])
        self.assertEqual((board.commands[-1][:5], "write" in board.commands), ("src x", False))


class Sentences(unittest.TestCase):
    def test_the_whole_command_runs_every_class(self):
        """The classes stand by hand in the last line, the slowest ones first. One that is missing there would never run, and nobody would see it."""
        listed = re.findall(r"\w+", pathlib.Path(__file__).read_text("utf-8").rstrip().rsplit("main(__file__", 1)[1])
        tests = {name for name, c in globals().items() if isinstance(c, type) and issubclass(c, unittest.TestCase) and any(x.startswith("test_") for x in dir(c))}
        self.assertEqual(sorted(listed), sorted(tests))

    """Commands of the second window that can't work: one sentence, and no traceback."""

    def run_keyway(self, *args):
        env = {**os.environ, "PYTHONPATH": str(FAKE), "KW_FAKE": "COM5=busy"}
        r = subprocess.run([sys.executable, str(ROOT / "keyway.py"), *args], env=env, capture_output=True, text=True, timeout=30)
        self.assertNotIn("Traceback", r.stderr)
        self.assertNotEqual(r.returncode, 0)
        return r.stderr

    def test_a_page_port_that_cannot_be(self):
        for port in "99999", "80", "-1", "x":
            self.assertIn("a number from 1024 to 65535", self.run_keyway("start", f"--http={port}"))

    def test_another_program_answers(self):
        class Other(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *_):
                pass
        with http.server.HTTPServer(("127.0.0.1", 0), Other) as s:
            threading.Thread(target=s.serve_forever, daemon=True).start()
            self.assertIn("Another program answers", self.run_keyway("check", "--http", str(s.server_port)))
            s.shutdown()

    def test_a_file_that_cannot_be_saved(self):
        a = argparse.Namespace(http=0, save=str(ROOT / "no such folder" / "x.toml"))
        with mock.patch.object(keyway, "ask", return_value={"r": "file", "text": "x"}), self.assertRaises(SystemExit) as e:
            keyway.do_file(a)
        self.assertIn("I can't save", str(e.exception))

    def test_a_command_that_powershell_understands_too(self):
        self.assertEqual(keyway.pip(r"C:\Python\python.exe"), r"C:\Python\python.exe -m pip install pyserial")
        self.assertEqual(keyway.pip(r"C:\My Python\python.exe"), r'"C:\My Python\python.exe" -m pip install pyserial')


class Practice(Bench):
    def test_the_page_plays_the_board(self):
        """The page gets the command, sends the answer back, and hears nothing twice."""
        self.begin("")
        self.assertIn(f"open http://localhost:{self.a.http} first", self.ask("check")["m"])
        page, answer = Page(self.a.http), {}
        t = threading.Thread(target=lambda: answer.update(self.ask("check")))
        t.start()
        soon(lambda: {"do": "check"} in page.heard)
        c = http.client.HTTPConnection("127.0.0.1", self.a.http, timeout=5)
        c.request("POST", "/api/answer", '{"r":"check","ok":15}')
        c.getresponse().read()
        c.close()
        t.join()
        self.assertEqual(answer, {"r": "check", "ok": 15})
        self.assertEqual(page.heard, [{"cmd": "check", "from": "script"}, {"do": "check"}])


    def test_two_tabs(self):
        """Only the newest one plays the board. With two answers for each command, the second would go to the next one."""
        self.begin("")
        pages = Page(self.a.http), Page(self.a.http)
        with mock.patch.object(self.hub.board, "PATIENCE", 0.3):
            self.ask("check")
        self.assertEqual([{"do": "check"} in p.heard for p in pages], [False, True])


def only(shows):
    """keyway.show, but somebody presses Ctrl+C after so many shows. So a test needs no time, however slow this computer is."""
    begun, show = [], keyway.show

    def one(ask):
        if len(begun) == shows:
            raise KeyboardInterrupt
        begun.append(ask)
        return show(ask)
    return mock.patch.object(keyway, "show", one)


class Rehearsing(Bench):
    def rehearse(self, seconds=4, plan=(), disguise=None, during=None, change=None, shows=None):
        """Returns the exit code, the counts of the last line, and the whole text. With shows, the seconds don't matter."""
        if shows:
            with only(shows):
                return self.rehearse(600, plan, disguise, during, change)
        serial.world.__init__(LAPTOP)
        begin, said = serial.Board.__init__, io.StringIO()

        def with_faults(board):
            begin(board)
            board.plan = list(plan)
            board.disguise.update(disguise or {})
            if change:
                run = board.run
                board.run = lambda line: change(run, line)
        a = argparse.Namespace(port=None, emu=False, practice=False, http=free_port(), minutes=seconds / 60)
        if during:
            threading.Thread(target=during, daemon=True).start()
        with mock.patch.object(serial.Board, "__init__", with_faults), contextlib.redirect_stdout(said):
            code = keyway.rehearse(a)
        text = said.getvalue()
        counts = {k: int(n) for n, k in re.findall(r"(\d+) (shows|errors|reconnects|restarts)", text.splitlines()[-1])}
        return code, counts, text


class Rehearsal(Rehearsing):
    def test_a_good_day(self):
        code, n, text = self.rehearse(3)
        self.assertGreater(n.pop("shows"), 0)
        self.assertEqual((code, n), (0, {"errors": 0, "reconnects": 0, "restarts": 0}), text)
        self.assertRegex(text.splitlines()[-1], r"^Keyway rehearsal \| .* \| COM5 \| 0\.\d minutes \| \d+ shows \| \d+ commands \| .* \| slowest answer \d+ ms \(\w+\)$")
        self.assertEqual(serial.world.open, {})

    def test_a_pulled_cable_counts_as_a_reconnect(self):
        def hand():
            soon(lambda: "COM5" not in serial.world.ports, 20)
            time.sleep(0.5)
            serial.world.ports["COM5"] = "cp2102"
        code, n, text = self.rehearse(plan=[(b'{"r":"heal"', "pull")], during=hand, shows=3)
        self.assertGreater(n.pop("shows"), 0)
        self.assertEqual((code, n), (0, {"errors": 0, "reconnects": 1, "restarts": 0}), text)

    def test_a_restart_counts_as_a_restart(self):
        code, n, text = self.rehearse(plan=[(b"~crc 3", "restart")], shows=3)
        self.assertEqual((code, n["errors"], n["reconnects"], n["restarts"]), (0, 0, 0, 1), text)

    def test_the_blue_button_is_not_an_error(self):
        """In every second show, somebody presses the button before the card is read, and the card changes."""
        reads = []

        def change(run, line):
            if line == b"read":
                reads.append(line)
                if len(reads) % 2:
                    run(b"poke 780 %02X" % (CARD[780] ^ 0xFF))
                    return serial.PRESS + run(line)
            return run(line)
        code, n, text = self.rehearse(change=change, shows=4)
        self.assertGreater(n["shows"], 0)
        self.assertEqual((code, n["errors"], n["reconnects"], n["restarts"]), (0, 0, 0, 0), text)
        self.assertRegex(text.splitlines()[-1], r" \| [1-9]\d* shows disturbed by the blue button$")

    def test_the_button_does_not_excuse_a_broken_line(self):
        code, n, text = self.rehearse(3, plan=[(b'{"r":"heal",', serial.PRESS + b"\n")])
        self.assertEqual((code, n["errors"]), (1, 1), text)

    def test_a_broken_line_is_an_error(self):
        code, n, text = self.rehearse(3, plan=[(b'{"r":"heal",', b"\n")])
        self.assertEqual((code, n["errors"], n["reconnects"], n["restarts"]), (1, 1, 0, 0), text)

    def test_a_wrong_result_is_an_error(self):
        """The board says that all is well, but one byte of the card isn't."""
        code, n, text = self.rehearse(2, disguise={b'"hex":"' + CARD[:1].hex().upper().encode(): b'"hex":"FF'})
        self.assertEqual((code, n["shows"]), (1, 0))
        self.assertGreater(n["errors"], 0)
        self.assertLess(len(text.splitlines()), 40)  # and it doesn't fill the window

    def test_letters_that_go_missing(self):
        """What is left of a dump can still be JSON."""
        code, n, text = self.rehearse(2, disguise={b'"hex":"' + CARD[:4].hex().upper().encode(): b'"hex":"'})
        self.assertEqual((code, n["shows"]), (1, 0))
        self.assertIn("Error 1: dump: 1020 bytes came", text)

    def test_a_cable_that_stays_out_is_not_a_good_day(self):
        code, n, text = self.rehearse(3, plan=[(b'{"r":"heal"', "pull")])
        self.assertEqual((code, n["errors"], n["reconnects"]), (1, 1, 0), text)
        self.assertIn("The board isn't back", text)

    def high(self, top):
        """A rehearsal with a board that measures 2,600 mV in its first answer, and then 1,800. After that, its highest number is top."""
        keyway.Supply.FILE.unlink(missing_ok=True)
        answers = []

        def change(run, line):
            if line != b"hello":
                return run(line)
            answers.append(line)
            return serial.hello(run(line), mv=2600 if len(answers) == 1 else 1800, max=2600 if len(answers) == 1 else top, typed=1800)
        return self.rehearse(shows=2, change=change)

    def test_a_high_voltage_is_not_a_good_day(self):
        """All answers are right, but the F-RAM is in danger. The window says the order at once, and again at the end."""
        code, n, text = self.high(2600)
        self.assertEqual((code, n["shows"], n["errors"]), (1, 2, 1), text)
        self.assertEqual(text.count(keyway.NOW), 2)
        self.assertRegex(text.splitlines()[-1], r"^Keyway rehearsal .* 1 errors")

    def test_a_high_voltage_counts_also_when_it_is_over(self):
        """A person has pressed the black button, and then ended the alarm on the page."""
        hubs, opened = [], keyway.opened

        def noted(a):
            hubs.append(opened(a))
            self.assertTrue(hubs[0][0].supply.reading({"mv": 1800, "max": 1800, "typed": 1800}))
            self.assertTrue(hubs[0][0].supply.press("measured"))
            return hubs[0]
        with mock.patch.object(keyway, "opened", noted):
            code, n, text = self.high(1800)
        self.assertEqual((code, n["errors"], text.count(keyway.NOW)), (1, 1, 1), text)

    def test_without_a_board(self):
        with self.assertRaises(SystemExit) as e, contextlib.redirect_stdout(io.StringIO()):
            serial.world.__init__("COM3=bluetooth")
            keyway.rehearse(argparse.Namespace(port=None, emu=False, practice=False, http=free_port(), minutes=1))
        self.assertIn("A rehearsal needs a board", str(e.exception))


class Clock:
    """The clock of the computer, but a test can make it jump."""
    jump = 0

    def __getattr__(self, name):
        return getattr(time, name)

    def monotonic(self):
        return time.monotonic() + self.jump


class Minutes(Rehearsing):
    """Only time in which the board really worked counts."""

    def setUp(self):
        super().setUp()
        self.begun = time.monotonic()

    def counted(self, text):
        """The minutes of the last line can't be more than those that have really gone by, but they are rounded to 0.1."""
        self.assertLessEqual(float(re.search(r"\| (\d+\.\d) minutes \|", text.splitlines()[-1])[1]), (time.monotonic() - self.begun) / 60 + 0.05, text)

    def test_a_laptop_that_sleeps(self):
        """In the second show the laptop sleeps for an hour, and that is no rehearsal. Then there is a third show."""
        clock, heard = Clock(), []

        def change(run, line):
            heard.append(line)
            if len(heard) == 100:  # one show has about 80 commands
                clock.jump = 3600
            return run(line)
        with mock.patch.object(keyway, "time", clock):
            code, n, text = self.rehearse(change=change, shows=3)
        self.assertEqual((code, n["errors"], n["shows"]), (0, 0, 2), text)
        self.assertRegex(text.splitlines()[-1], r" \| the computer slept for 60 minutes, not counted$")
        self.counted(text)
        self.assertLess(int(re.search(r"slowest answer (\d+) ms", text)[1]), 3000)

    def test_a_window_held_at_the_end(self):
        """A click into the window at the end can hold the last lines for as long as it likes. Here, for 10 seconds."""
        clock, free, join = Clock(), threading.Event(), queue.Queue.join

        def wait_for_the_window(q):
            clock.jump = 10  # a longer jump would look like a laptop that slept
            free.set()
            join(q)

        class Window(io.StringIO):
            def write(self, text):
                if "is out" in text:
                    free.wait(60)
                return super().write(text)

        def hand():
            soon(lambda: "COM5" not in serial.world.ports, 20)
            serial.world.ports["COM5"] = "cp2102"
        with mock.patch.object(io, "StringIO", Window), mock.patch.object(keyway, "time", clock), mock.patch.object(queue.Queue, "join", wait_for_the_window):
            code, n, text = self.rehearse(plan=[(b'{"r":"heal"', "pull")], during=hand, shows=2)
        self.assertIn("is out", text)
        self.counted(text)


class Tabs(Bench):
    """A browser opens six connections to one address, for all its tabs together, and each tab holds one for ever. So at most four are awake."""

    def setUp(self):
        super().setUp()
        self.board = self.begin()
        self.streams = []

    def tab(self, name):
        """Opens the stream of a tab. Its number begins with the time when it was opened, so "a" is older than "b"."""
        c = http.client.HTTPConnection("127.0.0.1", self.a.http, timeout=LONG)
        c.request("GET", "/api/events" + (name and "?page=" + name))
        stream = c.getresponse()
        self.streams.append((c, stream))
        self.assertTrue(self.next(stream)["supply"])
        return stream

    def next(self, stream):
        """The next message, or None at the end of the stream."""
        for line in stream:
            if line.startswith(b"data: "):
                return json.loads(line[6:])

    def close(self, stream):
        """As a browser does when a tab is closed or loaded again."""
        stream.close()
        next(c for c, s in self.streams if s is stream).close()

    def awake(self):
        return sorted(p.tab for p in self.hub.pages)

    def press(self, tab, path="/api/cmd", body="check"):
        return json.loads(self.request("POST", path, body, Origin=f"http://localhost:{self.a.http}", X_Page=tab)[2])

    def test_with_the_fifth_the_oldest_one_sleeps(self):
        streams = {x: self.tab(x) for x in "cabd"}  # not in the order of their age, as after a restart of keyway.py
        self.assertEqual(self.awake(), ["a", "b", "c", "d"])
        streams["e"] = self.tab("e")
        self.assertEqual(self.awake(), ["b", "c", "d", "e"])
        self.assertEqual([self.next(streams["a"]), self.next(streams["a"])], [{"sleep": True}, None])
        self.tab("")  # a program that listens isn't a tab
        self.assertEqual(self.awake(), ["", "b", "c", "d", "e"])
        self.tab("f")
        self.assertEqual([self.next(streams["b"]), self.next(streams["b"])], [{"sleep": True}, None])
        self.assertEqual(self.ask("check")["ok"], 15)
        self.assertEqual([self.next(streams["e"]) for _ in range(2)][0], {"cmd": "check", "from": "script"})

    def test_a_tab_that_sleeps_can_do_nothing(self):
        streams = {x: self.tab(x) for x in "abcde"}
        before = self.board.others()
        self.assertIn("lost", self.press("a", body="poke 900 11"))
        self.assertNotIn("page a", self.hub.acts)  # or the question for the voltage would wait 20 s for it
        self.assertEqual(self.board.others(), before)
        self.hub.supply.reading({"r": "hello", "mv": 2600})
        self.hub.supply.reading({"r": "hello", "mv": 1800})
        self.assertNotEqual(self.press("a", "/api/alarm", "measured").get("r"), "ended")
        self.assertEqual(self.hub.supply.high, 2600)
        self.assertEqual(self.press("b", "/api/alarm", "measured")["r"], "ended")
        self.assertEqual(self.press("b")["ok"], 15)
        self.close(streams["b"])
        c = http.client.HTTPConnection("127.0.0.1", self.a.http, timeout=LONG)  # only three are awake now. But "a" doesn't come back by itself
        c.request("GET", "/api/events?page=a")
        stream = c.getresponse()
        self.assertEqual([self.next(stream), self.next(stream)], [{"sleep": True}, None])

    def test_a_click_that_still_waits_when_the_tab_falls_asleep(self):
        for x in "abcd":
            self.tab(x)
        before, answers = self.board.others(), []
        with self.hub.lock:  # somebody else's command is running
            clicks = threading.Thread(target=lambda: answers.append(self.press("a", body="poke 900 11")))
            clicks.start()
            soon(lambda: "page a" in self.hub.acts, LONG)
            self.tab("e")
            self.assertNotIn("page a", self.hub.acts)  # the question for the voltage doesn't wait for it
        clicks.join()
        self.assertIn("lost", answers[0])
        self.assertEqual(self.board.others(), before)

    def test_a_tab_that_was_closed_or_loaded_again_does_not_count(self):
        streams = {x: self.tab(x) for x in "abcd"}
        for old, new in ("d", "e"), ("b", "f"), ("f", "g"), ("g", "h"):
            self.close(streams[old])
            streams[new] = self.tab(new)
        self.assertEqual(self.hub.asleep, set())
        soon(lambda: self.awake() == ["a", "c", "e", "h"], LONG)

    def test_a_stream_ends_just_when_its_page_falls_asleep(self):
        """Both want to take it out of the list, and the second one would fail. So the list stays as it is while somebody counts the pages."""
        for x in "abcd":
            self.tab(x)
        old, still = next(p for p in self.hub.pages if p.tab == "a"), []

        def just_now():
            old.put(None)  # its own end
            time.sleep(0.3)
            still.append(old in self.hub.pages)
            return False
        next(p for p in self.hub.pages if p.tab == "d").closed = just_now
        self.tab("e")
        self.assertEqual(still, [True])
        soon(lambda: self.awake() == ["b", "c", "d", "e"], LONG)

    def test_a_tab_that_does_not_read_loses_its_stream(self):
        """A browser freezes a tab that nobody looks at. Its connection must become free, or the other tabs have one less."""
        self.tab("a")
        with mock.patch.object(keyway, "STUCK", 1):
            stuck = socket.create_connection(("127.0.0.1", self.a.http))
            self.addCleanup(stuck.close)
            stuck.sendall(b"GET /api/events?page=b HTTP/1.1\r\nHost: localhost:%d\r\n\r\n" % self.a.http)
            soon(lambda: self.awake() == ["a", "b"], LONG)
            for _ in range(200):
                self.hub.tell({"line": "x" * 100_000})
            soon(lambda: self.awake() == ["a"], LONG)


class Supplied(Bench):
    """The F-RAM needs 1,710 to 1,890 mV. A loose contact can make a real 2,600 mV look like 1,409, so a low number proves nothing."""

    old = False  # a board with an older firmware, which doesn't say the highest voltage since its start
    warns = True  # the board says ~high by itself. A test that proves our questions must switch this off, or it would prove nothing
    top = 0

    @property
    def mv(self):
        return self.now

    @mv.setter
    def mv(self, mv):
        """The board measures all the time, and it remembers the highest voltage, also if nobody asks."""
        self.now, self.top = mv, max(self.top, mv)

    def black_button(self):
        """The board starts again, and it forgets the highest voltage."""
        self.world.open["COM5"].push(self.world.board.run(b"\x01"))
        soon(lambda: self.hub.board.why, LONG)
        soon(lambda: not self.hub.board.why, LONG)

    def start(self, mv, every=0.2, quiet=0.05, typed=1800):
        for name, seconds in ("EVERY", every), ("QUIET", quiet):
            p = mock.patch.object(keyway.Hub, name, seconds)
            p.start()
            self.addCleanup(p.stop)
        begin, self.top = serial.Board.__init__, 0
        self.mv = mv

        def measuring(board):
            begin(board)
            run = board.run

            def answer(line):
                if line == b"\x01":
                    self.top = self.mv
                return serial.hello(run(line), mv=self.mv, typed=typed, max=None if self.old else self.top) if line == b"hello" else run(line)
            board.run = answer
            board.warns(lambda: self.top if self.warns and typed and not self.old else 0)
        with mock.patch.object(serial.Board, "__init__", measuring):
            board = self.begin()
        self.me, self.page = {"Origin": f"http://localhost:{self.a.http}"}, Page(self.a.http)
        return board

    def named(self, name, **options):
        """Starts Keyway with a board whose firmware has this name."""
        begin = serial.Board.__init__

        def other(board):
            begin(board)
            board.disguise[b'"fw":"keyway 0.1"'] = b'"fw":"' + name + b'"'
        with mock.patch.object(serial.Board, "__init__", other):
            return self.start(1800, **options)

    def shows(self, state, mv, page=None):
        page = page or self.page
        soon(lambda: page.supply and (page.supply[-1]["supply"], page.supply[-1]["mv"]) == (state, mv), LONG)

    def press(self, button="measured"):
        """A person presses this button of the red band. Did it work?"""
        return json.loads(self.request("POST", "/api/alarm", button, **self.me)[2])["r"] == "ended"


class Voltage(Supplied):
    """What the pages hear about the voltage, and who can end the alarm."""

    def test_the_board_remembers_what_nobody_asked_for(self):
        self.warns = False
        board = self.start(1800, every=1)
        self.shows("in range", 1800)
        with self.hub.lock:  # so nobody can ask while it is high
            before = board.commands.count("hello")
            self.mv = 2600
            time.sleep(0.2)
            self.mv = 1800
            self.assertEqual(board.commands.count("hello"), before)
        self.shows("high", 1800)
        self.assertEqual((self.page.supply[-1]["high"], self.page.supply[-1]["end"]), (2600, []))
        soon(lambda: board.commands.count("hello") > before + 2, LONG)
        self.assertFalse(self.press())  # it reads 1,800 now, but it hasn't started again
        self.assertEqual((self.page.supply[-1]["supply"], self.page.supply[-1]["end"]), ("high", []))
        self.black_button()
        soon(lambda: self.page.supply[-1]["end"] == ["measured"], LONG)
        self.assertTrue(self.press())
        self.shows("in range", 1800)
        before = board.commands.count("hello")
        soon(lambda: board.commands.count("hello") > before + 2, LONG)
        self.assertEqual(self.page.supply[-1]["supply"], "in range")  # and no later answer brings the alarm back
        self.mv = 1890
        self.shows("in range", 1890)

    def test_the_black_button_does_not_help_while_it_is_still_high(self):
        self.start(2600)
        self.shows("high", 2600)
        self.black_button()
        self.shows("high", 2600)
        self.assertFalse(self.press())

    def test_every_number(self):
        """The chip's supply is 3.6 V at most, so it can't measure more. Such a number is damage, but nothing up to 3,600 is thrown away."""
        hub = keyway.Hub(0)
        hub.board, hub.real = argparse.Namespace(over=True), True
        for numbers, mv, high, free, whole in (
                ('"mv":1800', 1800, 0, True, True), ('"mv":2600', 2600, 2600, False, True),  # a board without max
                ('"mv":1800,"max":1800', 1800, 0, True, True), ('"mv":1800,"max":1891', 1800, 1891, False, True), ('"mv":0,"max":0', 0, 0, True, True),
                ('"mv":3600,"max":3600', 3600, 3600, False, True), ('"mv":1800,"max":3600', 1800, 3600, False, True), ('"mv":3600', 3600, 3600, False, True),
                ('"mv":3601,"max":3601', None, 0, False, False), ('"mv":9999', None, 0, False, False), ('"mv":26000,"max":2600', None, 2600, False, False),
                ('"mv":2600,"max":9999', 2600, 2600, False, False), ('"mv":1800,"max":9999', 1800, 0, False, False), ('"mv":1800,"max":-1', 1800, 0, False, False),
                ('"mv":1800,"max":null', 1800, 0, False, False), ('"mv":1800,"max":"1800"', 1800, 0, False, False), ('"mv":true,"max":true', None, 0, False, False),
                ('"mv":1800.0', None, 0, False, False), ('"max":1800', None, 0, False, False), ('"x":0', None, 0, False, False)):
            with self.subTest(numbers):
                hub.supply = keyway.Supply(hub)
                self.assertEqual(hub.supply.reading(json.loads('{"r":"hello",' + numbers + "}")), whole)
                self.assertEqual((hub.supply.mv, hub.supply.high, hub.supply.good()), (mv, high or None, free))
                keyway.Supply.FILE.unlink(missing_ok=True)

    def test_no_f_ram_only_if_the_board_says_so(self):
        """ "No F-RAM belongs to this board" ends an alarm without any measurement. So the board must say typed 0, in a whole and valid answer."""
        hub = keyway.Hub(0)
        hub.board, hub.real = argparse.Namespace(over=True), True
        for typed in '"typed":0', '"typed":1800', '"typed":null', '"typed":"0"', '"typed":""', '"typed":false', '"typed":0.0', '"typed":-1', '"typed":[]', '"type\u007f":0':
            with self.subTest(typed):
                hub.supply = keyway.Supply(hub)
                hub.supply.reading({"mv": 2600, "max": 2600, "typed": 0})
                self.assertEqual(hub.supply.message()["end"], [])
                hub.supply.reading(json.loads('{"mv":1800,"max":1800,' + typed + "}"))
                self.assertEqual(hub.supply.message()["end"], ["measured", "none"] if typed == '"typed":0' else ["measured"])
                self.assertEqual(hub.supply.press("none"), typed == '"typed":0')
                keyway.Supply.FILE.unlink(missing_ok=True)

    def test_no_reading_ends_the_alarm_and_a_person_does(self):
        self.old = True
        self.start(2600)
        self.shows("high", 2600)  # nobody has asked for anything
        self.assertFalse(self.press())
        for self.mv in 1409, 0, 1800:
            self.shows("high", self.mv)
        self.shows("high", 1800, Page(self.a.http))  # a page that comes later
        self.assertEqual(self.page.supply[-1]["high"], 2600)
        self.assertTrue(self.press())
        self.shows("in range", 1800)
        self.mv = 2500  # and it is high again
        self.shows("high", 2500)
        self.assertEqual(self.page.supply[-1]["high"], 2500)
        self.assertFalse(self.press())
        self.shows("high", 2500, Page(self.a.http))

    def test_the_real_pace(self):
        """The other tests ask more often. This one has the real times, and a board that remembers nothing."""
        self.assertTrue(3 <= keyway.Hub.EVERY <= 5 and 0.5 <= keyway.Hub.QUIET <= 2)
        self.assertEqual((keyway.Hub.LATEST, keyway.Hub.ACT), (30, 20))  # longer ones hide a high voltage for longer, and with a shorter ACT we talk in the middle of an act
        self.old = True
        self.start(1800, every=keyway.Hub.EVERY, quiet=keyway.Hub.QUIET)
        self.shows("in range", 1800)
        self.mv = 2600
        self.shows("high", 2600)

    def test_the_limits(self):
        self.warns = False
        self.start(1890)
        self.shows("in range", 1890)
        for self.mv, state in (1710, "in range"), (1709, "unknown"), (1409, "unknown"), (0, "unknown"), (1800, "in range"), (1891, "high"):
            self.shows(state, self.mv)

    def test_what_is_unknown_is_never_good(self):
        board = self.start(1800)
        self.shows("in range", 1800)
        before = len(self.page.supply)
        board.plan = [(b'"mv":', b"\xff")]  # noise in the answer to our own question
        soon(lambda: len(self.page.supply) >= before + 2, LONG)
        self.assertEqual([(m["supply"], m["mv"]) for m in self.page.supply[before:]], [("unknown", None), ("in range", 1800)])
        before = len(self.page.supply)
        self.world.open["COM5"].push(b"~fram lost\n")
        soon(lambda: len(self.page.supply) >= before + 2, LONG)
        self.assertEqual([(m["supply"], m["mv"]) for m in self.page.supply[before:]], [("unknown", None), ("in range", 1800)])
        self.assertEqual([m for m in self.page.heard if "line" in m], [{"line": "~fram lost"}])

    def test_the_answer_to_anybodys_hello_counts(self):
        self.warns = False
        board = self.start(1800, every=99)
        self.shows("in range", 1800)  # keyway.py itself has asked at its start
        self.mv = 2600
        self.assertEqual(self.ask("hello")["mv"], 2600)
        self.shows("high", 2600)
        self.old, self.mv = True, 1800
        before = len(self.page.supply)
        board.plan = [(b'"mv":', b"\xff")]
        with mock.patch.object(keyway.Hub, "QUIET", 1):
            self.assertIn("broken line", self.ask("hello")["m"])
            self.shows("high", None)
            self.assertFalse(self.press())  # no number isn't a good number
        self.shows("high", 1800)  # and we ask again at once
        self.assertEqual(len(self.page.supply), before + 2)

    def test_the_alarm_stays_while_the_cable_is_out(self):
        self.start(2600)
        self.shows("high", 2600)
        self.world.pull("COM5")
        self.shows("high", None)
        self.shows("high", None, Page(self.a.http))  # a page that opens while the cable is out
        self.assertFalse(self.press())
        self.old, self.mv = True, 1800
        self.world.ports["COM5"] = "cp2102"
        self.shows("high", 1800)
        self.assertTrue(self.press())

    def test_only_the_page_can_say_that_a_person_measured(self):
        self.start(2600)
        self.mv = 1800
        self.shows("high", 1800)
        for headers in {}, {"Origin": "https://example.com"}, {**self.me, "Host": "example.com"}:
            for path, body in ("/api/alarm", "measured"), ("/api/rest", ""):
                self.assertEqual(self.request("POST", path, body, **headers)[0], 403)
        self.shows("high", 1800)

    def test_the_bare_board(self):
        board = self.start(0)
        soon(lambda: board.commands.count("hello") > 4, LONG)
        self.assertEqual([(m["supply"], m["mv"]) for m in self.page.supply], [("unknown", 0)])
        self.assertEqual(self.page.heard, [])  # nothing for the log, and nothing for the picture of the wires

    def test_the_alarm_begins_just_when_a_page_opens(self):
        self.start(1800, every=99)
        self.shows("in range", 1800)
        message, threads = self.hub.supply.message, []

        def slow():
            now = message()
            if not threads:
                threads.append(threading.Thread(target=self.hub.supply.reading, args=({"r": "hello", "mv": 2600},)))
                threads[0].start()
                threads[0].join(0.5)
            return now
        self.hub.supply.message = slow
        page = Page(self.a.http)
        soon(lambda: len(page.supply) == 2, LONG)
        self.assertEqual([m["supply"] for m in page.supply], ["in range", "high"])


class Warned(Supplied):
    """The board says by itself that its voltage was too high: ~high 2600. No question can come too late for that."""

    def quiet_board(self, **options):
        """A board that is well. The test itself sends the lines, and Keyway asks for nothing."""
        self.warns = False
        board = self.start(1800, **{"every": 99, **options})
        self.shows("in range", 1800)
        return board

    def says(self, line=b"~high 2600\n"):
        self.world.open["COM5"].push(line)

    def lines(self):
        return [m["line"] for m in self.page.heard if "line" in m]

    def test_a_short_peak_and_then_the_black_button(self):
        """The board forgets the peak before we have asked. It is the finding of the fifth review."""
        board = self.start(1800, every=99)
        self.shows("in range", 1800)
        before = board.commands.count("hello")
        self.mv = 2600
        time.sleep(0.3)
        self.mv = 1800
        self.black_button()
        self.shows("high", 1800)
        self.assertEqual((self.page.supply[-1]["high"], self.page.supply[-1]["end"]), (2600, ["measured"]))
        self.assertEqual(json.loads(keyway.Supply.FILE.read_text()), {"high": 2600})
        self.assertEqual(board.commands.count("hello"), before + 1)  # only the one of the new start
        self.assertTrue(self.press())
        time.sleep(1.3)
        self.shows("in range", 1800)  # the board has forgotten it, so it says nothing more

    def test_in_the_middle_of_a_long_act(self):
        """While a page plays an act, we ask nothing. The warning comes, and the old number of now is no longer true."""
        board = self.start(1800, every=0.2)
        self.shows("in range", 1800)
        self.request("POST", "/api/cmd", "check", **self.me, **{"X-Page": "one"})
        before = board.commands.count("hello")
        self.mv = 2600
        self.shows("high", None)
        self.assertEqual((self.page.supply[-1]["high"], self.page.supply[-1]["max"], self.page.supply[-1]["end"]), (2600, 2600, []))
        self.assertEqual(json.loads(self.request("POST", "/api/cmd", "check", **self.me, **{"X-Page": "one"})[2])["ok"], 15)
        self.assertEqual(board.commands.count("hello"), before)
        self.request("POST", "/api/rest", "", **self.me, **{"X-Page": "one"})
        self.shows("high", 2600)

    def test_it_is_never_an_answer(self):
        """Right before an answer, in it and behind it, for somebody's command and for our own question."""
        board = self.quiet_board()
        self.ask("check")
        soon(lambda: self.lines()[-1:] == ["~irq 6"], LONG)
        right = self.lines()
        for place in b"", b"}\n", b"~irq 6\n":
            for ours in False, True:
                with self.subTest(place, ours=ours):
                    self.hub.supply.high = None
                    self.page.heard.clear()
                    board.plan = [(place, b"~high 2600\n")]
                    if ours:
                        self.hub.hurry = True
                        soon(lambda: not board.plan and not self.hub.mine, LONG)
                        self.assertTrue(self.hub.valid)
                    self.assertEqual(self.ask("check")["ok"], 15)
                    soon(lambda: self.lines()[-1:] == ["~irq 6"], LONG)
                    self.assertEqual(self.lines(), right)  # and no page hears the raw line
                    self.assertEqual(self.hub.supply.high, 2600)
        self.assertTrue(self.hub.answers.empty())
        self.assertEqual([m for m in self.page.heard if "lost" in m], [])

    def test_in_the_middle_of_a_press(self):
        """It neither ends the press of the blue button nor keeps it alive."""
        self.quiet_board()
        self.says(b"~press heal\n~high 2600\n~fram r 002000 1024\n")
        self.shows("high", None)
        soon(lambda: len(self.lines()) == 2, LONG)
        self.assertTrue(self.hub.pressed)
        self.says(b'~high 2600\n{"r":"heal"}\n~high 2600\n')
        soon(lambda: len(self.lines()) == 3, LONG)
        self.assertEqual((self.hub.pressed, self.lines()), (False, ["~press heal", "~fram r 002000 1024", '{"r":"heal"}']))
        with mock.patch.object(keyway.Hub, "PRESS", 1):
            self.says(b"~press check\n")
            begun = time.monotonic()
            while time.monotonic() - begun < LONG and "noise" not in self.lines()[-1]:
                self.says()
                time.sleep(0.05)
        self.assertIn("noise", self.lines()[-1])

    def test_a_board_without_a_name(self):
        """The first hello was damaged, so we ask nothing. The warning counts."""
        self.warns = False
        board = self.named(b"~eyway 0.1")
        self.shows("in range", 1800)
        self.says()
        self.shows("high", None)
        self.assertEqual(board.commands.count("hello"), 1)  # only the one of the start

    def test_the_questions_keep_their_pace(self):
        """The warning is no sign that somebody talks, and no reason to ask."""
        board = self.quiet_board(every=0.5, quiet=0.3)
        with mock.patch.object(keyway.Hub, "LATEST", 9999):
            before, begun = board.commands.count("hello"), time.monotonic()
            while (took := time.monotonic() - begun) < 4:
                self.says()
                time.sleep(0.02)
            asked = board.commands.count("hello") - before
        self.assertTrue(2 <= asked <= took / 0.5 + 1, asked)

    def test_every_line(self):
        """Only ~high and four digits from 1891 to 3600 are a warning. All else that begins so is damage, and we ask."""
        self.quiet_board()
        with self.hub.lock:  # nobody asks now
            for line, high in (("~high 1891", 1891), ("~high 2600", 2600), ("~high 3600", 3600), ("~high 1890", None), ("~high 3601", None), ("~high 0000", None), ("~high 9999", None),
                               ("~high 260", None), ("~high 26000", None), ("~high 02600", None), ("~high  260", None), ("~high 2600 ", None), ("~high 26OO", None), ("~high 26\ufffd0", None),
                               ("~high \u0662\u0666\u0660\u0660", None), ("~high +260", None), ("~high -260", None), ("~high 2_60", None), ("~high 2600 1", None), ("~high", None), ("~high2600", None), ("~high\ufffd2600", None),
                               ("~highest 2600", None), ("~high\t2600", None)):
                with self.subTest(line):
                    self.hub.supply.reading({"mv": 1800, "max": 1800, "typed": 1800})
                    self.hub.supply.high, self.hub.hurry, self.hub.talked = None, False, 7
                    self.hub.heard(line)
                    supply = self.hub.supply
                    self.assertEqual((supply.high, supply.mv, supply.top, self.hub.hurry, self.hub.talked), (high, None, high, not high, 7))
        self.assertEqual(self.lines(), [])

    def test_a_board_that_talks_but_does_not_hear(self):
        """The wire at PA3 is loose, so hello gets no answer and there is no link. The warning still comes through PA2, and it counts.
        It is the finding of the sixth review."""
        board = self.start(1800, every=1)
        self.shows("in range", 1800)
        with mock.patch.object(board, "heard", lambda data: (b"", None)):
            soon(lambda: self.hub.board.why, LONG)
            self.mv = 2600
            soon(lambda: self.hub.supply.high == 2600, LONG)
            self.assertTrue(self.hub.board.why)
            self.shows("high", None)
            self.assertEqual(self.page.supply[-1]["end"], [])
        soon(lambda: keyway.Supply.FILE.exists() and keyway.Supply.FILE.read_text(), LONG)  # the news goes to the page first, and the file follows
        self.assertEqual(json.loads(keyway.Supply.FILE.read_text()), {"high": 2600})

    def test_it_does_not_hear_when_keyway_starts(self):
        """Keyway can't start like that. The person hears about the voltage first, and the next start still knows it."""
        with mock.patch.object(serial.Board, "heard", lambda board, data: (b"", None)), self.assertRaises(SystemExit) as e:
            self.start(2600)
        self.assertIn("it isn't Keyway", str(e.exception))
        self.assertIn(f"{NOW} The highest voltage was 2,600 mV", self.said.getvalue())
        self.assertEqual(json.loads(keyway.Supply.FILE.read_text()), {"high": 2600})

    def test_a_slow_window_when_keyway_ends(self):
        """The order is in the window before Keyway ends, also if somebody has just clicked into the window and it needs half a second more."""
        greet, known, printed = keyway.greet, threading.Event(), threading.Event()

        def asks(*wire):
            try:
                return greet(*wire)
            finally:
                known.set()  # now Keyway knows that it can't start

        def slow(*text, **options):
            order = NOW in text[0]
            if order:
                known.wait(LONG)
                time.sleep(0.5)
            print(*text, **options)
            if order:
                printed.set()
        for name, heard in ("a stranger", b"hello yourself\n"), ("silence", b""):
            known.clear()
            printed.clear()
            keyway.Supply.FILE.unlink(missing_ok=True)
            with self.subTest(name), mock.patch.object(keyway, "greet", asks), mock.patch.object(keyway, "print", slow, create=True), \
                    mock.patch.object(serial.Board, "heard", lambda board, data: (heard, None)):  # beside this, the board says ~high 2600 by itself
                with self.assertRaises(SystemExit):
                    self.start(2600)
                text = self.said.getvalue()
                self.assertTrue(printed.wait(LONG))  # a late line must not land in the text of the next round
                self.assertIn(f"{NOW} The highest voltage was 2,600 mV", text)

    def test_the_highest_one_stays(self):
        """After a new start of the board the peak can be lower. The alarm keeps the highest one of all, because that one can have broken the F-RAM."""
        self.quiet_board()
        self.says(b"~high 3100\n")
        self.shows("high", None)
        self.black_button()  # the board forgets it
        self.shows("high", 1800)
        self.says(b"~high 1950\n")
        self.shows("high", None)
        self.assertEqual((self.page.supply[-1]["max"], self.page.supply[-1]["high"]), (1950, 3100))
        self.assertEqual(json.loads(keyway.Supply.FILE.read_text()), {"high": 3100})

    def test_the_five_steps(self):
        """The stick gets its power from the board. When the board's own USB cable is out, the CP2102 is still there, and the board says nothing."""
        board = self.start(2600)

        def usb(plugged):
            board.asleep, board.half = not plugged, b""
            if plugged:
                self.world.open["COM5"].push(board.run(b"\x01"))

        def shows(mv, *end):
            self.shows("high", mv)
            soon(lambda: self.page.supply[-1]["end"] == [*end], LONG)
        shows(2600)
        usb(False)  # step 1
        shows(None)
        usb(True)  # step 3, and the stick stands where it stood
        shows(2600)
        self.mv = 1800  # a person sets it
        shows(1800)
        self.assertFalse(self.press())  # since this start it was too high once
        usb(False)  # step 4
        shows(None)
        self.assertFalse(self.press())
        usb(True)  # step 5, and nobody has pressed the black button
        shows(1800, "measured")
        self.assertTrue(self.press())
        self.shows("in range", 1800)
        self.assertFalse(keyway.Supply.FILE.exists())

    def test_the_same_one_again_changes_nothing(self):
        """It comes each second. The number of now stays on the page."""
        self.quiet_board()
        self.top = 2600
        self.says()
        self.shows("high", None)
        self.hub.hurry = True
        self.shows("high", 1800)
        news = len(self.page.supply)
        for _ in range(5):
            self.says()
        time.sleep(0.3)
        self.assertEqual((len(self.page.supply), self.hub.supply.mv), (news, 1800))

    def test_a_damaged_one_makes_us_ask_soon(self):
        board = self.quiet_board()
        self.top = 2600  # the board remembers it, and noise has eaten a digit of its warning
        self.says(b"~high 26\xff0\n")
        self.shows("high", 1800)
        self.assertEqual(self.page.supply[-1]["max"], 2600)
        soon(lambda: not self.hub.mine, LONG)
        before = board.commands.count("hello")
        for _ in range(20):  # now we know it, so more damage is no reason to ask, and the band doesn't change
            self.says(b"~high 26\xff0\n")
            time.sleep(0.05)
        self.assertEqual((board.commands.count("hello"), self.page.supply[-1]["mv"]), (before, 1800))


class Saved(Supplied):
    """The alarm lives in a file, so it is still there when keyway.py starts again. And only what a person says about the real board ends it."""

    def again(self, mv, **options):
        self.hub.board.close()
        return self.start(mv, **options)

    def test_a_new_keyway_still_knows_the_alarm(self):
        self.start(2600)
        self.shows("high", 2600)
        self.mv = 3100
        self.shows("high", 3100)
        self.again(1800)  # and no page is open that could tell it
        self.shows("high", 1800)
        self.assertEqual(self.page.supply[-1]["high"], 3100)
        self.again(0)
        self.shows("high", 0)
        self.assertTrue(self.press())
        self.shows("unknown", 0)
        self.again(1800)
        self.shows("in range", 1800)
        self.assertEqual({m["supply"] for m in self.page.supply}, {"in range"})
        self.assertFalse(keyway.Supply.FILE.exists())

    def orders(self):
        """What the window has said about the voltage, one text for each time."""
        self.hub.window.join()
        return [NOW + x for x in self.said.getvalue().split(NOW)[1:]]

    def test_the_window_says_the_order_once(self):
        """Perhaps nobody looks at the page. The window says it once for each alarm, with every step in the safe order."""
        self.start(1800)
        self.shows("in range", 1800)
        self.assertEqual(self.orders(), [])
        for self.mv in 2600, 3100, 0, 2700:
            self.shows("high", self.mv)
        self.world.pull("COM5")
        self.shows("high", None)
        self.world.ports["COM5"] = "cp2102"
        self.shows("high", 2700)
        said, = self.orders()
        self.assertIn("was 2,600 mV", said)
        self.assertTrue(said.isascii())  # an old Windows console can't show more
        steps = NOW, "1. Pull out the board's Mini-USB cable. The stick gets its power from the board, so its 1.8 V goes off too.\n", "2. Lift the F-RAM out.\n", "3. Plug USB in, switch the stick on, and set it to 1.8 V. Measure at the F-RAM's empty place with the multimeter.\n", "4. Pull USB out again, and put the F-RAM back.\n", "5. Plug USB in only if it was between 1.71 and 1.89 V there. If not, leave the F-RAM out.\n", "the button that ends this alarm"
        places = [said.index(x) for x in steps]
        self.assertEqual(places, sorted(places))
        self.assertNotIn("not help", said)  # the stick can get its power from the board, and then pulling USB helps
        self.assertNotIn("black button", said)  # a person has typed a voltage, so there is an F-RAM
        page = (ROOT / "console" / "app.js").read_text("utf-8").replace("\\u2019", "'")
        same = re.findall(r"\d\. (.*)", keyway.STEPS)
        self.assertEqual((len(same), [x for x in same if f"'{x}'" not in page]), (5, []))  # the page says the same steps
        self.mv = 1800
        self.black_button()
        soon(lambda: self.press(), LONG)
        self.mv = 2500
        self.shows("high", 2500)
        self.assertEqual(len(self.orders()), 2)  # a new alarm
        self.again(1800)
        self.shows("high", 1800)
        said, = self.orders()  # and a new Keyway knows it from the file
        self.assertIn("was 2,500 mV", said)
        keyway.Supply.FILE.write_text("{")
        self.again(3000, typed=0)
        self.shows("high", 3000)
        said, = self.orders()
        self.assertIn("was 3,000 mV or more", said)
        self.assertIn("No F-RAM belongs to this board? Then just switch the stick off and press the black button, and the page has a button for that.", said)

    def test_a_damaged_file_is_an_alarm_without_a_number(self):
        file = keyway.Supply.FILE
        for text in b"", b"{", b"\xff\xfe\x00", b"[]", b"null", b"7", b"{}", b'{"high":"2600"}', b'{"high":1800}', b'{"high":99999}', b'{"high":true}', b"[" * 9999, None:
            with self.subTest(text[:20] if text else text):
                if text is None:
                    file.mkdir()  # it can't be read, and it can't be deleted
                else:
                    file.write_bytes(text)
                self.start(1800)
                self.shows("high", 1800)
                self.assertEqual(self.page.supply[-1]["high"], 0)
                self.assertTrue(self.press())
                self.shows("in range", 1800)
                self.assertEqual(file.exists(), text is None)
                self.hub.board.close()
        file.rmdir()
        said, = self.orders()
        self.assertIn("The highest number is lost", said)
        self.assertIn("can't be deleted", self.said.getvalue())

    def test_a_folder_that_cannot_be_written(self):
        with mock.patch.object(keyway.Supply, "FILE", FOLDER / "not there" / "alarm.json"):
            self.start(2600)
            self.shows("high", 2600)
            self.mv = 2700
            self.shows("high", 2700)
            self.old, self.mv = True, 1800
            self.shows("high", 1800)
            self.assertTrue(self.press())
            self.shows("in range", 1800)
            self.assertEqual(self.ask("check")["ok"], 15)
        self.hub.window.join()
        self.assertEqual(self.said.getvalue().count("The alarm can't be saved here, so don't close this window."), 1)

    def test_which_buttons_there_are(self):
        """typed 0: nobody has ever opened the lock of the F-RAM, so perhaps there is none."""
        for typed, buttons in (1800, ["measured"]), (0, ["measured", "none"]):
            for button in buttons:
                with self.subTest(button, typed=typed):
                    self.start(2600, typed=typed)
                    self.shows("high", 2600)
                    self.assertEqual(self.page.supply[-1]["end"], [])
                    self.mv = 0
                    self.shows("high", 0)
                    self.assertEqual(self.page.supply[-1]["end"], [])  # the board remembers 2,600
                    self.assertFalse(self.press(button))
                    self.black_button()
                    soon(lambda: self.page.supply[-1]["end"] == buttons, LONG)
                    for wrong in {"measured", "none", "off", "", "Measured"} - {*buttons}:
                        self.assertFalse(self.press(wrong))
                    self.assertTrue(keyway.Supply.FILE.exists())
                    self.assertTrue(self.press(button))
                    self.shows("unknown", 0)
                    self.assertFalse(keyway.Supply.FILE.exists())
                    self.hub.board.close()

    def test_a_board_that_is_not_real_ends_nothing(self):
        """The practice board or the emulator can't measure the stick. A person can put the band away, and it comes back with the real board."""
        self.start(2600)
        self.shows("high", 2600)
        file, saved = keyway.Supply.FILE, keyway.Supply.FILE.read_bytes()
        for options in {"practice": True}, {"emu": True}:
            self.hub.board.close()
            with mock.patch.object(keyway, "Emulator", Chip):
                self.begin("", **options)
            self.me, pages = {"Origin": f"http://localhost:{self.a.http}"}, [Page(self.a.http), Page(self.a.http)]
            self.shows("high", None, pages[0])
            self.assertEqual((pages[0].supply[-1]["end"], pages[0].supply[-1]["high"]), (["off"], 2600))
            for wrong in "measured", "none", "":
                self.assertFalse(self.press(wrong))
            self.hub.heard("~high 2600")
            for mv in 1800, 3000:  # whatever it says
                self.hub.answered(json.dumps({"r": "hello", "fw": "keyway 0.1", "mv": mv, "max": mv, "typed": 0}), {"line": "x"})
            soon(lambda: all(p.heard.count({"line": "x"}) == 2 for p in pages), LONG)  # they have heard all of it
            self.assertEqual([len(p.supply) for p in pages], [1, 1])
            self.assertTrue(self.press("off"))
            for page in *pages, Page(self.a.http):
                self.shows("unknown", None, page)
                self.assertEqual(page.supply[-1]["end"], [])
            self.assertEqual(file.read_bytes(), saved)
            self.assertEqual(self.orders(), [])  # the page has said it, and this is not the board with the stick
        self.again(1800)
        self.shows("high", 1800)
        self.assertEqual((self.page.supply[-1]["end"], self.page.supply[-1]["high"]), (["measured"], 2600))
        self.assertFalse(self.press("off"))


class Question(Supplied):
    """keyway.py asks the board by itself. Nobody may notice it, whatever happens to the question."""

    warns = False

    def test_the_question_never_mixes_with_anybody(self):
        """Questions without a pause, two scripts, and the blue button: every answer finds the one who waits for it."""
        board, wrong = self.start(1800, every=0, quiet=0), []

        def talk(command, right):
            for _ in range(60):
                answer = self.ask(command)
                if answer["r"] != right:
                    wrong.append((command, answer))
        both = [threading.Thread(target=talk, args=x) for x in (("check", "check"), ("src", "src"), ("hello", "hello"))]
        [t.start() for t in both]
        for _ in range(10):
            time.sleep(0.05)
            board.plan.append((b"", serial.PRESS))  # just before the next answer, also before that to our question
        [t.join() for t in both]
        self.assertEqual(wrong, [])
        soon(lambda: not board.plan, LONG)
        time.sleep(0.2)
        self.assertGreater(board.commands.count("hello"), 65)
        lines = [m.get("line", "") for m in self.page.heard]
        self.assertEqual(sum("cmd" in m for m in self.page.heard), 180)
        self.assertEqual(sum(x.startswith("~irq") for x in lines), 180)
        self.assertEqual(sum(x.startswith('{"r":"hello"') for x in lines), 60)
        self.assertEqual("\n".join(lines).count(serial.PRESS.decode().strip()), 10)

    def test_no_question_in_the_middle_of_an_act(self):
        """An act of the page has silent pauses. The page says when it is over, and a page that has vanished counts for a while."""
        board = self.start(1800)
        soon(lambda: board.commands.count("hello") > 3, LONG)
        for end in "rest", "vanished":
            with mock.patch.object(keyway.Hub, "ACT", 1.5 if end == "vanished" else 60):
                self.request("POST", "/api/cmd", "check", **self.me, **{"X-Page": "one"})
                before = len(board.commands)
                time.sleep(0.8)
                self.assertEqual(len(board.commands), before)
                if end == "rest":
                    self.request("POST", "/api/rest", "", **self.me, **{"X-Page": "one"})
                soon(lambda: len(board.commands) > before, LONG)
        self.request("POST", "/api/rest", "", **self.me, **{"X-Page": "one"})
        self.world.open["COM5"].push(b"~press heal\n")  # the board is busy with the button
        soon(lambda: self.hub.pressed, LONG)
        before = len(board.commands)
        time.sleep(0.6)
        self.assertEqual(len(board.commands), before)
        self.world.open["COM5"].push(b'{"r":"heal"}\n')
        soon(lambda: len(board.commands) > before, LONG)

    def test_after_a_damaged_answer_we_ask_again_at_once(self):
        """Three times at most. Only a whole answer gives us three new tries, or a lost F-RAM."""
        board = self.start(1800, every=99)
        self.shows("in range", 1800)
        hello = lambda: board.commands.count("hello")
        for damage in (b'"mv":', b"\xff"), (b'"mv":', b"9"):  # the line isn't JSON any more; 91,800 mV
            for damaged, asked in (1, 2), (2, 3), (9, 4), (9, 1):  # by somebody else's hello, and then by our own ones
                before = hello()
                board.plan = [damage] * damaged
                self.ask("hello")
                soon(lambda: hello() >= before + asked, LONG)
                time.sleep(0.8)
                self.assertEqual(hello(), before + asked, (damage, damaged))
                self.assertEqual(self.page.supply[-1]["supply"], "unknown" if damaged == 9 else "in range")
            board.plan = []
            self.ask("hello")
            self.shows("in range", 1800)
        before = hello()
        self.world.open["COM5"].push(b"~fram lost\n")
        soon(lambda: hello() == before + 1, 2)

    def test_an_answer_before_the_hub_has_its_board(self):
        """The listener begins inside of Wire.__init__. A second answer to the first hello can come before opened() knows the board."""
        hub = keyway.Hub(0)
        hub.real = True
        hub.heard('{"r":"hello","fw":"keyway 0.1","mv":2600,"max":2600,"typed":1800}')
        self.assertEqual((hub.supply.message()["supply"], hub.answers.get(timeout=1)["mv"]), ("high", 2600))

    def test_an_error_in_our_own_code(self):
        """The window says it once, the pages know nothing more, and the questions go on."""
        self.start(1800)
        self.shows("in range", 1800)
        with mock.patch.object(self.hub, "question", side_effect=RuntimeError("a test")) as question:
            self.shows("unknown", None)
            soon(lambda: question.call_count > 3, LONG)
        self.shows("in range", 1800)
        self.hub.window.join()
        self.assertEqual(self.said.getvalue().count("a test"), 1)

    def garbage(self, every):
        """Something sends rubbish again and again, until the test ends."""
        stop = threading.Event()

        def noise():
            while not stop.wait(every):
                self.world.open["COM5"].push(b"\xf3\x81\n")
        threading.Thread(target=noise, daemon=True).start()
        self.addCleanup(stop.set)

    def test_a_press_without_an_end(self):
        """Noise eats the last line of a press. After PRESS seconds of silence it is over, also if something sends rubbish all the time."""
        board = self.start(1800)
        self.shows("in range", 1800)
        for name, seconds in ("PRESS", 0.5), ("LATEST", 1):
            p = mock.patch.object(keyway.Hub, name, seconds)
            p.start()
            self.addCleanup(p.stop)
        for noise in False, True:
            if noise:
                self.garbage(0.02)
            soon(lambda: not self.hub.mine, LONG)
            begun = time.monotonic()
            self.world.open["COM5"].push(b"~press heal\n~fram r 002000 1024\n")
            soon(lambda: "noise" in str(self.page.heard), LONG)
            self.assertGreater(time.monotonic() - begun, 0.5)
            self.assertFalse(self.hub.pressed)
            before = board.commands.count("hello")
            soon(lambda: board.commands.count("hello") > before, LONG)
            lines = [m["line"] for m in self.page.heard if "line" in m]
            self.assertEqual(lines[lines.index("~press heal"):], ["~press heal", "~fram r 002000 1024", '{"r":"err","m":"noise"}'])  # or the page would take the next answer for the end
            self.assertEqual(self.ask("check")["ok"], 15)
            self.page.heard.clear()

    def test_a_long_press_is_not_over(self):
        """Its lines come one after the other, and each one gives it more time."""
        self.start(1800, every=99)
        with mock.patch.object(keyway.Hub, "PRESS", 1.5):
            for line in b"~press heal", b"~fram r 002000 1024", b"~crc 0 1111 1111", b"~crc 1 1111 1111", b"~crc 2 1111 1111":
                self.world.open["COM5"].push(line + b"\n")
                time.sleep(0.5)
            self.assertTrue(self.hub.pressed)  # after 2.5 s
        self.world.open["COM5"].push(b'{"r":"heal"}\n')
        soon(lambda: not self.hub.pressed, LONG)
        self.assertNotIn("noise", str(self.page.heard))

    def test_a_good_line_counts_although_its_end_is_lost(self):
        """The board says 2,600 mV in a whole line. Then the cable goes, the board starts again, or ~irq is damaged."""
        for fault in "pull", "restart", b"\xff":
            with self.subTest(fault):
                keyway.Supply.FILE.unlink(missing_ok=True)
                board = self.start(1800)
                self.shows("in range", 1800)
                soon(lambda: not self.hub.mine, LONG)
                hear, said = board.heard, []

                def once(data, hear=hear, said=said, fault=fault):
                    if data != b"hello\n" or said:
                        return hear(data)
                    self.mv = 2600
                    line = hear(data)[0].split(b"\n")[0] + b"\n"
                    self.now = self.top = 1800  # and nobody will ever measure it again
                    said.append(line)
                    return {"pull": (line, "pull"), "restart": (line + b'{"r":"boot"}\n', None)}.get(fault, (line + b"~irq\xff 6\n", None))
                board.heard = once
                soon(lambda: self.page.supply[-1]["high"] == 2600, LONG)
                self.hub.board.close()

    def test_garbage_without_a_pause(self):
        """It can't stop the question for ever. But an act of a page can."""
        board = self.start(1800, quiet=0.3)
        self.shows("in range", 1800)
        with mock.patch.object(keyway.Hub, "LATEST", 1.5):
            self.garbage(0.05)
            time.sleep(0.2)
            self.mv = 2600
            self.shows("high", 2600)
            self.request("POST", "/api/cmd", "check", **self.me, **{"X-Page": "one"})
            before = len(board.commands)
            time.sleep(2.5)
            self.assertEqual(len(board.commands), before)
            self.request("POST", "/api/rest", "", **self.me, **{"X-Page": "one"})
            soon(lambda: len(board.commands) > before, LONG)

    def test_a_question_that_gets_lost(self):
        """Noise eats the end of the line, or all of it. The next command must not find half a line in the board."""
        board = self.start(1800)
        self.shows("in range", 1800)
        hear = board.heard
        for left in b"hello", b"":
            soon(lambda: not self.hub.mine, LONG)
            eaten = []

            def deaf(data, left=left, eaten=eaten):
                if data == b"hello\n" and not eaten:
                    eaten.append(data)
                    data = left
                return hear(data)
            board.heard = deaf
            soon(lambda: eaten, LONG)
            self.assertEqual(self.ask("check")["ok"], 15)
        self.shows("in range", 1800)
        self.assertEqual([m for m in self.page.heard if "lost" in m], [])

    def test_a_board_that_answers_the_question_late(self):
        """Our own empty line is answered too, so two answers are on their way. Nobody else may take one of them for his own."""
        board = self.start(1800)
        self.shows("in range", 1800)
        hear = board.heard
        for delay, gap in (0.45, 0.05), (0.55, 0.05), (0.7, 0.05), (0.7, 0.8), (1.5, 0.05):
            soon(lambda: not self.hub.mine, LONG)
            late = []  # all answers from our question on, until they come, one after the other

            def slow(data, delay=delay, gap=gap, late=late):
                if data != b"hello\n" and not late:
                    return hear(data)
                late.append(hear(data)[0])
                if len(late) == 1:
                    def come():
                        board.heard = hear
                        for answer in late:
                            self.world.open["COM5"].push(answer)
                            time.sleep(gap)
                    threading.Timer(delay, come).start()
                return b"", None
            board.heard = slow
            soon(lambda: late, LONG)
            self.assertEqual(self.ask("check").get("ok"), 15, delay)
            self.assertEqual(self.ask("src")["r"], "src", delay)
        self.shows("in range", 1800)
        self.assertEqual([m for m in self.page.heard if "lost" in m or m.get("line", "").startswith(('{"r":"hello"', '{"r":"err"'))], [])

    def test_the_question_ends_just_when_a_line_comes(self):
        """The listener has seen that we wait, and then we don't any more. It must live on."""
        self.start(1800, every=99)
        self.shows("in range", 1800)

        class Gone(keyway.Hub):
            looks = 0

            @property
            def mine(self):
                self.looks += 1
                return queue.Queue() if self.looks % 2 else None

            @mine.setter
            def mine(self, value):
                pass
        self.hub.__class__ = Gone
        for line in "~irq 6", '{"r":"hello"}', "~irq 6":
            self.hub.heard(line)
        self.hub.looks = 0
        self.hub.lost("a test", None)

    def restarts(self):
        return [m["why"] for m in self.page.heard if "lost" in m].count(keyway.RESTART)

    def test_a_restart_during_the_question_reaches_the_pages(self):
        """Somebody presses the black button while we ask. The card on the stick can be another one now, so every page must hear of it."""
        board = self.start(1800)
        self.shows("in range", 1800)
        board.plan = [(b'"mv":', "restart")]  # in the middle of the answer to us
        soon(lambda: self.restarts() == 1, LONG)
        self.shows("in range", 1800)  # keyway.py has connected again
        self.assertEqual(self.ask("check")["ok"], 15)
        soon(lambda: not self.hub.mine, LONG)
        hear, eaten = board.heard, []

        def held(data):  # the person holds the button, and the board hears nothing
            if data == b"hello\n" and not eaten:
                eaten.append(data)
                threading.Timer(0.2, lambda: self.world.open["COM5"].push(board.run(b"\x01"))).start()
                return b"", None
            return hear(data)
        board.heard = held
        soon(lambda: self.restarts() == 2, LONG)
        self.shows("in range", 1800)
        self.assertEqual(self.ask("check")["ok"], 15)
        self.assertEqual(sum("lost" in m for m in self.page.heard), 2)  # and no other trouble

    def test_the_questions_go_on_when_one_of_them_fails(self):
        """The cable goes just when we write. After that, nobody else talks."""
        self.start(1800)
        self.shows("in range", 1800)
        send, failed = self.hub.board.send, []

        def broken(line):
            if not failed:
                failed.append(line)
                self.world.pull("COM5")
            return send(line)
        self.hub.board.send = broken
        self.shows("unknown", None)
        self.assertEqual(failed, ["hello"])
        self.world.ports["COM5"] = "cp2102"
        self.shows("in range", 1800)
        self.mv = 2600
        self.shows("high", 2600)

    def test_a_silent_board_is_silent_for_the_question_too(self):
        board = self.start(1800)
        self.shows("in range", 1800)
        board.asleep = True
        soon(lambda: [m["why"] for m in self.page.heard if "lost" in m] == [keyway.SILENT], LONG)
        self.shows("unknown", None)
        board.asleep = False
        self.shows("in range", 1800)


class Named(Supplied):
    """Keyway asks only a board whose firmware says that it is keyway. One damaged letter must not change that."""

    warns = False

    def asked(self, board, more=3):
        """Does Keyway ask this board again and again?"""
        soon(lambda: not self.hub.mine, LONG)
        before = board.commands.count("hello")
        soon(lambda: board.commands.count("hello") > before + more, LONG)

    def not_asked(self, board):
        before = len(board.commands)
        time.sleep(1.5)
        self.assertEqual(len(board.commands), before)

    def test_only_keyway_is_asked(self):
        """The test program for the wires (firmware/h6.c) answers hello too, but it never sends ~irq. It would look silent."""
        board = self.named(b"H6 wire test, NOT the show")
        self.not_asked(board)
        self.ask("hello")
        self.not_asked(board)
        board.disguise.popitem()  # the show is on the board again
        self.black_button()
        self.asked(board)

    def test_the_wire_test_comes_and_goes(self):
        """flash.sh ends with a restart, so the board gets its name anew. The wire test says no boot line, and it is silent after our question."""
        board = self.start(1800)
        self.asked(board)
        plain, h6 = board.run, [True]
        hear = lambda line: re.sub(b"~irq.*\n", b"", plain(line).replace(b"keyway 0.1", b"H6 wire test, NOT the show")) if h6 else plain(line)
        soon(lambda: not self.hub.mine, LONG)
        board.run = hear
        soon(lambda: self.hub.fw.startswith("H6") and not self.hub.board.why, LONG)
        self.not_asked(board)
        h6.clear()
        self.black_button()
        self.asked(board)

    def test_a_damaged_name_does_not_end_the_questions(self):
        """One letter of noise in somebody's hello, just before the voltage gets too high."""
        for damaged in b"~", b"\\u007e", b'"', b"\xff":  # another name, and three broken lines
            with self.subTest(damaged):
                keyway.Supply.FILE.unlink(missing_ok=True)
                board = self.start(1800)
                self.asked(board)
                self.hub.EVERY = 99  # so the damage meets our hello, and not a question
                soon(lambda: not self.hub.mine, LONG)
                board.plan.append((b'"fw":"', damaged))
                self.ask("hello")
                self.assertEqual(board.plan, [])
                del self.hub.EVERY
                self.asked(board)
                self.mv = 2600
                self.shows("high", 2600)
                self.hub.board.close()

    def test_a_damaged_name_at_the_start_is_healed_by_connect(self):
        """The first hello has a wrong letter. The button Connect sends another one, and from then on we ask."""
        board = self.named(b"~eyway 0.1")
        self.not_asked(board)
        board.disguise.popitem()
        self.ask("hello")
        self.asked(board)


class Web(Bench):
    def test_other_websites_cannot_send_commands(self):
        board = self.begin()
        before, me = board.others(), f"localhost:{self.a.http}"
        for headers in ({"Origin": "https://example.com"}, {"Origin": "null"}, {"Origin": f"https://{me}"}, {"Origin": f"http://{me}.example.com"},
                        {"Origin": "http://localhost:1"}, {"Host": "example.com"}, {"Host": f"example.com:{self.a.http}"}, {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
            with self.subTest(headers):
                self.assertEqual(self.request("POST", "/api/cmd", "heal", **headers)[0], 403)
                self.assertEqual(self.request("GET", "/api/info", **headers)[0], 403)
        self.assertEqual(self.request("GET", "/api/cmd?heal")[0], 404)
        self.assertEqual(board.others(), before)
        self.assertEqual(self.request("POST", "/api/cmd", "heal", Origin=f"http://{me}", Host=me)[0], 200)

    def test_each_page_knows_its_own_commands(self):
        """With two pages, each one must see that the other has changed the card. A page can't look like a script, whatever it says it is."""
        self.begin()
        page, me = Page(self.a.http), {"Origin": f"http://localhost:{self.a.http}"}
        for headers in ({**me, "X-Page": "one"}, {**me, "X-Page": '"}\\u000a script' + "x" * 99}, me, {}, {"X-Page": "one"}):
            self.assertEqual(self.request("POST", "/api/cmd", "check", **headers)[0], 200)
        soon(lambda: len([m for m in page.heard if "cmd" in m]) == 5)
        self.assertEqual([m["from"] for m in page.heard if "cmd" in m], ["page one", 'page "}\\u000a scriptxxxxx', "page ", "script", "script"])

    def test_a_long_body_cannot_hide_a_second_request(self):
        """The server reads 100,000 bytes at most. What follows must not count as a new request."""
        board = self.begin()
        before = board.others()
        hidden = f"POST /api/cmd HTTP/1.1\r\nHost: localhost:{self.a.http}\r\nContent-Length: 4\r\n\r\nheal"
        for origin in "Origin: https://example.com\r\n", "":
            body = "x" * 100_000 + hidden
            with socket.create_connection(("127.0.0.1", self.a.http), timeout=2) as s, contextlib.suppress(OSError):
                s.sendall(f"POST /nothing HTTP/1.1\r\nHost: localhost:{self.a.http}\r\n{origin}Content-Length: {len(body)}\r\n\r\n{body}".encode())
                while s.recv(4096):
                    pass
        time.sleep(0.3)
        self.assertEqual(board.others(), before)

    def test_a_link_on_another_website_can_open_the_page(self):
        self.begin()
        self.assertEqual(self.request("GET", "/", Sec_Fetch_Site="cross-site")[0], 200)
        self.assertEqual(self.request("GET", "/cards.js", Sec_Fetch_Site="same-site")[0], 403)  # and nothing can load the cards

    def test_a_browser_that_hangs_up(self):
        self.begin()
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            for _ in range(5):
                s = socket.create_connection(("127.0.0.1", self.a.http), timeout=2)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh", 1, 0))  # close with a reset
                s.sendall(b"GET /core.js HTTP/1.1\r\nHost: localhost:%d\r\n" % self.a.http)
                s.close()
            time.sleep(0.5)
        self.assertEqual(said.getvalue(), "")

    def test_strange_sizes(self):
        self.begin()
        for size in "-5", "abc", "":
            self.assertEqual(self.request("POST", "/api/cmd", None, Content_Length=size)[0], 200)

    def test_only_this_computer_can_connect(self):
        self.begin()
        own = {i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)} - {"127.0.0.1"}
        for address in own:
            with self.assertRaises(OSError), socket.create_connection((address, self.a.http), timeout=1):
                pass

    def test_the_browser_refuses_scripts_from_elsewhere(self):
        self.begin()
        policy = dict(x.strip().split(" ", 1) for x in self.request("GET", "/")[1]["Content-Security-Policy"].split(";"))
        self.assertEqual(policy["default-src"], "'self'")
        self.assertNotIn("script-src", policy)  # so scripts follow default-src

    def test_the_page_asks_no_other_computer(self):
        """In the room of the show, the network can swallow a request. Then a page with fonts from the internet is empty for 30 s."""
        self.assertEqual([w for w in keyway.POLICY.replace(";", " ").split() if not re.fullmatch(r"[a-z]+-[a-z]+|'self'|'none'", w)], [])  # no address
        for name in "index.html", "style.css", "core.js", "cards.js", "sim.js", "app.js":  # each one by its name: cards-private.js is nobody's business
            text = (ROOT / "console" / name).read_text("utf-8").replace("'http://www.w3.org/2000/svg'", "")  # the name of SVG. Nobody loads it
            self.assertEqual(re.findall(r"(?i)(?:https?|wss?)://[^\s\"']*|(?:src|href)=[\"']?//.*|(?:url\(|@import)\s*[\"']?//.*", text), [], name)

    def test_the_page_never_builds_html_from_text(self):
        for name in "app.js", "sim.js":
            text = (ROOT / "console" / name).read_text("utf-8")
            self.assertIsNone(re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|srcdoc", text), name)


if __name__ == "__main__":
    main(__file__, Noise, Question, Named, Rehearsal, Voltage, Warned, Saved, Tabs, Minutes, Faults, Driver, Finding, Web, Together, Button, Emulated, Sentences, Practice)
