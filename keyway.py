#!/usr/bin/env python3
"""Keyway: start the console, and break, heal or make RAM cards from a terminal.

First window (keep it open):
  python keyway.py start                 practice board inside the page
  python keyway.py start --port COM5     your real board (needs: pip install pyserial)
  python keyway.py start --emu           the real firmware on an emulated ARM chip (needs QEMU)

Second window:
  python keyway.py break                 break 5 random bytes in the EXPO block
  python keyway.py break --block any --count 12 --slow
  python keyway.py check                 do the four keys still fit?
  python keyway.py heal                  repair every block that has a healthy twin
  python keyway.py box                   rebuild XMP and EXPO from the numbers on the box
  python keyway.py file --save my.ofp.toml       read the stick as an Open Fast Profile file
  python keyway.py write my.ofp.toml     write that file into both formats
  python keyway.py make "HOCAM" --speed 6000
  python keyway.py plug 3                put another card of the library on the stick

Only one program can use a serial port, so "start" owns the board and passes
everything on: to the page, and back to the commands of the second window.
"""
import argparse
import json
import pathlib
import queue
import random
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
BLOCKS = {"header": (640, 701), "xmp1": (704, 765), "xmp2": (768, 829), "expo": (832, 957), "any": (640, 959)}
NAMES = ["XMP header", "Profile 1", "Profile 2", "EXPO"]
# speed: CL, tRCD, tRP, tRAS, millivolts, taken from real cards
SPEEDS = {5600: (40, 40, 40, 84, 1200), 6000: (38, 38, 38, 78, 1250), 8000: (38, 48, 48, 84, 1450)}
BOX = HERE / "cards" / "teamgroup-6000.ofp.toml"
WHY = {1: "the public half of this card is damaged", 2: 'the file must start with ofp = "0.1"', 3: "OFP doesn't know this form",
       4: "OFP doesn't know this word here", 5: "this is in the file twice", 6: "this value isn't allowed", 7: "something is missing here",
       8: "a file needs one or two profiles, and one in each format"}


# ---------------------------------------------------------------- the board
class Practice:
    """No board connected: the page itself plays the board."""

    kind = "practice"

    def __init__(self, hub):
        self.hub = hub

    def send(self, line):
        self.hub.tell({"do": line})


class Wire:
    """A real serial port, or the emulator's network socket."""

    def __init__(self, hub, kind, read, write):
        self.hub, self.kind, self.read, self.write = hub, kind, read, write
        threading.Thread(target=self.listen, daemon=True).start()

    def send(self, line):
        self.write(line.encode("ascii", "replace") + b"\n")

    def listen(self):
        rest = b""
        while True:
            try:
                data = self.read()
            except OSError:
                data = None
            if data is None or data == b"" and self.kind == "emulated":
                self.hub.tell({"lost": True})
                return
            *lines, rest = (rest + data).split(b"\n")
            for x in lines:
                self.hub.heard(x.decode("ascii", "replace").strip())


class Hub:
    """Passes lines between the board, the page and the commands."""

    def __init__(self):
        self.pages, self.answers, self.lock, self.board = [], queue.Queue(), threading.Lock(), None

    def tell(self, message):
        for q in list(self.pages):
            q.put(message)

    def heard(self, line):
        self.tell({"line": line})
        if line.startswith("{"):
            self.answers.put(line)

    def ask(self, line, source):
        with self.lock:
            while not self.answers.empty():
                self.answers.get()
            if self.board.kind == "practice" and not self.pages:
                return {"r": "err", "m": "open http://localhost first: without a board, the page plays the board"}
            self.tell({"cmd": line, "from": source})
            self.board.send(line)
            try:
                return json.loads(self.answers.get(timeout=6))
            except queue.Empty:
                return {"r": "err", "m": "the board didn't answer within 6 seconds"}
            except ValueError:
                return {"r": "err", "m": "the board sent a broken line"}


# ------------------------------------------------------------ the local site
def site(hub, port):
    kinds = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}

    class Page(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def local(self):
            """Refuse other websites: only this computer's own page may talk."""
            here = {f"localhost:{port}", f"127.0.0.1:{port}"}
            origin = self.headers.get("Origin")
            return self.headers.get("Host") in here and (origin is None or origin.split("//")[-1] in here)

        def give(self, code, body, kind="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self.local():
                return self.give(403, b"{}")
            path = self.path.split("?")[0]
            if path == "/api/info":
                return self.give(200, json.dumps({"kind": hub.board.kind}).encode())
            if path == "/api/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                q = queue.Queue()
                hub.pages.append(q)
                try:
                    while True:
                        try:
                            text = "data: " + json.dumps(q.get(timeout=10)) + "\n\n"
                        except queue.Empty:
                            text = ": still here\n\n"
                        self.wfile.write(text.encode())
                        self.wfile.flush()
                except OSError:
                    pass
                finally:
                    hub.pages.remove(q)
                    self.close_connection = True
                return None
            name = "index.html" if path == "/" else path[1:]
            file = HERE / "console" / name
            if "/" in name or file.suffix not in kinds or not file.is_file():
                return self.give(404, b"{}")
            return self.give(200, file.read_bytes(), kinds[file.suffix])

        def do_POST(self):
            body = self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 100_000)).decode("utf-8", "replace")
            if not self.local():
                return self.give(403, b"{}")
            if self.path == "/api/cmd":
                line = body.splitlines()[0].rstrip()[:470] if body.strip() else ""
                source = "page" if self.headers.get("Origin") else "script"
                return self.give(200, json.dumps(hub.ask(line, source)).encode())
            if self.path == "/api/answer" and hub.board.kind == "practice":
                hub.answers.put(body)
                return self.give(200, b"{}")
            return self.give(404, b"{}")

    return ThreadingHTTPServer(("127.0.0.1", port), Page)


