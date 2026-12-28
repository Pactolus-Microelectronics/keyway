#!/usr/bin/env python3
"""Does hil.py tell the truth? Each test plants one fault behind a fake serial port, and exactly the
right row must say FAIL. Needs Node.js, and no board. Run: python tests/test_hil.py"""
import collections
import contextlib
import io
import json
import pathlib
import re
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE / "fake"), str(HERE)]
import hil  # noqa: E402
import keyway  # noqa: E402
import serial  # noqa: E402
from side_by_side import main  # noqa: E402

assert pathlib.Path(serial.__file__).parent == HERE / "fake" / "serial", "these tests must never open a real port"
FOLDER = tempfile.TemporaryDirectory()
ALARM = keyway.Supply.FILE = pathlib.Path(FOLDER.name) / "alarm.json"  # the real alarm of this folder must stay as it is, whatever happens here
ALL = ["hello", "serial link", "F-RAM ID", "storage", "all acts", "320 of 320", "heal", "voltage"]
PARTS = {b'"fram":"00000000"': b'"fram":"06805160"', b'"mv":0': b'"mv":1800', b'"real":[]': b'"real":[3,5,6,7,8,11,12]'}
# What a person must do about a voltage that is too high, word for word. test_the_same_order_everywhere looks for it in every place that says it
NOW = "SWITCH THE 1.8 V OFF NOW: pull the board's Mini-USB cable, or switch the stick off"
STEPS = ["Pull out the board's Mini-USB cable. The stick gets its power from the board, so its 1.8 V goes off too.", "Lift the F-RAM out.",
         "Plug USB in, switch the stick on, and set it to 1.8 V. Measure at the F-RAM's empty place with the multimeter.", "Pull USB out again, and put the F-RAM back.",
         "Plug USB in only if it was between 1.71 and 1.89 V there. If not, leave the F-RAM out"]


def card(answer):
    """The bytes in the answer to dump."""
    return bytes.fromhex(re.search(rb'"hex":"(\w+)"', answer)[1].decode())


class Bench(unittest.TestCase):
    def run_hil(self, disguise=None, plan=(), change=None, args=("--port", "COM5"), ports="COM3=bluetooth COM5=cp2102", rounds=(20, 64, 5), alarm=None):
        """Returns the exit code, {row: status} and the whole text. alarm: what keyway.py's file says before the run. None: there is no file."""
        ALARM.unlink(missing_ok=True)
        if alarm is not None:
            ALARM.write_bytes(alarm)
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
                               r"\| heal 100/100 \| slowest answer \d+ ms \| 5 PASS \| 0 FAIL \| 3 NOT CONNECTED \(F-RAM ID, storage, voltage\) "
                               r"\| not tested: lights, button and screen need your eyes$")
        commands = [c for c in serial.world.board.commands if c]
        self.assertEqual(([c for c in commands if c != "hello"][-1], commands[-1]), ("plug 1", "hello"))  # the public card is back, and the last question is about the voltage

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
        self.assertNotIn("button was pressed", self.run_hil()[2])
        self.assertNotIn("button pressed", self.run_hil()[2])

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
            code, rows, text = self.run_hil(PARTS, change=change)
            self.assertEqual((code, [r for r in rows if rows[r] == "FAIL"]), (1, [row, "voltage"]), text)  # the voltage went with it
            self.assertRegex(text, rf"{row} +FAIL .*gone now")

    def test_a_heal_that_only_paints_over(self):
        """The board keeps the damage and writes a new checksum over it, so every key fits. Its answer and its list of
        repairs look like those of a real repair. In the header, the painter always leaves the old names there, and
        Heal always writes new ones: so it can't hide, whatever byte the dice hit."""
        def change(run, line):
            if line != b"heal":
                return run(line)
            before = card(run(b"dump 8"))
            answer = run(line)
            for i, (at, n) in enumerate(hil.BLOCKS):
                painted = bytearray(before)
                painted[at + n - 2:at + n] = hil.sums(before)[i][0].to_bytes(2, "little")
                if i in blocks and painted != before:
                    for x in range(at, at + n):
                        run(b"poke %d %02X" % (x, painted[x]))
            return answer
        for blocks, bad in ((0, 1, 2, 3), ["all acts", "heal"]), ((0,), ["heal"]):
            code, rows, text = self.run_hil(change=change)
            self.assertEqual((code, [r for r in rows if rows[r] == "FAIL"]), (1, bad), text)
            self.assertRegex(text, r"heal +FAIL +round 5: the keys fit, but \d+ bytes are wrong")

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
            change.makes += line == b"make"
            if line == b"dump 8" and change.makes == 2:  # the last question before the wait. An earlier restart would hit another test
                change.makes += 1
                threading.Timer(0.5, lambda: serial.world.open["COM5"].push(change.boot(run))).start()
            return run(line)
        for boot, status in (lambda run: b'\0\xff{"r":"boot"}\n', "PASS"), (lambda run: run(b"\x01"), "FAIL"):
            change.makes, change.boot = 0, boot
            code, rows, text = self.run_hil(PARTS, change=change, args=("--port", "COM5", "--pull"))
            self.assertEqual((code, rows["survival"]), (int(status == "FAIL"), status), text)
            self.assertIn("switch off the 1.8 V stick", text)  # it feeds the F-RAM, so with a supply of its own the cable alone proves nothing
            self.assertIn("Does the stick get its 5 V from the board? Then the cable alone is enough, and the stick's switch stays on.", text)
        code, rows, text = self.run_hil(args=("--port", "COM5", "--pull"))
        self.assertEqual((code, rows["survival"]), (0, "NOT CONNECTED"), text)


