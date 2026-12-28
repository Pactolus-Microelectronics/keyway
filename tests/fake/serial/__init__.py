"""A fake pyserial. The tests put this folder first on Python's path, so no test can open a real port.

It behaves like pyserial 3.5 on Windows where that matters: a port opens only once, a read waits until all
the bytes are there or the time is over, and a pulled cable raises SerialException. The practice board
(console/sim.js) answers. The variable KW_FAKE describes the ports for a test in another process, for
example "COM3=bluetooth COM5=cp2102 COM7=busy"; "missing" stands for a computer without pyserial.
"""
import json
import os
import pathlib
import subprocess
import threading
import time

if os.environ.get("KW_FAKE") == "missing":
    raise ImportError("No module named 'serial'")


class SerialException(IOError):
    pass


def hello(out, **fields):
    """Changes these fields in the answer to hello. max=None is a board with an older firmware, which has no such field.
    A change that finds nothing would test nothing, so that is an error."""
    lines = out.split(b"\n")
    at = next(i for i, line in enumerate(lines) if line.startswith(b'{"r":"hello"'))
    old, new = json.loads(lines[at]), {}
    fields.setdefault("max", old.get("max"))
    assert not {*fields} - {*old, "max"}, f"hello has no {fields}"
    for name in old:
        if name != "max":
            new[name] = fields.get(name, old[name])
        if name == "mv" and fields["max"] is not None:
            new["max"] = fields["max"]  # right after mv, as the firmware sends it
    lines[at] = json.dumps(new, separators=(",", ":")).encode()
    return b"\n".join(lines)


