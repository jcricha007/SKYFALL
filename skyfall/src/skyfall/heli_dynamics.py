"""Conventional helicopter screening. Body FRD, structural coordinates aft/right/up.

A trim deficit must produce acceleration. No attitude, lateral, or height
constraint is applied here. All calibration is explicit in the frozen case.
"""
from __future__ import annotations

import math
import numpy as np

from .scenario import number
from .rotary import G, RotorMap, rotation
from .aircraft_definition import _object, digest

FEEDBACK = "ArduHeli servo feedback"
GOVERNED = "Governed free flight"
SCHEMA = "skyfall-heli-plant/1"
ROLES = ("main", "tail")


def model_id(model):
    return digest({k:v for k,v in model.items() if k != "plant"})


def validate_plant(cfg, model):
    fields = ("schema", "model_sha256", "source", "channels", "cyclic_limit_deg",
              "swash_azimuth_deg", "servo_tau_s", "flap_tau_s", "inflow_tau_s",
              "main", "tail", "pack", "wake_loss", "ground_gain", "drag_area_m2")
    _object(cfg, "helicopter plant", fields)
    if cfg["schema"] != SCHEMA or cfg["model_sha256"] != model_id(model):
        raise ValueError("Helicopter plant is for another model or map revision.")
    if not isinstance(cfg["source"], str) or not cfg["source"].strip():
        raise ValueError("Declare a source for the plant settings.")
    channels = cfg["channels"]
    if (not isinstance(channels, list) or len(channels) != 6
            or any(type(i) is not int or not 1 <= abs(i) <= 32 for i in channels)
            or len(set(map(abs, channels))) != 6):
        raise ValueError("Map three swash servos, tail pitch and two governors to distinct PWM outputs.")
    for name in ("servo_tau_s","flap_tau_s","inflow_tau_s"):
        number(cfg[name], name, .001, 5)
    number(cfg["swash_azimuth_deg"], "swash angle", -360, 360)
    number(cfg["cyclic_limit_deg"], "cyclic tilt", .01, 45)
    number(cfg["wake_loss"], "tail wake loss", 0, 1)
    number(cfg["ground_gain"], "ground gain", 0, 1)
    number(cfg["drag_area_m2"], "drag area", 0, 100)
    pack = cfg["pack"]
    _object(pack, "pack", ("open_V","resistance_ohm","capacity_Ah","cutoff_V","max_A"))
    for key in pack:
        number(pack[key], key, 0 if key == "resistance_ohm" else .001, 1e5)
    if pack["cutoff_V"] >= pack["open_V"]:
        raise ValueError("Pack cutoff must be below open voltage")
    for role in ROLES:
        d = cfg[role]
        _object(d, role, ("rpm", "pitch_deg", "radius_m", "inertia_kgm2", "efficiency",
                           "max_torque_Nm", "max_A", "governor_tau_s", "spin"), ("axial",))
        for name in ("radius_m", "inertia_kgm2", "max_torque_Nm", "max_A", "governor_tau_s"):
            number(d[name], name, 1e-8, 1e6)
        number(d["efficiency"], "drive efficiency", .01, 1)
        if type(d["spin"]) is not int or d["spin"] not in (-1,1):
            raise ValueError("Shaft spin direction must be +1 or -1.")
        table = RotorMap.parse(model["rotors"][role]["cells"])
        table.sample(d["rpm"], d["pitch_deg"])
        if "axial" in d:
            axial_tables(d["axial"], table)
    return cfg


def axial_tables(slices, base):
    """Zero axial velocity uses the original hover map. No extrapolation."""
    if not isinstance(slices, list) or not 1 <= len(slices) <= 64:
        raise ValueError("Supply one or more nonzero axial velocity slices.")
    tables = {0.: base}
    for row in slices:
        _object(row, "axial slice", ("mps", "cells"))
        v = number(row["mps"], "axial velocity", -500, 500)
        if v in tables:
            raise ValueError("Duplicate axial velocity.")
        other = RotorMap.parse(row["cells"])
        if other.rpm != base.rpm or other.pitch != base.pitch:
            raise ValueError("Match the hover RPM and collective grid.")
        tables[v] = other
    return sorted(tables.items())


def sample(tables, rpm, pitch, axial):
    if len(tables) == 1:
        return tables[0][1].sample(rpm, pitch)
    for (a,left), (b,right) in zip(tables, tables[1:]):
        if a <= axial <= b:
            w = (axial-a)/(b-a)
            return (1-w)*left.sample(rpm,pitch) + w*right.sample(rpm,pitch)
    raise ValueError("Rotor velocity outside axial map coverage.")


def swash(outputs, azimuth_deg):
    """Invert 120-degree CCPM. Coordinates normalized to servo half-travel."""
    a = math.radians(azimuth_deg) + np.arange(3)*2*math.pi/3
    return np.array([np.mean(outputs), 2/3*np.dot(outputs,np.cos(a)), 2/3*np.dot(outputs,np.sin(a))])


def pwm_inputs(values, channels):
    if max(map(abs, channels)) > len(values):
        raise ValueError("ArduHeli output channel unavailable.")
    out = [number(values[abs(c)-1], "servo PWM", 1000, 2000) for c in channels]
    return np.array([(p-1500)/500 * (1 if c>0 else -1) for p,c in zip(out, channels)])


