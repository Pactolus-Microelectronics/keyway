#!/usr/bin/env python3
"""Keyway: start the console, and break, heal or make RAM cards from a terminal.

First window (keep it open):
  python keyway.py start                 your board, if its CP2102 is plugged in; if not, the page plays the board
  python keyway.py start --port COM5     the board on this port (needs: pip install pyserial)
  python keyway.py start --emu           the real firmware on an emulated ARM chip (needs QEMU)
  python keyway.py start --practice      the page plays the board, even if one is plugged in
  python keyway.py rehearse              the whole show again and again for 30 minutes, counting errors

Second window:
  python keyway.py break                 break 5 random bytes in the EXPO block
  python keyway.py break --block any --count 12 --slow
  python keyway.py check                 do the four keys still fit?
  python keyway.py heal                  repair every block that has a healthy twin
  python keyway.py box                   rebuild XMP and EXPO from the numbers in the text file
  python keyway.py file --save my.ofp.toml       read the stick as an Open Fast Profile file
  python keyway.py write my.ofp.toml     write that file into both formats
  python keyway.py make "HOCAM" --speed 6000
  python keyway.py plug 3                put another card of the library on the stick

Only one program can use a serial port, so "start" owns the board and passes
everything on: to the page, and back to the commands of the second window.
"""
import argparse
import atexit
import contextlib
import datetime
import http.client
import json
import os
import pathlib
import queue
import random
import select
import shutil
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
BLOCKS = {"header": (640, 701), "xmp1": (704, 765), "xmp2": (768, 829), "expo": (832, 957), "any": (640, 959)}
NAMES = ["XMP header", "Profile 1", "Profile 2", "EXPO"]
# speed: CL, tRCD, tRP, tRAS, millivolts, taken from real cards
SPEEDS = {5600: (40, 40, 40, 84, 1200), 6000: (38, 38, 38, 78, 1250), 8000: (38, 48, 48, 84, 1450)}
BOX = HERE / "cards" / "teamgroup-6000.ofp.toml"
WHY = {1: "the public half of this card is damaged", 2: 'the file must start with ofp = "0.1"', 3: "OFP doesn't know this form",
       4: "OFP doesn't know this word here", 5: "this is in the file twice", 6: "this value isn't allowed", 7: "something is missing here",
       8: "a file needs one or two profiles, and one in each format",
       12: "this [[unknown]] writes a byte that it must leave alone, for example a voltage",
       14: "its EXPO bytes would also be an XMP profile. That can happen by chance, and then another tras_ps in [profile.expo] helps, for example 1 more"}


# ---------------------------------------------------------------- the board
class Practice:
    """No board connected: the page itself plays the board."""

    kind, name, why, PATIENCE = "practice", "the page", None, 6

    def __init__(self, hub):
        self.hub = hub

    def drop(self, *_):
        pass

    def close(self):
        pass

    def send(self, line):
        for page in self.hub.pages[-1:]:  # only the newest: with two answers, the second one would go to the next command
            page.put({"do": line})


class Trouble(Exception):
    """Something that the user can fix, in one plain sentence."""


class NoPort(Trouble):
    """The CP2102 itself is out."""


def pip(python):
    """PowerShell takes a program in quotes for a text, so there are quotes only where the path has a space."""
    return (f'"{python}"' if " " in python else python) + " -m pip install pyserial"


PULLED = "The cable is out: plug it in again, and Keyway goes on by itself."
STOPPED = "The emulator stopped: Keyway starts a new one by itself."
HUNG = "The driver of the CP2102 hangs: unplug the CP2102, plug it in again, and restart Keyway."
SILENT = "The board is silent: is it on, is the firmware flashed, and do PA2 to RXD, PA3 to TXD and ground to ground sit right?"
RUBBISH = "Something answers, but it is rubbish: is the speed 115200 baud, and is ground connected?"
STRANGER = "Something answers, but it isn't Keyway: is this the right port?"
RESTART = "The board restarted: try that again."
PYSERIAL = f"The real board needs pyserial. Please run this once: {pip(sys.executable)}"


def cp2102():
    """The names of the ports with a CP2102. Bluetooth ports have no USB numbers, so they never match."""
    from serial.tools import list_ports
    try:
        return sorted(p.device for p in list_ports.comports() if (p.vid, p.pid) == (0x10C4, 0xEA60) and p.device)  # a new one can be without a name
    except OSError:  # Windows is setting up a new USB device just now
        return []


class Port:
    """A serial port. read gives what has arrived, or b"" after 0.1 s. After a pulled cable, both raise OSError.
    GONE says that to the user, and COUNT is the counter that goes up when the link is back."""

    GONE, COUNT = PULLED, "reconnects"

    def __init__(self, name):
        try:
            import serial
        except ImportError:
            raise Trouble(PYSERIAL) from None
        self.name = name
        try:
            self.s = serial.Serial(name, 115200, timeout=0.1, write_timeout=2)
        except (OSError, ValueError) as e:
            # Python makes a PermissionError of many errors of Windows. Only these two mean that another program has the port.
            if "PermissionError" in str(e) and not any(f", {n})" in str(e) for n in (5, 32)):
                raise Trouble(f"{name} isn't ready: wait a moment, or unplug the CP2102 and plug it in again.") from None
            if "PermissionError" in str(e):
                raise Trouble(f"{name} is busy: close the other Keyway window, or any other program that uses this port.") from None
            if "FileNotFoundError" in str(e):
                raise NoPort(f"{name} isn't there: is the CP2102 plugged in, and is this the right number?") from None
            raise Trouble(f"{name} doesn't open: {e}") from None

    def read(self):
        try:
            return self.s.read(self.s.in_waiting or 1)  # for a larger number, Windows waits until the time is over
        except (TypeError, AttributeError) as e:  # pyserial, when another thread closes the port
            raise OSError("closed") from e

    def write(self, data):
        try:
            self.s.write(data)
        except (TypeError, AttributeError) as e:
            raise OSError("closed") from e

    def close(self):
        self.s.close()