class Quiet(Bench):
    """Faults that a table can hide: hil.py once said PASS for each of them. Everything is connected here."""

    def planted(self, row, words, change, rounds=(20, 64, 8)):
        text = self.only(row, words, disguise=PARTS, change=change, rounds=rounds)
        self.assertRegex(text, rf"{row} +FAIL .*{re.escape(words)}")
        return text

    def test_dump_always_sends_the_stick(self):
        def change(run, line):
            return run(b"dump 8").replace(b"~irq 7", b"~irq %d" % (len(line) + 1)) if line.startswith(b"dump") else run(line)
        code, rows, text = self.run_hil(PARTS, change=change)
        self.assertEqual((code, rows["storage"]), (1, "FAIL"), text)
        self.assertIn("asked for place 0, and place 8 came", text)

    def test_a_write_that_also_lands_in_another_place(self):
        """An address line that sticks. Card 2 isn't on the stick, so nobody looks at it."""
        wrong = {}

        def change(run, line):
            if line.startswith(b"poke"):
                wrong[int(line.split()[1])] = int(line.split()[2], 16)
            out = run(line)
            if line != b"dump 2":
                return out
            two = bytearray(card(out))
            for at, value in wrong.items():
                two[at] = value
            return out.replace(card(out).hex().upper().encode(), two.hex().upper().encode())
        self.planted("storage", "writing to the stick also changed place 2", change)

    def test_a_voltage_that_goes_wrong_later(self):
        late = []

        def change(run, line):
            late.extend([1] * line.startswith(b"src"))
            return run(line).replace(b'"mv":1800', b'"mv":3300') if late else run(line)
        code, rows, text = self.run_hil(PARTS, change=change)
        self.assertEqual((code, [r for r in rows if rows[r] == "FAIL"]), (1, ["all acts", "voltage"]), text)
        self.assertRegex(text, r"all acts +FAIL +SWITCH THE 1\.8 V OFF NOW.*1800 mV before, 3300 mV now")

    def test_a_voltage_that_is_low_and_then_too_high(self):
        late = []

        def change(run, line):
            late.extend([1] * line.startswith(b"src"))
            return run(line).replace(b'"mv":1800', b'"mv":2600' if late else b'"mv":300')
        code, rows, text = self.run_hil(PARTS, change=change)
        self.assertEqual((code, [r for r in rows if rows[r] == "FAIL"]), (1, ["all acts", "voltage"]), text)
        self.assertRegex(text, r"all acts +FAIL +SWITCH THE 1\.8 V OFF NOW.*300 mV before, 2600 mV now")

    def test_a_voltage_that_is_good_only_for_a_moment(self):
        """It was too high at the start, and good in every later answer."""
        hellos = []

        def change(run, line):
            hellos.extend([1] * (line == b"hello"))
            return run(line).replace(b'"mv":1800', b'"mv":2500') if len(hellos) < 5 else run(line)
        self.planted("voltage", "2500 mV", change)

    def test_checksums_with_swapped_bytes(self):
        def change(run, line):
            swap = lambda m: b'"' + m[1][2:] + m[1][:2] + b'"'  # noqa: E731
            return re.sub(rb'"([0-9A-F]{4})"', swap, run(line)) if line == b"check" else run(line)
        self.planted("all acts", "the checksums aren't those of the stick", change)

    def test_a_trace_that_lies(self):
        """The page draws its locks and lights from these lines."""
        for old, new in ((rb"~crc (\d) (\w+) (\w+)", rb"~crc \1 0000 0000"), (rb"~light 3 1", rb"~light 3 0"),
                         (rb"~light 3 1", rb"~light 3 1\n~tone 1047")):  # this one is what a board with an older firmware says
            self.planted("all acts", "the lines ~crc and ~light are wrong", lambda run, line: re.sub(old, new, run(line)))

    def test_wrong_origins(self):
        def change(run, line):
            return re.sub(rb'"from":"\d+"', b'"from":"' + b"1" * 320 + b'"', run(line))
        code, rows, text = self.run_hil(PARTS, change=change)
        self.assertEqual((code, [r for r in rows if rows[r] == "FAIL"]), (1, ["all acts", "320 of 320"]), text)
        self.assertRegex(text, r"320 of 320 +FAIL +the bytes are right, but \d+ of 320 origins are wrong")
        self.assertRegex(text, r"write: \d+ of 320 origins are wrong\. make: \d+ of 320 origins are wrong")

    def test_a_wrong_speed(self):
        self.planted("all acts", "read: the decoded text isn't the one of the public card", lambda run, line: run(line).replace(b"|6000|", b"|0060|"))

    def test_a_restart_in_the_first_hello(self):
        done = []

        def change(run, line):
            return b'{"r":"boot"}\n' + run(line) if line == b"hello" and not done and not done.append(1) else run(line)
        self.planted("hello", "the board has just restarted", change)

    def test_a_restart_behind_a_press(self):
        """The press excuses the changed card, but not the restart that comes before the second try."""
        state = {"at": 0}

        def change(run, line):
            if state["at"] == 0 and line == b"plug 1":
                state["at"] = 1
            elif state["at"] == 1 and line == b"dump 8":
                state["at"] = 2
                run(b"poke 780 11")
                return serial.PRESS + run(line)
            elif state["at"] == 2 and line == b"":
                state["at"] = 3
                return run(b"\x01")
            return run(line)
        self.planted("storage", "The board also restarted", change)
        self.assertEqual(state["at"], 3)

    def test_slower_than_keyway_waits(self):
        def change(run, line):
            if line == b"make":
                time.sleep(hil.PATIENCE + 0.5)
            return run(line)
        self.planted("all acts", "no full answer to make within 3 s", change)

    def test_a_list_of_repairs_that_stays_empty(self):
        self.planted("heal", "the list of repairs in place 9 is wrong",
                     lambda run, line: re.sub(rb'"hex":"\w+"', b'"hex":"' + b"00" * 1024 + b'"', run(line)) if line == b"dump 9" else run(line))

    def test_place_7_still_holds_the_last_card(self):
        """A second run must not take the card of the first run for its own."""
        self.run_hil(PARTS)
        old = []

        def change(run, line):
            if not old:
                for text in hil.BOX.replace("TG-6000-38-38-78", first).splitlines():
                    run(b"src " + text.encode() if text else b"src")
                run(b"make")
                old.append(run(b"dump 7"))
                run(b"plug 1")
            return old[0] if line == b"dump 7" else run(line)
        first = "HIL-TEST"
        self.planted("all acts", "make: the stick and place 7 differ", change)
        names = set()
        self.run_hil(change=lambda run, line: names.update(re.findall(rb"src name = \"(HIL-\w+)", line)) or run(line))
        self.run_hil(change=lambda run, line: names.update(re.findall(rb"src name = \"(HIL-\w+)", line)) or run(line))
        self.assertEqual(len(names), 2)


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
        self.only("F-RAM ID", "ID 06805160 answers, but the board doesn't use it", disguise={b'"fram":"00000000"': b'"fram":"06805160"'})
        for chip in b"06825160", b"60518006", b"12345678":  # the 3 V sister, the right ID with its bytes swapped, and any other
            self.only("F-RAM ID", f"but the ID is {chip.decode()}", disguise={**PARTS, b'"fram":"00000000"': b'"fram":"%s"' % chip})
        self.assertEqual(self.run_hil({**PARTS, b'"fram":"00000000"': b'"fram":"06805167"'})[0], 0)  # another revision of the right chip
        self.only("F-RAM ID", "but the ID is 00000000", disguise={b'"real":[]': b'"real":[6]'})
        self.assertEqual(self.run_hil({b'"fram":"00000000"': b'"fram":"FFFFFFFF"'})[1]["F-RAM ID"], "NOT CONNECTED")

    # The first real board said 0 because the stick's own switch was off, and nothing told where to look. Nobody may switch it on with the F-RAM in its place
    NO_VOLTAGE = (". Does this board have a 1.8 V stick? First pull USB out and lift the F-RAM out, then look at the 1.8 V stick's own switch. "
                  "A bad contact can also hide a high voltage, so only the multimeter can tell\n")

    def test_no_voltage_yet(self):
        for real in b"", b"5,8,11,12", b"3,4,5,8,9,10,11,12,13":
            code, rows, text = self.run_hil({b'"real":[]': b'"real":[%s]' % real})
            self.assertEqual((code, rows["voltage"]), (0, "NOT CONNECTED"), text)
            self.assertRegex(text, "voltage +NOT CONNECTED +no steady voltage at PC1" + re.escape(self.NO_VOLTAGE))

    def test_the_voltage_was_there(self):
        """0 now, but the board has measured one since its start. With a typed voltage the F-RAM counts on it, so that is a FAIL, as when it goes away
        during the run. Without one it is honest: somebody has switched the stick off, or has touched a bare board."""
        for highest in 300, 1800:
            seen = {b'"max":0': b'"max":%d' % highest}
            text = self.only("voltage", "The board can't measure the 1.8 V any more: the stick is off, or a contact is loose.", disguise={**seen, b'"typed":0': b'"typed":1800'})
            self.assertRegex(text, r"voltage +FAIL .*HIGH voltage.*multimeter before you turn anything, and pull USB out and lift the F-RAM out")
            code, rows, text = self.run_hil(seen)
            self.assertEqual((code, rows["voltage"]), (0, "NOT CONNECTED"), text)
            self.assertRegex(text, f"voltage +NOT CONNECTED +no steady voltage at PC1 now, after {highest} mV" + re.escape(self.NO_VOLTAGE))
        self.assertEqual(self.run_hil({b'"typed":0': b'"typed":1800'})[1]["voltage"], "NOT CONNECTED")  # it was never there

    def test_the_black_button(self):
        """The voltage came after the board's start. Then the F-RAM is out of use until somebody presses the black button, and the page says so too."""
        open_, button = {b'"typed":0': b'"typed":1800', b'"mv":0': b'"mv":1800', b'"real":[]': b'"real":[5,7,8,11,12]'}, "Press the black button; if that doesn't help, look at its wires"
        code, rows, text = self.run_hil(open_)
        self.assertEqual((code, rows["F-RAM ID"], rows["voltage"]), (0, "NOT CONNECTED", "PASS"), text)
        self.assertRegex(text, f"F-RAM ID +NOT CONNECTED +ID 00000000: both locks are open, but the F-RAM is not in use. {button}\n")
        self.only("F-RAM ID", f"ID 06805160 answers, but the board doesn't use it: the wrong chip, or a loose wire. {button}\n", disguise={**open_, b'"fram":"00000000"': b'"fram":"06805160"'})
        for less in {b'"typed":0': b'"typed":0'}, {b'"mv":0': b'"mv":0', b'"real":[]': b'"real":[5]'}, {b'"mv":0': b'"mv":1709'}, {b'"max":0': b'"max":2600'}:
            self.assertNotIn(button, self.run_hil({**open_, **less})[2])  # a lock is closed, or the voltage was too high
        self.assertNotIn(button, self.run_hil(open_, alarm=b'{"high": 2600}')[2])  # the order of the alarm comes first

    def test_voltage(self):
        for mv, status in (1709, "FAIL"), (1710, "PASS"), (1890, "PASS"), (1891, "FAIL"), (0, "FAIL"):
            code, rows, _ = self.run_hil({**PARTS, b'"mv":0': b'"mv":%d' % mv})
            self.assertEqual((code, rows["voltage"]), (int(status == "FAIL"), status), mv)
        code, rows, text = self.run_hil({**PARTS, b'"mv":0': b'"mv":0', b'"real":[]': b'"real":[3,5,6,8,11,12]'})  # no 7: it doesn't measure
        self.assertEqual((code, rows["voltage"]), (0, "NOT CONNECTED"), text)
        self.assertRegex(text, "voltage +NOT CONNECTED +no steady voltage at PC1" + re.escape(self.NO_VOLTAGE))
        self.only("voltage", "3300 mV", disguise={b'"mv":0': b'"mv":3300'})  # also when the board doesn't call it real
        self.only("voltage", "sends no value", disguise={b'"mv":0,': b"", b'"real":[]': b'"real":[7]'})

    def test_a_voltage_that_is_too_high(self):
        """The F-RAM has a supply of its own, the 1.8 V stick. Only a person can switch that off, and the order can't wait for the table."""
        for mv in 1891, 2600:
            text = self.only("voltage", f"{mv} mV", disguise={**PARTS, b'"mv":0': b'"mv":%d' % mv})
            self.assertRegex(text, rf"voltage +FAIL +{NOW}\. The board measured {mv} mV")
            for order in re.findall("SWITCH THE.*", text):  # nobody may set the stick while the F-RAM hangs on it
                self.assertTrue(order.startswith(NOW + ". "), order)
                at = [order.index(f" {i}. {step}") for i, step in enumerate(STEPS, 1)]
                self.assertEqual(at, sorted(at), order)
                self.assertNotRegex(order, "black button|n't help")  # USB comes in last, and that starts the board anyway. And pulling it helps
            self.assertLess(text.index(NOW), text.index("  hello  "), text)
            self.assertEqual((text.count("SWITCH THE"), "dangerous" in text), (2, False), text)  # at once, and in the table

    def test_a_voltage_that_is_too_low(self):
        for mv in 1709, 300:
            text = self.only("voltage", f"{mv} mV", disguise={**PARTS, b'"mv":0': b'"mv":%d' % mv})
            self.assertRegex(text, r"voltage +FAIL +.* too low.*loose contact can also make a HIGH voltage look low.*[Mm]easure with the multimeter before you turn anything")
            self.assertNotRegex(text, "(?i)dangerous|set too low|unplug|switch the|\\bnow\\b")
            self.assertIn("pull USB out and lift the F-RAM out before you set the stick", text)  # nobody touches the F-RAM while it has power

    def test_a_voltage_that_was_too_high_and_is_low_now(self):
        """Somebody has switched the stick off meanwhile. The table must still say what was wrong."""
        heard = []

        def change(run, line):
            heard.extend([line] * (line == b"hello"))
            return run(line).replace(b'"mv":1800', b'"mv":2600' if len(heard) < 4 else b'"mv":300')
        text = self.run_hil(PARTS, change=change)[2]
        self.assertRegex(text, rf"voltage +FAIL +{NOW}\. .*2600 mV")

    def test_a_voltage_that_the_board_cannot_measure_any_more(self):
        late = []

        def change(run, line):
            late.extend([1] * line.startswith(b"src"))
            return run(line).replace(b'"mv":1800', b'"mv":0').replace(b",7,", b",") if late else run(line)  # board_real() then leaves week 7 out
        code, rows, text = self.run_hil(PARTS, change=change)
        self.assertEqual((code, [r for r in rows if rows[r] == "FAIL"]), (1, ["all acts", "voltage"]), text)
        self.assertIn("1800 mV before, 0 mV now", text)
        self.assertRegex(text, r"all acts +FAIL +The board can't measure the 1\.8 V any more: the stick is off, or a contact is loose.*multimeter before you turn anything")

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

    def test_an_emulator_that_ends_has_no_cable(self):
        class Ends:
            """It says hello, and then it is gone."""
            GONE, COUNT, close = hil.Emulator.GONE, "restarts", lambda self: None

            def __init__(self):
                self.out = [b"", b'{"r":"boot"}\n{"r":"hello","fw":"keyway 0.1","cpu":"410FC240","fram":"00000000","mv":0,"real":[]}\n~irq 6\n']

            def write(self, data):
                pass

            def read(self):
                if not self.out:
                    raise OSError("closed")
                return self.out.pop(0)
        with mock.patch.object(hil, "Emulator", Ends):
            code, rows, text = self.run_hil(args=("--emu",))
        self.assertEqual((code, list(rows.values())), (1, ["FAIL"]), text)
        self.assertIn("The emulator stopped", text)
        self.assertNotIn("cable", text)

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


