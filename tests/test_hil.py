#!/usr/bin/env python3
"""Does hil.py tell the truth? Each test plants one fault behind a fake serial port, and exactly the
right row must say FAIL. Needs Node.js, and no board. Run: python tests/test_hil.py"""
import contextlib
import io
import pathlib
import re
import sys
import threading
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE / "fake"), str(HERE)]
import hil  # noqa: E402
import serial  # noqa: E402
from side_by_side import main  # noqa: E402

assert pathlib.Path(serial.__file__).parent == HERE / "fake" / "serial", "these tests must never open a real port"
ALL = ["hello", "serial link", "F-RAM ID", "storage", "voltage", "all acts", "320 of 320", "heal"]
PARTS = {b'"fram":"00000000"': b'"fram":"12345678"', b'"mv":0': b'"mv":1800', b'"real":[]': b'"real":[3,5,6,7,8,11,12]'}


class Bench(unittest.TestCase):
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


class Truth(Bench):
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


class Button(Bench):
    def pressed_at(self, command):
        """Somebody presses the button right before the first answer to this command. The card on the stick changes."""
        todo = [command]

        def change(run, line):
            if not todo or not line.startswith(todo[0]):
                return run(line)
            todo.clear()
            run(b"poke 780 %02X" % (hil.CARD[780] ^ 0xFF))
            return serial.PRESS + run(line)
        return change

    def test_the_blue_button(self):
        """A press changes the card in the middle of a test. That isn't the board's fault, and it is said."""
        for command in b"poke", b"dump 8", b"map", b"write", b"heal", b"check":
            with self.subTest(command):
                code, rows, text = self.run_hil(change=self.pressed_at(command))
                self.assertEqual((code, len(rows)), (0, 8), text)
                self.assertIn("The blue button was pressed", text)
                self.assertTrue(text.splitlines()[-1].endswith("| button pressed"), text)
        self.assertNotIn("button", self.run_hil()[2])

    def test_half_a_press_before_a_restart(self):
        """The restart is the fault, also when somebody pressed the button right before it."""
        todo = [b"check"]

        def change(run, line):
            return b'~press heal\n~fram r 0020{"r":"boot"}\n' if line in todo and not todo.clear() else run(line)
        self.only("all acts", "restarted during check", change=change)

    def test_a_press_does_not_excuse_a_lost_fram(self):
        """The test runs again after a press. The second time, normal memory would look like a part that was never there."""
        state = []

        def change(run, line):
            out = run(line)
            if line.startswith(b"dump 1") and not state:
                state.append(1)
                return serial.PRESS + out
            if line == b"hello" and state:
                for empty, real in PARTS.items():
                    out = out.replace(real, empty)
            return out
        code, rows, text = self.run_hil(PARTS, change=change)
        self.assertEqual((code, rows["storage"]), (1, "FAIL"), text)
        self.assertIn("gone now", text)

    def test_a_press_does_not_excuse_a_damaged_line(self):
        """A press changes the card. It doesn't change letters on the wire."""
        press = self.pressed_at(b"poke")

        def change(run, line):
            out = press(run, line)
            return out.replace(serial.PRESS, serial.PRESS + b"fr\xffam\n")
        self.only("serial link", "a damaged line in the answer to poke", change=change)

    def test_a_press_while_the_cable_is_out(self):
        """It changes the stick, so the comparison would blame the F-RAM."""
        boots = []

        def change(run, line):
            if line == b"make":
                change.cards += 1
            if line == b"dump 8" and change.cards == len(boots) + 2:  # the first card is the one of the acts
                stick = run(line)
                first = not boots
                boots.append(1)

                def later():
                    if first:
                        run(b"poke 780 %02X" % (int(re.search(rb'"hex":"(\w+)"', stick)[1][1560:1562], 16) ^ 0xFF))
                    serial.world.open["COM5"].push((serial.PRESS if first else b"") + b'{"r":"boot"}\n')
                threading.Timer(0.5, later).start()
                return stick
            return run(line)
        change.cards = 0
        code, rows, text = self.run_hil(PARTS, change=change, args=("--port", "COM5", "--pull"))
        self.assertEqual((code, rows["survival"], len(boots)), (0, "PASS", 2), text)
        self.assertIn("button pressed", text)