class Emulator:
    """The real firmware in QEMU. It looks like a Port."""

    name = "the emulator"
    GONE, COUNT = STOPPED, "restarts"

    def __init__(self):
        program = shutil.which("qemu-system-arm") or shutil.which("qemu-system-arm", path=r"C:\Program Files\qemu")
        if not program:
            raise Trouble("QEMU isn't installed: use start without --emu, or get QEMU from qemu.org.")
        if not (HERE / "firmware" / "keyway-emu.elf").is_file():
            raise Trouble("The firmware for the emulator isn't built yet: run bash build.sh first.")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            free = s.getsockname()[1]
        # nodelay: without it, Windows holds back single characters. cwd: QEMU gets no path that it can misread.
        self.q = subprocess.Popen([program, "-M", "netduinoplus2", "-kernel", "keyway-emu.elf", "-display", "none", "-monitor", "none", "-serial", "null",
                                   "-serial", f"tcp:127.0.0.1:{free},server=on,wait=on,nodelay=on"], cwd=HERE / "firmware", stderr=subprocess.DEVNULL)
        atexit.register(self.q.kill)
        for _ in range(80):
            try:
                self.s = socket.create_connection(("127.0.0.1", free))
                break
            except OSError:
                time.sleep(0.25)
        else:
            self.q.kill()
            raise Trouble("The emulator didn't start.")
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.s.settimeout(0.1)

    def read(self):
        try:
            data = self.s.recv(4096)
        except socket.timeout:
            return b""
        if not data:
            raise OSError("closed")
        return data

    def write(self, data):
        self.s.sendall(data)

    def close(self):
        self.s.close()
        self.q.kill()
        self.q.wait()


def greet(link, warned):
    """Is Keyway at the other end? Returns the answer to hello, or closes the link and raises Trouble.
    warned() gets each warning about the voltage. A board that doesn't hear us never answers hello, but its warning still comes through.
    The empty line comes first: it ends a half line that an earlier program left in the board.
    hello goes out up to three times, because one letter of noise must not end the show.
    link.booted says if the board told us meanwhile that it has just started."""
    seen = b""
    try:
        for line in b"\n", b"hello\n", b"hello\n", b"hello\n":
            link.write(line)
            got, quiet, end = b"", time.monotonic() + 1.5, time.monotonic() + 4
            while time.monotonic() < min(quiet, end) and not got.endswith(b"\n~irq 6\n"):  # hello has 6 letters with its line end
                more = link.read()
                if more:
                    got, quiet = got + more, time.monotonic() + 0.3  # 0.3 s without a byte is the end
            seen += got
            link.booted = b'{"r":"boot"}' in seen
            lines = got.splitlines()
            for x in lines:
                if x.startswith(b"~high"):
                    warned(x.decode("ascii", "replace").strip())
            for answer in lines:
                if answer.startswith(b'{"r":"hello"') and answer.isascii():
                    with contextlib.suppress(ValueError):
                        return json.loads(answer)
            if line != b"\n" and not got:
                break
    except OSError:
        link.close()
        raise NoPort(link.GONE) from None
    link.close()
    if not seen.strip():
        raise Trouble(SILENT)
    raise Trouble(RUBBISH if sum(b > 126 or b < 9 for b in seen) * 5 > len(seen) else STRANGER)


def within(seconds, do):
    """Runs do() and waits for its end, but only so long. Is it done? A driver that hangs never comes back."""
    t = threading.Thread(target=do, daemon=True)
    t.start()
    t.join(seconds)
    return not t.is_alive()


class Wire:
    """The real board or the emulator. After any trouble it opens the link again by itself."""

    PATIENCE = 3  # seconds. The slowest answer takes a quarter of a second
    HANGS = 20  # seconds. A listener that is well comes back after 0.1 s, or after 16 s when somebody else answers with rubbish
    LONGEST = 8192  # no line is longer. The longest is an OFP file: 2,048 letters, and two for some of them

    def __init__(self, hub, kind, connect):
        self.hub, self.kind, self.connect, self.why, self.count = hub, kind, connect, None, None
        hub.real = kind == "real"
        self.over, self.quiet = False, 0
        self.link = connect()
        self.meet(greet(self.link, hub.warned))
        self.listener = threading.Thread(target=self.listen, daemon=True)
        self.listener.start()
        threading.Thread(target=self.watch, daemon=True).start()

    @property
    def name(self):
        return self.link.name

    def meet(self, hello):
        self.hub.fw = str(hello.get("fw"))
        self.hub.reading(hello)

    def send(self, line):
        link = self.link

        def write():
            try:
                link.write(line.encode("ascii", "replace") + b"\n")
            except OSError:
                if link is self.link:  # and not one that hung for so long that there is a new link
                    self.drop(link.GONE, link.COUNT)
        if not within(self.PATIENCE, write):
            self.drop(SILENT)

    def drop(self, why, count=None):
        """The link can't be used any more. Whoever waits for an answer hears it at once. count is the counter that
        goes up when the board is back. After silence we don't know the reason yet: again() finds it."""
        if not self.why:
            self.why, self.count = why, count
            self.hub.lost(why, count)

    def watch(self):
        """pyserial waits for the driver without a limit, also in close, and then the listener stands still. The page must
        say so. This counts seconds of its own, because the clock jumps when the laptop sleeps."""
        while not self.over:
            time.sleep(1)
            self.quiet += 1
            if self.quiet == self.HANGS:
                self.why = HUNG
                self.hub.lost(HUNG, self.count)

    def listen(self):
        rest = b""
        while True:
            self.quiet = 0
            try:
                *lines, rest = (rest + self.link.read()).split(b"\n")
                for x in lines:
                    self.hear(x.decode("ascii", "replace").strip())
                if len(rest) > self.LONGEST:
                    self.drop(RUBBISH)
            except OSError:
                if self.over:
                    return
                self.drop(self.link.GONE, self.link.COUNT)
            if self.why:
                rest = b""
                self.again()

    def hear(self, line):
        if line.endswith('{"r":"boot"}'):  # at the end, because half a line from before can stand in front of it
            self.drop(RESTART, "restarts")
        elif not self.why:
            self.hub.heard(line)

    def close(self):
        self.over = True
        within(3, self.link.close)
        self.listener.join(3)  # it may be opening the port again just now

    def again(self):
        self.link.close()
        while not self.over:
            self.quiet, begin = 0, time.monotonic()
            try:
                link = self.connect()
                hello = greet(link, self.hub.warned)
            except Trouble as e:
                self.why = str(e)
                if not self.count and isinstance(e, NoPort):
                    self.count = self.link.COUNT
                time.sleep(max(0, 0.5 - (time.monotonic() - begin)))  # a silent board took longer: listen again at once, or we miss its start
                continue
            if self.over:
                return link.close()
            if not self.count and self.kind == "real" and link.booted:
                self.count = "restarts"
            self.link, self.why = link, None
            self.meet(hello)
            return self.hub.back(self.name, self.count)


