"""Bounded, still-air conventional helicopter screening model, SI body FRD / earth NED."""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product
import json
import math
from pathlib import Path
import time

import numpy as np

from .model import write_json
from .protocol import Pose
from .scenario import number
from .session import report

G = 9.80665
ASSISTED = "Assisted hover"
RELEASE = "Free release"
CLIMB = "Climb and hold"


def vector(values, name):
    if not isinstance(values, list) or len(values) != 3:
        raise ValueError(name + " requires three components.")
    return np.array([number(v, name, -1e6, 1e6) for v in values], dtype=float)


@dataclass
class RotorMap:
    rpm: list
    pitch: list
    data: dict

    @classmethod
    def parse(cls, cells):
        if not isinstance(cells, list) or not 4 <= len(cells) <= 10000:
            raise ValueError("Provide a rectangular VORTEX map of at least 2 × 2 cells.")
        data = {}
        for cell in cells:
            key = (number(cell["rpm"], "rpm", 1, 1e6),
                   number(cell["collective_deg"], "collective", -90, 90))
            if key in data:
                raise ValueError("Duplicate rotor map point.")
            data[key] = np.array([number(cell["thrust_N"], "thrust", 0, 1e6),
                                  number(cell["torque_Nm"], "torque", 0, 1e6)])
        rpm, pitch = (sorted({k[i] for k in data}) for i in (0, 1))
        if min(len(rpm), len(pitch)) < 2 or len(rpm) * len(pitch) != len(data):
            raise ValueError("Incomplete VORTEX grid. No extrapolation is allowed.")
        return cls(rpm, pitch, data)

    @staticmethod
    def bracket(axis, value):
        number(value, "Map coordinate", axis[0], axis[-1])
        for a, b in zip(axis, axis[1:]):
            if a <= value <= b:
                return (a, (b-value)/(b-a)), (b, (value-a)/(b-a))
        raise ValueError("Outside rotor map.")

    def sample(self, rpm, pitch):
        return sum(self.data[r, p] * wr * wp for (r, wr), (p, wp) in product(
            self.bracket(self.rpm, rpm), self.bracket(self.pitch, pitch)))

    def limits(self):
        return float(min(v[0] for v in self.data.values())), float(max(v[0] for v in self.data.values()))


def body_inertia(rows):
    if not isinstance(rows, list) or len(rows) != 3:
        raise ValueError("Provide the inertia tensor about the CG.")
    inertia = np.array([vector(row, "Inertia") for row in rows])
    eigen = np.linalg.eigvalsh(inertia)
    if (not np.allclose(inertia, inertia.T, rtol=0, atol=1e-10) or eigen[0] <= 1e-9
            or eigen[0]+eigen[1]+1e-9 < eigen[2]):
        raise ValueError("Invalid body inertia tensor about CG.")
    return inertia


def validate(model, *, partial=False):
    """An incomplete draft can be reviewed, but only a complete model can fly."""
    if not partial or "mass_kg" in model:
        number(model["mass_kg"], "Mass in kg", .001, 10000)
    if not partial or "cg_mm" in model:
        vector(model["cg_mm"], "Structural CG in mm")
    inertia = None
    if not partial or "inertia_frd_kg_m2" in model:
        inertia = body_inertia(model["inertia_frd_kg_m2"])
    if not partial or "map_density_kg_m3" in model:
        number(model["map_density_kg_m3"], "Map density", .01, 2)
    rotors = model.get("rotors", {})
    if not isinstance(rotors, dict) or set(rotors) - {"main", "tail"}:
        raise ValueError("Expected a conventional main and tail rotor configuration.")
    for name, axis in (("main", [0, 0, 1]), ("tail", [0, 1, 0])):
        rotor = rotors.get(name, {})
        if not isinstance(rotor, dict):
            raise ValueError("Expected a rotor object.")
        if (not partial or "axis_structural" in rotor) and rotor.get("axis_structural") != axis:
            raise ValueError("Expected a vertical main and right-facing tail shaft.")
        if not partial or "shaft_mm" in rotor:
            vector(rotor.get("shaft_mm"), "Shaft location")
        if not partial or "cells" in rotor:
            RotorMap.parse(rotor.get("cells"))
    if "mass_calibration" in model:
        from .heli_calibration import verify
        verify(model)
    return inertia


