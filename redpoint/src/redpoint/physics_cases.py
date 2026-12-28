"""Repeatable native-engine cases. Numerical agreement is not aircraft validation."""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path
import platform

import jsbsim
import numpy as np

from .model import prepare, write_json
from .scenario import number

FT = .3048
FIELDS = ("t", "airspeed_mps", "altitude_m", "roll_rad", "pitch_rad", "yaw_rad",
          "p_rad_s", "q_rad_s", "r_rad_s", "alpha_deg", "beta_deg", "thrust_n",
          "elevator_rad", "aileron_rad", "rudder_rad")
PROPERTIES = ("velocities/vt-fps", "position/h-sl-meters", "attitude/phi-rad",
              "attitude/theta-rad", "attitude/psi-rad", "velocities/p-rad_sec",
              "velocities/q-rad_sec", "velocities/r-rad_sec", "aero/alpha-deg", "aero/beta-deg",
              "external_reactions/edf/magnitude", "fcs/elevator-pos-rad", "fcs/aileron-pos-rad",
              "fcs/rudder-pos-rad")


def engine(run, dt):
    p = json.loads((Path(run) / "sim/model_resolved.json").read_text())
    f = jsbsim.FGFDMExec(str(Path(run) / "jsbsim_root"))
    f.set_debug_level(0)
    # Discrete FCS filters calculate coefficients when the model is loaded.
    f.set_dt(dt)
    if not f.load_model(p["name"]): raise RuntimeError("JSBSim could not load aircraft")
    return f, p


def initialize(f, p, *, speed=25., altitude=1000., alpha=5., elevator=.2, throttle=.1, gamma=0.):
    h = p["environment"]["home"]
    for key, value in {"lat-geod-deg": h["lat"], "long-gc-deg": h["lon"],
                       "terrain-elevation-ft": h["alt_m"] / FT, "h-sl-ft": altitude / FT,
                       "vt-fps": speed / FT, "alpha-deg": alpha, "gamma-deg": gamma,
                       "psi-true-deg": 0., "phi-deg": 0., "beta-deg": 0.}.items():
        f["ic/" + key] = value
    f["fcs/elevator-cmd-norm"] = elevator
    f["fcs/aileron-cmd-norm"] = f["fcs/rudder-cmd-norm"] = 0.
    f["edf/throttle-cmd-norm"] = throttle
    # Hold the same IC while settling the actual actuator/filter states. The
    # inherited filter executes during RunIC; stop on observed state convergence.
    previous = None
    for _ in range(10000):
        if not f.run_ic(): raise RuntimeError("JSBSim initial condition failed")
        state = (f["propulsion/edf-throttle"], f["fcs/elevator-pos-rad"])
        target = math.radians(p["controls"]["elevator"]["max_deg"]) * elevator
        if (previous is not None and max(abs(a-b) for a,b in zip(state, previous)) < 1e-12
                and abs(state[0] - throttle) < 1e-8 and abs(state[1] - target) < 1e-6):
            return
        previous = state
    raise RuntimeError("Actuator/filter steady state did not settle")


def trim(run, speed, altitude, *, glide=False):
    """Solve longitudinal body acceleration and pitch acceleration residuals."""
    f, p = engine(run, .004)
    x = np.array([5., .2, -5. if glide else .15])
    lower = np.array([-19., -1., -35. if glide else 0.])
    upper = np.array([39., 1., 0. if glide else 1.])
    def evaluate(v):
        initialize(f, p, speed=speed, altitude=altitude, alpha=v[0], elevator=v[1],
                   throttle=0. if glide else v[2], gamma=v[2] if glide else 0.)
        return np.array([f["accelerations/udot-ft_sec2"] * FT,
                         f["accelerations/wdot-ft_sec2"] * FT,
                         f["accelerations/qdot-rad_sec2"]])
    residual = evaluate(x)
    for _ in range(35):
        if max(abs(residual)) < 1e-5: break
        steps = [1e-3, 1e-4, 1e-3 if glide else 1e-4]
        jac = np.column_stack([(evaluate(x + np.eye(3)[i]*step) - residual) / step
                               for i, step in enumerate(steps)])
        delta = np.linalg.lstsq(jac, -residual, rcond=None)[0]
        improved = False
        for scale in (1., .5, .25, .1, .03):
            trial = np.clip(x + delta*scale, lower, upper)
            result = evaluate(trial)
            if np.linalg.norm(result) < np.linalg.norm(residual):
                x, residual, improved = trial, result, True
                break
        if not improved: break
    return dict(status="converged" if max(abs(residual)) < 1e-4 else "not-converged",
                alpha_deg=float(x[0]), elevator_norm=float(x[1]),
                throttle_norm=0. if glide else float(x[2]), gamma_deg=float(x[2]) if glide else 0.,
                residual_udot_mps2=float(residual[0]), residual_wdot_mps2=float(residual[1]),
                residual_qdot_radps2=float(residual[2]))


def sample(f):
    row = [f.get_sim_time(), *[f[x] for x in PROPERTIES]]
    row[1] *= FT
    row[12] *= 4.4482216
    if not all(math.isfinite(x) for x in row): raise RuntimeError("Nonfinite benchmark state")
    return row