class Firmware:
    """Does what firmware/fram.c does, with everything connected: as soon as the voltage isn't good, the F-RAM is given up until
    the next start, and the next access says ~fram lost. volts(n) is the voltage at this moment. n counts each command.
    "max" is the highest one since the start."""

    def __init__(self, volts):
        self.volts, self.n, self.fram, self.tell, self.max = volts, collections.Counter(), None, False, 0

    def __call__(self, run, line):
        name = line.split(b" ")[0].decode("latin-1")
        self.n[name] += 1
        mv = self.volts(self.n)
        good = hil.LOW <= mv <= hil.HIGH
        if self.fram is None or name == "\x01":
            self.fram, self.tell, self.max = good, False, 0
        self.max = max(self.max, mv)
        if self.fram and not good:
            self.fram, self.tell = False, True
        out = run(line)
        if self.tell and b"~fram" in out:
            out, self.tell = out.replace(b"~fram", b"~fram lost\n~fram", 1), False
        real = [3, 5, *[6] * self.fram, *[7] * (mv > 0), 8, 11, 12]
        for old, new in {'"fram":"00000000"': '"fram":"06805160"' if self.fram else '"fram":"00000000"', '"mv":0': f'"mv":{mv}', '"max":0': f'"max":{self.max}', '"real":[]': f'"real":{real}'}.items():
            out = out.replace(old.encode(), new.encode())
        return out