def rotation(angles):
    roll, pitch, yaw = angles
    sr, sp, sy = map(math.sin, angles)
    cr, cp, cy = map(math.cos, angles)
    return np.array([[cp*cy, sr*sp*cy-cr*sy, cr*sp*cy+sr*sy],
                     [cp*sy, sr*sp*sy+cr*cy, cr*sp*sy-sr*cy],
                     [-sp, sr*cp, cr*cp]])


class RotorFlight:
    """Integrate a rigid body with measured or estimated rotor-map forces.

    Assisted runs use ideal support moments and a horizontal constraint. The
    unassisted release retains the actual CG offsets and both shaft reactions.
    """
    def __init__(self, model, profile, height=5.):
        self.profile = profile
        self.mass = model["mass_kg"]
        self.j = validate(model)
        self.inv = np.linalg.inv(self.j)
        self.arms, self.maps = {}, {}
        for key in ("main", "tail"):
            rotor = model["rotors"][key]
            self.maps[key] = RotorMap.parse(rotor["cells"])
            self.arms[key] = (np.array(rotor["shaft_mm"])-model["cg_mm"]) * [-.001, .001, -.001]
        self.initial_height = number(height, "Height", 1, 100)
        self.position = np.array([0., 0., -float(height)])
        self.velocity = np.zeros(3)
        self.angles = np.zeros(3)
        self.rates = np.zeros(3)
        self.time = 0.
        self.force = np.zeros(3)
        self.support = np.zeros(3)
        self.specific = np.zeros(3)
        self.halted = ""
        from .heli_dynamics import FEEDBACK, GOVERNED, Plant
        if profile not in (FEEDBACK, GOVERNED, RELEASE, CLIMB, ASSISTED):
            raise ValueError("Unknown helicopter profile.")
        self.plant = Plant(self, model) if profile in (FEEDBACK, GOVERNED) else None
        self.low, self.high = self.maps["main"].limits()
        # Assisted studies vary RPM on the highest supplied collective line.
        main = self.maps["main"]
        self.line = np.array([main.data[r, main.pitch[-1]] for r in main.rpm])
        if profile in (CLIMB, ASSISTED):
            if np.any(np.diff(self.line[:, 0]) <= 0) or not self.line[0, 0] <= self.mass*G <= self.line[-1, 0]:
                raise ValueError("Hover weight is outside the increasing high-collective VORTEX thrust curve. Try Free release.")
        self.main_n = self.tail_n = 0.

    def loads(self):
        main, tail = self.maps["main"], self.maps["tail"]
        mp, tp = main.pitch[-1], tail.pitch[-1]
        if self.profile == RELEASE:
            mr = main.rpm[len(main.rpm)//2]
            tr = tail.rpm[len(tail.rpm)//2]
            self.main_n, torque = main.data[mr, mp]
            self.tail_n, reaction = tail.data[tr, tp]
        else:
            target = self.initial_height
            if self.profile == CLIMB:
                target += min(3., max(0., self.time-1.)*.65)
            command = self.mass*(G + 2.*(target+self.position[2]) + 2.6*self.velocity[2])
            mr = float(np.interp(command, self.line[:, 0], main.rpm))
            self.main_n, torque = main.sample(mr, mp)
            # Use available anti-torque. The logged support moment accounts for any shortfall.
            tr = tail.rpm[-1]
            self.tail_n, reaction = tail.data[tr, tp]
        self.rpm = (mr, tr)
        lift = np.array([0., 0., -self.main_n])
        side = np.array([0., self.tail_n, 0.])
        moments = (np.cross(self.arms["main"], lift) + np.cross(self.arms["tail"], side)
                   + np.array([0., -reaction, torque]))
        self.support = -moments if self.profile != RELEASE else np.zeros(3)
        self.force = lift + side
        if self.profile != RELEASE:
            self.force[1] = 0.
        return self.force, moments + self.support

    def step(self, dt):
        force, moment = self.plant.step(self, dt) if self.plant else self.loads()
        self.specific = force / self.mass
        acceleration = rotation(self.angles) @ self.specific + [0., 0., G]
        self.position += self.velocity*dt + .5*acceleration*dt*dt
        self.velocity += acceleration*dt
        angular = self.inv @ (moment - np.cross(self.rates, self.j @ self.rates))
        p, q, r = self.rates + .5*angular*dt
        self.rates += angular*dt
        a, b = self.angles[:2]
        u = q*math.sin(a) + r*math.cos(a)
        self.angles += dt*np.array([p+u*math.tan(b), q*math.cos(a)-r*math.sin(a), u/math.cos(b)])
        self.time += dt
        if not np.isfinite([self.angles, self.rates, self.position, self.velocity]).all():
            raise ValueError("Divergent helicopter state.")
        if self.position[2] >= 0:
            self.halted = "Ground contact"
        elif max(abs(self.angles[:2])) >= math.radians(30) or np.linalg.norm(self.rates) > 6:
            self.halted = "Attitude or rate outside the hover screening envelope"

    def pose(self):
        return Pose(self.time, *map(float, self.position), *map(float, self.angles),
                    float(np.linalg.norm(self.velocity)), 0., 0., 0., 0.,
                    3 if self.position[2] >= 0 else 2)


def simulate(model, profile, duration, directory, stop, on_pose, *, realtime=True, link=None, on_rotors=None, finish=None):
    from .heli_dynamics import FEEDBACK
    flight = RotorFlight(model, profile)
    feedback = profile == FEEDBACK
    if feedback and not getattr(link, "feedback", False):
        raise ValueError("This profile requires an ArduHeli servo feedback link.")
    duration = number(duration, "Duration", .1, 300)
    directory = Path(directory)
    if not link:
        directory.mkdir(parents=True)
    write_json(directory / "rotary-model.json", model)
    meta = dict(schema_version=1, mode="rotary", profile=profile, state="running",
                assisted=profile in (ASSISTED, CLIMB), duration_s=duration, model_status="estimated-unvalidated",
                autopilot="ArduHeli feedback" if feedback else "ArduHeli observer" if link else "offline")
    write_json(directory / "run.json", meta)
    try:
        with (directory / "poses.jsonl").open("x") as poses, (directory / "rotor-loads.jsonl").open("x") as loads:
            if link:
                link.prime(flight)
            # Advance exactly once per feedback request. Oversampling a 200 Hz
            # plant would answer faster requests with duplicated sensor states.
            hz = link.rate if feedback and not stop.is_set() else 200
            if type(hz) is not int or not 200 <= hz <= 2000:
                raise ValueError("Helicopter feedback requires a 200 to 2000 Hz simulation clock.")
            meta["integration_hz"] = hz
            steps = round(duration*hz)
            start = time.monotonic()
            for frame in range(1, steps+1):
                if stop.is_set():
                    break
                if feedback:
                    flight.plant.command = link.commands(flight)
                flight.step(1./hz)
                if link:
                    link.update(flight)
                if frame*50//hz > (frame-1)*50//hz or flight.halted or frame == steps:
                    pose = flight.pose()
                    poses.write(json.dumps(pose.dict(), allow_nan=False)+"\n")
                    loads.write(json.dumps(dict(t=pose.t, rpm=flight.rpm, main_N=flight.main_n,
                        tail_N=flight.tail_n, ideal_support_Nm=flight.support.tolist(),
                        ideal_lateral_N=-flight.tail_n if meta["assisted"] else 0.,
                        **(flight.plant.channels if flight.plant else {})), allow_nan=False)+"\n")
                    if on_rotors:
                        on_rotors(pose.t, flight.rpm)
                    on_pose(pose)
                if flight.halted or frame == steps:
                    break
                if realtime:
                    stop.wait(max(0., start + flight.time - time.monotonic()))
        meta["state"] = "stopped" if stop.is_set() or flight.halted else "completed"
        meta["limit"] = flight.halted
    except Exception:
        meta["state"] = "failed"
        raise
    finally:
        try:
            if finish:
                finish()
        finally:
            write_json(directory / "run.json", meta)
            report(directory)
    return flight.halted or directory
