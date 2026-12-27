#!/usr/bin/env python3
"""Does keyway.py survive a bad day? A fake serial port does the harm: tests/fake/serial.
Needs Node.js, and no board. Run: python tests/test_keyway.py"""
import argparse
import contextlib
import http.client
import http.server
import io
import json
import os
import pathlib
import re
import socket
import struct
import subprocess
import sys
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
LAPTOP = "COM3=bluetooth COM4=bluetooth COM5=cp2102 COM6=bluetooth"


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


class Page:
    """A page that listens. Like a browser, it opens the stream again when it ends."""

    def __init__(self, port):
        self.port, self.heard, self.streams = port, [], 0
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
                        self.heard.append(json.loads(line[6:]))
            except OSError:
                return
            time.sleep(0.1)


class Bench(unittest.TestCase):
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
        soon(lambda: self.hub.board.why)
        time.sleep(1)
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
        time.sleep(0.2)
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
        time.sleep(1)
        with mock.patch.object(serial.Serial, "write", lambda port, data: port.push(b'{"r":"boot"}\n') or board.heard(data) and len(data)):
            board.asleep = False
            time.sleep(1.2)
        soon(lambda: not self.hub.board.why, 5)
        self.assertEqual(self.hub.counts, {"reconnects": 0, "restarts": 1})

    def test_silent_and_then_the_cable_is_pulled(self):
        board = self.begin()
        self.silent()
        self.world.pull("COM5")
        time.sleep(1)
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
        with mock.patch("serial.tools.list_ports.comports", side_effect=OSError("no more data")):
            time.sleep(1)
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


class Sentences(unittest.TestCase):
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


class Rehearsal(Bench):
    def rehearse(self, seconds=4, plan=(), disguise=None, during=None, change=None):
        """Returns the exit code, the counts of the last line, and the whole text."""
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
        code, n, text = self.rehearse(8, plan=[(b'{"r":"heal"', "pull")], during=hand)
        self.assertGreater(n.pop("shows"), 0)
        self.assertEqual((code, n), (0, {"errors": 0, "reconnects": 1, "restarts": 0}), text)

    def test_a_restart_counts_as_a_restart(self):
        code, n, text = self.rehearse(6, plan=[(b"~crc 3", "restart")])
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
        code, n, text = self.rehearse(4, change=change)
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

    def test_without_a_board(self):
        with self.assertRaises(SystemExit) as e, contextlib.redirect_stdout(io.StringIO()):
            serial.world.__init__("COM3=bluetooth")
            keyway.rehearse(argparse.Namespace(port=None, emu=False, practice=False, http=free_port(), minutes=1))
        self.assertIn("A rehearsal needs a board", str(e.exception))


class Web(Bench):
    def request(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.a.http, timeout=5)
        c.request(method, path, body, {k.replace("_", "-"): v for k, v in headers.items()})
        r = c.getresponse()
        return r.status, r.headers, r.read()

    def test_other_websites_cannot_send_commands(self):
        board = self.begin()
        before, me = len(board.commands), f"localhost:{self.a.http}"
        for headers in ({"Origin": "https://example.com"}, {"Origin": "null"}, {"Origin": f"https://{me}"}, {"Origin": f"http://{me}.example.com"},
                        {"Origin": "http://localhost:1"}, {"Host": "example.com"}, {"Host": f"example.com:{self.a.http}"}, {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
            with self.subTest(headers):
                self.assertEqual(self.request("POST", "/api/cmd", "heal", **headers)[0], 403)
                self.assertEqual(self.request("GET", "/api/info", **headers)[0], 403)
        self.assertEqual(self.request("GET", "/api/cmd?heal")[0], 404)
        self.assertEqual(len(board.commands), before)
        self.assertEqual(self.request("POST", "/api/cmd", "heal", Origin=f"http://{me}", Host=me)[0], 200)

    def test_a_long_body_cannot_hide_a_second_request(self):
        """The server reads 100,000 bytes at most. What follows must not count as a new request."""
        board = self.begin()
        before = len(board.commands)
        hidden = f"POST /api/cmd HTTP/1.1\r\nHost: localhost:{self.a.http}\r\nContent-Length: 4\r\n\r\nheal"
        for origin in "Origin: https://example.com\r\n", "":
            body = "x" * 100_000 + hidden
            with socket.create_connection(("127.0.0.1", self.a.http), timeout=2) as s, contextlib.suppress(OSError):
                s.sendall(f"POST /nothing HTTP/1.1\r\nHost: localhost:{self.a.http}\r\n{origin}Content-Length: {len(body)}\r\n\r\n{body}".encode())
                while s.recv(4096):
                    pass
        time.sleep(0.3)
        self.assertEqual(len(board.commands), before)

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

    def test_the_page_never_builds_html_from_text(self):
        for name in "app.js", "sim.js":
            text = (ROOT / "console" / name).read_text("utf-8")
            self.assertIsNone(re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|srcdoc", text), name)


if __name__ == "__main__":
    main(__file__, Noise, Rehearsal, Faults, Finding, Web, Button, Sentences, Practice)
