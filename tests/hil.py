#!/usr/bin/env python3
"""Does the real board work? One command, one table, and one line to copy.

  python tests/hil.py --port COM5            everything, about a minute. Without --port, it looks for the CP2102
  python tests/hil.py --port COM5 --quick    the same tests with fewer rounds, about 20 seconds
  python tests/hil.py --port COM5 --pull     also asks you to take the power away: does a new card survive that?
  python tests/hil.py --emu                  the emulated chip in place of the board (needs QEMU and build.sh)

PASS            it was done, and the result is right.
FAIL            it was done, and the result is wrong, or the board didn't answer.
NOT CONNECTED   the board itself says that this part isn't there. It is not a pass.

The exit code is 0 only if nothing failed. The test writes over the stick (place 8 of the F-RAM) and
the last card that you made (place 7), and it fills the list of repairs (place 9). At the end, the
public card is on the stick again. Please leave the blue button alone: a press changes the card.
"""
import argparse
import datetime
import json
import pathlib
import random
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(1, str(ROOT))
from keyway import PYSERIAL, Emulator, Port, Trouble, cp2102, greet, which  # noqa: E402
CARD = (ROOT / "cards" / "teamgroup-6000.spd").read_bytes()  # the public card, place 1 of the library
BOX = (ROOT / "cards" / "teamgroup-6000.ofp.toml").read_text("utf-8")
REAL_CPU, QEMU_CPU = "410FC241", "410FC240"  # the ID register of a Cortex-M4: revision r0p1, and QEMU's r0p0
BLOCKS = [(640, 64), (704, 64), (768, 64), (832, 128)]  # where each block starts, and its length
SPI, ADC = 6, 7  # the weeks that board_real() lists when the F-RAM and the voltage are real
PASS, FAIL, ABSENT = "PASS", "FAIL", "NOT CONNECTED"
FULL, QUICK = (2000, 320, 500), (300, 64, 100)  # lines, stored bytes, healed blocks
GONE = "The link broke: is the cable still in?"


class Wrong(Exception):
    """This test failed. The next one can still run. After Trouble, nothing else can."""


ODD = (Wrong, LookupError, TypeError, ValueError, AttributeError)  # Wrong, or an answer without the right fields


def crcs(card):
    """The mask of healthy blocks, calculated here and not by the board: CRC-16, polynomial 1021, start 0."""
    mask = 0
    for i, (at, n) in enumerate(BLOCKS):
        c = 0
        for b in card[at:at + n - 2]:
            c ^= b << 8
            for _ in range(8):
                c = (c << 1 ^ 0x1021 if c & 0x8000 else c << 1) & 0xFFFF
        mask |= (c == int.from_bytes(card[at + n - 2:at + n], "little")) << i
    return mask


def healed(card):
    """Are the old bytes back, and not only checksums that fit? Healing the header writes new names for the two profiles,
    because the old names are nowhere else. So the names, and the header's checksum over them, are left out."""
    new = {*range(654, 686), 702, 703}
    return all(card[i] == CARD[i] for i in range(640, 960) if i not in new)


class Board:
    """One command out, then every line until ~irq. Never two at once: the board's buffer holds 256 bytes."""

    def __init__(self, link):
        self.link, self.rest = link, b""
        self.trace = []  # the lines with ~ of the last answer
        self.pressed = self.damaged = False  # the blue button, or an answer that wasn't a good one, since somebody last set these back
        self.commands = self.bytes = 0
        self.slowest = 0.0

    def line(self, until):
        while b"\n" not in self.rest:
            if time.monotonic() > until:
                return None
            try:
                self.rest += self.link.read()
            except OSError as e:
                raise Trouble(GONE) from e
        line, self.rest = self.rest.split(b"\n", 1)
        return line.decode("latin-1").strip()

    def write(self, data):
        try:
            self.link.write(data)
        except OSError as e:
            raise Trouble(GONE) from e
        self.bytes += len(data)

    def sync(self):
        """Who is there? It also throws away what is still on its way."""
        self.rest = b""
        return greet(self.link)

    def ask(self, command, wait=4):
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
        if answer.get("r") == "err" or answer.get("r") != name:
            raise Wrong(f"{name} was refused: {answer.get('m', 'it is the answer to another command')}")
        return answer

    def dump(self, place):
        try:
            card = bytes.fromhex(self.ask(f"dump {place}")["hex"])
        except (ValueError, KeyError):
            raise Wrong("a damaged dump") from None
        need(len(card) == 1024, f"a dump of {len(card)} bytes")
        return card


