"""Offline level-hover force and moment audit using the free-release sign convention."""
from dataclasses import dataclass
import math
from pathlib import Path

import numpy as np

from . import heli_calibration, rotary
from .heli_dynamics import model_id
from .model import write_json


@dataclass
class PitchLine:
    rpm: float
    pitch: list
    thrust: np.ndarray
    torque: np.ndarray

    @classmethod
    def at(cls, table, rpm):
        # Sample the requested RPM once. No search beyond the supplied pitch axis.
        thrust, torque = np.array([table.sample(rpm, p) for p in table.pitch]).T
        if np.any(np.diff(thrust) <= 0):
            raise ValueError("Hover screening requires thrust increasing with collective.")
        return cls(rpm, table.pitch, thrust, torque)

    def at_thrust(self, target, *, limit=False):
        if not limit and not self.thrust[0]-1e-9 <= target <= self.thrust[-1]+1e-9:
            raise ValueError("Required thrust is outside the supplied pitch range.")
        force = float(np.clip(target, self.thrust[0], self.thrust[-1]))
        return dict(rpm=self.rpm, thrust_N=force,
                    pitch_deg=float(np.interp(force, self.thrust, self.pitch)),
                    torque_Nm=float(np.interp(force, self.thrust, self.torque)))


def resolve_loads(arms, lift, main, tail):
    side = np.array([0., tail["thrust_N"], 0.])
    reaction = np.array([0., -tail["torque_Nm"], main["torque_Nm"]])
    return (lift + side,
            np.cross(arms["main"], lift) + np.cross(arms["tail"], side) + reaction)


def solve(flight, main_rpm=None, tail_rpm=None):
    """Match weight, lateral force and yaw. Roll and pitch are outputs."""
    span = flight.arms["main"][0] - flight.arms["tail"][0]
    if span <= 1e-6:
        raise ValueError("The tail rotor must be aft of the main shaft.")
    main, tail = (PitchLine.at(grid, grid.rpm[-1] if rpm is None else rpm)
                  for grid, rpm in ((flight.maps["main"], main_rpm), (flight.maps["tail"], tail_rpm)))
    weight = rotary.G*flight.mass
    # T = hypot(W, Q/TailArm). Bound the slope so each piece has one possible crossing.
    if np.any(np.diff(main.thrust)*span <= np.abs(np.diff(main.torque))):
        raise ValueError("Cannot establish a unique solution on this torque curve.")

    def residual(thrust):
        reaction = np.interp(thrust, main.thrust, main.torque)
        return thrust - math.hypot(weight, reaction/span)

    lo, hi = main.thrust[0], main.thrust[-1]
    if residual(lo) > 1e-9 or residual(hi) < -1e-9:
        raise ValueError("Required lift is outside the main rotor map at this RPM.")
    for _ in range(60):
        mid = (lo+hi)/2
        if residual(mid) < 0:
            lo = mid
        else:
            hi = mid
    m = main.at_thrust((lo+hi)/2)
    try:
        t = tail.at_thrust(m["torque_Nm"]/span)
    except ValueError as exc:
        raise ValueError("Required anti-torque is outside the tail rotor map at this RPM.") from exc
    lift = np.array([0., -t["thrust_N"], -weight])
    force, moment = resolve_loads(flight.arms, lift, m, t)
    # A translation of the CG changes the two residual moments under net vertical load.
    shift = np.array([-moment[1], -moment[0], 0.])*1000/weight
    return dict(main=m, tail=t, main_force_frd_N=lift.tolist(),
                main_tilt_deg=math.degrees(math.atan2(t["thrust_N"], weight)),
                net_force_with_weight_frd_N=(force + [0., 0., weight]).tolist(),
                residual_frd_Nm=moment.tolist(), cg_delta_structural_mm=shift.tolist(),
                initial_angular_accel_rad_s2=(flight.inv @ moment).tolist(),
                level_equilibrium=bool(np.linalg.norm(moment) < 1e-7))