def trajectory(run, equilibrium, case, dt, duration, speed, altitude):
    f, p = engine(run, dt)
    initialize(f, p, speed=speed, altitude=altitude, alpha=equilibrium["alpha_deg"],
               elevator=equilibrium["elevator_norm"], throttle=equilibrium["throttle_norm"],
               gamma=equilibrium["gamma_deg"])
    from .physics_runtime import check_envelope
    scenario = json.loads((Path(run)/"scenario.json").read_text())
    definition = scenario.get("aircraft_definition")
    check_envelope(f, definition, p["reference"]["cbar_m"])
    rows = [sample(f)]
    commands = {"pitch": ("fcs/elevator-cmd-norm", equilibrium["elevator_norm"] + .02),
                "roll": ("fcs/aileron-cmd-norm", .02), "yaw": ("fcs/rudder-cmd-norm", .02),
                "thrust": ("edf/throttle-cmd-norm", min(1., equilibrium["throttle_norm"] + .1))}
    total = round(duration/dt)
    for i in range(total):
        if i*dt >= .48 and case in commands: f[commands[case][0]] = commands[case][1]
        if not f.run(): raise RuntimeError("JSBSim stopped during physics case")
        check_envelope(f, definition, p["reference"]["cbar_m"])
        if (i+1) % round(.04/dt) == 0: rows.append(sample(f))
    return rows


def run_cases(scenario, output, *, speed=25., altitude=1000., duration=2.):
    number(speed, "case speed", 5, 150)
    number(altitude, "case altitude MSL", 100, 10000)
    number(duration, "case duration", 1, 10)
    if abs(duration/.04 - round(duration/.04)) > 1e-8:
        raise ValueError("Case duration must be a multiple of 0.04 s")
    output = Path(output)
    run = prepare(scenario, output)
    report = dict(schema_version=1, kind="redpoint-physics-cases", status="failed",
                  aircraft_accuracy="unvalidated", python=platform.python_version(),
                  jsbsim=jsbsim.__version__, speed_mps=speed, altitude_msl_m=altitude,
                  duration_s=duration, source_run=json.loads((run/"run.json").read_text()),
                  environment="Still standard atmosphere; isolated from native mission weather",
                  cases={}, limitations=["Numerical comparisons do not validate aircraft coefficients.",
                  "Longitudinal trim leaves lateral accelerations untrimmed."])
    write_json(run/"physics-cases.json", report)
    try:
        level, glide = trim(run, speed, altitude), trim(run, speed, altitude, glide=True)
        report.update(level_trim=level, glide_trim=glide)
        if level["status"] != "converged" or glide["status"] != "converged":
            report["status"] = "inconclusive"
            return report
        report["status"] = "passed"
        for case in ("trim", "glide", "pitch", "roll", "yaw", "thrust"):
            trajectories = []
            for hz in (125, 250, 500):
                rows = trajectory(run, glide if case == "glide" else level, case, 1/hz, duration, speed, altitude)
                path = run/f"{case}-{hz}hz.csv"
                with path.open("x", newline="") as stream:
                    writer = csv.writer(stream); writer.writerow(FIELDS); writer.writerows(rows)
                trajectories.append(np.array(rows))
            # Compare equal simulation timestamps, never row-match unequal clocks.
            if any(not np.allclose(x[:, 0], trajectories[0][:, 0], atol=1e-9, rtol=0) for x in trajectories):
                raise RuntimeError("Refinement clocks differ")
            indices = [1, 2, 3, 4, 5, 6, 7, 8]
            limits = np.array([.1, .1, .005, .005, .005, .02, .02, .02])
            errors = []
            for a, b in zip(trajectories, trajectories[1:]):
                difference = a[:, indices] - b[:, indices]
                difference[:, 2:5] = (difference[:, 2:5] + math.pi) % (2*math.pi) - math.pi
                errors.append(np.max(np.abs(difference), axis=0))
            passed = bool(np.all(errors[1] <= limits))
            report["cases"][case] = dict(status="passed" if passed else "failed",
                compared_fields=[FIELDS[i] for i in indices], limits=limits.tolist(),
                max_abs_125_vs_250=errors[0].tolist(), max_abs_250_vs_500=errors[1].tolist(),
                traces=[f"{case}-{hz}hz.csv" for hz in (125, 250, 500)])
            if not passed: report["status"] = "failed"
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        fig = Figure(figsize=(11, 8)); FigureCanvasAgg(fig)
        for index, case in enumerate(report["cases"]):
            ax = fig.add_subplot(3, 2, index+1)
            column = 1 if case in ("trim", "glide", "thrust") else {"pitch":7, "roll":6, "yaw":8}[case]
            for hz in (125, 250, 500):
                values = np.genfromtxt(run/f"{case}-{hz}hz.csv", delimiter=",", skip_header=1)
                ax.plot(values[:,0], values[:,column], label=f"{hz} Hz")
            ax.set(title=case, xlabel="Time (s)", ylabel=FIELDS[column]); ax.grid(True); ax.legend(fontsize=7)
        fig.tight_layout(); fig.savefig(run/"physics-cases.png", dpi=130)
        return report
    except Exception as exc:
        report.update(status="failed", error=str(exc))
        raise
    finally:
        write_json(run/"physics-cases.json", report)