def need(true, otherwise):
    if not true:
        raise Wrong(otherwise)


# ------------------------------------------------------------------ the tests
class Bench:
    def __init__(self, board, emulated, quick, pull=False):
        self.b, self.emulated, self.info, self.counts = board, emulated, {}, {}
        self.links, self.bytes, self.heals = QUICK if quick else FULL
        self.dice = random.Random()
        self.progress, self.tell, self.button = lambda done, of: None, print, False
        self.tests = [("hello", self.hello), ("serial link", self.link), ("F-RAM ID", self.fram_id), ("storage", self.storage),
                      ("voltage", self.voltage), ("all acts", self.acts), ("320 of 320", self.bytes_320), ("heal", self.heal)]
        if pull:
            self.tests.append(("survival", self.survival))

    def real(self, week):
        return week in self.info.get("real", [])

    def poke(self, at, value):
        r = self.b.ask(f"poke {at} {value:02X}")
        need(r["a"] == at and int(r["now"], 16) == value, f"poke {at} {value:02X} came back as {r['a']} {r['now']}")
        return int(r["was"], 16)

    def hello(self):
        self.info = self.b.sync()
        cpu = self.info["cpu"]
        need(self.info["fw"].startswith("keyway"), f"the board says \"{self.info['fw']}\": write the show on it with flash.sh")
        if self.emulated:
            need(cpu == QEMU_CPU, f"the processor says {cpu}, and QEMU's Cortex-M4 says {QEMU_CPU}")
            return ABSENT, f"{self.info['fw']} answers, but {cpu} is QEMU's processor, not a real one"
        need(cpu == REAL_CPU, f"the processor says {cpu}" + (", and that is QEMU" if cpu == QEMU_CPU else f", and the STM32F407 says {REAL_CPU}"))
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
            need(chip.strip("0") and chip.strip("F"), f"the board calls it real, but the ID is {chip}")
            return PASS, f"ID {chip}, accepted by the firmware"
        if not chip.strip("0") or not chip.strip("F"):
            return ABSENT, f"ID {chip}: nothing answered, or the board didn't ask"
        raise Wrong(f"ID {chip} answers, but the board doesn't use it: the wrong chip, or a loose wire")

    def storage(self):
        self.b.ask("plug 1")
        shadow = bytearray(self.b.dump(8))
        need(shadow == CARD, "card 1 came out of the storage damaged")
        need(self.b.dump(1) == CARD, "card 1 is damaged in its own place")
        for i in range(self.bytes):
            at, value = 640 + i * 320 // self.bytes, self.dice.randrange(256)
            was = self.poke(at, value)
            need(was == shadow[at], f"byte {at} was {was:02X}, but {shadow[at]:02X} was written")
            shadow[at] = value
            self.progress(i + 1, self.bytes)
        bad = sum(a != b for a, b in zip(self.b.dump(8), shadow))
        need(not bad, f"{bad} of 1024 bytes came back wrong")
        if self.real(SPI):
            return PASS, f"{self.bytes} random bytes and a whole card came back right"
        return ABSENT, "normal memory stands in for the F-RAM, and it works"

    def voltage(self):
        mv = self.info.get("mv")
        if mv is None:
            need(not self.real(ADC), "the board calls it real, but sends no value")
            return ABSENT, "this firmware doesn't report a voltage"
        if not mv:
            return ABSENT, "the board doesn't measure it" + (", so only a multimeter can say if the F-RAM is safe" if self.real(SPI) else "")
        need(1710 <= mv <= 1890, f"{mv} mV. The F-RAM needs 1710 to 1890: unplug USB now")
        return PASS, f"{mv} mV, allowed are 1710 to 1890"

    def acts(self):
        """Every act once, on the public card, so that each answer is known before."""
        b, name = self.b, CARD[521:551].split(b"\0")[0].decode().strip()

        def plug():
            need(b.ask("plug 1")["s"] == 1, "another card was plugged")

        def map_():
            slots = dict(b.ask("map")["slots"])
            need(slots.get(1) == name and slots.get(8) == name, "place 1 or 8 doesn't hold the public card")

        def dump():
            need(b.dump(8) == CARD, "the bytes aren't those of the public card")

        def read():
            text = b.ask("read")["text"]
            need(all(p in text for p in ("TG-6000-38-38-78", "TG-5600-40-40-84")), "the names of the two profiles are missing")

        def check(good=15):
            r = b.ask("check")
            need(r["ok"] == good, f"the board says {r['ok']}, right is {good}")
            need([r["calc"][i] == r["kept"][i] for i in range(4)] == [bool(good >> i & 1) for i in range(4)], "the checksums don't fit the verdict")

        def poke():
            need(self.poke(854, CARD[854] ^ 0x5A) == CARD[854], "the old byte is wrong")
            check(7)

        def heal():
            r = b.ask("heal")
            need((r["broken"], r["healed"], r["left"]) == (8, 8, 0), f"broken {r['broken']}, healed {r['healed']}, left {r['left']}")
            check()
            need(healed(b.dump(8)), "the keys fit, but the bytes aren't the old ones")

        def src(text=BOX):
            n = b.ask("src")["n"]
            for line in filter(None, text.splitlines()):
                n += len(line) + 1
                need(b.ask("src " + line)["n"] == n, "the board counts the letters of the file wrong")

        def built(command):
            r = b.ask(command)
            need(not r["err"], f"error {r['err']} in line {r['line']}")
            need(len(r["from"]) == 320, f"{len(r['from'])} origins, right are 320")
            check()

        def make():
            src(BOX.replace("TG-6000-38-38-78", "HIL-TEST"))
            built("make")
            need(dict(b.ask("map")["slots"]).get(7) == "KEYWAY-DEMO", "place 7 doesn't hold the new card")
            need(b.dump(7) == b.dump(8), "the stick and place 7 differ")

        def file():
            text = b.ask("file")["text"]
            need(text.startswith('ofp = "0.1"') and '"HIL-TEST"' in text, "the file isn't the one of the new card")

        plan = {"plug": plug, "map": map_, "dump": dump, "read": read, "check": check, "poke": poke, "heal": heal,
                "src": src, "write": lambda: built("write"), "make": make, "file": file}
        bad = []
        for i, (act, go) in enumerate(plan.items(), 1):
            try:
                go()
            except ODD as e:
                bad.append(f"{act}: {words(e)}")
                b.sync()  # so that a late answer doesn't spoil the next act too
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
        return PASS, "320 of 320 bytes are the factory's, after all four blocks were damaged"

    def heal(self):
        b = self.b
        b.ask("plug 1")
        first = b.ask("heal")["repairs"]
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
            need(r["repairs"] == first + i + 1, f"round {i + 1}: the board counts {r['repairs'] - first} repairs")
            need(b.ask("check")["ok"] == 15, f"round {i + 1}, byte {at}: a key doesn't fit after healing")
            if i % 50 == 49 or i + 1 == self.heals:
                card = b.dump(8)
                need(crcs(card) == 15, f"round {i + 1}: the board says healthy, this computer says damaged")
                need(healed(card), f"round {i + 1}: the keys fit, but the bytes aren't the old ones")
            self.progress(i + 1, self.heals)
        self.counts["heal"] = f"{self.heals}/{self.heals}"
        return PASS, f"{self.heals} of {self.heals} damaged blocks healed"

    def survival(self):
        """A card that was made just now must still be there after a restart without power."""
        if not self.real(SPI):
            return ABSENT, "only the real F-RAM keeps a card without power"
        b, name = self.b, f"HIL-{self.dice.randrange(10 ** 6):06}"
        b.ask("src")
        for line in filter(None, BOX.replace("TG-6000-38-38-78", name).splitlines()):
            b.ask("src " + line)
        need(b.ask("make")["err"] == 0, "the board refused the new card")
        before = b.dump(7), b.dump(8)
        # The stick feeds the F-RAM. The cable goes out first and in last, so that no signal is higher than the F-RAM's supply.
        self.tell("Pull the board's own USB cable now. Then switch off the 1.8 V stick and count to five.\n"
                  "Switch the stick on again first, and plug the cable in after it. The CP2102 stays in. You have 2 minutes.")
        until = time.monotonic() + 120
        while True:
            line = b.line(until)
            need(line is not None, "the board didn't restart within 2 minutes, so nothing is proved")
            if line.startswith("~press "):
                b.pressed = True
            if line.endswith('{"r":"boot"}'):
                break
        b.sync()
        need((b.dump(7), b.dump(8)) == before, "the board restarted, and the new card is gone or damaged")
        return PASS, "the new card is still there. This counts only if the 1.8 V stick was off too"

    def still_there(self):
        """The board changes to normal memory by itself when the F-RAM stops answering, and the show goes on.
        So a test is only worth something if the same parts are real after it."""
        old, self.info = self.info, self.b.ask("hello")
        need(SPI not in old["real"] or self.real(SPI), "the F-RAM was there before, and it is gone now: look for a loose wire")
        need((self.info["real"], self.info["fram"]) == (old["real"], old["fram"]), "the board's list of real parts changed during the test")

    def attempt(self, test):
        """Returns (status, words). If somebody pressed the blue button during a test that failed, the test runs again,
        because the press changed the card. It can't damage an answer, restart the board or remove a part.
        After a failure, sync finds out if the board is still there."""
        for last in False, False, True:
            self.b.pressed = self.b.damaged = finished = False
            try:
                result = test()
                finished = True  # from here on, a press is no excuse
                self.still_there()
                self.button |= self.b.pressed
                return result
            except ODD as e:
                why, again = words(e), self.b.pressed and not (self.b.damaged or finished or last)
                self.button |= self.b.pressed
            try:
                self.b.sync()
            except Trouble as e:
                raise Trouble(f"{why}. {e}") from None
            if not again:
                return FAIL, why

    def run(self):
        """Yields (name, status, words). Stops when the board can't be used any more."""
        for name, test in self.tests:
            try:
                yield name, *self.attempt(test)
            except Trouble as e:
                yield name, FAIL, str(e)
                return
        self.b.ask("plug 1")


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

    def row(name, status, words):
        results.append((name, status))
        print(("\r" + " " * 20 + "\r" if live else "") + f"  {name:<13} {status:<14} {words}", flush=True)

    print(f"Keyway bench test on {place}\n")
    try:
        link = Emulator() if a.emu else Port(a.port)
        board = Board(link)
        bench = Bench(board, a.emu, a.quick, a.pull)
        if live:
            bench.progress = lambda done, of: print(f"\r  {done} of {of} ", end="", flush=True)
        for result in bench.run():
            row(*result)
    except (Trouble, Wrong) as e:
        row("the port" if bench is None else "the end", FAIL, str(e))
    except KeyboardInterrupt:
        row("stopped", FAIL, "you pressed Ctrl+C, so the other tests didn't run")
    finally:
        if link:
            link.close()

    count = {s: [n for n, x in results if x == s] for s in (PASS, FAIL, ABSENT)}
    done = bench and len(results) >= len(bench.tests)  # one more if the last command after them failed
    if not done:
        print("\n  The other tests didn't run.")
    parts = [f"{datetime.datetime.now():%Y-%m-%d %H:%M}", place, "CPU " + (bench.info.get("cpu", "unknown") if bench else "unknown")]
    if bench:
        parts += [f"{k} {v}" for k, v in bench.counts.items()] + [f"slowest answer {board.slowest * 1000:.0f} ms"]
    parts += [f"{len(count[PASS])} PASS", f"{len(count[FAIL])} FAIL" + (f" ({', '.join(count[FAIL])})" if count[FAIL] else ""),
              f"{len(count[ABSENT])} NOT CONNECTED" + (f" ({', '.join(count[ABSENT])})" if count[ABSENT] else "")]
    if bench and bench.button:
        print("\n  The blue button was pressed. That changes the card on the stick, so a test that failed then ran again.")
        parts.append("button pressed")
    print(f"\n  {time.monotonic() - start:.0f} seconds. Copy this line:\n\nKeyway HIL | " + " | ".join(parts))
    return 1 if count[FAIL] or not done else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")  # a noisy line can't stop the table
    sys.exit(main())
