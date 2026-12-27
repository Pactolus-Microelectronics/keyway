"""The list of the fake ports, as pyserial gives it on Windows."""
import types

import serial


def comports():
    usb = lambda kind: (None, None) if kind == "bluetooth" else (0x10C4, 0xEA60)
    return [types.SimpleNamespace(device=name, vid=usb(kind)[0], pid=usb(kind)[1]) for name, kind in serial.world.ports.items()]
