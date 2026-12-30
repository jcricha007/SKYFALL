"""Offline sensitivity to balance and bounded ideal disc tilt. No actuator outputs."""
from collections import Counter
import csv
import math
from pathlib import Path

import numpy as np

from . import heli_balance as hb, rotary
from .model import write_json
from .scenario import number
from .visual_identity import sha256


class HoverTrial(rotary.RotorFlight):
    """Use the existing free rigid body. Only applied rotor forces and reactions vary."""

    def __init__(self, model, point, *, virtual=False, feedback=False, limit_deg=8.):
        super().__init__(model, rotary.RELEASE)
        self.virtual = virtual
        self.feedback = feedback
        self.limit = math.radians(number(limit_deg, "Assumed tilt in degrees", .01, 45))
        if virtual:
            # Translate the mass distribution relative to both hubs, holding
            # central inertia fixed. Do not edit the input model or display mesh.
            shift = np.array(point["cg_delta_structural_mm"])*[-.001, .001, -.001]
            self.arms = {role: arm-shift for role, arm in self.arms.items()}
        self.main, self.tail = point["main"], point["tail"]
        self.rpm = (self.main["rpm"], self.tail["rpm"])
        self.m_line, self.t_line = (hb.PitchLine.at(self.maps[k], r)
                                    for k, r in zip(("main", "tail"), self.rpm))
        self.lift = np.array(point["main_force_frd_N"])
        self.tilt = math.radians(point["main_tilt_deg"])
        self.clipped = set()
        self.moment = np.zeros(3)
        if feedback:
            # Columns give the moments of forward and right main thrust
            # and right tail thrust. Account for lift and shaft reactions separately.
            a, b, c = self.arms["main"]
            x, _, z = self.arms["tail"]
            influence = np.array([[0., -c, -z], [c, 0., 0.], [-b, a, x]])
            if np.linalg.cond(influence) > 1e6:
                raise ValueError("Insufficient moment arms for independent force allocation.")
            self.allocator = np.linalg.inv(influence)

    def demand(self):
        # Small-angle position correction in heading coordinates. This feedback
        # uses exact simulated states and cannot connect to a servo link.
        co, si = math.cos(self.angles[2]), math.sin(self.angles[2])
        north, east = .32*self.position[:2] + .94*self.velocity[:2]
        correction = np.array([si*north-co*east, co*north+si*east, 0.])/rotary.G
        reference = np.clip(correction, -.10, .10)
        angular = (reference-self.angles)*[22., 22., 3.] - self.rates*[8., 8., 3.]
        torque = self.j @ angular + np.cross(self.rates, self.j @ self.rates)
        upward = rotary.G + 2.*(self.position[2]+self.initial_height) + 2.6*self.velocity[2]
        return torque, self.mass*upward

    def allocate(self):
        desired, upward = self.demand()
        a, b, _ = self.arms["main"]
        nx, ny, nz = rotary.rotation(self.angles)[2]
        # Iterate coupling between vertical force, shaft torques and thrust.
        # Only final bounded forces enter integration, never the demand.
        for _ in range(3):
            z = max(0., (upward+nx*self.lift[0]+ny*(self.lift[1]+self.tail["thrust_N"]))/nz)
            fixed = np.array([-b*z, a*z-self.tail["torque_Nm"], self.main["torque_Nm"]])
            x, y, tail = self.allocator @ (desired-fixed)
            radius = math.hypot(x, y)
            angle = math.atan2(radius, z)
            self.tilt = min(angle, self.limit)
            target = z/math.cos(self.tilt)
            self.main = self.m_line.at_thrust(target, limit=True)
            self.tail = self.t_line.at_thrust(tail, limit=True)
            lateral = self.main["thrust_N"]*math.sin(self.tilt)
            scale = lateral/radius if radius else 0.
            self.lift = np.array([x*scale, y*scale, -self.main["thrust_N"]*math.cos(self.tilt)])
        self.clipped = {name for name, active in (
            ("cyclic", angle > self.limit+1e-10),
            ("main", abs(target-self.main["thrust_N"]) > 1e-9),
            ("tail", abs(tail-self.tail["thrust_N"]) > 1e-9)) if active}

    def loads(self):
        if self.feedback:
            self.allocate()
        self.main_n, self.tail_n = self.main["thrust_N"], self.tail["thrust_N"]
        self.force, self.moment = hb.resolve_loads(self.arms, self.lift, self.main, self.tail)
        return self.force, self.moment


HZ = 200
SECONDS = 10
TRIALS = (
    # Name, virtual mass translation, feedback, initial roll/pitch/yaw in deg
    ("release", False, False, (0, 0, 0)),
    ("force-balance", False, False, (0, 0, 0)),
    ("input-hold", False, True, (0, 0, 0)),
    ("input-disturbed", False, True, (2, -2, 1)),
    ("virtual-fixed", True, False, (2, -2, 1)),
    ("virtual-hold", True, True, (2, -2, 1)),
    ("virtual-reverse", True, True, (-2, 2, -1)),
)
COLUMNS = ("time_s", "north_m", "east_m", "height_error_m", "speed_mps",
           "roll_deg", "pitch_deg", "yaw_deg", "rate_deg_s", "main_N", "tail_N",
           "main_pitch_deg", "tail_pitch_deg", "tilt_deg", "main_forward_N", "main_right_N",
           "roll_Nm", "pitch_Nm", "yaw_Nm", "limited")
TOLERANCE = dict(position_m=.25, speed_mps=.1, angle_deg=1., rate_deg_s=1.)