def analyze(model, *, main_rpm=None, tail_rpm=None):
    f = rotary.RotorFlight(model, rotary.RELEASE)
    force, moment = f.loads()
    weight = f.mass*rotary.G
    speeds = [grid.rpm[-1] if rpm is None else rotary.number(rpm, "Screen RPM")
              for grid, rpm in ((f.maps["main"], main_rpm), (f.maps["tail"], tail_rpm))]
    result = dict(schema="skyfall-hover-balance/1", model_sha256=model_id(model), screen_rpm=speeds,
                  status="estimated-unvalidated", mass_kg=f.mass, weight_N=weight,
                  cg_structural_mm=list(model["cg_mm"]), map_density_kg_m3=model["map_density_kg_m3"],
                  calibration_basis=model.get("mass_calibration", {}).get("record", {}).get("basis"),
                  release=dict(rpm=f.rpm, main_N=f.main_n, tail_N=f.tail_n,
                               lift_deficit_N=weight+force[2], moment_frd_Nm=moment.tolist(),
                               initial_angular_accel_rad_s2=(f.inv @ moment).tolist()),
                  assumptions=["Static map forces at constant shaft speeds. Still air.",
                               "Positive main reaction about body down and negative tail reaction about right.",
                               "At level attitude, lateral disc tilt cancels tail thrust. No support loads.",
                               "Drive dynamics and hardware limits are excluded. Virtual CG is diagnostic only."])
    try:
        point = solve(f, *speeds)
    except ValueError as exc:
        result.update(balance=None, blocked=str(exc))
    else:
        point["virtual_cg_structural_mm"] = (np.array(model["cg_mm"])+point["cg_delta_structural_mm"]).tolist()
        result.update(balance=point, blocked=None)
    return result


def headline(report):
    if report["blocked"]:
        return report["blocked"]
    point = report["balance"]
    roll, pitch, _ = point["residual_frd_Nm"]
    return f"Level hover residuals are {roll:+.3f} N m roll and {pitch:+.3f} N m pitch."


def summary(report):
    start = report["release"]
    lines = ["# SKYFALL helicopter balance", "", "Estimated and unvalidated. " + headline(report), "",
             f"Free release lift deficit is {start['lift_deficit_N']:+.3f} N. "
             f"Initial pitch moment is {start['moment_frd_Nm'][1]:+.3f} N m.", ""]
    point = report["balance"]
    if point:
        lines += ["| Shaft | RPM | Collective (deg) | Thrust (N) | Reaction magnitude (N m) |",
                  "| --- | ---: | ---: | ---: | ---: |"]
        for role in ("main", "tail"):
            shaft = point[role]
            lines.append(f"| {role} | {shaft['rpm']:g} | {shaft['pitch_deg']:.4f} | "
                         f"{shaft['thrust_N']:.3f} | {shaft['torque_Nm']:.4f} |")
        lines += ["", f"The lateral tilt assumption is {point['main_tilt_deg']:.3f} degrees.",
                  "CG coordinates in mm use aft, right, up.", ""]
        for label, cg in (("Input", report["cg_structural_mm"]),
                          ("Virtual balance", point["virtual_cg_structural_mm"])):
            lines.append(f"- {label} ({', '.join(f'{x:.3f}' for x in cg)})")
    return "\n".join(lines + ["", *report["assumptions"], "", "Model SHA-256 " + report["model_sha256"], ""])


def run(case, directory, *, main_rpm=None, tail_rpm=None):
    from .flight_case import ROTARY
    data = case.verify()
    model = data["rotary"]
    if data["kind"] != ROTARY or model.get("stl_sha256") != data["mesh_sha256"]:
        raise ValueError("Build a rotary case with matching CAD before checking hover balance.")
    result = analyze(model, main_rpm=main_rpm, tail_rpm=tail_rpm)
    result.update(case_sha256=case.digest, mesh_sha256=data["mesh_sha256"])
    output = Path(directory)
    output.mkdir(parents=True, exist_ok=False)
    write_json(output/"balance.json", result)
    (output/"summary.md").write_text(summary(result), encoding="utf-8")
    if "mass_calibration" not in model:
        write_json(output/"mass-worksheet.json", heli_calibration.worksheet(model))
    return result