class Voltage(Bench):
    """The board gives up the F-RAM at a wrong voltage, but the 1.8 V stick still feeds it. Only a person can switch that off, so every
    sight of a high voltage counts, and nothing may hide it."""

    def high(self, failed, change, first=2600, highest=2600, **more):
        """Exactly these rows fail. From the order on, no line may say anything else first, or send the person to a wire."""
        code, rows, text = self.run_hil(PARTS if change.__name__ == "change" else None, change=change if change.__name__ == "change" else Firmware(change), **more)
        self.assertEqual((code, [r for r in rows if rows[r] == "FAIL"]), (1, failed), text)
        self.assertRegex(text, rf"\n  {NOW}\. .*{first} mV")  # at once
        later = text[text.index(NOW):]
        lines = re.findall(r"^  (\S.{12}) (?:FAIL|NOT CONNECTED) +(.*)$", later, re.M)
        for row, words in lines:
            self.assertTrue(words.startswith(NOW + ". "), row + words)
            words = words[len(NOW):].replace(hil.STEPS, "")  # the order itself has one cable in it: the board's own one, which can switch the 1.8 V off
            self.assertNotRegex(words, "(?i)wire|contact|cable|ground|loose|is it on|not dangerous")
        self.assertRegex(lines[-1][0] + lines[-1][1], rf"^voltage +{NOW}\. .*{highest} mV")
        self.assertNotIn("stick on again", later)
        return text

    def test_no_later_answer_takes_it_back(self):
        """The contact goes bad after the first hello, so the board can't measure any more."""
        self.high(["hello", "voltage"], lambda n: 2600 if n["hello"] < 2 else 0)
        self.high(["voltage"], lambda n: 2600 if n["hello"] < 2 else 1400)
        self.high(["voltage"], lambda n: 2600 if n["hello"] < 2 else 1800)
        self.high(["serial link", "voltage"], lambda n: 2600 if n["hello"] == 1 else 1800)  # good, too high once, and good again

    def test_it_rises_in_the_middle_of_a_test(self):
        self.high(["storage", "voltage"], lambda n: 2600 if n["poke"] >= 40 else 1800)
        self.high(["heal", "voltage"], lambda n: 2600 if n["heal"] >= 4 else 1800)  # the last test

    def test_only_the_question_after_a_fail_sees_it(self):
        """Each failed test asks hello again. That answer counts too, also inside "all acts"."""
        for command, row in (b"dump 2", "storage"), (b"map", "all acts"):
            state = []

            def change(run, line):
                if line == command and not state:
                    state.append("damaged")
                    return b'{"r":"\n~irq %d\n' % (len(line) + 1)
                if line == b"hello" and state == ["damaged"]:
                    state.append("said")
                    return run(line).replace(b'"mv":1800', b'"mv":2600')
                return run(line)
            self.high([row, "voltage"], change)

    def test_it_rises_between_two_tests(self):
        self.high(["F-RAM ID", "storage", "voltage"], lambda n: 2600 if n["hello"] >= 4 else 1800)

    def test_it_rises_after_the_last_test(self):
        self.high(["the end", "voltage"], lambda n: 2600 if n["plug"] >= 5 else 1800)

    def test_the_highest_one_counts(self):
        self.high(["voltage"], lambda n: {1: 1900, 2: 3300, 3: 2000}.get(n["hello"], 1950), first=1900, highest=3300)

    def test_a_link_that_breaks_after_it(self):
        """The person obeys, and the board's power goes too."""
        for end in "pull", "sleep":
            text = self.high(["storage", "voltage"], lambda n: 2600, plan=[(b'{"r":"dump"', end)])
            self.assertIn("The other tests didn't run.", text)

    def once(self, spoil, at=3):
        """Only the n-th answer to hello is another one."""
        hellos = []

        def change(run, line):
            hellos.extend([line] * (line == b"hello"))
            return spoil(run(line)) if line == b"hello" and len(hellos) == at else run(line)
        return change

    def test_a_damaged_answer_still_says_it(self):
        """2,600 mV stand in one answer, and nobody can use this answer. The next ones say 1,800."""
        for name, spoil in {
            "one letter of the question came twice": lambda a: a.replace(b"~irq 6", b"~irq 7"),
            "the last line is damaged": lambda a: a.replace(b"~irq 6", b"~i\xffq 6"),
            "the F-RAM was lost": lambda a: b"~fram lost\n" + a,
            "a line of noise": lambda a: a.replace(b"~irq", b"\xfe\n~irq"),
            "the board restarted": lambda a: a.replace(b"~irq 6", b'{"r":"boot"}'),
            "a second answer": lambda a: a.replace(b"2600", b"1800").replace(b"~irq 6\n", b"") + a,
            "noise in front": lambda a: b"~fram r 00\xff" + a,
            "a damaged letter somewhere else": lambda a: a.replace(b"keyway", b"key\xffay").replace(b'"new"', b'"n\xffw'),
            "its line end is gone": lambda a: a.replace(b"\n~irq", b"~irq"),
        }.items():
            with self.subTest(name):
                text = self.high(["serial link", "voltage"], self.once(lambda a: spoil(a.replace(b'"mv":1800', b'"mv":2600'))))
                self.assertRegex(text, r"serial link +FAIL .* Also: ")
        # greet() doesn't take a damaged line either, and asks again. Then nothing else is wrong in the whole run.
        self.high(["voltage"], self.once(lambda a: a.replace(b'"mv":1800', b'"mv":2600').replace(b"keyway", b"key\xffay"), at=1))

    def test_an_answer_that_comes_letter_by_letter(self):
        """A real port gives what is there at this moment, so a number can come in two pieces."""
        with mock.patch.object(serial.Serial, "in_waiting", 0):
            self.high(["serial link", "voltage"], self.once(lambda a: a.replace(b'"mv":1800', b'"mv":2600').replace(b"~irq 6", b"~irq 7")), rounds=(20, 1, 1))

    def test_a_voltage_that_only_the_board_has_seen(self):
        """It was too high between two questions, or before this run. "mv" is good in every answer."""
        self.high(["voltage"], self.once(lambda a: a.replace(b'"max":0', b'"max":2600'), at=6))
        self.high(["voltage"], self.once(lambda a: a.replace(b'"max":0', b'"max":2600'), at=1))
        code, rows, text = self.run_hil({b'"max":0': b'"max":1891'})  # a board that measures nothing any more
        self.assertEqual((code, rows["voltage"]), (1, "FAIL"), text)
        self.high(["hello", "voltage"], self.once(lambda a: a.replace(b'"max":0', b'"max":2600').replace(b"~irq 6", b"~irq 7"), at=2))

    def test_max_is_no_second_voltage(self):
        """Only the highest one can alarm. A low "max" is older than this run, or a bare board that somebody has touched."""
        for highest in 300, 1409, 1800:
            code, rows, text = self.run_hil({b'"max":0': b'"max":%d' % highest})
            self.assertEqual((code, rows["voltage"]), (0, "NOT CONNECTED"), text)

    def test_an_old_firmware_without_max(self):
        code, rows, text = self.run_hil({**PARTS, b'"max":0,': b""})
        self.assertEqual((code, set(rows.values())), (0, {"PASS"}), text)
        self.high(["voltage"], self.once(lambda a: a.replace(b'"mv":1800', b'"mv":2600').replace(b'"max":0,', b""), at=1))

    def test_a_number_that_no_board_can_say(self):
        """The chip works up to 3.6 V, so it can't measure more. A larger number is a damaged letter, and not a voltage."""
        self.high(["voltage"], self.once(lambda a: a.replace(b'"mv":1800', b'"mv":3600'), at=1), first=3600, highest=3600)
        for old, new in (b'"mv":1800', b'"mv":3601'), (b'"max":0', b'"max":18000'), (b'"mv":1800', b'"mv":-1800'), (b'"mv":1800', b'"mv":"1800"'):
            with self.subTest(new):
                text = self.only("serial link", "a damaged answer to hello", disguise=PARTS, change=self.once(lambda a: a.replace(old, new)))
                self.assertRegex(text, r"voltage +PASS +1800 mV")
                self.assertNotIn("SWITCH", text)
                code, rows, text = self.run_hil(PARTS, change=self.once(lambda a: a.replace(old, new), at=1))  # as with any noise in the first answer
                self.assertEqual((code, set(rows.values())), (0, {"PASS"}), text)
        code, rows, text = self.run_hil({**PARTS, b'"mv":0': b'"mv":9800'})  # always
        self.assertEqual((code, rows["hello"], rows["voltage"]), (1, "FAIL", "FAIL"), text)
        self.assertNotIn("SWITCH", text)

    def test_one_of_the_two_numbers_is_damaged(self):
        for mv, highest in (2600, 9600), (9600, 2600):
            self.high(["serial link", "voltage"], self.once(lambda a: a.replace(b'"mv":1800', b'"mv":%d' % mv).replace(b'"max":0', b'"max":%d' % highest)))

    def test_ctrl_c_after_it(self):
        fw = Firmware(lambda n: 2600)

        def change(run, line):
            if line == b"map":
                raise KeyboardInterrupt
            return fw(run, line)
        code, rows, text = self.run_hil(change=change)
        self.assertEqual((code, list(rows)[-2:], rows["voltage"]), (1, ["stopped", "voltage"], "FAIL"), text)
        self.assertRegex(text, rf"voltage +FAIL +{NOW}")

    def test_the_stick_comes_back_too_high(self):
        """--pull: somebody touched the screw of the stick while it was off."""
        after = []

        def change(run, line):
            out = fw(run, line)
            if line == b"dump 8" and fw.n["make"] == 2 and not after:
                after.append(1)
                threading.Timer(0.5, lambda: serial.world.open["COM5"].push(fw(run, b"\x01"))).start()
            return out
        fw = Firmware(lambda n: 2600 if n["\x01"] else 1800)
        code, rows, text = self.run_hil(change=change, args=("--port", "COM5", "--pull"))
        self.assertEqual((code, [r for r in rows if rows[r] == "FAIL"]), (1, ["survival", "voltage"]), text)
        self.assertRegex(text, rf"(?s)\n  {NOW}\..*survival +FAIL +{NOW}.*voltage +FAIL +{NOW}")

    def test_only_the_first_answer_after_the_restart_sees_it(self):
        """--pull: the contact comes and goes. The card is still there, and every later answer says 1,800 mV."""
        state = []

        def change(run, line):
            if line == b"make":
                state.append("make")
            if line == b"dump 8" and state == ["make"] * 2:
                state.append("restart")
                threading.Timer(0.5, lambda: serial.world.open["COM5"].push(b'{"r":"boot"}\n')).start()
            elif line == b"hello" and state[-1:] == ["restart"]:
                state.append("said")
                return run(line).replace(b'"mv":1800', b'"mv":2600')
            return run(line)
        self.assertRegex(self.high(["voltage"], change, args=("--port", "COM5", "--pull")), "survival +PASS")

    def test_pull_does_not_ask_for_the_stick_after_it(self):
        """The voltage was high for a moment. "Switch the stick on again" would be the wrong order now."""
        hellos, makes = [], []

        def change(run, line):
            hellos.extend([line] * (line == b"hello"))
            makes.extend([line] * (line == b"make"))
            if line == b"dump 8" and len(makes) == 2 and not makes.append(line):  # it did ask, so go on quickly
                threading.Timer(0.5, lambda: serial.world.open["COM5"].push(b'{"r":"boot"}\n')).start()
            return run(line).replace(b'"mv":1800', b'"mv":2600') if len(hellos) == 1 else run(line)
        self.high(["survival", "voltage"], change, args=("--port", "COM5", "--pull"))

    def test_no_reading_after_a_good_one(self):
        """0 can hide a high voltage behind a bad contact, so the multimeter comes before the search for a wire."""
        for mv in 0, 1400:
            code, rows, text = self.run_hil(change=Firmware(lambda n: mv if n["hello"] >= 4 else 1800))
            self.assertEqual((code, rows["F-RAM ID"]), (1, "FAIL"), text)
            self.assertRegex(text, r"F-RAM ID +FAIL .*gone now.*HIGH voltage.*multimeter before you turn anything")
            self.assertRegex(text, r"voltage +FAIL .*HIGH voltage.*multimeter before you turn anything")  # it was there, so it isn't "not connected"
            self.assertNotIn("look for a loose wire", text)

    def test_a_press_does_not_hide_a_lost_fram(self):
        """The first try fails because of a press, and the F-RAM goes at the same time. The question after that failure sees it."""
        fw = Firmware(lambda n: 0 if n["dump"] >= 2 else 1800)
        press = Button.pressed_at(self, b"dump 1")
        code, rows, text = self.run_hil(change=lambda run, line: press(lambda x: fw(run, x), line).replace(b"~fram lost\n", b""))
        self.assertEqual((code, rows["storage"]), (1, "FAIL"), text)
        self.assertIn("gone now", text)


