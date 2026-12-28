#!/usr/bin/env python3
"""Does the real board work? One command, one table, and one line to copy.

  python tests/hil.py --port COM5            everything, about three minutes. Without --port, it looks for the CP2102
  python tests/hil.py --port COM5 --quick    the same tests with fewer rounds, about 20 seconds
  python tests/hil.py --port COM5 --pull     also asks you to take the power away: does a new card survive that?
  python tests/hil.py --emu                  the emulated chip in place of the board (needs QEMU and build.sh)

PASS            it was done, and the result is right.
FAIL            it was done, and the result is wrong, or the board didn't answer.
NOT CONNECTED   the board itself says that this part isn't there. It is not a pass.
The voltage comes last, because the highest one of the whole run counts, and also the highest one that the board
has measured since its start. On a real port, one that is too high also sets the alarm of keyway.py. As long as this
alarm stands, the voltage is FAIL, whatever the board says today: only a person can end it, in keyway.py.
The lights, the button and the screen have no line in the table: no program can see them.

The exit code is 0 only if nothing failed. The test writes over the stick (place 8 of the F-RAM) and
the last card that you made (place 7), and it fills the list of repairs (place 9). At the end, the
public card is on the stick again. Please leave the blue button alone: a press changes the card.
"""
import argparse
import datetime
import json
import pathlib
import random
import re
import sys
import time
import types

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(1, str(ROOT))
from keyway import PYSERIAL, Emulator, NoPort, Port, Supply, Trouble, Wire, cp2102, greet, which  # noqa: E402
CARD = (ROOT / "cards" / "teamgroup-6000.spd").read_bytes()  # the public card, place 1 of the library
BOX = (ROOT / "cards" / "teamgroup-6000.ofp.toml").read_text("utf-8")
REAL_CPU, QEMU_CPU = "410FC241", "410FC240"  # the ID register of a Cortex-M4: revision r0p1, and QEMU's r0p0
BLOCKS = [(640, 64), (704, 64), (768, 64), (832, 128)]  # where each block starts, and its length
SPI, ADC = 6, 7  # the weeks that board_real() lists when the F-RAM and the voltage are real
CHIP = 0x06805160  # the ID of a CY15V116QSN. Its last 3 bits are the revision. firmware/fram.c asks for the same
LOW, HIGH = 1710, 1890  # mV, the supply that the F-RAM needs
TOP = 3600  # mV. The board can't measure more than its own supply, and firmware/rail.c takes no higher one. A larger number is a damaged letter
# The answer to hello has "mv", the voltage now, and "max", the highest one since the start. "~high 2600" comes by itself, at any
# moment between two answers: at once when the voltage is too high, and then every second until the board starts again.
VOLTS = re.compile(rb'"(mv|max)":(\d{1,9})[,}]|~(high) (\d{1,9})(?=\D)')
ORDER = "SWITCH THE 1.8 V OFF NOW: pull the board's Mini-USB cable, or switch the stick off"
# What comes after it. Nobody may set the stick while the F-RAM hangs on it. keyway.py, its page, build-hw.sh and README.md say the same words, and test_hil.py compares them.
STEPS = ("1. Pull out the board's Mini-USB cable. The stick gets its power from the board, so its 1.8 V goes off too. 2. Lift the F-RAM out. "
         "3. Plug USB in, switch the stick on, and set it to 1.8 V. Measure at the F-RAM's empty place with the multimeter. 4. Pull USB out again, and put the F-RAM back. "
         "5. Plug USB in only if it was between 1.71 and 1.89 V there. If not, leave the F-RAM out")
MULTIMETER = "Measure with the multimeter before you turn anything, and pull USB out and lift the F-RAM out before you set the stick"
WIRING = "wire|contact|cable|ground|loose"  # words that send a person to a wire
PATIENCE = Wire.PATIENCE  # an answer that comes later than this is lost for the page too
# What the firmware must say about the public card. The practice board says the same (tests/test_hil.py).
READ = """part|UD5-6000
seal|XH|252C|252C|1
seal|X1|0A5F|0A5F|1
prof|X1|TG-6000-38-38-78|6000|333|38|38|38|78|1250|1800
seal|X2|0AC4|0AC4|1
prof|X2|TG-5600-40-40-84|5600|357|40|40|40|84|1200|1800
seal|E|9FE2|9FE2|1
prof|E1||6000|333|38|38|38|78|1250|1800
prof|E2||5600|357|40|40|40|84|1200|1800
"""
# Where each byte comes from: 0 empty, 1 the file, 2 the open half of the card, 3 the standard, 4 fixed marks, 5 unexplained, 6 checksum
ORIGINS = ("4441022555000011111111111111111111111111111111333333333333333366"
           "3110311010000111111111122222222000000000000000000000000000003066"
           "3110311010000111111111122222222000000000000000000000000000003066"
           "4444413000113011111111111122222222222222223322222211301111111111"
           "1122222222222222223322222200000000000000000000000000000000000066")
