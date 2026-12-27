"""keyway.py with the fake serial port, for tests/test_page.js. Each line on stdin does something to the board:

  real 5,8,11,12      from now on the board lists these weeks as real
  gone COMMAND        the F-RAM stops answering when this command comes
  plan TEXT|FAULT     right after TEXT in an answer comes the fault, see Board.heard in serial/__init__.py
  pull, plug          the cable of the CP2102 goes out, or in again
  press COMMAND       somebody presses the blue button, and the board runs this command
  alone COMMAND       the same while the cable is out, so nobody hears it
  after THIS|COMMAND  the same, once, right after the answer to THIS: nothing can come between them
  restart             the board starts again, and its memory is new
"""
import os
import pathlib
import sys
import threading
import time

HERE = pathlib.Path(__file__).resolve().parent
os.environ["KW_FAKE"] = "COM5=cp2102"
sys.path[:0] = [str(HERE), str(HERE.parent.parent)]
import keyway  # noqa: E402
import serial  # noqa: E402

assert pathlib.Path(serial.__file__).parent == HERE / "serial", "this must never open a real port"
begin, state = serial.Board.__init__, {"real": b"", "gone at": None, "after": None}


def pressed(run, command):
    return b"~press " + command + b"\n" + b"".join(x + b"\n" for x in run(command).split(b"\n") if x and not x.startswith(b"~irq"))


def disguised(board):
    begin(board)
    run = board.run

    def answer(line):
        if state["gone at"] and line.startswith(state["gone at"]):  # the F-RAM stops answering just now
            state["real"], state["gone at"] = b"5,8,11,12", None
        out = run(line).replace(b'"real":[]', b'"real":[%s]' % state["real"])
        if state["after"] and line == state["after"][0]:
            command, state["after"] = state["after"][1], None
            out += pressed(run, command)
        return out
    board.run = answer


def port():
    while "COM5" not in serial.world.open:  # Keyway is opening it again just now
        time.sleep(0.01)
    return serial.world.open["COM5"]


def hands():
    world = serial.world
    for text in sys.stdin:
        word, _, rest = text.strip().partition(" ")
        rest = rest.encode()
        if word == "real":
            state["real"] = rest
        elif word == "gone":
            state["gone at"] = rest
        elif word == "after":
            state["after"] = rest.split(b"|")
        elif word == "plan":
            before, fault = rest.split(b"|")
            world.board.plan.append((before, fault.decode()))
        elif word == "pull":
            world.pull("COM5")
        elif word == "plug":
            world.ports["COM5"] = "cp2102"
        elif word in ("press", "alone"):
            answer = pressed(world.board.run, rest)
            if word == "press":
                port().push(answer)
        elif word == "restart":
            port().push(world.board.run(b"\x01"))


serial.Board.__init__ = disguised
threading.Thread(target=hands, daemon=True).start()
sys.exit(keyway.main())
