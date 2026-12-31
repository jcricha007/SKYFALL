"""Pilot input for local, airborne JSBSim flights. No radio or autopilot outputs."""
from __future__ import annotations

from dataclasses import dataclass
import math
import threading
import time

from .joystick import AXES, CONTROLS, Axis, calibration_document

USB = "USB radio"
KEYBOARD = "Keyboard"
RATES = {"Gentle": .25, "Normal": .55, "Full": 1.}
MAX_AGE = .35


@dataclass(frozen=True)
class Sticks:
    """Right bank, nose up, nose right, absolute power."""
    roll: float
    pitch: float
    yaw: float
    throttle: float

    def __post_init__(self):
        for name in CONTROLS:
            value = getattr(self, name)
            low = 0. if name == "throttle" else -1.
            if type(value) not in (float, int) or not math.isfinite(value) or not low <= value <= 1.:
                raise ValueError(f"Invalid {name} input.")

    def pickup(self, target):
        if max(abs(self.roll), abs(self.pitch), abs(self.yaw)) > .07:
            return "Center roll, pitch and yaw."
        if abs(self.throttle - target) > .05:
            return f"Move throttle to {target:.0%} (within 5 percentage points)."
        return ""

    def commands(self, trim, rate):
        # Keep full throttle travel. Reduce sensitivity near centered sticks.
        def curve(x):
            return rate * (.65*x + .35*x*x*x)
        return (curve(self.roll), max(-1., min(1., trim + curve(self.pitch))),
                curve(self.yaw), self.throttle)


def checked_axes(values, axes):
    if not all(name in AXES and name in values and type(values[name]) is int
               and 0 <= values[name] <= 65535 for name in axes):
        raise ValueError("Missing or invalid USB axis. Check the radio and rescan.")
    return values


def check_bindings(device, axes, bindings):
    calibration_document(device, bindings)
    if set(bindings) != set(CONTROLS) or any(b.axis not in axes for b in bindings.values()):
        raise ValueError("Map all four controls to axes on the selected radio.")
    for key, binding in bindings.items():
        if (binding.maximum - binding.minimum < 16000 or
                (key != "throttle" and min(binding.center - binding.minimum,
                                           binding.maximum - binding.center) < 6000)):
            raise ValueError("Insufficient travel. Calibrate using full stick movement.")


def normalize(raw, bindings):
    checked_axes(raw, [b.axis for b in bindings.values()])
    return Sticks(**{key: b.normalize(raw[b.axis], unipolar=key == "throttle")
                     for key, b in bindings.items()})


class Calibration:
    """Learn directions from a centered reference and seven explicit captures."""
    steps = (
        ("", "Center roll, pitch and yaw. Move throttle fully down."),
        ("roll", "Hold full RIGHT roll."),
        ("roll", "Hold full LEFT roll."),
        ("pitch", "Pull fully BACK for nose up."),
        ("pitch", "Push fully FORWARD for nose down."),
        ("yaw", "Hold full RIGHT rudder."),
        ("yaw", "Hold full LEFT rudder."),
        ("throttle", "Center steering. Move throttle fully UP."),
    )

    def __init__(self, axes):
        self.axes = tuple(axes)
        if len(set(self.axes)) < 4 or any(axis not in AXES for axis in self.axes):
            raise ValueError("Four independent USB axes are required.")
        self.index = 0
        self.bindings = {}

    @property
    def prompt(self):
        return f"{self.index+1}/{len(self.steps)}   {self.steps[self.index][1]}"

    def capture(self, raw):
        checked_axes(raw, self.axes)
        if not self.index:
            self.rest = dict(raw)
        else:
            control = self.steps[self.index][0]
            changes = sorted(((abs(raw[a]-self.rest[a]), a) for a in self.axes), reverse=True)
            (travel, name), (other, _) = changes[:2]
            if travel < 6000 or other > .4*travel:
                raise ValueError("Move only the requested control to its full endpoint.")
            if name in {b.axis for b in self.bindings.values()}:
                raise ValueError("This axis is already mapped. Return the previous stick to center.")
            center, end = self.rest[name], raw[name]
            if control == "throttle":
                if travel < 16000:
                    raise ValueError("Capture full throttle travel.")
                self.bindings[control] = Axis(name, min(center, end), (center+end)/2.,
                                              max(center, end), 0., end < center)
            elif self.index % 2:
                self.first = name, end
            else:
                prev, start = self.first
                if prev != name or (start-center)*(end-center) >= 0 or abs(start-end) < 16000:
                    raise ValueError("Use the opposite endpoint of the same stick.")
                self.bindings[control] = Axis(name, min(start, end), center, max(start, end),
                                              .04, start < center)
        self.index += 1
        return dict(self.bindings) if self.index == len(self.steps) else None


class PilotLink:
    """One flight only. A paused link never reacquires authority on its own."""
    def __init__(self, source, rate, throttle, *, clock=time.monotonic):
        if source not in (USB, KEYBOARD) or rate not in RATES:
            raise ValueError("Unknown input or response setting.")
        self.source, self.rate = source, rate
        self._clock = clock
        self._lock = threading.Lock()
        self._sticks = Sticks(0., 0., 0., throttle)
        self._reason = "Ready for handover"
        self._last = 0.
        self._timing = {}
        self._pauses = 0
        self._closed = False

    def _expire(self, now):
        if not self._reason and now - self._last > MAX_AGE:
            self._reason = "Input timed out"
            self._pauses += 1

    def _stamp(self, read_ns):
        self._timing = dict(accepted_ns=time.perf_counter_ns())
        if self.source == USB and read_ns:
            self._timing.update(winmm_begin_ns=read_ns[0], winmm_end_ns=read_ns[1])

    def resume(self, sticks, read_ns=None):
        with self._lock:
            if self._closed or not self._reason:
                raise ValueError("Start a new flight or pause before resuming.")
            warning = sticks.pickup(self._sticks.throttle)
            if warning:
                raise ValueError(warning)
            self._sticks, self._last, self._reason = sticks, self._clock(), ""
            self._stamp(read_ns)

    def update(self, sticks, read_ns=None):
        with self._lock:
            now = self._clock()
            self._expire(now)
            if not self._reason:
                self._sticks, self._last = sticks, now
                self._stamp(read_ns)

    def pause(self, reason="Paused by pilot"):
        with self._lock:
            if not self._reason:
                self._reason = reason
                self._pauses += 1

    def status(self):
        with self._lock:
            self._expire(self._clock())
            return self._reason, self._sticks.throttle, self._pauses

    def read(self):
        return self.command()[0]

    def command(self):
        with self._lock:
            self._expire(self._clock())
            return (self._sticks if not self._reason else None), dict(self._timing)

    def close(self):
        with self._lock:
            self._closed = True
            self._reason = "Flight ended"