NAMES = b"6000-38-38-38-785600-40-40-40-84"  # Heal can't find the names of the profiles, so it makes new ones: speed, CL, tRCD, tRP, tRAS
PASS, FAIL, ABSENT = "PASS", "FAIL", "NOT CONNECTED"
FULL, QUICK = (2000, 320, 500), (300, 64, 100)  # lines, stored bytes, healed blocks


def supply(mv):
    """What a person must do about this voltage at the F-RAM, or "" if it is good. The first order stops the danger: the F-RAM
    gets its power from the 1.8 V stick, and that gets its own from the board, or it has a switch.
    A low value, or none, is no proof of a low voltage: in our model of the pin (ui_hw_test.c), 2.6 V look like 1.4 V through a bad contact."""
    if mv > HIGH:
        return f"{ORDER}. The board measured {mv} mV, and above 2400 mV the F-RAM can break. {STEPS}"
    if not mv:
        return f"The board can't measure the 1.8 V any more: the stick is off, or a contact is loose. That can also hide a HIGH voltage. {MULTIMETER}"
    if mv < LOW:
        return f"{mv} mV is too low: the F-RAM needs {LOW} to {HIGH} mV. A loose contact can also make a HIGH voltage look low. {MULTIMETER}"
    return ""


def alarm_of_keyway():
    """The alarm of keyway.py, from its file. .high: the voltage, 0 if the file is damaged, None if there is no alarm. .reading() sets
    it and writes the file. There is no page here, so nobody hears its news. We never end it: only a person can, and only in keyway.py."""
    return Supply(types.SimpleNamespace(real=True, tell=lambda news: None, say=lambda words: None))


def danger(highest, alarm):
    """What the row "voltage" says after a voltage that was too high, in this run or in an alarm that still stands, or ""."""
    stands = alarm is not None and alarm.high is not None
    if highest > HIGH:
        said = supply(highest)
    elif stands:
        much = f"{alarm.high} mV" if alarm.high else "too much, and nobody knows how much,"
        said = f"{ORDER}. An alarm still stands: the board measured {much} before this run. Nobody has said since then that the F-RAM's supply is right. {STEPS}"
    else:
        return ""
    return said + ". To end this alarm after that, start keyway.py, and press the button there" * stands


class Wrong(Exception):
    """This test failed. The next one can still run. After Trouble, nothing else can."""


ODD = (Wrong, LookupError, TypeError, ValueError, AttributeError)  # Wrong, or an answer without the right fields


def impossible(hello):
    """Is there a number in this answer to hello that no board can say? An old firmware doesn't say "max"."""
    return any(type(mv) is not int or not 0 <= mv <= TOP for mv in (hello.get("mv", 0), hello.get("max", 0)))


def sums(card):
    """Two numbers for each block: the checksum calculated here and not by the board (CRC-16, polynomial 1021, start 0),
    and the one that is stored in the block."""
    out = []
    for at, n in BLOCKS:
        c = 0
        for b in card[at:at + n - 2]:
            c ^= b << 8
            for _ in range(8):
                c = (c << 1 ^ 0x1021 if c & 0x8000 else c << 1) & 0xFFFF
        out.append((c, int.from_bytes(card[at + n - 2:at + n], "little")))
    return out


def crcs(card):
    """The mask of healthy blocks."""
    return sum((right == kept) << i for i, (right, kept) in enumerate(sums(card)))


def renamed():
    """The public card after its header was lost and healed: new names, and a new checksum over them. All else is as before."""
    new = bytearray(CARD)
    new[654:686] = NAMES
    new[702:704] = sums(new)[0][0].to_bytes(2, "little")
    return new


def differ(a, b):
    return sum(x != y for x, y in zip(a, b))