class Board:
    """The board at the other end. Like the real one, it keeps a half line until the line end comes."""

    def __init__(self):
        self.node = subprocess.Popen(["node", str(pathlib.Path(__file__).parents[1] / "board.js")], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.half, self.asleep, self.commands, self.plan = b"", False, [], []
        self.disguise = {b'"cpu":"00000000"': b'"cpu":"410FC241"'}  # changes the answers, every time

    def others(self):
        """How many commands came that aren't hello? Keyway asks for the voltage by itself, every few seconds."""
        return sum(c != "hello" for c in self.commands)

    def run(self, line):
        self.node.stdin.write(line + b"\n")
        self.node.stdin.flush()
        out = b""
        while not out.endswith(b"\n\n") and out != b"\n":
            out += self.node.stdout.readline()
        out = out[:-1]
        for old, new in self.disguise.items():
            out = out.replace(old, new)
        return out

    def heard(self, data):
        """Returns what the board answers, and the fault that strikes in the middle of it.
        A plan is (text, fault): right after this text in an answer, the fault happens, once."""
        *lines, self.half = (self.half + data).split(b"\n")
        out = b""
        for line in lines:
            if self.asleep:
                continue
            self.commands.append(line.decode("ascii", "replace"))
            answer = self.run(line)
            if self.plan and self.plan[0][0] in answer:
                text, fault = self.plan.pop(0)
                cut = answer.index(text) + len(text)
                if fault == "pull":
                    return out + answer[:cut], "pull"
                if fault == "restart":
                    self.half = b""
                    return out + answer[:cut] + self.run(b"\x01"), None
                if fault == "sleep":
                    self.asleep = True
                    return out + answer[:cut], None
                answer = answer[:cut] + fault + answer[cut:]
            out += answer
        return out, None

    def warns(self, highest):
        """From now on the board warns by itself, as firmware/main.c does: ~high and the highest voltage since its start, as soon as
        this is above 1,890 mV, and then each second until the board starts again. highest() returns that voltage."""
        def run():
            last = 0
            while self.node.poll() is None:
                time.sleep(0.01)
                for port in list(world.open.values()):
                    with port.news:  # between two answers, and before the boot line that follows when the board forgets it
                        # the board of the last test must not speak on the port of this one: its node ended before that port was opened
                        if self.node.poll() is None and highest() > 1890 and not self.asleep and time.monotonic() - last >= 1:
                            last = time.monotonic()
                            port.push(b"~high %d\n" % highest())
        threading.Thread(target=run, daemon=True).start()


# Somebody presses the blue button on a broken card: README.md, "The text protocol"
PRESS = (b'~press heal\n~fram r 002000 1024\n{"r":"heal","broken":4,"healed":0,"left":4,"names":0,"repairs":7}\n'
         b'~press check\n~crc 0 1111 1111\n{"r":"check","ok":11,"calc":["1111","2222","3333","4444"],"kept":["1111","2222","0000","4444"]}\n')


class World:
    """The ports of the computer: a name, and cp2102, bluetooth, busy, silent, rubbish, stranger or the number of a Windows error."""

    def __init__(self, text=""):
        if getattr(self, "board", None):
            self.board.node.kill()
            self.board.node.wait()
        self.ports = dict(x.split("=") for x in text.split())
        self.board, self.open, self.opened = None, {}, []
        if getattr(self, "free", None):
            self.free.set()
        self.stuck, self.free = set(), threading.Event()  # "read", "write" and "close" in stuck never come back, until free is set
        self.held_back = 0  # how often a read kept bytes that were there already until its time was over

    def pull(self, name):
        self.ports.pop(name, None)
        if name in self.open:
            self.open[name].gone = True


world = World(os.environ.get("KW_FAKE", ""))


class Serial:
    def __init__(self, name, baudrate=9600, timeout=None, write_timeout=None):
        world.opened.append(name)
        kind = world.ports.get(name)
        if not kind:
            raise SerialException(f"could not open port '{name}': FileNotFoundError(2, 'The system cannot find the file specified.', None, 2)")
        if kind.isdecimal():  # Python makes a PermissionError of 5, "in use", and also of 19 to 36, "not ready"
            raise SerialException(f"could not open port '{name}': PermissionError(13, 'Windows says so.', None, {kind})")
        if kind == "busy" or name in world.open:
            raise SerialException(f"could not open port '{name}': PermissionError(13, 'Access is denied.', None, 5)")
        self.name, self.kind, self.timeout, self.gone, self.waiting = name, kind, timeout, False, b""
        self.cut, self.news, self.closed = False, threading.Condition(), False
        world.open[name] = self
        if kind == "cp2102" and not world.board:
            world.board = Board()

    def hang(self, call):
        """What a driver can do that has lost its device."""
        if call in world.stuck:
            world.free.wait(60)

    def check(self):
        if self.closed:
            raise SerialException("Attempting to use a port that is not open")
        if self.gone:
            raise SerialException("ClearCommError failed (PermissionError(13, 'The device does not recognize the command.', None, 22))")

    @property
    def in_waiting(self):
        if not self.waiting and self.cut:
            world.pull(self.name)
        self.check()
        return min(len(self.waiting), 4096)  # the size of the buffer in Windows

    def read(self, size=1):
        self.hang("read")
        end = time.monotonic() + (self.timeout or 0)
        with self.news:
            while len(self.waiting) < size and time.monotonic() < end:
                self.check()
                self.news.wait(0.02)
            self.check()
            world.held_back += 0 < len(self.waiting) < size
            data, self.waiting = self.waiting[:size], self.waiting[size:]
        return data

    def write(self, data):
        self.hang("write")
        self.check()
        out, fault = b"", None
        if self.kind == "cp2102":
            out, fault = world.board.heard(data)
        elif self.kind == "rubbish":
            out = bytes((b * 7 + 131) % 256 | 128 for b in data) * 5
        elif self.kind == "stranger":
            out = b"ERROR\r\n"
        with self.news:
            self.waiting += out
            self.cut = self.cut or fault == "pull"
            self.news.notify()
        return len(data)

    def push(self, data):
        """The board sends this by itself."""
        with self.news:
            self.waiting += data
            self.news.notify()

    def close(self):
        self.hang("close")
        self.closed = True
        if world.open.get(self.name) is self:
            del world.open[self.name]
