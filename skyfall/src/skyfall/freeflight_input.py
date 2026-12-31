"""Windows radio discovery, calibration and optional keyboard input for the local simulator."""
from __future__ import annotations

import time

from . import joystick
from .freeflight import Calibration, Sticks, check_bindings, checked_axes, normalize


def identity(caps):
    # WinMM identifies a driver slot, not a transmitter serial number.
    return tuple(caps[k] for k in ("device_id", "manufacturer", "product", "name",
                                   "registry_key", "driver")) + (tuple(caps["axes"]),)


class Radio:
    def __init__(self):
        self.caps = self.reader = self.raw = self.bindings = self.guide = None
        self.error = ""
        self.next_check = 0.

    def disconnect(self, reason):
        self.reader = self.raw = self.guide = None
        self.error = reason

    def connect(self, caps):
        self.disconnect("")
        if not self.caps or identity(self.caps) != identity(caps):
            self.bindings = None
        self.caps = caps
        if len(caps["axes"]) < 4:
            self.error = "Four independent axes required. Check the EdgeTX USB settings."
            return
        self.reader = joystick.WinMM(caps["device_id"])
        self.next_check = 0.
        self.sample()

    def sample(self):
        if self.reader is None:
            return None
        try:
            now = time.monotonic()
            if now >= self.next_check:
                if identity(self.reader.capabilities()) != identity(self.caps):
                    raise ValueError("Device changed. Scan and verify the radio.")
                self.next_check = now + .5
            begin = time.perf_counter_ns()
            self.raw = checked_axes(self.reader.read(), self.caps["axes"])
            self.read_ns = (begin, time.perf_counter_ns())
            if self.bindings and not self.guide:
                return normalize(self.raw, self.bindings)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.disconnect(f"Radio lost. Reconnect and scan. {exc}")
        return None

    def begin(self):
        self.guide = Calibration(self.caps["axes"])

    def capture(self):
        self.sample()
        if not self.guide or self.raw is None:
            raise ValueError(self.error or "Connect the radio and restart calibration.")
        result = self.guide.capture(self.raw)
        if result:
            check_bindings(self.caps["device_id"], self.caps["axes"], result)
            self.bindings, self.guide = result, None

    def load(self, path):
        device, bindings = joystick.load_calibration(path)
        if device != self.caps["device_id"]:
            raise ValueError("Calibration uses a different joystick slot. Calibrate this device.")
        check_bindings(device, self.caps["axes"], bindings)
        self.bindings = bindings

    def save(self, path):
        joystick.save_calibration(path, self.caps["device_id"], self.bindings)


class Keyboard:
    """Return to center on release. Power holds the last selected setting."""
    def __init__(self):
        self.keys = set()
        self.reset(0.)

    def reset(self, throttle):
        self.keys.clear()
        self.throttle = throttle
        self.last = time.monotonic()
        self.axes = [0., 0., 0.]

    def sample(self):
        now = time.monotonic()
        dt, self.last = min(.05, now-self.last), now
        def direction(positive, negative):
            return int(positive in self.keys) - int(negative in self.keys)
        self.throttle = min(1., max(0., self.throttle + dt*.35*direction("w", "s")))
        for i, target in enumerate((direction("right", "left"), direction("up", "down"),
                                    direction("d", "a"))):
            delta = target - self.axes[i]
            limit = dt * (2. if target else 5.)
            self.axes[i] += min(limit, max(-limit, delta))
        return Sticks(*self.axes, self.throttle)