def sample(f):
    """Measure the worst axis, not just pitch. Include lateral drift."""
    offset = f.position + [0., 0., f.initial_height]
    angles = np.degrees(f.angles)
    metrics = dict(position_m=math.hypot(*offset), speed_mps=math.hypot(*f.velocity),
                   angle_deg=max(abs(angles)), rate_deg_s=math.degrees(math.hypot(*f.rates)))
    return metrics, [f.time, *offset[:2], -offset[2], metrics["speed_mps"], *angles, metrics["rate_deg_s"]]


def trial(model, point, spec, output, limit_deg, stop=None):
    name, virtual, feedback, initial = spec
    record = dict(name=name, virtual=virtual, feedback=feedback, initial_deg=initial,
                  state="blocked", settled=False)
    if name == "release":
        f = rotary.RotorFlight(model, rotary.RELEASE)
        _, moment = f.loads()
        # Free release holds the same map cells at every step.
        commands = [f.main_n, f.tail_n, f.maps["main"].pitch[-1], f.maps["tail"].pitch[-1],
                    0., 0., 0., *moment, ""]
    else:
        if point is None:
            return dict(record, reason="No feasible force and yaw balance.")
        if not feedback and point["main_tilt_deg"] > limit_deg+1e-9:
            return dict(record, reason="Fixed lateral tilt exceeds the assumed bound.")
        try:
            f = HoverTrial(model, point, virtual=virtual, feedback=feedback, limit_deg=limit_deg)
        except ValueError as exc:
            return dict(record, reason=str(exc))
    f.angles = np.radians(initial)
    trace = output/(name+".csv")
    clips = Counter()
    last_outside = 0
    peak, _ = sample(f)
    final = peak.copy()
    record.update(state="complete", rpm=f.rpm)
    with trace.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(COLUMNS)
        for frame in range(1, HZ*SECONDS+1):
            if stop is not None and stop.is_set():
                record.update(state="cancelled", reason="Stopped by user")
                break
            try:
                f.step(1./HZ)
            except ValueError as exc:
                record.update(state="failed", reason=str(exc))
                break
            if name != "release":
                clips.update(f.clipped)
                commands = [f.main_n, f.tail_n, f.main["pitch_deg"], f.tail["pitch_deg"],
                            math.degrees(f.tilt), *f.lift[:2], *f.moment, " ".join(sorted(f.clipped))]
            final, state = sample(f)
            writer.writerow(state + commands)
            for key, value in final.items():
                peak[key] = max(peak[key], value)
                if value > TOLERANCE[key]:
                    last_outside = frame
            if f.halted:
                record.update(state="stopped", reason=f.halted)
                break
    record.update(time_s=round(f.time, 6), peak=peak, final=final, limited_steps=dict(clips),
                  trace=trace.name, trace_sha256=sha256(trace))
    if record["state"] == "complete" and last_outside <= (SECONDS-1)*HZ:
        record.update(settled=True, within_since_s=(last_outside+1)/HZ)
    return record


def headline(report):
    if report["cancelled"]:
        return "Hover trials cancelled."
    if report["blocked"]:
        return report["blocked"]
    rows = {r["name"]: r for r in report["trials"]}

    def verdict(name):
        row = rows[name]
        if row["state"] == "complete":
            return "settled" if row["settled"] else "drifted"
        return row["state"]

    return f"Disturbed input {verdict('input-disturbed')}. Virtual CG {verdict('virtual-hold')}."


def summary(report):
    lines = ["", "## Offline hover trials", "", headline(report), "",
             f"Feedback assumes instantaneous force changes and up to {report['limit_deg']:g} degrees of tilt.",
             "The virtual trials translate the mass distribution and hold central inertia fixed.",
             "All runs are still-air estimates. No ideal support moments or position constraints are active.", "",
             "| Trial | State | Seconds | Settled | Final distance (m) | Steps at tilt limit |",
             "| --- | --- | ---: | --- | ---: | ---: |"]
    for r in report["trials"]:
        distance = f"{r['final']['position_m']:.4f}" if "final" in r else "-"
        lines.append(f"| {r['name']} | {r['state']} | {r.get('time_s', '-')} | "
                     f"{'Yes' if r['settled'] else 'No'} | {distance} | "
                     f"{r.get('limited_steps', {}).get('cyclic', 0)} |")
    lines += ["", "Settled requires the entire final second inside all four numerical tolerances.",
              "Distance from start must be at most 0.25 m and speed at most 0.1 m/s.",
              "Each angle must be within 1 degree of zero and body rate at most 1 degree/s.",
              "The JSON report includes saturation counts, stop reasons and trace hashes.", ""]
    return "\n".join(lines)


def run(case, directory, *, main_rpm=None, tail_rpm=None, limit_deg=8., stop=None):
    number(limit_deg, "Assumed tilt in degrees", .01, 45)
    output = Path(directory)
    balance = hb.run(case, output, main_rpm=main_rpm, tail_rpm=tail_rpm)
    model = case.verify()["rotary"]
    report = dict(schema="skyfall-hover-trials/1", status="estimated-unvalidated",
                  case_sha256=case.digest, model_sha256=balance["model_sha256"],
                  hz=HZ, seconds=SECONDS, limit_deg=limit_deg, tolerances=TOLERANCE,
                  blocked=balance["blocked"], cancelled=False, trials=[])
    for spec in TRIALS:
        if stop is not None and stop.is_set():
            report["cancelled"] = True
            break
        row = trial(model, balance["balance"], spec, output, limit_deg, stop)
        report["trials"].append(row)
        if row["state"] == "cancelled":
            report["cancelled"] = True
            break
    write_json(output/"trials.json", report)
    with (output/"summary.md").open("a", encoding="utf-8") as stream:
        stream.write(summary(report))
    return report
