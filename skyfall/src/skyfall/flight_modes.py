"""Owned flight plans derived from OXCART's EDF demonstration (ecc861c).

These are software demonstration profiles, not aircraft performance claims.
All coordinates remain local north/east/AGL metres before MAVLink conversion.
"""
from collections import deque
from copy import deepcopy
import math
import threading
import time

MODES = {
    "mission": "Autopilot mission",
    "show": "Autopilot airshow",
    "manual-assist": "Manual · ArduPlane FBWA",
    "manual-raw": "Manual · ArduPlane MANUAL",
    "acro": "Aerobatic sequence",
    "demo": "Narrated team demo",
    "connectivity": "Ground-station checks",
}
MANEUVERS = {
    "roll_right": "Right roll", "roll_left": "Left roll", "loop": "Loop",
    "barrel": "Barrel roll", "immelmann": "Immelmann", "double_roll": "Double roll",
    "split_s": "Split-S", "knife": "High-bank pass",
}
DEFAULT_SEQUENCE = tuple(MANEUVERS)
PILOT_MODES = {"manual-assist", "manual-raw", "acro", "demo"}


def mode_parameters(model, mode):
    """Only the fresh local SITL's generated defaults receive pilot settings."""
    if mode in PILOT_MODES:
        model["autopilot"]["params"].update({
            "SYSID_MYGCS": 255, "RC_OVERRIDE_TIME": 1, "RC_OPTIONS": 0,
            "ACRO_ROLL_RATE": 100, "ACRO_PITCH_RATE": 85, "ACRO_YAW_RATE": 0,
            "ACRO_LOCKING": 1,
        })
    return model


def flight_plan(model, mode):
    """Return transfer items and explicit loiter/finale/landing boundaries.

The first five tuple fields match the existing mission transfer; optional
fields six/seven carry MAVLink parameters 2/3 for speed and loiter commands.
"""
    from .mission import mission_items
    if mode == "mission":
        items = mission_items(model)
        return items, {"landing": max(1, len(items) - 2)}
    home = model["environment"]["home"]

    def item(cmd, n=0, e=0, alt=0, p1=0, p2=0, p3=0):
        lat = home["lat"] + n / 111319.5
        lon = home["lon"] + e / (111319.5 * math.cos(math.radians(home["lat"])))
        if cmd == 178: lat = lon = 0
        return cmd, p1, round(lat * 1e7), round(lon * 1e7), alt, p2, p3

    if mode == "show":
        codes = {"TAKEOFF": 22, "LOITER_TURNS": 18, "WP": 16, "SPEED": 178, "LAND": 21}
        items = [item(16)]
        for row in model["show_mission"]:
            # Ordinary AUTO landing does not need an RTL_AUTOLAND marker.
            if row["cmd"] == "LAND_START": continue
            if row["cmd"] not in codes: raise ValueError("Unknown airshow mission command")
            values = {k: row[k] for k in ("n", "e", "alt", "p1", "p2", "p3") if k in row}
            if row["cmd"] == "SPEED": values.setdefault("p3", -1)
            items.append(item(codes[row["cmd"]], **values))
        return items, {"landing": len(items) - 2}
    if mode not in PILOT_MODES:
        raise ValueError("This flight mode has no airborne mission")
    items = [item(16), item(22, 0, 60, 110, 12), item(17, 0, 260, 110, p3=130)]
    finale = len(items)
    # The original team-demo finale: fast pass, bank, return, circle, approach.
    if mode == "demo":
        items += [item(178, p2=26, p3=-1), item(16, 0, 900, 85),
                  item(16, 260, 900, 85), item(16, 260, 200, 110),
                  item(178, p2=16, p3=-1), item(18, 40, 120, 110, 1, 0, -55)]
    landing = len(items)
    items += [item(16, 0, -150, 40), item(21, *model["test_mission"]["land"])]
    return items, {"hold": 2, "finale": finale, "landing": landing}


class PilotCommands:
    """Bounded, process-local UI input. Never connects to a vehicle or a port."""
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.axes = (0., 0., 0., .55)
        self.active = False
        self.updated = 0.
        self.commands = deque()

    def controls(self, aileron=0., elevator=0., rudder=0., throttle=.55, *, active=True):
        values = (aileron, elevator, rudder, throttle)
        for i, value in enumerate(values):
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
                raise ValueError("Pilot inputs must be finite numbers")
            if not (0 if i == 3 else -1) <= value <= 1:
                raise ValueError("Pilot input outside normalized range")
        with self.lock:
            self.axes, self.active, self.updated = values, bool(active), self.clock()

    def release(self):
        with self.lock: self.active = False

    def snapshot(self):
        with self.lock:
            return self.axes, self.active and self.clock() - self.updated <= .75

    def send(self, command, value=None):
        if command not in {"land", "finale", "restart_sequence", "maneuver"}:
            raise ValueError("Unknown pilot command")
        if command == "maneuver" and value not in MANEUVERS:
            raise ValueError("Unknown maneuver")
        with self.lock:
            if command in {"land", "finale"}:
                self.commands.clear()
                self.commands.append((command, value))
                return
            if len(self.commands) >= 32: raise ValueError("Pilot command queue is full")
            self.commands.append((command, value))

    def drain(self):
        with self.lock:
            result = list(self.commands)
            self.commands.clear()
            return result


def apply_aircraft_preset(scenario, preset):
    """Explicit estimated mass/airspeed what-ifs, preserving local runtime paths."""
    result = deepcopy(scenario)
    if preset not in {"EDF 0.8 kg", "EDF 1.1 kg"}: raise ValueError("Unknown aircraft preset")
    mass = .8 if preset == "EDF 0.8 kg" else 1.1
    overrides = result["overrides"]
    overrides.setdefault("mass", {})["mass_kg"] = mass
    speeds = (10, 14, 28) if mass == .8 else (11, 15, 28)
    overrides.setdefault("autopilot", {}).setdefault("params", {}).update(
        dict(zip(("AIRSPEED_MIN", "AIRSPEED_CRUISE", "AIRSPEED_MAX"), speeds)))
    result["name"] = preset + " / estimated model"
    return result
