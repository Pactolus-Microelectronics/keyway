#!/usr/bin/env python3
"""Does hil.py tell the truth? Each test plants one fault behind a fake serial port, and exactly the
right row must say FAIL. Needs Node.js, and no board. Run: python tests/test_hil.py"""
import contextlib
import io
import pathlib
import re
import sys
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE / "fake"), str(HERE)]
import hil  # noqa: E402
import serial  # noqa: E402

assert pathlib.Path(serial.__file__).parent == HERE / "fake" / "serial", "these tests must never open a real port"
ALL = ["hello", "serial link", "F-RAM ID", "storage", "voltage", "all acts", "320 of 320", "heal"]
PARTS = {b'"fram":"00000000"': b'"fram":"12345678"', b'"mv":0': b'"mv":1800', b'"real":[]': b'"real":[3,5,6,7,8,11,12]'}


class Truth(unittest.TestCase):
    def run_hil(self, disguise=None, plan=(), change=None, args=("--port", "COM5"), ports="COM3=bluetooth COM5=cp2102", rounds=(20, 64, 5)):
        """Returns the exit code, {row: status} and the whole text."""
        world, begin = serial.world, serial.Board.__init__
        world.__init__(ports)
        self.addCleanup(world.__init__)

        def with_faults(board):
            begin(board)
            board.disguise.update(disguise or {})
            board.plan = list(plan)
            if change:
                run = board.run
                board.run = lambda line: change(run, line)
        said = io.StringIO()
        with mock.patch.object(serial.Board, "__init__", with_faults), mock.patch.object(sys, "argv", ["hil.py", "--quick", *args]), \
                mock.patch.object(hil, "QUICK", rounds), contextlib.redirect_stdout(said):
            code = hil.main()
        rows = dict(re.findall(r"^  (\S.{12}) (PASS|FAIL|NOT CONNECTED) ", said.getvalue(), re.M))
        return code, {k.strip(): v for k, v in rows.items()}, said.getvalue()

    def only(self, row, words, **faults):
        code, rows, text = self.run_hil(**faults)
        self.assertEqual((code, [r for r in rows if rows[r] == "FAIL"]), (1, [row]), text)
        self.assertIn(words, text)
        return text

    def test_a_bare_board(self):
        code, rows, text = self.run_hil(rounds=hil.QUICK)
        self.assertEqual(list(rows), ALL)
        self.assertEqual((code, [r for r in rows if rows[r] == "NOT CONNECTED"]), (0, ["F-RAM ID", "storage", "voltage"]), text)
        last = text.splitlines()[-1]
        self.assertRegex(last, r"^Keyway HIL \| \d{4}-\d\d-\d\d \d\d:\d\d \| COM5 \| CPU 410FC241 \| link 300/300 \| acts 11/11 \| bytes 320/320 "
                               r"\| heal 100/100 \| slowest answer \d+ ms \| 5 PASS \| 0 FAIL \| 3 NOT CONNECTED \(F-RAM ID, storage, voltage\)$")
        self.assertEqual(serial.world.board.commands[-1], "plug 1")

    def test_finds_the_port_itself(self):
        self.assertIn("| COM5 |", self.run_hil(args=())[2])

    def test_everything_connected(self):
        code, rows, text = self.run_hil(PARTS)
        self.assertEqual((code, set(rows.values())), (0, {"PASS"}), text)

    def test_the_emulator_is_not_a_board(self):
        self.only("hello", "that is QEMU", disguise={b"410FC241": b"410FC240"})

    def test_wrong_fram_id(self):
        self.only("F-RAM ID", "wrong ID, 12345678", disguise={b'"fram":"00000000"': b'"fram":"12345678"'})
        self.only("F-RAM ID", "but the ID is 00000000", disguise={b'"real":[]': b'"real":[6]'})
        self.assertEqual(self.run_hil({b'"fram":"00000000"': b'"fram":"FFFFFFFF"'})[1]["F-RAM ID"], "NOT CONNECTED")

    def test_voltage(self):
        for mv, status in (1709, "FAIL"), (1710, "PASS"), (1890, "PASS"), (1891, "FAIL"), (0, "NOT CONNECTED"):
            code, rows, _ = self.run_hil({**PARTS, b'"mv":0': b'"mv":%d' % mv})
            self.assertEqual((code, rows["voltage"]), (int(status == "FAIL"), status), mv)
        self.only("voltage", "sends no value", disguise={b'"mv":0,': b"", b'"real":[]': b'"real":[7]'})

    def test_a_write_that_does_nothing(self):
        lie = b'{"r":"write","err":0,"line":0,"from":"' + b"1" * 320 + b'"}\n~irq 6\n'
        code, rows, text = self.run_hil(change=lambda run, line: lie if line == b"write" else run(line))
        self.assertEqual((code, rows["320 of 320"]), (1, "FAIL"), text)
        self.assertIn("of 320 bytes are right", text)

    def test_a_storage_that_forgets_one_byte(self):
        code, rows, text = self.run_hil(PARTS, change=lambda run, line: run(b"poke 700 00") if line.startswith(b"poke 700 ") else run(line))
        self.assertEqual((code, rows["storage"]), (1, "FAIL"), text)

    def test_a_board_that_calls_a_damaged_card_healthy(self):
        code, rows, text = self.run_hil({b'"ok":7,': b'"ok":15,'})
        self.assertEqual((code, rows["all acts"]), (1, "FAIL"), text)
        self.assertIn("poke: the board says 15, right is 7", text)

    def test_a_heal_that_heals_nothing(self):
        code, rows, text = self.run_hil({b'"healed":8': b'"healed":0'})
        self.assertEqual((code, rows["all acts"], rows["heal"]), (1, "FAIL", "FAIL"), text)

    def test_one_lost_letter(self):
        self.only("serial link", "a damaged", plan=[(b'{"r":"poke"', b"\xff")])

    def test_a_restart(self):
        self.only("all acts", "restarted during check", plan=[(b"~crc 2", "restart")])

    def test_a_pulled_cable(self):
        code, rows, text = self.run_hil(plan=[(b'{"r":"dump"', "pull")])
        self.assertEqual((code, list(rows)[-1], rows["storage"]), (1, "storage", "FAIL"), text)
        self.assertIn("The link broke", text)
        self.assertIn("The other tests didn't run.", text)

    def test_port_trouble(self):
        for ports, words in {"COM5=busy": "COM5 is busy", "COM3=bluetooth": "COM5 isn't there", "COM5=silent": "The board is silent",
                             "COM5=rubbish": "it is rubbish", "COM5=stranger": "isn't Keyway"}.items():
            code, _, text = self.run_hil(ports=ports)
            self.assertEqual(code, 1)
            self.assertIn(words, text)
            self.assertIn("The other tests didn't run.", text)

    def test_never_shows_card_bytes_or_names(self):
        name = hil.CARD[521:551].split(b"\0")[0].strip()
        code, rows, text = self.run_hil({name: b"SECRET", b'"hex":"' + hil.CARD[:1].hex().upper().encode(): b'"hex":"FF'})
        self.assertEqual(rows["all acts"], "FAIL")
        self.assertNotIn("SECRET", text)
        self.assertIsNone(re.search(r"[0-9A-F]{12}", text))


if __name__ == "__main__":
    unittest.main(warnings="ignore")
