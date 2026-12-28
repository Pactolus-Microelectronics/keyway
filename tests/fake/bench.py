"""keyway.py with the fake serial port, for tests/test_page.js. Each line on stdin does something to the board:

  real 5,8,11,12      from now on the board lists these weeks as real
  mv 2600 1800        from now on the board measures 2,600 mV, and somebody has typed 1,800. It remembers the highest one until it starts again
  old                 the board has an older firmware, which doesn't say the highest voltage
  mute                the board has a firmware that says it only when we ask, and doesn't warn by itself
  gone COMMAND        the F-RAM stops answering when this command comes
  plan TEXT|FAULT     right after TEXT in an answer comes the fault, see Board.heard in serial/__init__.py. \n is a line end
  pull, plug          the cable of the CP2102 goes out, or in again
  press COMMAND       somebody presses the blue button, and the board runs this command
  alone COMMAND       the same while the cable is out, so nobody hears it
  after THIS|COMMAND  the same, once, right after the answer to THIS: nothing can come between them
  dark                the board's own USB cable goes out, so it has no power. The CP2102 has a cable of its own, and the port stays
  restart             the board starts again, and its memory is new. That is also USB in again after "dark"
  hang up             the stream to each page ends, and the page opens a new one 0.3 s later
  every 0.3           Keyway asks for the voltage every 0.3 s, and not every 4 s
  commands            prints all commands that the board has heard, in one line
  slow 15             from now on the board needs 15 ms more for each command, as a slow computer or a real cable
"""
import json
import os
import pathlib
import sys
import tempfile
import threading
import time

HERE = pathlib.Path(__file__).resolve().parent
os.environ["KW_FAKE"] = os.environ.get("KW_PORTS", "COM5=cp2102").replace("none", "")  # none: no adapter is there
sys.path[:0] = [str(HERE), str(HERE.parent.parent)]
import keyway  # noqa: E402
import serial  # noqa: E402

assert pathlib.Path(serial.__file__).parent == HERE / "serial", "this must never open a real port"
keyway.Supply.FILE = pathlib.Path(os.environ.get("KW_ALARM") or tempfile.mkdtemp() + "/alarm.json")  # never the real one: a test must not end a real alarm
hubs, hub_begin = [], keyway.Hub.__init__
begin, state = serial.Board.__init__, {"real": b"", "gone at": None, "after": None, "slow": 0, "mv": 0, "typed": 0, "max": 0, "old": False, "mute": False}


def pressed(run, command):
    return b"~press " + command + b"\n" + b"".join(x + b"\n" for x in run(command).split(b"\n") if x and not x.startswith(b"~irq"))


def disguised(board):
    begin(board)
    plain, one = board.run, threading.Lock()

    def run(line):  # hands() and the reader of the port use the board at the same time
        with one:
            return plain(line)

    def answer(line):
        if state["gone at"] and line.startswith(state["gone at"]):  # the F-RAM stops answering just now
            state["real"], state["gone at"] = b"5,8,11,12", None
        time.sleep(state["slow"] / 1000)
        out = run(line)
        if line == b"\x01":
            state["max"] = state["mv"]
        if line == b"hello":
            out = serial.hello(out, real=[int(w) for w in state["real"].split(b",") if w], mv=state["mv"], typed=state["typed"], max=None if state["old"] else state["max"])
        if state["after"] and line == state["after"][0]:
            command, state["after"] = state["after"][1], None
            out += pressed(run, command)
        return out
    board.run = answer
    board.warns(lambda: 0 if state["old"] or state["mute"] or not state["typed"] else state["max"])


def port():
    while "COM5" not in serial.world.open:  # Keyway is opening it again just now
        time.sleep(0.01)
    return serial.world.open["COM5"]


def noted(hub, *rest):
    hubs.append(hub)
    hub_begin(hub, *rest)


def hands():
    world = serial.world
    for text in sys.stdin:
        word, _, rest = text.strip().partition(" ")
        rest = rest.encode()
        if word == "real":
            state["real"] = rest
        elif word == "mv":
            state["mv"], state["typed"] = map(int, rest.split())
            state["max"] = max(state["max"], state["mv"])
        elif word in ("old", "mute"):
            state[word] = True
        elif word == "gone":
            state["gone at"] = rest
        elif word == "hang":
            hubs[0].tell(None)
        elif word == "every":
            keyway.Hub.EVERY, keyway.Hub.QUIET = float(rest), 0.1
        elif word == "commands":
            print("commands", json.dumps(world.board.commands), flush=True)
        elif word == "slow":
            state["slow"] = int(rest)
        elif word == "after":
            state["after"] = rest.split(b"|")
        elif word == "plan":
            before, fault = rest.replace(b"\\n", b"\n").split(b"|")
            world.board.plan.append((before, fault.decode() if fault.isalpha() else fault))
        elif word == "pull":
            world.pull("COM5")
        elif word == "plug":
            world.ports["COM5"] = "cp2102"
        elif word in ("press", "alone"):
            answer = pressed(world.board.run, rest)
            if word == "press":
                port().push(answer)
        elif word == "dark":
            world.board.asleep, world.board.half = True, b""
        elif word == "restart":
            world.board.asleep = False
            port().push(world.board.run(b"\x01"))


serial.Board.__init__, keyway.Hub.__init__ = disguised, noted
threading.Thread(target=hands, daemon=True).start()
sys.exit(keyway.main())