class Stream(queue.Queue):
    """What one listener still has to hear. None ends the stream. tab: the number of the page, or "" for a program that only listens.
    The number begins with the time when the page was opened, so the smallest one is the oldest page."""

    def __init__(self, tab, link):
        super().__init__()
        self.tab, self.link = tab, link

    def sleep(self):
        self.put({"sleep": True})
        self.put(None)  # we end it too, because the browser can have frozen that page

    def closed(self):
        """Has the browser closed it? A page that was closed or loaded again doesn't count, and a write would fail only seconds later."""
        try:
            return bool(select.select([self.link], [], [], 0)[0]) and not self.link.recv(1, socket.MSG_PEEK)
        except (OSError, ValueError):
            return True


# What a person must do, in this order. The stick gets its 5 V from the board, so the board's own cable switches the 1.8 V off too. A stick with a
# supply of its own has a switch. It is set while the F-RAM is out: the F-RAM must never see how it is set. The page, tests/hil.py, build-hw.sh and
# README.md say the same words, and tests/test_hil.py compares them.
NOW = "Switch the 1.8 V off now: pull the board's Mini-USB cable, or switch the stick off."
STEPS = """  1. Pull out the board's Mini-USB cable. The stick gets its power from the board, so its 1.8 V goes off too.
  2. Lift the F-RAM out.
  3. Plug USB in, switch the stick on, and set it to 1.8 V. Measure at the F-RAM's empty place with the multimeter.
  4. Pull USB out again, and put the F-RAM back.
  5. Plug USB in only if it was between 1.71 and 1.89 V there. If not, leave the F-RAM out.
After that, the button that ends this alarm is on Keyway's page."""


class Supply:
    """What we know about the 1.8 V of the F-RAM. Above 1,890 mV it can break. The multimeter is the real protection, not this:
    a loose contact can make a real 2,600 mV look like 1,409. So one high number sets the alarm, and no number ends it. Only a
    person does, who has measured at the F-RAM's place. For the same reason a number below 1,710 is as good as none: unknown.
    Every page gets each change as a message, and the state of now as its first one."""

    LOW, HIGH = 1710, 1890
    MOST = 3600  # the board never says more, because its own supply is 3.6 V at most (firmware/rail.c, with the source). A higher number is damage on the wire
    FILE = HERE / ".keyway-alarm.json"  # as long as it is there, the alarm stands, also when Keyway starts again

    def __init__(self, hub):
        self.hub, self.changing = hub, threading.Lock()
        self.mv = None  # what the board measures now. None: there is no good number since the last trouble
        self.top = None  # the highest one since the board's start, in the same way. A board with an older firmware doesn't say it
        self.typed = None  # the voltage that a person has typed for the F-RAM. 0: nobody has. None: we don't know
        self.high = self.saved()  # the highest number of this alarm, 0 if it is lost, and None if there is no alarm
        self.away = False  # without a real board, somebody has put the alarm away until the next start
        self.told = False
        self.ordered, self.orders = False, 0  # has the window said what to do about this alarm? And how many alarms were there?

    def saved(self):
        try:
            high = json.loads(self.FILE.read_text("utf-8"))["high"]
            return high if type(high) is int and self.HIGH < high <= self.MOST else 0
        except FileNotFoundError:
            return None
        except (OSError, ValueError, LookupError, TypeError, RecursionError):
            return 0  # a damaged file is an alarm too

    def save(self):
        try:
            if self.high is None:
                self.FILE.unlink(missing_ok=True)
            else:
                self.FILE.write_text(json.dumps({"high": self.high}), "utf-8")
        except OSError:
            if self.high is None:
                self.hub.say(f"The alarm is over, but {self.FILE} can't be deleted. Delete it, or the alarm is back at the next start.")
            elif not self.told:
                self.told = True
                self.hub.say("The alarm can't be saved here, so don't close this window.")

    def order(self):
        """What the window says about this alarm. Perhaps nobody looks at the page."""
        high = f"The highest voltage was {self.high:,} mV{' or more' if self.high > 2800 else ''}" if self.high else "The highest number is lost"
        return (f"\n{NOW} {high}, and above 2,400 mV the F-RAM can break.\n{STEPS}\n"
                + ("No F-RAM belongs to this board? Then just switch the stick off and press the black button, and the page has a button for that.\n" if self.typed == 0 else ""))

    def message(self):
        state = "high" if self.high is not None and not self.away else "in range" if self.mv is not None and self.LOW <= self.mv <= self.HIGH else "unknown"
        return {"supply": state, "mv": self.mv, "max": self.top, "high": self.high, "typed": self.typed, "end": self.buttons() if state == "high" else []}

    def good(self):
        """Are both numbers there, and is none of them too high?"""
        return None not in (self.mv, self.top) and max(self.mv, self.top) <= self.HIGH

    def buttons(self):
        """What a person can say now about the alarm. "none": no F-RAM belongs to this board. One that was only lifted out
        does belong to it. On a bare board, a damp finger at pin PC1 is enough for an alarm."""
        if not self.hub.real:
            return ["off"]
        return [] if not self.good() else ["measured", "none"] if self.typed == 0 else ["measured"]

    @contextlib.contextmanager
    def change(self):
        """The pages hear what is new, and after that the file follows. A slow disk must not hold back the news."""
        with self.changing:
            before, high = self.message(), self.high
            yield
            if self.message() != before:
                self.hub.tell(self.message())
            if self.high is None:
                self.ordered = False
            elif self.hub.real and not self.ordered:
                self.ordered, self.orders = True, self.orders + 1
                self.hub.say(self.order())
            if self.high != high:
                self.save()

    def reading(self, answer):
        """answer: what the board says to hello, or None if there is no valid answer. Each good number can set the alarm, also if
        the other one is damaged. Returns if all of it was whole. Only a real board measures anything."""
        if not self.hub.real:
            return True
        answer = answer or {}
        mv, top, typed = (v if type(v) is int and 0 <= v <= self.MOST else None for v in (answer.get("mv"), answer.get("max", answer.get("mv")), answer.get("typed")))
        highest = max(mv or 0, top or 0)
        with self.change():
            self.mv, self.top, self.typed = mv, top, typed
            if highest > max(self.high or 0, self.HIGH):
                self.high = highest
        return None not in (mv, top)

    def warned(self, highest):
        """The board says by itself how high its voltage was since its start."""
        if self.hub.real:
            with self.change():
                if highest > (self.top or 0):
                    self.mv, self.top = None, highest  # what we knew about now is too old
                self.high = max(self.high or 0, highest)

    def press(self, button):
        """A person presses this button of the alarm. Returns False if it isn't there now."""
        with self.change():
            if button not in self.message()["end"]:
                return False
            if button == "off":
                self.away = True
            else:
                self.high = None
            return True