class Board:
    """One command out, then every line until ~irq. Never two at once: the board's buffer holds 256 bytes."""

    def __init__(self, link):
        self.link, self.rest = link, b""
        self.read, link.read = link.read, self.listen  # from now on, every byte passes listen()
        self.tail, self.heard = b"", lambda name, mv: None  # Bench puts its own function here
        self.gone = "The emulator stopped" if isinstance(link, Emulator) else "The link broke: is the cable still in?"
        self.trace = []  # the lines with ~ of the last answer
        self.pressed = self.damaged = self.restarted = False  # the blue button, a bad answer, a restart, since somebody last set these back
        self.commands = self.bytes = 0
        self.slowest = 0.0

    def listen(self):
        """Takes the place of link.read(), for greet() too. Both ways to read throw an answer away when anything about it is damaged, and
        with it a voltage that is too high. So each voltage is heard here first."""
        got = self.read()
        text, end = self.tail + got, 0
        for found in VOLTS.finditer(text):
            end, mv = found.end(), int(found[2] or found[4])
            if mv <= TOP:
                self.heard(found[1] or found[3], mv)
        self.tail = text[end:][-20:]  # half a number can wait for its end
        return got

    def line(self, until):
        while b"\n" not in self.rest:
            if time.monotonic() > until:
                return None
            try:
                self.rest += self.link.read()
            except OSError as e:
                raise Trouble(self.gone) from e
        line, self.rest = self.rest.split(b"\n", 1)
        return line.decode("latin-1").strip()

    def write(self, data):
        try:
            self.link.write(data)
        except OSError as e:
            raise Trouble(self.gone) from e
        self.bytes += len(data)

    def sync(self):
        """Who is there? It also throws away what is still on its way."""
        self.rest = b""
        for _ in range(3):  # greet() also asks up to three times if an answer is damaged
            try:
                info = greet(self.link, lambda line: None)  # listen() has heard each voltage already
            except NoPort:  # its sentence says that Keyway goes on by itself, but this test doesn't
                raise Trouble(self.gone) from None
            self.restarted |= self.link.booted
            if not impossible(info):
                return info
        self.damaged = True
        raise Wrong("a damaged answer to hello")

    def ask(self, command, wait=PATIENCE):
        try:
            return self.exchange(command, wait)
        except Wrong:
            self.damaged = True
            raise

    def exchange(self, command, wait):
        """The JSON answer to one command. It raises Wrong for anything that isn't exactly one good answer."""
        answer, start, button = None, time.monotonic(), False
        self.trace = []
        self.write(command.encode("ascii") + b"\n")
        name = command.split(" ")[0]
        while True:
            line = self.line(start + wait)
            if line is None:
                raise Wrong(f"no full answer to {name} within {wait} s")
            self.bytes += len(line) + 1
            if line.startswith("~high"):  # the board says this by itself, and listen() has heard it. It belongs to no command
                if re.fullmatch(r"~high \d{4}", line) and HIGH < int(line[6:]) <= TOP:
                    continue
                raise Wrong(f"a damaged line in the answer to {name}")
            if line.startswith("~irq "):
                break
            if line.endswith('{"r":"boot"}'):  # half a line from before can stand in front of it
                raise Wrong(f"the board restarted during {name}")
            if line.startswith("~press "):  # somebody pressed the blue button: up to the next JSON line, nothing is ours
                button = self.pressed = True
            if button:
                button = not line.startswith("{")
                continue
            if line.startswith("{"):
                try:
                    now = json.loads(line)
                except ValueError:
                    raise Wrong(f"a damaged answer to {name}") from None
                if impossible(now):
                    raise Wrong(f"a damaged answer to {name}")
                if answer is not None:
                    raise Wrong(f"two answers to {name}")
                answer = now
            elif line.startswith("~"):
                self.trace.append(line)
            else:
                raise Wrong(f"a damaged line in the answer to {name}")
        self.slowest = max(self.slowest, time.monotonic() - start)
        self.commands += 1
        if answer is None:
            raise Wrong(f"no answer to {name}")
        if line != f"~irq {len(command) + 1}":  # one interrupt for each byte, and one for the line end
            raise Wrong(f"the board counted {line[5:]} bytes of {name}, but {len(command) + 1} were sent")
        if "~fram lost" in self.trace:
            raise Wrong(f"the board stopped using the F-RAM during {name}: its supply or its answers were wrong")
        if answer.get("r") == "err" or answer.get("r") != name:
            raise Wrong(f"{name} was refused: {answer.get('m', 'it is the answer to another command')}")
        return answer

    def dump(self, place):
        try:
            r = self.ask(f"dump {place}")
            card, came = bytes.fromhex(r["hex"]), r["s"]
        except (ValueError, KeyError):
            raise Wrong("a damaged dump") from None
        need(came == place, f"asked for place {place}, and place {came} came")
        need(len(card) == 1024, f"a dump of {len(card)} bytes")
        return card