class High(Bench):
    """The board says ~high 2600 by itself: at once, and then every second. In all answers here, "mv" and "max" are good, so only this line can tell."""
    LINE = b"~high 2600\n"
    high = Voltage.high

    def said(self, command, put, times=1):
        """put(answer, line) puts the line somewhere, at the first answers to this command."""
        done = []

        def change(run, line):
            out = run(line)
            return put(out, self.LINE) if line.startswith(command) and len(done) < times and not done.append(line) else out
        return change

    def test_at_any_moment(self):
        before, behind = lambda a, h: h + a, lambda a, h: a + h
        for command in b"poke", b"check", b"dump", b"hello", b"src", b"heal", b"make":
            for put in before, behind:
                with self.subTest(command, before=put is before):
                    self.high(["voltage"], self.said(command, put, times=5))

    def test_every_second_for_the_whole_run(self):
        end = threading.Event()

        def every():
            while not end.wait(0.37):
                if port := serial.world.open.get("COM5"):
                    port.push(self.LINE)
        thread = threading.Thread(target=every)
        thread.start()
        try:
            text = self.high(["voltage"], self.said(b"nothing", None), rounds=(300, 64, 5))
        finally:
            end.set()
            thread.join()
        self.assertIn("300 of 300 answers right", text)

    def test_beside_the_blue_button(self):
        """Right before its work, and between that and our own answer."""
        press = Button.pressed_at(self, b"check")

        def change(run, line):
            return press(run, line).replace(serial.PRESS, self.LINE + serial.PRESS + self.LINE)
        self.assertIn("The blue button was pressed", self.high(["voltage"], change))

    def test_the_line_beside_it_is_damaged(self):
        """The number is whole, so it counts. The damage is real too, so that test fails."""
        for name, put in {"its line end is gone": lambda a, h: h.strip() + a, "noise in front": lambda a, h: b"\xff" + h + a,
                          "the answer before it lost its line end": lambda a, h: a.replace(b"\n~irq", h + b"~irq")}.items():
            with self.subTest(name):
                self.high(["serial link", "voltage"], self.said(b"poke", put))

    def test_letter_by_letter(self):
        with mock.patch.object(serial.Serial, "in_waiting", 0):
            self.high(["voltage"], self.said(b"poke", lambda a, h: h + a), rounds=(20, 1, 1))

    def test_a_damaged_number_is_no_voltage(self):
        """But it is damage, so hil.py asks again, and "max" tells it then."""
        for line in b"~high 260\n", b"~high 9600\n", b"~high 1800\n", b"~high 26000\n", b"~high \n", b"~high 26\xff0\n", b"~high -2600\n":
            with self.subTest(line), mock.patch.object(self, "LINE", line):
                text = self.only("serial link", "a damaged line in the answer to poke", disguise=PARTS, change=self.said(b"poke", lambda a, h: h + a))
                self.assertNotIn("SWITCH", text)
                self.assertFalse(ALARM.exists())
        state = []

        def change(run, line):
            if line.startswith(b"poke") and not state:
                state.append("damaged")
                return b"~high 26\xff0\n" + run(line)
            return run(line).replace(b'"max":0', b'"max":2600') if state else run(line)
        self.high(["serial link", "voltage"], change)

    def test_right_before_the_stick_goes_off(self):
        """--pull asks for the stick to be switched on again. That must never be the newest order on the screen after this one."""
        for command in b"HIL-", b"make", b"dump 7", b"dump 8":
            with self.subTest(command):
                state = []

                def change(run, line):
                    if b"HIL-" in line:  # the name of a new card. "all acts" makes the first one, this test the second
                        state.append("card")
                    if command in line and state == ["card"] * 2:
                        state.append("said")
                        return self.LINE + run(line)
                    return run(line)
                text = self.high(["survival", "voltage"], change, args=("--port", "COM5", "--pull"))
                self.assertEqual((state, "stick on again" in text, "this test didn't run" in text), (["card", "card", "said"], False, False), text)

    def test_while_the_stick_comes_back(self):
        """--pull: "switch the stick on again" was the last order. The test ends at once, and doesn't wait for a restart."""
        makes = []

        def change(run, line):
            makes.extend([line] * (line == b"make"))
            if line == b"dump 8" and len(makes) == 2 and not makes.append(line):
                threading.Timer(0.5, lambda: serial.world.open["COM5"].push(self.LINE)).start()
            return run(line)
        begin = time.monotonic()
        self.high(["survival", "voltage"], change, args=("--port", "COM5", "--pull"))
        self.assertLess(time.monotonic() - begin, 60)