class Hub:
    """Passes lines between the board, the page and the commands."""

    EVERY = 4  # seconds between two questions for the voltage
    QUIET = 1  # so long nobody has said anything
    LATEST = 30  # after so long we ask also if somebody always says something. It takes 0.02 s
    PRESS = 2  # so long the blue button can be silent in the middle of its work. The slowest answer takes a quarter of a second
    TRIES = 3  # so often we ask again at once after a damaged answer
    ACT = 20  # so long an act of a page can be silent. Then the page is gone
    TABS = 4  # A browser opens six connections to one address, for all its tabs together, and each page holds one for ever: its stream.
    # With six pages, no button worked any more in any of them, and a click could be sent much later.

    def __init__(self, port):
        self.port, self.pages, self.answers, self.lock, self.board = port, [], queue.Queue(), threading.Lock(), None
        self.counts = {"reconnects": 0, "restarts": 0}
        self.pressed = False  # or the time of the last whole line of a press. The next JSON line belongs to the blue button
        self.presses = 0  # commands of the blue button. A short press sends two: plug and check
        self.window = queue.Queue()
        threading.Thread(target=self.print_all, daemon=True).start()
        self.real = False  # is it a real board, and not the emulator or the page?
        self.fw = ""  # the name of its firmware
        self.supply = Supply(self)
        self.tries, self.hurry = self.TRIES, False  # hurry: the next question doesn't wait for its time
        self.error = ""  # the last one in our own code
        self.mine = None  # the ends of the answers to our own question, while we wait for them
        self.command = ""  # the one that somebody waits for
        self.asleep = set()  # the pages that must be quiet, because newer ones are open. They wake up only when somebody loads them again
        self.acts = {}  # the pages that are in the middle of an act, and when each one has sent its last command
        self.talked = self.asked = time.monotonic()
        threading.Thread(target=self.watch_supply, daemon=True).start()

    def say(self, text):
        """Prints a line in the window, but never waits for it: in the old Windows console, a click into the window
        stops every print until the selection ends. The board and the page must go on."""
        self.window.put(text)

    def print_all(self):
        while True:
            text = self.window.get()
            with contextlib.suppress(OSError, ValueError):  # the window is gone
                print(text, flush=True)
            self.window.task_done()

    def enter(self, stream):
        """A page opens its stream. If it is one too many, the oldest page goes to sleep. That can be this one, if it was cut off for a while."""
        with self.supply.changing:  # or a change could come in between, and the page would hear the older state last
            if f"page {stream.tab}" in self.asleep:  # it was frozen, and it hasn't heard that
                return stream.sleep()
            self.pages.append(stream)
            stream.put(self.supply.message())
            for tab in sorted({p.tab for p in self.pages if p.tab and not p.closed()})[:-self.TABS]:
                self.asleep.add(f"page {tab}")
                self.acts.pop(f"page {tab}", None)
                for p in [p for p in self.pages if p.tab == tab]:
                    self.pages.remove(p)
                    p.sleep()

    def tell(self, message):
        for q in list(self.pages):
            q.put(message)

    def reading(self, answer):
        """After a damaged one we ask again at once, but not for ever: a board can always send the same nonsense."""
        if self.supply.reading(answer):
            self.tries, self.hurry = self.TRIES, False
        elif self.tries:
            self.tries, self.hurry = self.tries - 1, True

    def answered(self, line, page=None):
        """Is it a whole answer? Then the pages get their message, and ask gets the answer. If not, ask gets an error, at once.
        The pages come first: they must hear this answer before the next command."""
        try:
            answer = json.loads(line)
            if page:
                self.tell(page)
                if answer.get("r") == "hello":
                    if str(answer.get("fw")).startswith("keyway"):  # one damaged letter must not end our questions. Wire.meet() hears of any other program
                        self.fw = answer["fw"]
                    self.reading(answer)
        except (ValueError, RecursionError):
            if self.command == "hello":
                self.reading(None)
            answer = {"r": "err", "m": "The board sent a broken line: try that again.", "lost": None}
        self.answers.put(answer)

    def heard(self, line):
        """The board sends plain ASCII. The page never sees a line with anything else, or half an answer.
        ~press: somebody pressed the blue button, and the board runs a command by itself. Everything up to the next
        JSON line belongs to that. The pages hear it, but it isn't the answer that ask() waits for."""
        if line.startswith("~high"):
            return self.warned(line)
        clean = line if line.isprintable() and line.isascii() else ""
        if clean == "~fram lost":  # is it the voltage? We ask as soon as nobody talks
            self.supply.reading(None)
            self.hurry = True
        elif (mine := self.mine) and not self.pressed and not line.startswith("~press "):  # once: the question can end at any moment
            return self.answer_to_us(clean, mine)
        self.talked = time.monotonic()
        if line.startswith("~press "):
            self.pressed = self.talked
            self.presses += 1
        elif self.pressed and clean[:1] == "~":  # only a whole line, so garbage can't keep a press alive
            self.pressed = self.talked
        if line[:1] == "{" and self.pressed:
            self.pressed = False
            try:
                json.loads(clean)
            except (ValueError, RecursionError):
                clean = '{"r":"err","m":"noise"}'  # the page waits for the end of the press, so it gets one
        elif line[:1] == "{":
            return self.answered(clean, {"line": clean})
        if clean:
            self.tell({"line": clean})

    def warned(self, line):
        """~high 2600: between two commands, the board says by itself that its voltage was too high, again and again until it starts anew.
        So it is no answer, no part of a press, and nobody who talks. A damaged one is a reason to ask, if we don't know it yet."""
        mv = line[6:]
        if line[:6] == "~high " and len(mv) == 4 and mv.isascii() and mv.isdecimal() and Supply.HIGH < int(mv) <= Supply.MOST:
            self.supply.warned(int(mv))
        elif (self.supply.top or 0) <= Supply.HIGH:
            self.supply.reading(None)
            self.hurry = True

    def answer_to_us(self, line, mine):
        """A line of the answer to our own question. Nobody else hears it."""
        if line.startswith("~irq "):  # the last line of each answer
            return mine.put(line)
        with contextlib.suppress(ValueError, RecursionError):
            answer = json.loads(line) if line[:1] == "{" else {}
            if answer.get("r") == "hello":
                self.valid = True
                self.reading(answer)  # at once: the end of this answer may never come

    def free(self):
        """Is this a moment in which our question disturbs nobody?"""
        now = time.monotonic()
        quiet = now - self.talked > self.QUIET or now - self.asked > self.LATEST
        return ((self.hurry or now - self.asked > self.EVERY) and quiet and not self.pressed and not self.board.why
                and self.fw.startswith("keyway")  # the test program for the wires never sends ~irq, so it would look silent
                and all(now - t > self.ACT for t in list(self.acts.values())))

    def watch_supply(self):
        """Asks the real board for its voltage, again and again, as long as Keyway runs."""
        while not getattr(self.board, "over", False):
            time.sleep(min(0.2, self.EVERY))
            try:
                self.look()
            except Exception as e:  # a mistake of ours. Nobody would notice that the questions have ended, so they go on
                self.asked, self.hurry = time.monotonic(), False
                if self.error != repr(e):
                    self.error = repr(e)
                    self.say(f"The question for the voltage has an error: {self.error}")
                self.supply.reading(None)

    def look(self):
        if (pressed := self.pressed) and time.monotonic() - pressed > self.PRESS:  # noise has eaten its end, and each page waits for that too
            self.pressed = False
            self.tell({"line": '{"r":"err","m":"noise"}'})
        if self.board and self.real and self.lock.acquire(blocking=False):  # if somebody has it, it isn't our moment
            try:
                if self.free():
                    self.question()
            finally:
                self.lock.release()

    def question(self):
        """One hello of our own. The board answers it in about 0.02 s, and whoever wants to talk now waits so long.
        If noise has eaten the end of our line, the board waits for it. So an empty line follows after 0.5 s, and it ends the half one.
        After the usual patience the board is silent for everybody. Then the link opens again: a late answer must not reach somebody else."""
        self.valid, self.mine, self.asked, self.hurry = False, queue.Queue(), time.monotonic(), False
        try:
            self.board.send("hello")
            try:
                self.mine.get(timeout=0.5)
            except queue.Empty:
                self.board.send("")
                self.mine.get(timeout=self.board.PATIENCE)
                with contextlib.suppress(queue.Empty):
                    self.mine.get(timeout=1)  # the board was only slow, so there are two answers
            if not self.valid and not self.board.why:
                self.reading(None)
        except queue.Empty:
            self.board.drop(SILENT)
        finally:
            self.mine, self.asked = None, time.monotonic()

    def lost(self, why, count):
        self.pressed = False
        self.supply.reading(None)
        if mine := self.mine:
            mine.put(None)
        self.say(f"{datetime.datetime.now():%H:%M:%S}  {why}")
        self.tell({"lost": True, "why": why})
        self.answers.put({"r": "err", "m": why, "lost": count})

    def back(self, name, count):
        self.say(f"{datetime.datetime.now():%H:%M:%S}  The board is back on {name}.")
        if count:
            self.counts[count] += 1
        self.talked = time.monotonic()
        self.tell(None)  # ends the stream to each page. The page opens a new one by itself, and shows the board again

    def ask(self, lines, source):
        """Runs these commands with nobody else's in between, and stops at the first error. Returns the last answer.
        A file for the board is many commands, src and src and then write: two files at once would make a mixture."""
        if source != "script":
            self.acts[source] = time.monotonic()
        with self.lock:
            if source in self.asleep:  # a click must not come true later, when nobody expects it any more
                self.acts.pop(source, None)
                return {"r": "err", "m": "This page sleeps, because newer ones are open.", "lost": None}
            try:
                for line in lines:
                    self.command = line.split(" ")[0]
                    answer = self.one(line, source)
                    if answer.get("r") == "err":
                        break
                return answer
            finally:
                self.command, self.talked = "", time.monotonic()
                if source in self.acts:
                    self.acts[source] = self.talked

    def one(self, line, source):
        """The answer to one command. An error with "lost" in it comes from here and not from the board: "lost" names
        the counter of a pulled cable or a restart, and it is None if the answer was late or broken."""
        while not self.answers.empty():
            self.answers.get()
        if self.board.kind == "practice" and not self.pages:
            return {"r": "err", "m": f"Please open http://localhost:{self.port} first: without a board, the page plays the board.", "lost": None}
        if self.board.why:
            return {"r": "err", "m": self.board.why, "lost": self.board.count}
        self.tell({"cmd": line, "from": source})
        self.board.send(line)
        until = time.monotonic() + self.board.PATIENCE
        while True:
            try:
                answer = self.answers.get(timeout=max(0, until - time.monotonic()))
            except queue.Empty:
                self.board.drop(SILENT)
                return {"r": "err", "m": f"The board didn't answer within {self.board.PATIENCE} seconds.", "lost": None}
            if answer.get("r") in (line.split(" ")[0], "err"):  # anything else is a late answer to an older command
                return answer