def need(true, otherwise):
    if not true:
        raise Wrong(otherwise)


# ------------------------------------------------------------------ the tests
class Bench:
    def __init__(self, board, emulated, quick, pull=False, alarm=None):
        self.b, self.emulated, self.info, self.counts, self.alarm = board, emulated, {}, {}, alarm
        self.volts, self.highest = [0], 0  # every "mv" that the board said, because one good value between bad ones is no good supply. 0 is no value
        board.heard = self.heard
        self.links, self.bytes, self.heals = QUICK if quick else FULL
        self.dice = random.Random()
        self.progress, self.tell, self.button = lambda done, of: None, print, False
        self.tests = [("hello", self.hello), ("serial link", self.link), ("F-RAM ID", self.fram_id), ("storage", self.storage),
                      ("all acts", self.acts), ("320 of 320", self.bytes_320), ("heal", self.heal), *[("survival", self.survival)] * pull,
                      ("the end", self.end), ("voltage", self.voltage)]

    def real(self, week):
        return week in self.info.get("real", [])

    def poke(self, at, value):
        r = self.b.ask(f"poke {at} {value:02X}")
        need(r["a"] == at and int(r["now"], 16) == value, f"poke {at} {value:02X} came back as {r['a']} {r['now']}")
        return int(r["was"], 16)

    def heard(self, name, mv):
        """Every voltage that the board says, also in an answer that is good for nothing else. Of "max" and "~high", only a high one
        counts: a low one is older than this run, or damaged."""
        if mv > HIGH:
            first = not self.high()
            if first:  # the table comes much too late for this
                self.tell(f"\n  {supply(mv)}.\n")
            if self.alarm:  # and the file comes now, because this run can end at any moment
                self.alarm.reading({"mv": mv})
                if first and self.alarm.saved() != self.alarm.high:
                    self.tell("\n  The alarm can't be saved in this folder, so keyway.py won't know of it. Write the voltage down.\n")
        self.highest = max(self.highest, mv)
        if name == b"mv":
            self.volts.append(mv)

    def high(self):
        return self.highest > HIGH

    def sync(self):
        self.info = self.b.sync()

    def hello(self):
        self.sync()
        cpu = self.info["cpu"]
        need(self.info["fw"].startswith("keyway"), f"the board says \"{self.info['fw']}\": write the show on it with flash.sh")
        if self.emulated:
            need(cpu == QEMU_CPU, f"the processor says {cpu}, and QEMU's Cortex-M4 says {QEMU_CPU}")
            return ABSENT, f"{self.info['fw']} answers, but {cpu} is QEMU's processor, not a real one"
        need(cpu == REAL_CPU, f"the processor says {cpu}" + (", and that is QEMU" if cpu == QEMU_CPU else f", and the STM32F407 says {REAL_CPU}"))
        need(not self.b.restarted, "the board has just restarted. If you switched it on a moment ago, run this again. If not, look at its supply")
        return PASS, f"{self.info['fw']} on a real Cortex-M4, {cpu}"

    def link(self):
        """Each command carries a random place and byte, and the board has to send both back, twice. The old byte
        isn't compared here: if it is wrong, that is the storage and not the wire."""
        for i in range(self.links):
            self.counts["link"] = f"{i}/{self.links}"
            at = self.dice.randrange(640, 960)
            self.poke(at, self.dice.randrange(256))
            need(self.b.trace == [f"~fram w {8 * 1024 + at:06X} 1"], f"the line ~fram for byte {at} came back damaged")
            self.progress(i + 1, self.links)
        self.counts["link"] = f"{self.links}/{self.links}"
        return PASS, f"{self.links} of {self.links} answers right"

    def fram_id(self):
        chip = self.info["fram"]
        if self.real(SPI):
            need(int(chip, 16) & ~7 == CHIP, f"the board calls it real, but the ID is {chip}, and the CY15V116QSN says {CHIP:08X}")
            return PASS, f"ID {chip}, accepted by the firmware"
        # A voltage that became good after the start opens nothing before the next start. console/app.js says the same (locked)
        ready = self.info.get("typed") and not supply(self.info.get("mv") or 0) and not danger(self.highest, self.alarm)
        button = "Press the black button; if that doesn't help, look at its wires"
        if not chip.strip("0") or not chip.strip("F"):
            return ABSENT, f"ID {chip}: " + (f"both locks are open, but the F-RAM is not in use. {button}" if ready else "nothing answered, or the board didn't ask")
        raise Wrong(f"ID {chip} answers, but the board doesn't use it: the wrong chip, or a loose wire" + (f". {button}" if ready else ""))

    def storage(self):
        self.b.ask("plug 1")
        shadow = bytearray(self.b.dump(8))
        need(shadow == CARD, "card 1 came out of the storage damaged")
        others = [i for i in range(16) if i != 8]  # all that dump can reach
        before = [self.b.dump(i) for i in others]
        need(before[1] == CARD, "card 1 is damaged in its own place")
        for i in range(self.bytes):
            at, value = 640 + i * 320 // self.bytes, self.dice.randrange(256)
            was = self.poke(at, value)
            need(was == shadow[at], f"byte {at} was {was:02X}, but {shadow[at]:02X} was written")
            shadow[at] = value
            self.progress(i + 1, self.bytes)
        bad = differ(self.b.dump(8), shadow)
        need(not bad, f"{bad} of 1024 bytes came back wrong")
        for i, old in zip(others, before):
            need(self.b.dump(i) == old, f"writing to the stick also changed place {i}")
        if self.real(SPI):
            return PASS, f"{self.bytes} random bytes and a whole card came back right"
        return ABSENT, "normal memory stands in for the F-RAM, and it works"

    def voltage(self):
        """The last test, so it knows every answer of this run. attempt() asks once more after it, and verdict() knows what was too high."""
        said = [mv for mv in self.volts if mv]
        need(not said or min(said) >= LOW, supply(min(said, default=0)))
        mv = self.info.get("mv")
        if mv is None:
            need(not self.real(ADC), "the board calls it real, but sends no value")
            return ABSENT, "this firmware doesn't report a voltage"
        need(mv or not said, supply(0))  # it was there, so it isn't "not connected"
        if not mv:
            need(not self.real(ADC), "the board says that it measures, but the value is 0")
            if self.emulated:
                return ABSENT, "the emulator doesn't measure it"
            # It was there before this run. With a typed voltage the F-RAM counts on it. Without one, somebody may have switched the stick off, or touched a bare board
            highest = self.info.get("max")
            need(not (highest and self.info.get("typed")), supply(0))
            return ABSENT, ("no steady voltage at PC1" + (f" now, after {highest} mV" if highest else "") + ". Does this board have a 1.8 V stick? First pull USB out and "
                            "lift the F-RAM out, then look at the 1.8 V stick's own switch. A bad contact can also hide a high voltage, so only the multimeter can tell")
        return PASS, f"{mv} mV, allowed are {LOW} to {HIGH}"

    def origins(self, answer, right=ORIGINS):
        need(len(answer["from"]) == 320, f"{len(answer['from'])} origins, right are 320")
        need(not differ(answer["from"], right), f"{differ(answer['from'], right)} of 320 origins are wrong")

    def acts(self):
        """Every act once, on the public card, so that each answer is known before."""
        b, name = self.b, CARD[521:551].split(b"\0")[0].decode().strip()
        new = f"HIL-{self.dice.randrange(10 ** 6):06}"  # another one each time, because place 7 can still hold the card of the last run

        def plug():
            need(b.ask("plug 1")["s"] == 1, "another card was plugged")

        def map_():
            slots = dict(b.ask("map")["slots"])
            need(slots.get(1) == name and slots.get(8) == name, "place 1 or 8 doesn't hold the public card")

        def dump():
            need(b.dump(8) == CARD, "the bytes aren't those of the public card")

        def read():
            need(b.ask("read")["text"] == READ, "the decoded text isn't the one of the public card")

        def check(good=15):
            r, said = b.ask("check"), b.trace
            need(r["ok"] == good, f"the board says {r['ok']}, right is {good}")
            right = [(f"{a:04X}", f"{b:04X}") for a, b in sums(b.dump(8))]
            need((r["calc"], r["kept"]) == ([a for a, _ in right], [b for _, b in right]), "the checksums aren't those of the stick")
            lines = ["~fram r 002000 1024"]
            for i, (a, k) in enumerate(right):
                lines += [f"~crc {i} {a} {k}", f"~light {i} {int(a == k)}"]
            need(said == lines, "the lines ~crc and ~light are wrong")

        def poke():
            need(self.poke(854, CARD[854] ^ 0x5A) == CARD[854], "the old byte is wrong")
            check(7)

        def heal():
            r = b.ask("heal")
            need((r["broken"], r["healed"], r["left"]) == (8, 8, 0), f"broken {r['broken']}, healed {r['healed']}, left {r['left']}")
            check()
            need(b.dump(8) == CARD, "the keys fit, but the bytes aren't the old ones")

        def src(text=BOX):
            n = b.ask("src")["n"]
            for line in filter(None, text.splitlines()):
                n += len(line) + 1
                need(b.ask("src " + line)["n"] == n, "the board counts the letters of the file wrong")

        def built(command, origins=ORIGINS):
            r = b.ask(command)
            need(not r["err"], f"error {r['err']} in line {r['line']}")
            self.origins(r, origins)
            check()

        def make():
            src(BOX.replace("TG-6000-38-38-78", new))
            built("make", ORIGINS[:14 + len(new)] + "3" * (16 - len(new)) + ORIGINS[30:])  # a name has 16 places, and the rest is blank
            need(dict(b.ask("map")["slots"]).get(7) == "KEYWAY-DEMO", "place 7 doesn't hold the new card")
            need(b.dump(7) == b.dump(8), "the stick and place 7 differ")

        def file():
            text = b.ask("file")["text"]
            need(text.startswith('ofp = "0.1"') and f'"{new}"' in text, "the file isn't the one of the new card")

        plan = {"plug": plug, "map": map_, "dump": dump, "read": read, "check": check, "poke": poke, "heal": heal,
                "src": src, "write": lambda: built("write"), "make": make, "file": file}
        bad = []
        for i, (act, go) in enumerate(plan.items(), 1):
            try:
                go()
            except ODD as e:
                bad.append(f"{act}: {words(e)}")
                self.sync()  # so that a late answer doesn't spoil the next act too
            self.progress(i, len(plan))
        self.counts["acts"] = f"{len(plan) - len(bad)}/{len(plan)}"
        need(not bad, f"{len(plan) - len(bad)} of {len(plan)}. " + ". ".join(bad))
        return PASS, " ".join(plan)

    def bytes_320(self):
        """Damage all four blocks first: a write that does nothing would pass otherwise."""
        self.counts["bytes"] = "0/320"
        self.b.ask("plug 1")
        for at, n in BLOCKS:
            for i in range(0, n, 7):
                self.poke(at + i, CARD[at + i] ^ self.dice.randrange(1, 256))
        need(crcs(self.b.dump(8)) == 0, "the damage before the test didn't arrive")
        self.b.ask("src")
        for line in filter(None, BOX.splitlines()):
            self.b.ask("src " + line)
        r = self.b.ask("write")
        need(not r["err"], f"error {r['err']} in line {r['line']}")
        same = sum(a == b for a, b in zip(self.b.dump(8)[640:960], CARD[640:960]))
        self.counts["bytes"] = f"{same}/320"
        need(same == 320, f"{same} of 320 bytes are right")
        try:
            self.origins(r)
        except Wrong as e:
            raise Wrong(f"the bytes are right, but {e}") from None
        return PASS, "320 of 320 bytes are the factory's, after all four blocks were damaged"

    def heal(self):
        b = self.b
        b.ask("plug 1")
        first, log = b.ask("heal")["repairs"], bytearray(b.dump(9))  # nothing is broken, so this only asks for the number
        for i in range(self.heals):
            self.counts["heal"] = f"{i}/{self.heals}"
            k = i % 4
            at = BLOCKS[k][0] + self.dice.randrange(BLOCKS[k][1])
            value = self.dice.randrange(256)
            if self.poke(at, value) == value:  # it was this value already, so nothing is broken yet
                self.poke(at, value ^ 0x5A)
            r = b.ask("heal")
            need((r["broken"], r["healed"], r["left"]) == (1 << k, 1 << k, 0),
                 f"round {i + 1}, byte {at}: broken {r['broken']}, healed {r['healed']}, left {r['left']}")
            line = (first + i) % 256 * 4  # the list holds 256 repairs, then it starts again at its top
            log[line:line + 4] = 1 << k, 1 << k, 0, 1
            need(r["repairs"] == first + i + 1, f"round {i + 1}: the board counts {r['repairs'] - first} repairs")
            need(b.ask("check")["ok"] == 15, f"round {i + 1}, byte {at}: a key doesn't fit after healing")
            if i % 50 == 49 or i + 1 == self.heals:
                card = b.dump(8)
                need(crcs(card) == 15, f"round {i + 1}: the board says healthy, this computer says damaged")
                bad = differ(card, renamed())  # the first round broke the header, so the names are new from then on
                need(not bad, f"round {i + 1}: the keys fit, but {bad} bytes are wrong")
            self.progress(i + 1, self.heals)
        need(b.dump(9) == log, "the list of repairs in place 9 is wrong")
        self.counts["heal"] = f"{self.heals}/{self.heals}"
        return PASS, f"{self.heals} of {self.heals} damaged blocks healed"

    def survival(self):
        """A card that was made just now must still be there after a restart without power."""
        if not self.real(SPI):
            return ABSENT, "only the real F-RAM keeps a card without power"
        need(not danger(self.highest, self.alarm), "this test didn't run, because it needs the stick once more")
        b, name = self.b, f"HIL-{self.dice.randrange(10 ** 6):06}"
        b.ask("src")
        for line in filter(None, BOX.replace("TG-6000-38-38-78", name).splitlines()):
            b.ask("src " + line)
        need(b.ask("make")["err"] == 0, "the board refused the new card")
        before = b.dump(7), b.dump(8)
        need(not self.high(), "the test stopped, because it needs the stick once more")  # it can rise during the commands above too
        # The stick feeds the F-RAM. The cable goes out first and in last, so that no signal is higher than the F-RAM's supply.
        # A stick that gets its 5 V from the board goes off and on with the cable. Then its switch isn't needed, but the order is right too.
        self.tell("Pull the board's own USB cable now. Then switch off the 1.8 V stick and count to five.\n"
                  "Switch the stick on again first, and plug the cable in after it. The CP2102 stays in. You have 2 minutes.\n"
                  "Does the stick get its 5 V from the board? Then the cable alone is enough, and the stick's switch stays on.")
        until = time.monotonic() + 120
        while True:
            line = b.line(until)
            need(line is not None, "the board didn't restart within 2 minutes, so nothing is proved")
            need(not self.high(), "the voltage was too high when the stick came back")
            if line.startswith("~press "):
                b.pressed = True
            if line.endswith('{"r":"boot"}'):
                break
        self.sync()
        need((b.dump(7), b.dump(8)) == before, "the board restarted, and the new card is gone or damaged")
        return PASS, "the new card is still there. This counts only if the 1.8 V stick was off too"

    def end(self):
        self.b.ask("plug 1")
        return PASS, "the public card is on the stick again"

    def worse(self, old):
        """What got worse since this older answer to hello, or "". The board changes to normal memory by itself when the F-RAM
        stops answering, and the show goes on. So a test is only worth something if the same parts are real after it."""
        if not old:
            return ""
        was, now = old.get("mv") or 0, self.info.get("mv") or 0
        change = f"{was} mV before, {now} mV now"
        if SPI in old["real"] and not self.real(SPI):
            return "The F-RAM was there before, and it is gone now. " + (change if now > HIGH else supply(now) or "Look for a loose wire")
        if was <= HIGH < now:
            return change  # verdict() adds the order
        if supply(now) and not supply(was):  # a supply that was wrong before has its FAIL already
            return f"{supply(now)} ({change})"
        same = (self.info["real"], self.info["fram"]) == (old["real"], old["fram"])
        return "" if same else "The board's list of real parts changed during the test"

    def verdict(self, name, status, words):
        """One line of the table. After a voltage that was too high, the stick comes first: the row "voltage" fails whatever the
        board says later, and no other row sends the person to a wire."""
        if name == "voltage" and (said := danger(self.highest, self.alarm)):
            return name, FAIL, said
        if self.high() and status != PASS:
            words = f"{ORDER}. The board measured {self.highest} mV, see the row voltage" + ("" if re.search(WIRING, words) else f". Also: {words}")
        return name, status, words

    def attempt(self, test):
        """Returns (status, words). If somebody pressed the blue button during a test that failed, the test runs again,
        because the press changed the card. It can't damage an answer, restart the board or remove a part.
        After a failure, sync finds out if the board is still there, and if it has restarted or lost a part meanwhile."""
        old = self.info
        for last in False, False, True:
            self.b.pressed = self.b.damaged = self.b.restarted = finished = False
            try:
                result = test()
                finished = True  # from here on, a press is no excuse
                old = old or self.info  # before the first test, nobody knew anything
                self.info = self.b.ask("hello")
                need(not self.worse(old), self.worse(old))
                self.button |= self.b.pressed
                return result
            except ODD as e:
                why, again = words(e), self.b.pressed and not (self.b.damaged or finished or last)
                self.button |= self.b.pressed
            try:
                self.sync()
                worse = self.worse(old)
            except Trouble as e:
                raise Trouble(f"{why}. {e}") from None
            except ODD as e:
                worse = words(e)
            if worse and worse not in why:
                why = f"{why}. {worse}"
            if self.b.restarted and "restarted" not in why:
                return FAIL, f"{why}. The board also restarted"
            if not again:
                return FAIL, why

    def run(self):
        """Yields (name, status, words). Stops when the board can't be used any more."""
        for name, test in self.tests:
            try:
                result = self.attempt(test)
            except Trouble as e:
                yield self.verdict(name, FAIL, str(e))
                return
            if name != "the end" or result[0] != PASS:  # the end is no test, so it has a row only if it fails
                yield self.verdict(name, *result)