class Alarm(Bench):
    """keyway.py keeps an alarm in a file, until a person has measured and says so there. hil.py has the board for itself while it
    runs, so it must set this alarm too, and it can't end one."""
    high = Voltage.high

    def standing(self):
        """What keyway.py would find at its next start."""
        return keyway.Supply(mock.Mock(real=True)).high

    def test_a_good_run_leaves_no_file(self):
        self.assertEqual(self.run_hil(PARTS)[0], 0)
        self.assertEqual(self.run_hil()[0], 0)
        self.assertFalse(ALARM.exists())

    def test_it_sets_the_alarm(self):
        for name, change in {"mv": lambda run, line: run(line).replace(b'"mv":1800', b'"mv":2600'), "max": lambda run, line: run(line).replace(b'"max":0', b'"max":2600'),
                             "~high": lambda run, line: b"~high 2600\n" + run(line) if line.startswith(b"poke") else run(line)}.items():
            with self.subTest(name):
                code, rows, text = self.run_hil(PARTS, change=change)
                self.assertEqual((code, rows["voltage"], self.standing(), json.loads(ALARM.read_text())), (1, "FAIL", 2600, {"high": 2600}), text)
                self.assertRegex(text, r"voltage +FAIL +SWITCH THE.*start keyway\.py.*press the button there")
                self.assertNotIn(FOLDER.name, text)  # a path can hold a person's name, and people copy this text

    def test_the_highest_one_stays(self):
        volts = lambda n: {1: 1900, 2: 3300, 3: 2000}.get(n["hello"], 1950)  # noqa: E731
        for before, after in (None, 3300), (b'{"high": 3500}', 3500), (b'{"high": 2000}', 3300), (b"rubbish", 3300):
            self.assertEqual(self.run_hil(change=Firmware(volts), alarm=before)[1]["voltage"], "FAIL")
            self.assertEqual(self.standing(), after)

    def test_the_file_is_there_before_the_run_ends(self):
        """The person obeys, or presses Ctrl+C, or this window is closed."""
        seen = []

        def change(run, line):
            seen.append(ALARM.exists())
            if line == b"map":
                raise KeyboardInterrupt
            return run(line).replace(b'"mv":1800', b'"mv":2600')
        self.run_hil(PARTS, change=change)
        self.assertEqual(seen.index(True), 2)  # the first two lines are the empty one and hello
        self.assertEqual(self.standing(), 2600)

    def test_a_standing_alarm(self):
        """All is well today, but nobody has said that they measured. Without an F-RAM too: only a person knows that there is none."""
        for alarm, number in (b'{"high": 2600}', "2600 mV"), (b"", "nobody knows"), (b"{", "nobody knows"), (b"[]", "nobody knows"), (b'{"high": 1800}', "nobody knows"), (b"\xff\xfe\0", "nobody knows"):
            for parts in PARTS, None:
                with self.subTest(alarm, bare=not parts):
                    text = self.only("voltage", number, disguise=parts, alarm=alarm)
                    self.assertRegex(text, rf"voltage +FAIL +{NOW}\. .*2\. Lift the F-RAM out\. .*start keyway\.py.*press the button there")
                    self.assertLess(text.index("SWITCH THE"), text.index("  hello  "))  # the table comes much too late
                    self.assertEqual(ALARM.read_bytes(), alarm)

    def test_a_file_that_nobody_can_read(self):
        ALARM.unlink(missing_ok=True)
        with mock.patch.object(keyway.Supply, "FILE", pathlib.Path(FOLDER.name)):  # a folder in its place: Windows says that access is denied
            self.only("voltage", "nobody knows")
            code, rows, text = self.run_hil({b'"mv":0': b'"mv":2600'})
        self.assertEqual((code, rows["voltage"]), (1, "FAIL"), text)
        self.assertIn("The alarm can't be saved", text)
        self.assertNotIn(FOLDER.name, text)

    def test_other_news_of_keyway(self):
        """keyway.py may also say other things in its window. hil.py has its own words, and looks at the file itself."""
        real = keyway.Supply.reading

        def reading(supply, answer):
            supply.hub.say("some news")
            return real(supply, answer)
        with mock.patch.object(keyway.Supply, "reading", reading):
            _, _, text = self.run_hil({b'"mv":0': b'"mv":2600'})
        self.assertEqual((self.standing(), "can't be saved" in text, "some news" in text), (2600, False, False), text)

    def test_a_run_that_ends_early(self):
        for more in {"ports": "COM5=busy"}, {"ports": "COM5=silent"}, {"plan": [(b'{"r":"dump"', "pull")]}:
            code, rows, text = self.run_hil(alarm=b'{"high": 2600}', **more)
            self.assertEqual((code, rows["voltage"]), (1, "FAIL"), text)
            self.assertIn("The other tests didn't run.", text)

    def test_pull_does_not_ask_for_the_stick(self):
        code, rows, text = self.run_hil(PARTS, args=("--port", "COM5", "--pull"), alarm=b'{"high": 2600}')
        self.assertEqual((code, [r for r in rows if rows[r] == "FAIL"]), (1, ["survival", "voltage"]), text)
        self.assertNotIn("stick on again", text)

    def test_the_emulator_has_no_alarm(self):
        """It measures nothing, and the alarm belongs to the real board."""
        class Emulator(hil.Port):
            def __init__(self):
                super().__init__("COM5")
        never = mock.Mock(side_effect=AssertionError("--emu must not touch the alarm"))
        for mv, code in (b"0", 0), (b"2600", 1):
            for alarm in None, b'{"high": 2600}':
                with mock.patch.object(hil, "Emulator", Emulator), mock.patch.object(hil, "Supply", never):
                    got, rows, text = self.run_hil({b"410FC241": b"410FC240", b'"mv":0': b'"mv":' + mv}, args=("--emu",), alarm=alarm)
                self.assertEqual((got, "keyway.py" in text), (code, False), text)
                self.assertNotIn("stick's own switch", text)  # it has no stick
                self.assertEqual(ALARM.read_bytes() if ALARM.exists() else None, alarm)

    def test_the_same_order_everywhere(self):
        """A person can read it in five places. One of them with another step would be worse than none."""
        text = {name: (HERE.parent / name).read_text("utf-8").replace("\\u2019", "'") for name in ("keyway.py", "console/app.js", "build-hw.sh", "README.md")}
        page = re.search(r"steps\.append\(\.\.\.\[(.*?)\]\.map", text["console/app.js"], re.S)[1]
        steps = {"keyway.py": re.findall(r"^  (\d)\. (.*)$", keyway.STEPS, re.M),
                 "console/app.js": [(str(i), step) for i, step in enumerate(re.findall(r"'([^\n]*?)'(?:,|$)", page), 1)],
                 "tests/hil.py": re.findall(r"(\d)\. (.*?)(?= \d\. |$)", hil.STEPS),
                 "build-hw.sh": re.findall(r'^ +echo "(\d)\. (.*)"$', text["build-hw.sh"], re.M),
                 "README.md": re.findall(r"^> (\d)\. (.*)$", text["README.md"], re.M)}
        right = [(str(i), step) for i, step in enumerate(STEPS, 1)]
        for place, found in steps.items():
            with self.subTest(place):
                self.assertEqual([(i, step.rstrip(".")) for i, step in found], [(i, step.rstrip(".")) for i, step in right])
        # And the order itself. In two places its first words are in capitals.
        self.assertEqual((hil.ORDER, keyway.NOW.lower()), (NOW, NOW.lower() + "."))
        self.assertIn(f'echo "{NOW}. You typed', text["build-hw.sh"])
        self.assertIn(f"order.textContent = '{keyway.NOW}'", text["console/app.js"])
        self.assertIn(f"> {keyway.NOW}\n", text["README.md"])
        for place, words in {**text, "tests/hil.py": (HERE / "hil.py").read_text("utf-8")}.items():
            self.assertNotRegex(words, "(?i)pulling USB (alone )?(does not|doesn't) help", place)


if __name__ == "__main__":
    main(__file__, Truth, Button, Storage, Quiet, Broken, Voltage, High, Alarm)