def start(a):
    hub = Hub()
    emulator = None
    if a.port:
        try:
            import serial
        except ImportError:
            sys.exit("Please run this once: pip install pyserial")
        try:
            wire = serial.Serial(a.port, 115200, timeout=0.05)
        except serial.SerialException as e:
            sys.exit(f"I can't open {a.port}: {e}\nClose any other program that uses this port.")
        hub.board = Wire(hub, "real", lambda: wire.read(4096), wire.write)
    elif a.emu:
        program = shutil.which("qemu-system-arm")
        if not program:
            sys.exit("QEMU isn't installed. Use start without --emu, or get QEMU from qemu.org.")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            free = s.getsockname()[1]
        emulator = subprocess.Popen([program, "-M", "netduinoplus2", "-kernel", str(HERE / "firmware" / "keyway-emu.elf"), "-display", "none",
                                     "-monitor", "none", "-serial", "null", "-serial", f"tcp:127.0.0.1:{free},server=on,wait=on"], stderr=subprocess.DEVNULL)
        for _ in range(80):
            try:
                link = socket.create_connection(("127.0.0.1", free))
                break
            except OSError:
                time.sleep(0.25)
        else:
            emulator.kill()
            sys.exit("The emulator didn't start.")
        hub.board = Wire(hub, "emulated", lambda: link.recv(4096), link.sendall)
        time.sleep(0.4)
    else:
        hub.board = Practice(hub)
    try:
        server = site(hub, a.http)
    except OSError:
        if emulator:
            emulator.kill()
        sys.exit(f"Port {a.http} is busy. Is Keyway already running?")
    what = {"practice": "practice board, inside the page", "real": f"real board on {a.port}", "emulated": "real firmware on an emulated ARM chip"}
    print(f"Keyway is running: {what[hub.board.kind]}\nOpen   http://localhost:{a.http}\nStop   Ctrl+C\n\nNow try this in a second window:  python keyway.py break")
    if not a.quiet:
        import webbrowser
        webbrowser.open(f"http://localhost:{a.http}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        if emulator:
            emulator.kill()


# ------------------------------------------------------------- the commands
def ask(a, line):
    r = urllib.request.Request(f"http://127.0.0.1:{a.http}/api/cmd", line.encode())
    try:
        with urllib.request.urlopen(r, timeout=10) as f:
            answer = json.load(f)
    except (urllib.error.URLError, OSError):
        sys.exit("Keyway isn't running. Start it first in another window:  python keyway.py start")
    if answer.get("r") == "err":
        sys.exit("The board says: " + answer["m"])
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
    """Send an Open Fast Profile file line by line, then write it."""
    ask(a, "src")
    number = [0]
    for i, line in enumerate(text.splitlines(), 1):
        line = plain(line).strip()
        if line and not line.startswith("#"):
            ask(a, "src " + line)
            number.append(i)
    r = ask(a, command)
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
        pathlib.Path(a.save).write_text(text, "utf-8")
        print(f"Saved as {a.save}")
    else:
        print(text, end="")


def do_box(a):
    if dict(ask(a, "map")["slots"]).get(8) != "UD5-6000":
        sys.exit("I only know the box numbers of the TEAMGROUP 6000. Put it on the stick first:  python keyway.py plug 1")
    print("Rebuilding XMP and EXPO from the numbers on a TEAMGROUP 6000 box.")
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


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--http", type=int, default=8765, help="port of the local page (8765)")
    s = p.add_subparsers(dest="what", required=True, metavar="command")
    x = s.add_parser("start", help="start the console")
    x.add_argument("--port", help="serial port of the real board, such as COM5")
    x.add_argument("--emu", action="store_true", help="run the firmware on an emulated ARM chip")
    x.add_argument("--quiet", action="store_true", help="don't open the browser")
    x.set_defaults(go=start)
    x = s.add_parser("break", help="break random bytes")
    x.add_argument("--block", choices=BLOCKS, default="expo")
    x.add_argument("--count", type=int, default=5)
    x.add_argument("--seed", type=int, help="same number, same bytes")
    x.add_argument("--slow", action="store_true", help="one byte at a time, for an audience")
    x.set_defaults(go=do_break)
    s.add_parser("check", help="do the four keys fit?").set_defaults(go=show_check)
    s.add_parser("heal", help="repair from the healthy twin").set_defaults(go=do_heal)
    s.add_parser("box", help="rebuild from the numbers on the box").set_defaults(go=do_box)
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
    a = p.parse_args()
    a.go(a)


if __name__ == "__main__":
    main()