class Storage(Bench):
    def test_the_fram_drops_out(self):
        """At the first hello the F-RAM is there. Then a wire comes loose, and normal memory takes its place."""
        for last, row in (b"poke", "serial link"), (b"dump 1", "storage"), (b"map", "all acts"):
            gone = []

            def change(run, line):
                out = run(line)
                if line.startswith(last):
                    gone.append(1)
                if line == b"hello" and gone:
                    for empty, real in PARTS.items():
                        out = out.replace(real, empty)
                return out
            self.only(row, "gone now", disguise=PARTS, change=change)

    def test_a_heal_that_only_paints_over(self):
        """The board keeps the damage and writes a new checksum over it, so every key fits."""
        def crc(data):
            c = 0
            for b in data:
                c ^= b << 8
                for _ in range(8):
                    c = (c << 1 ^ 0x1021 if c & 0x8000 else c << 1) & 0xFFFF
            return c

        def change(run, line):
            if line != b"heal":
                return run(line)
            stick = bytes.fromhex(re.search(rb'"hex":"(\w+)"', run(b"dump 8"))[1].decode())
            for i, (at, n) in enumerate(hil.BLOCKS):
                new = crc(stick[at:at + n - 2])
                if i in change.blocks and new != int.from_bytes(stick[at + n - 2:at + n], "little"):
                    run(b"poke %d %02X" % (at + n - 2, new & 255))
                    run(b"poke %d %02X" % (at + n - 1, new >> 8))
                    change.repairs += 1
                    return b'{"r":"heal","broken":%d,"healed":%d,"left":0,"names":0,"repairs":%d}\n~irq 5\n' % (1 << i, 1 << i, change.repairs)
            out = run(line)
            change.repairs += b'"healed":0' not in out
            return re.sub(rb'"repairs":\d+', b'"repairs":%d' % change.repairs, out)
        for change.blocks, bad in ((0, 1, 2, 3), ["all acts", "heal"]), ((0,), ["heal"]):
            change.repairs = 0
            code, rows, text = self.run_hil(change=change)
            self.assertEqual((code, [r for r in rows if rows[r] == "FAIL"]), (1, bad), text)

    def test_the_marks_stay_as_they_are(self):
        """The places 0 and 13 hold the marks that tell the board that its cards are there."""
        seen = []

        def change(run, line):
            seen.append(run(b"dump 0") + run(b"dump 13"))
            return run(line)
        self.run_hil(change=change)
        self.assertEqual(len(set(seen)), 1)
        self.assertEqual(seen[0].count(b"KEYWAY1".hex().upper().encode()), 2)

    def test_an_old_list_of_repairs(self):
        """The list of repairs survives a restart, so it doesn't start at 0."""
        def change(run, line):
            return re.sub(rb'"repairs":(\d+)', lambda m: b'"repairs":%d' % (int(m[1]) + 256), run(line))
        self.assertEqual(self.run_hil(change=change)[0], 0)

    def test_survival(self):
        """--pull: the board says boot, and the card made before must be there."""
        def change(run, line):
            if line == b"dump 7" and not change.done:
                change.done = True
                threading.Timer(0.5, lambda: serial.world.open["COM5"].push(change.boot(run))).start()
            return run(line)
        for boot, status in (lambda run: b'\0\xff{"r":"boot"}\n', "PASS"), (lambda run: run(b"\x01"), "FAIL"):
            change.done, change.boot = False, boot
            code, rows, text = self.run_hil(PARTS, change=change, args=("--port", "COM5", "--pull"))
            self.assertEqual((code, rows["survival"]), (int(status == "FAIL"), status), text)
            self.assertIn("switch off the 1.8 V stick", text)  # it feeds the F-RAM, so the cable alone proves nothing
        code, rows, text = self.run_hil(args=("--port", "COM5", "--pull"))
        self.assertEqual((code, rows["survival"]), (0, "NOT CONNECTED"), text)


class Broken(Bench):
    def test_a_restart_at_the_very_end(self):
        """All tests are done, and then the last command fails: that is one FAIL, and no test is missing."""
        plugs = []

        def change(run, line):
            plugs.append(line)
            return b'{"r":"boot"}\n' if line == b"plug 1" and plugs.count(line) == 5 else run(line)
        code, rows, text = self.run_hil(change=change)
        self.assertEqual((code, rows.get("the end")), (1, "FAIL"), text)
        self.assertNotIn("didn't run", text)

    def test_noise_in_the_first_hello(self):
        code, rows, text = self.run_hil(plan=[(b'{"r":"hello","fw"', b"\xff")])
        self.assertEqual((code, rows["hello"]), (0, "PASS"), text)

    def test_letters_that_go_missing(self):
        """What is left can still be JSON."""
        code, rows, text = self.run_hil({b'"kept":["': b'"kept":[],"x":["'})
        self.assertEqual((code, rows["all acts"], rows["320 of 320"]), (1, "FAIL", "PASS"), text)
        self.only("serial link", "~fram", disguise={b"~fram w 0022": b"~fram w 0032"})

    def test_wrong_fram_id(self):
        """Also the right ID, from a chip that the board gave up after a write that didn't come back."""
        self.only("F-RAM ID", "ID 12345678 answers, but the board doesn't use it", disguise={b'"fram":"00000000"': b'"fram":"12345678"'})
        self.only("F-RAM ID", "but the ID is 00000000", disguise={b'"real":[]': b'"real":[6]'})
        self.assertEqual(self.run_hil({b'"fram":"00000000"': b'"fram":"FFFFFFFF"'})[1]["F-RAM ID"], "NOT CONNECTED")

    def test_voltage(self):
        for mv, status in (1709, "FAIL"), (1710, "PASS"), (1890, "PASS"), (1891, "FAIL"), (0, "NOT CONNECTED"):
            code, rows, _ = self.run_hil({**PARTS, b'"mv":0': b'"mv":%d' % mv})
            self.assertEqual((code, rows["voltage"]), (int(status == "FAIL"), status), mv)
        self.only("voltage", "3300 mV", disguise={b'"mv":0': b'"mv":3300'})  # also when the board doesn't call it real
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
    main(__file__, Truth, Button, Storage, Broken)