class Plant:
    def __init__(self, flight, model):
        if "plant" not in model:
            raise ValueError("Add a model-bound helicopter plant file before using this profile.")
        self.cfg = cfg = validate_plant(model["plant"], model)
        self.density = model["map_density_kg_m3"]
        self.tables = {}
        self.omega = np.array([cfg[k]["rpm"] * math.pi/30 for k in ROLES])
        self.servo = np.zeros(6)
        self.disc = np.zeros(2)
        self.thrust = np.zeros(2)
        for i,k in enumerate(ROLES):
            grid = flight.maps[k]
            d = cfg[k]
            self.tables[k] = axial_tables(d["axial"], grid) if "axial" in d else [(0., grid)]
            self.thrust[i] = grid.sample(d["rpm"], d["pitch_deg"])[0]
            value = np.interp(d["pitch_deg"], [grid.pitch[0], grid.pitch[-1]], [-1.,1.])
            if i:
                self.servo[3] = value
            else:
                self.servo[:3] = value
            self.servo[4+i] = np.interp(d["rpm"], [grid.rpm[0],grid.rpm[-1]], [-1.,1.])
        self.command = self.servo.copy()
        self.consumed = 0.
        self.energy = 0.
        self.channels = {}

    def step(self, f, dt):
        cfg = self.cfg
        self.servo += -math.expm1(-dt/cfg["servo_tau_s"])*(self.command-self.servo)
        c,lon,lat = swash(self.servo[:3], cfg["swash_azimuth_deg"])
        goal = np.array([lon,lat])*math.radians(cfg["cyclic_limit_deg"])/max(1.,math.hypot(lon,lat))
        self.disc += -math.expm1(-dt/cfg["flap_tau_s"])*(goal-self.disc)
        tilt = float(np.linalg.norm(self.disc))
        xy = self.disc * (math.sin(tilt)/tilt if tilt else 1.)
        normal = np.array([*xy, -math.cos(tilt)])
        body = rotation(f.angles).T @ f.velocity
        force = -.5*self.density*cfg["drag_area_m2"]*np.linalg.norm(body)*body
        moment = np.zeros(3)
        powers, pitches, torques, axial = [], [], [], []
        rpm = self.omega * (30/math.pi)
        for i,role in enumerate(ROLES):
            d,grid = cfg[role],f.maps[role]
            axis = np.array([0.,1.,0.]) if i else np.array([0.,0.,1.])
            direction = axis if i else normal
            lever = f.arms[role]
            velocity = float(np.dot(body + np.cross(f.rates,lever), direction))
            axial.append(velocity)
            pitch = float(np.interp(self.servo[3] if i else c, [-1,1],[grid.pitch[0],grid.pitch[-1]]))
            pitches.append(pitch)
            speed = float(np.clip(rpm[i],grid.rpm[0],grid.rpm[-1]))
            if abs(speed-rpm[i]) > 1e-7:
                raise ValueError(role + " rotor fell outside RPM map coverage")
            thrust,drag = sample(self.tables[role],speed,pitch,velocity)
            self.thrust[i] += -math.expm1(-dt/cfg["inflow_tau_s"])*(thrust-self.thrust[i])
            # Explicit, source-supplied near-ground and tail interference corrections.
            height = max(0., -f.position[2] - (rotation(f.angles) @ lever)[2])
            factor = (1.-cfg["wake_loss"]) if i else 1.+cfg["ground_gain"]*math.exp(-height/d["radius_m"])
            load = self.thrust[i]*factor*direction
            target = np.interp(self.servo[4+i], [-1,1],[grid.rpm[0],grid.rpm[-1]])*math.pi/30
            j, w = d["inertia_kgm2"], self.omega[i]
            torque = float(np.clip(drag+j*(target-w)/max(dt,d["governor_tau_s"]), 0, d["max_torque_Nm"]))
            self.omega[i] += dt*(torque-drag)/j
            powers.append(torque*w/d["efficiency"])
            torques.append(torque)
            force += load
            moment += np.cross(lever, load) - d["spin"]*(torque*axis + np.cross(f.rates,j*w*axis))
            if i:
                f.tail_n = float(load[1])
            else:
                f.main_n = float(-load[2])
        pack = cfg["pack"]
        disc = pack["open_V"]**2 - 4*pack["resistance_ohm"]*sum(powers)
        if disc < 0:
            raise ValueError("Battery demand exceeds the pack power curve")
        volts = (pack["open_V"]+math.sqrt(disc))/2
        currents = [float(p/volts) for p in powers]
        self.consumed += sum(currents)*dt/3600
        self.energy += sum(powers)*dt/3600
        if (volts < pack["cutoff_V"] or sum(currents) > pack["max_A"]
                or self.consumed >= pack["capacity_Ah"]
                or any(currents[i] > cfg[k]["max_A"] for i,k in enumerate(ROLES))):
            f.halted = "Motor, ESC or battery operating limit"
        self.channels = dict(servo=self.servo.tolist(), cyclic_rad=self.disc.tolist(), collective_deg=pitches,
                             axial_mps=axial, shaft_Nm=torques, current_A=currents, bus_V=volts,
                             used_Ah=self.consumed, used_Wh=self.energy, body_moment_Nm=moment.tolist())
        f.rpm = tuple(rpm)
        f.force = force
        return force, moment