# ------------------------------------------------------------ the local site
# The browser takes scripts and styles only from console/, whatever text the board or a file puts into the page. And the page asks no other computer.
POLICY = "default-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"


STUCK = 5  # seconds. A browser can freeze a page that nobody looks at, and it reads nothing more. Then its stream ends, so the other pages have that connection


class Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"  # on Windows, this would let a second Keyway take the same port in silence

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], OSError):  # a browser may hang up whenever it likes
            super().handle_error(request, client_address)


def site(hub, port):
    kinds = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}

    class Page(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        disable_nagle_algorithm = True  # an answer goes out in two pieces, and the second one must not wait

        def log_message(self, *_):
            pass

        def local(self):
            """Refuse other websites: only this computer's own page may talk."""
            here = {f"localhost:{port}", f"127.0.0.1:{port}"}
            own = self.headers.get("Sec-Fetch-Site") in (None, "same-origin", "none")  # none: typed in the address bar
            opening = self.command == "GET" and self.path == "/"  # the page itself, also from a link on another website
            return self.headers.get("Host") in here and self.headers.get("Origin") in {None, *(f"http://{h}" for h in here)} and (own or opening)

        def refuse(self, code=403):
            """Then hang up: the rest of a long body could look like a new request, with any headers it likes."""
            self.close_connection = True
            return self.give(code, b"{}")

        def give(self, code, body, kind="application/json"):
            self.send_response(code)
            self.send_header("Content-Security-Policy", POLICY)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self.local():
                return self.refuse()
            path = self.path.split("?")[0]
            if path == "/api/info":
                return self.give(200, json.dumps({"kind": hub.board.kind}).encode())
            if path == "/api/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.connection.settimeout(STUCK)
                q = Stream(self.path.partition("?page=")[2][:20], self.connection)
                hub.enter(q)
                if hub.board.why:
                    q.put({"lost": True, "why": hub.board.why})
                try:
                    self.wfile.write(b"retry: 300\n\n")  # the page comes back 0.3 s after the stream ends
                    while True:
                        try:
                            message = q.get(timeout=2)
                            if message is None:
                                break
                            text = "data: " + json.dumps(message) + "\n\n"
                        except queue.Empty:
                            text = ": still here\n\n"
                        self.wfile.write(text.encode())
                        self.wfile.flush()
                except OSError:
                    pass
                finally:
                    with hub.supply.changing, contextlib.suppress(ValueError):  # a page that sleeps isn't there any more
                        hub.pages.remove(q)
                    self.close_connection = True
                return None
            name = "index.html" if path == "/" else path[1:]
            file = HERE / "console" / name
            if "/" in name or file.suffix not in kinds or not file.is_file():
                return self.give(404, b"{}")
            return self.give(200, file.read_bytes(), kinds[file.suffix])

        def do_POST(self):
            size = self.headers.get("Content-Length", "")
            size = int(size) if size.isascii() and size.isdigit() else 0
            body = self.rfile.read(min(size, 100_000)).decode("utf-8", "replace")
            if not self.local():
                return self.refuse()
            if size > 100_000 or self.headers.get("Transfer-Encoding"):
                return self.refuse(413)
            page = "page " + self.headers.get("X-Page", "")[:20]  # which one? Another page must look at the card again
            if self.path == "/api/cmd":
                lines = [x.rstrip()[:470] for x in body.splitlines() if x.strip()] or [""]
                source = page if self.headers.get("Origin") else "script"
                return self.give(200, json.dumps(hub.ask(lines, source)).encode())
            if self.path in ("/api/rest", "/api/alarm") and not self.headers.get("Origin"):
                return self.refuse()  # only a page has a person in front of it
            if self.path == "/api/rest":  # the page has finished its act
                hub.acts.pop(page, None)
                return self.give(200, b"{}")
            if self.path == "/api/alarm":  # the body says which button
                return self.give(200, b'{"r":"ended"}' if page not in hub.asleep and hub.supply.press(body) else b'{"r":"err"}')
            if self.path == "/api/answer" and hub.board.kind == "practice":
                hub.answered(body)
                return self.give(200, b"{}")
            return self.give(404, b"{}")

    return Server(("127.0.0.1", port), Page)


def real(name):
    """Returns the function that opens the board's port, now and after a pulled cable. In another USB socket,
    Windows can give the CP2102 another number. So if the old one is gone, one that wasn't there before is fine."""
    others = set(cp2102()) - {name}

    def connect():
        here = cp2102()
        new = [n for n in here if n not in others]
        return Port(new[0] if name not in here and len(new) == 1 else name)
    return connect


def which(found):
    print("More than one CP2102 is plugged in: " + ", ".join(found))
    while True:
        try:
            answer = input("Which one is the board? ").strip().upper()
        except EOFError:
            raise Trouble(f"More than one CP2102 is plugged in: say which one is the board, for example --port {found[0]}") from None
        for name in found:
            if answer in (name.upper(), name.upper().removeprefix("COM")):
                return name


def find_board(a, hub):
    if a.emu:
        return Wire(hub, "emulated", Emulator)
    if a.practice:
        return Practice(hub)
    name = a.port
    try:
        found = cp2102()
    except ImportError:
        if name:
            raise Trouble(PYSERIAL) from None
        print("The page plays the board. " + PYSERIAL)
        return Practice(hub)
    if not name and not found:
        print("No CP2102 is plugged in, so the page plays the board.")
        return Practice(hub)
    if not name:
        name = found[0] if len(found) == 1 else which(found)
        print(f"Found the CP2102 on {name}.")
    return Wire(hub, "real", real(name))


def opened(a):
    """The hub with its board, and the local site."""
    hub = Hub(a.http)
    try:
        server = site(hub, a.http)
    except OSError:
        sys.exit(f"Keyway is already running, or another program uses port {a.http}. Try http://localhost:{a.http}, or add --http {a.http + 1}")
    try:
        hub.board = find_board(a, hub)
    except Trouble as e:
        hub.window.join()  # the order about a too high voltage comes before the reason
        sys.exit(str(e))
    return hub, server


def start(a):
    hub, server = opened(a)
    what = {"practice": "practice board, inside the page", "real": f"real board on {hub.board.name}", "emulated": "real firmware on an emulated ARM chip"}
    print(f"Keyway is running: {what[hub.board.kind]}\nOpen   http://localhost:{a.http}\nStop   Ctrl+C\n\nNow try this in a second window:  python keyway.py break", flush=True)
    if not a.quiet:
        import webbrowser
        webbrowser.open(f"http://localhost:{a.http}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        hub.board.close()


# ------------------------------------------------------------- the commands
def post(a, line):
    link = http.client.HTTPConnection("127.0.0.1", a.http, timeout=10)  # not urllib: that one can go through a proxy
    try:
        link.request("POST", "/api/cmd", line.encode())
        return json.loads(link.getresponse().read())
    finally:
        link.close()


def ask(a, line):
    try:
        answer = post(a, line)
    except (OSError, http.client.HTTPException, ValueError):
        sys.exit("Keyway isn't running. Start it first in another window:  python keyway.py start")
    if not isinstance(answer, dict) or "r" not in answer:
        sys.exit(f"Another program answers on port {a.http}: start Keyway with another one, for example --http {a.http + 1}")
    if answer["r"] == "err":
        sys.exit(answer["m"] if "lost" in answer else "The board says: " + answer["m"])
    return answer


def blocks(mask):
    return [n for i, n in enumerate(NAMES) if mask >> i & 1]


def show_check(a):
    r = ask(a, "check")
    for i, n in enumerate(NAMES):
        fits = r["ok"] >> i & 1
        print(f"  {n:<11} key {r['calc'][i]}  lock {r['kept'][i]}  {'fits' if fits else 'DOES NOT FIT'}")
    return r["ok"]


def do_break(a):
    dice = random.Random(a.seed)
    low, high = BLOCKS[a.block]
    count = max(1, min(a.count, high - low + 1))
    print(f"Breaking {count} random byte{'s' if count > 1 else ''} in {a.block}:")
    for at in sorted(dice.sample(range(low, high + 1), count)):
        value = dice.randrange(256)
        r = ask(a, f"poke {at} {value:02X}")
        if r["was"] == r["now"]:
            was = r["was"]
            r = ask(a, f"poke {at} {value ^ 0x5A:02X}")
            r["was"] = was
        print(f"  byte {at}:  {r['was']} -> {r['now']}")
        if a.slow:
            time.sleep(0.35)
    show_check(a)


def do_heal(a):
    r = ask(a, "heal")
    if not r["broken"]:
        print("Nothing to repair: every key fits.")
    else:
        print("Broken:   " + ", ".join(blocks(r["broken"])))
        print("Repaired: " + (", ".join(blocks(r["healed"])) or "nothing"))
        if r["names"]:
            print("The profile names were lost with the header, so they are new.")
        if r["left"]:
            print("No healthy twin left for: " + ", ".join(blocks(r["left"])) + "\nTry this:  python keyway.py box")
    show_check(a)


def plain(text):
    """The board and the format take ASCII only."""
    return "".join(c for c in text.translate(str.maketrans("şŞğĞıİçÇöÖüÜ\t", "sSgGiIcCoOuU ")) if " " <= c <= "~")


def put_file(a, text, command):
    """Send an Open Fast Profile file line by line, then write it. All in one piece, so that no other file can get into it."""
    lines, number = ["src"], [0]
    for i, line in enumerate(text.splitlines(), 1):
        line = plain(line).strip()
        if line and not line.startswith("#"):
            lines.append("src " + line)
            number.append(i)
    r = ask(a, "\n".join([*lines, command])[:90_000])  # far more than the board takes, and it says so
    if r["err"]:
        where = f"line {number[r['line']]}: " if r["line"] else ""
        sys.exit(f"Refused, nothing was changed. {where}{WHY.get(r['err'], r['err'])}")
    count = [r["from"].count(str(i)) for i in range(7)]
    print(f"Written in both formats. Of 320 bytes, {count[1]} come from the file, {count[2]} from the open half of the card,\n"
          f"{count[3] + count[4] + count[0]} from published rules, {count[6]} are checksums, and {count[5]} have no public explanation.")


def do_write(a):
    try:
        text = pathlib.Path(a.path).read_text("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        sys.exit(f"I can't read {a.path}: {e}")
    put_file(a, text, "write")
    show_check(a)


def do_file(a):
    text = ask(a, "file")["text"]
    if not text:
        sys.exit("This card has no fast profile, or a block is damaged. Try:  python keyway.py heal")
    if a.save:
        try:
            pathlib.Path(a.save).write_text(text, "utf-8")
        except OSError as e:
            sys.exit(f"I can't save {a.save}: {e.strerror}")
        print(f"Saved as {a.save}")
    else:
        print(text, end="")


def do_box(a):
    if dict(ask(a, "map")["slots"]).get(8) != "UD5-6000":
        sys.exit("I only have the text file of the TEAMGROUP 6000. Put it on the stick first:  python keyway.py plug 1")
    print("Rebuilding XMP and EXPO from the numbers in the text file of the TEAMGROUP 6000.")
    put_file(a, BOX.read_text("utf-8"), "write")
    show_check(a)


def do_make(a):
    name = plain(a.name).replace('"', "").replace("\\", "").strip()[:16]
    if not name:
        sys.exit("Please give a name with letters or numbers.")
    keys = zip(("cl", "trcd", "trp", "tras", "vdd_mv"), SPEEDS[a.speed])
    put_file(a, "\n".join(['ofp = "0.1"', "[[profile]]", f'name = "{name}"', f"speed = {a.speed}", *(f"{k} = {v}" for k, v in keys)]), "make")
    print(f"New card: {name}, DDR5-{a.speed}")
    show_check(a)


# ------------------------------------------------------------ the rehearsal
class Wrong(Exception):
    """The show went on, but this answer was wrong."""


class Damaged(Wrong):
    """There was no good answer at all. Nobody can cause that by changing the card."""


class Interrupted(Exception):
    """The cable was pulled, or the board restarted: the hub counts these. Or the laptop slept."""


def show(ask):
    """The six acts once, with the commands of the page and the scripts. Every result is compared with what it must be."""
    card, dice = (HERE / "cards" / "teamgroup-6000.spd").read_bytes(), random.Random()

    def need(true, what):
        if not true:
            raise Wrong(what)

    def dump(place):
        got = bytes.fromhex(ask(f"dump {place}")["hex"])
        need(len(got) == 1024, f"dump: {len(got)} bytes came, and not 1024")
        return got

    def spoil(*blocks):
        """Flips one bit in each of 5 bytes. A CRC with an even polynomial, like this one, notices every odd number
        of flipped bits. With 5 random bytes, one try in 65,536 would keep its checksum and look like an error."""
        stick = dump(8)
        for low, high in blocks:
            for at in dice.sample(range(low, high + 1), 5):
                ask(f"poke {at} {stick[at] ^ 1 << dice.randrange(8):02X}")

    def file(text):
        ask("src")
        for line in text.splitlines():
            if line:
                ask("src " + line)

    # 1 connect
    ask("hello")
    ask("plug 1")
    need(dict(ask("map")["slots"]).get(8), "map: the stick is empty")
    for place in 0, 1, 2, 3, 4, 5, 6, 7, 9:
        dump(place)
    need(dump(8) == card, "dump: the stick isn't the public card")
    # 2 decode
    need("TG-6000-38-38-78" in ask("read")["text"], "read: the name of the profile is missing")
    # 3 break
    spoil(BLOCKS["expo"])
    need(ask("check")["ok"] == 7, "check: the broken EXPO block wasn't noticed")
    # 4 heal, then wreck both copies
    r = ask("heal")
    need((r["broken"], r["healed"], r["left"]) == (8, 8, 0), "heal: EXPO wasn't healed")
    need(ask("check")["ok"] == 15, "check: a key doesn't fit after healing")
    spoil(BLOCKS["xmp1"], BLOCKS["xmp2"], BLOCKS["expo"])
    need(ask("heal")["left"] == 14, "heal: without a healthy twin, nothing can be healed")
    # 5 one file
    file(BOX.read_text("utf-8"))
    need(ask("write")["err"] == 0, "write: the file was refused")
    need(dump(8)[640:960] == card[640:960], "write: not all 320 bytes are the factory's")
    need(ask("file")["text"].startswith('ofp = "0.1"'), "file: the card didn't turn into a file")
    # 6 make
    file(BOX.read_text("utf-8").replace("TG-6000-38-38-78", "REHEARSAL"))
    need(ask("make")["err"] == 0, "make: the file was refused")
    need(ask("check")["ok"] == 15, "check: a key of the new card doesn't fit")
    need(dump(7) == dump(8), "make: the stick and the new card differ")


def rehearse(a):
    """The show again and again, through the same site and hub as on stage."""
    hub, server = opened(a)
    if hub.board.kind == "practice":
        server.server_close()
        sys.exit("A rehearsal needs a board: plug it in, or use --emu.")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    place = "EMULATOR, not the board" if hub.board.kind == "emulated" else hub.board.name
    shows = errors = commands = disturbed = 0
    slowest, slow = 0.0, "-"
    last, lasted, slept, tick, end = time.monotonic(), 0.0, 0.0, 60, a.minutes * 60

    def clock():
        """The seconds of this rehearsal. A step that is longer than any command can take means that the laptop slept."""
        nonlocal last, lasted, slept
        step, last = time.monotonic() - last, time.monotonic()
        if step < 15:
            lasted += step
        else:
            slept += step
        return lasted

    def ask(line):
        nonlocal commands, slowest, slow
        start, before = clock(), slept
        try:
            answer = post(a, line)
        except (OSError, http.client.HTTPException, ValueError) as e:
            raise Damaged(f"{line.split(' ')[0]}: Keyway itself didn't answer ({type(e).__name__})") from None
        commands += 1
        took = clock() - start
        if answer.get("lost") or slept > before:
            raise Interrupted
        if answer["r"] == "err":
            raise Damaged(f"{line.split(' ')[0]}: {answer['m']}")
        if took > slowest:
            slowest, slow = took, line.split(" ")[0]
        return answer

    def status():
        return f"{shows} shows | {commands} commands | {errors + hub.supply.orders} errors | {hub.counts['reconnects']} reconnects | {hub.counts['restarts']} restarts"

    print(f"Rehearsal on {place} for {a.minutes:g} minutes. Stop earlier with Ctrl+C.\n", flush=True)
    try:
        while clock() < end:
            presses = hub.presses
            try:
                show(ask)
                shows += 1
            except Interrupted:
                pass
            except (Wrong, LookupError, TypeError, ValueError, AttributeError) as e:
                if type(e) is Wrong and hub.presses > presses:  # the button changed the card in the middle of the show
                    disturbed += 1
                    continue
                errors += 1
                if errors <= 20:
                    hub.say(f"{datetime.datetime.now():%H:%M:%S}  Error {errors}: {e if isinstance(e, Wrong) else 'an answer without the right fields'}")
                time.sleep(0.2)
            while hub.board.why and clock() < end:
                time.sleep(0.1)
            if lasted >= tick:
                tick += 60
                hub.say(f"{datetime.datetime.now():%H:%M:%S}  {status()}")
    except KeyboardInterrupt:
        hub.say("\nStopped early.")
    clock()  # before the next line, because a click into the window can hold it for as long as it likes
    hub.window.join()  # everything is printed before the last lines
    if hub.board.why:
        errors += 1
        print(f"The board isn't back. {hub.board.why}")
    if hub.supply.orders and hub.supply.high is not None:  # each alarm is an error. The first time was perhaps long ago
        print(hub.supply.order())
    if hub.counts["reconnects"]:
        print("If nobody pulled the cable, look for a loose one.")
    if hub.counts["restarts"] and hub.board.kind == "real":
        print("If nobody pressed reset or pulled the board's own cable, look at its supply.")
    hub.board.close()
    server.shutdown()
    server.server_close()
    print(f"\nCopy this line:\n\nKeyway rehearsal | {datetime.datetime.now():%Y-%m-%d %H:%M} | {place} | {lasted / 60:.1f} minutes | "
          f"{status()} | slowest answer {slowest * 1000:.0f} ms ({slow})" + (f" | {disturbed} shows disturbed by the blue button" if hub.presses else "")
          + (f" | the computer slept for {slept / 60:.0f} minutes, not counted" if slept else ""))
    return 1 if errors or hub.supply.orders or not shows else 0


def page_port(text):
    if not text.isdecimal() or not 1024 <= int(text) <= 65535:
        raise argparse.ArgumentTypeError("a number from 1024 to 65535, please")
    return int(text)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--http", type=page_port, default=8765, help="port of the local page (8765)")
    s = p.add_subparsers(dest="what", required=True, metavar="command")
    x = s.add_parser("start", help="start the console")
    x.add_argument("--quiet", action="store_true", help="don't open the browser")
    x.set_defaults(go=start)
    y = s.add_parser("rehearse", help="the whole show again and again, counting errors")
    y.add_argument("--minutes", type=float, default=30, help="how long (30)")
    y.set_defaults(go=rehearse, practice=False)
    for x in x, y:
        where = x.add_mutually_exclusive_group()
        where.add_argument("--port", help="serial port of the real board, such as COM5; without it, Keyway looks for the CP2102")
        where.add_argument("--emu", action="store_true", help="run the firmware on an emulated ARM chip")
        if x is not y:
            where.add_argument("--practice", action="store_true", help="the page plays the board, even if one is plugged in")
    x = s.add_parser("break", help="break random bytes")
    x.add_argument("--block", choices=BLOCKS, default="expo")
    x.add_argument("--count", type=int, default=5)
    x.add_argument("--seed", type=int, help="same number, same bytes")
    x.add_argument("--slow", action="store_true", help="one byte at a time, for an audience")
    x.set_defaults(go=do_break)
    s.add_parser("check", help="do the four keys fit?").set_defaults(go=show_check)
    s.add_parser("heal", help="repair from the healthy twin").set_defaults(go=do_heal)
    s.add_parser("box", help="rebuild from the numbers in the text file").set_defaults(go=do_box)
    x = s.add_parser("write", help="write an Open Fast Profile file into both formats")
    x.add_argument("path", help="a file such as my.ofp.toml")
    x.set_defaults(go=do_write)
    x = s.add_parser("file", help="read the stick as an Open Fast Profile file")
    x.add_argument("--save", metavar="PATH", help="save it instead of showing it")
    x.set_defaults(go=do_file)
    x = s.add_parser("make", help="make a new card")
    x.add_argument("name")
    x.add_argument("--speed", type=int, choices=SPEEDS, default=6000)
    x.set_defaults(go=do_make)
    x = s.add_parser("plug", help="put a library card, 1 to 6, on the stick")
    x.add_argument("card", type=int, choices=range(1, 7))
    x.set_defaults(go=lambda a: (ask(a, f"plug {a.card}"), show_check(a)))
    for x in s.choices.values():
        x.add_argument("--http", type=page_port, default=argparse.SUPPRESS, help=argparse.SUPPRESS)  # also after the command
    a = p.parse_args()
    sys.stdout.reconfigure(errors="replace")  # an old code page can't stop the show
    result = a.go(a)
    return result if a.what == "rehearse" else 0


if __name__ == "__main__":
    sys.exit(main())