def words(e):
    return str(e) if isinstance(e, Wrong) else f"an answer without the right fields ({type(e).__name__})"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    where = p.add_mutually_exclusive_group()
    where.add_argument("--port", help="the serial port of the real board, such as COM5; without it, the CP2102")
    where.add_argument("--emu", action="store_true", help="use the emulated chip")
    p.add_argument("--quick", action="store_true", help="fewer rounds, about 20 seconds")
    p.add_argument("--pull", action="store_true", help="also ask you to take the power away, and look if a new card survives it")
    a = p.parse_args()

    if not a.emu and not a.port:
        try:
            found = cp2102()
            a.port = which(found) if len(found) > 1 else found[0]
        except IndexError:
            sys.exit("No CP2102 is plugged in: plug it in, name another port with --port, or use --emu.")
        except Trouble as e:
            sys.exit(str(e))
        except ImportError:
            sys.exit(PYSERIAL)

    start, live = time.monotonic(), sys.stdout.isatty()
    place = "EMULATOR, not the board" if a.emu else a.port
    results, link, bench = [], None, None
    alarm = None if a.emu else alarm_of_keyway()  # the emulator measures nothing, and the alarm belongs to the real board

    def row(name, status, words):
        results.append((name, status))
        print(("\r" + " " * 20 + "\r" if live else "") + f"  {name:<13} {status:<14} {words}", flush=True)

    print(f"Keyway bench test on {place}\n")
    if stands := danger(0, alarm):
        print(f"  {stands}.\n", flush=True)
    try:
        link = Emulator() if a.emu else Port(a.port)
        board = Board(link)
        bench = Bench(board, a.emu, a.quick, a.pull, alarm)
        if live:
            bench.progress = lambda done, of: print(f"\r  {done} of {of} ", end="", flush=True)
        for result in bench.run():
            row(*result)
    except Trouble as e:
        row("the port", FAIL, str(e))
    except KeyboardInterrupt:
        row("stopped", FAIL, "you pressed Ctrl+C, so the other tests didn't run")
    finally:
        if link:
            link.close()

    said = danger(bench.highest if bench else 0, alarm)
    if said and "voltage" not in dict(results):  # the run ended early
        row("voltage", FAIL, said)
    count = {s: [n for n, x in results if x == s] for s in (PASS, FAIL, ABSENT)}
    done = bench and {n for n, _ in bench.tests} <= {"the end", *dict(results)}
    if not done:
        print("\n  The other tests didn't run.")
    parts = [f"{datetime.datetime.now():%Y-%m-%d %H:%M}", place, "CPU " + (bench.info.get("cpu", "unknown") if bench else "unknown")]
    if bench:
        parts += [f"{k} {v}" for k, v in bench.counts.items()] + [f"slowest answer {board.slowest * 1000:.0f} ms"]
    parts += [f"{len(count[PASS])} PASS", f"{len(count[FAIL])} FAIL" + (f" ({', '.join(count[FAIL])})" if count[FAIL] else ""),
              f"{len(count[ABSENT])} NOT CONNECTED" + (f" ({', '.join(count[ABSENT])})" if count[ABSENT] else ""),
              "not tested: lights, button and screen need your eyes"]
    if bench and bench.button:
        print("\n  The blue button was pressed. That changes the card on the stick, so a test that failed then ran again.")
        parts.append("button pressed")
    print(f"\n  {time.monotonic() - start:.0f} seconds. Copy this line:\n\nKeyway HIL | " + " | ".join(parts))
    return 1 if count[FAIL] or not done else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")  # a noisy line can't stop the table
    sys.exit(main())
