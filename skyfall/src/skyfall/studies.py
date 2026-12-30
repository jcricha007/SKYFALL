"""Repeatable, isolated response studies. No SITL, UI automation or hardware."""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path
import random
import tempfile

from . import aircraft_definition as aircraft
from . import rotary
from .engineering_inputs import validate_snapshot
from .flight_case import FIXED, ROTARY, no_commands
from .model import prepare, resolve, write_json
from .scenario import number, validate_scenario
from .visual_identity import sha256

SCHEMA = "skyfall-study/1"
DURATION = 2.
METRICS = ("duration_s", "peak_rate_deg_s", "peak_tilt_deg", "height_change_m", "final_speed_mps")


def plan(kind, seed=1, samples=4):
    if kind not in (FIXED, ROTARY) or type(seed) is not int or type(samples) is not int or not 0 <= samples <= 100:
        raise ValueError("Select a flight model, integer seed and 0 to 100 Monte Carlo samples.")
    fixed = kind == FIXED
    rows = []

    def add(name, mass=1., cg=0., speed=1., event="none"):
        rows.append(dict(id=name, mass_factor=mass, cg_shift_mm=cg, speed_factor=speed, event=event))

    add("baseline")
    for sign, label in ((-1,"low"),(1,"high")):
        add("mass-"+label, mass=1.+.05*sign)
        add("cg-"+label, cg=5.*sign)
        if fixed:
            add("speed-"+label, speed=1.+.1*sign)
    if fixed:
        for axis in ("pitch", "roll", "yaw"):
            add(axis+"-doublet", event=axis)
        add("throttle-cut", event="throttle-cut")
    else:
        for drive in ("main","tail"):
            add(drive+"-loss", event=drive+"-loss")
    rng = random.Random(seed)
    for i in range(samples):
        add(f"draw-{i:03d}", rng.uniform(.95,1.05), rng.uniform(-5.,5.),
            rng.uniform(.9,1.1) if fixed else 1.)
    return rows


def scale_inertia(tensor, factor):
    return [[x * factor for x in row] for row in tensor]


def fixed_case(scenario, spec, directory, speed, trims, info):
    """Scale all component masses uniformly and translate the mass system as a unit."""
    from .physics_cases import engine, initialize, trim, sample
    from .physics_runtime import check_envelope

    definition = aircraft.capture(scenario)
    mass = definition["mass"]
    scale = spec["mass_factor"]
    if scale != 1. or spec["cg_shift_mm"]:
        mass["mass_kg"] *= scale
        mass["inertia_body_kgm2"] = scale_inertia(mass["inertia_body_kgm2"], scale)
        mass["cg_structural_m"][0] += .001 * spec["cg_shift_mm"]
        definition["sources"]["mass"] = dict(status="assumed", reference="Hypothetical study variation")
    variant = aircraft.attach(scenario, definition)
    # Only the private, validated derivative is unbound from the input snapshot.
    variant.pop("engineering_inputs", None)
    run = prepare(variant, directory)
    dt = .004
    f, model = engine(run, dt)
    altitude = model["environment"]["home"]["alt_m"] + 100.
    v = number(speed * spec["speed_factor"], "test speed", 1., 500.)
    key = (scale, spec["cg_shift_mm"], v)
    if key not in trims:
        trims[key] = trim(run,v,altitude)
    point = trims[key]
    info.update(trim=point, speed_mps=v, altitude_msl_m=altitude)
    if point["status"] != "converged":
        raise ValueError("Longitudinal trim did not converge")
    initialize(f,model,speed=v,altitude=altitude,alpha=point["alpha_deg"],
               throttle=point["throttle_norm"],elevator=point["elevator_norm"])
    command = {"pitch":"elevator","roll":"aileron","yaw":"rudder"}.get(spec["event"])
    baseline = point["elevator_norm"] if command=="elevator" else 0.
    if command and abs(baseline) > .98:
        raise ValueError("Insufficient control travel for a symmetric doublet")
    chord = model["reference"]["cbar_m"]
    for step in range(501):
        check_envelope(f,definition,chord)
        row = sample(f)
        if step % 5 == 0:
            yield (step*dt, row[2]-altitude, row[1], *map(math.degrees,row[3:5]),
                   *map(math.degrees,row[6:9]))
        if step == 500:
            break
        if command:
            pulse = .02 if 120 <= step < 170 else -.02 if 170 <= step < 220 else 0.
            f[f"fcs/{command}-cmd-norm"] = baseline+pulse
        if step == 120 and spec["event"] == "throttle-cut":
            f["edf/throttle-cmd-norm"] = 0.
        if not f.run():
            raise RuntimeError("JSBSim stopped")


def rotary_case(model, spec, info):
    from copy import deepcopy
    model = deepcopy(model)
    # The parent was verified in run(). A perturbed copy is hypothetical.
    model.pop("mass_calibration", None)
    model["mass_kg"] *= spec["mass_factor"]
    model["inertia_frd_kg_m2"] = scale_inertia(model["inertia_frd_kg_m2"], spec["mass_factor"])
    model["cg_mm"][0] += spec["cg_shift_mm"]
    # Every study uses the same unassisted release. A load reduction changes
    # only this run's private maps, including both torque and thrust.
    flight = rotary.RotorFlight(model,rotary.RELEASE)
    info.update(profile=rotary.RELEASE, assisted=False, event_applied=False)
    for step in range(401):
        if step%4 == 0 or flight.halted:
            yield (flight.time, -flight.position[2]-flight.initial_height,
                   math.hypot(*flight.velocity), *map(math.degrees,flight.angles[:2]),
                   *map(math.degrees,flight.rates))
        if flight.halted:
            raise ValueError(flight.halted)
        if step==400:
            break
        if step==10 and spec["event"]!="none":
            drive = spec["event"].split("-")[0]
            table = flight.maps[drive].data
            for key, pair in table.items():
                table[key] = tuple(.5 * x for x in pair)
            info["event_applied"] = True
        flight.step(.005)


CHANNELS = ("time_s","height_change_m","speed_mps","roll_deg","pitch_deg","p_deg_s","q_deg_s","r_deg_s")


def metrics(trace):
    return dict(duration_s=trace[-1][0], peak_rate_deg_s=max(math.hypot(*x[5:]) for x in trace),
                peak_tilt_deg=max(math.degrees(math.acos(math.cos(math.radians(x[3]))*
                                                    math.cos(math.radians(x[4])))) for x in trace),
                height_change_m=trace[-1][1], final_speed_mps=trace[-1][2])


def run(case, output, *, samples=4, seed=1, speed=None, stop=None):
    data = case.verify()
    kind = data["kind"]
    variants = plan(kind, seed, samples)
    if kind == FIXED:
        scenario = data["scenario"]
        if no_commands(scenario) != scenario or scenario.get("flight_environment") or scenario.get("fault_schedule"):
            raise ValueError("Build an offline still-air case without weather or scheduled faults.")
        validate_scenario(scenario)
        validate_snapshot(scenario)
        model, _ = resolve(scenario)
        if any(model["environment"]["wind_mps"]):
            raise ValueError("Select zero wind for response studies.")
        if speed is None:
            speed = data.get("trim",{}).get("speed_mps",data.get("trim_speed_mps",25.))
        number(speed,"speed",1,500)
    else:
        rotary.validate(data["rotary"])
        if speed is not None:
            raise ValueError("Release studies do not use fixed-wing airspeed.")
    folder = Path(output)
    folder.mkdir(parents=True,exist_ok=False)
    results = []
    report = dict(schema=SCHEMA,kind=kind,case_sha256=case.digest,mesh_sha256=data["mesh_sha256"],
                  aircraft=data["aircraft"],source_pins=data["source_pins"],planned=variants,
                  state="running",seed=seed,results=results,requested_duration_s=DURATION,
                  speed_mps=speed,accuracy="estimated-unvalidated",
                  fallback=[p["label"] for p in data["params"] if p["state"]=="Fallback"])
    write_json(folder/"report.json",report)
    trims = {}
    with (folder/"summary.csv").open("x",newline="",encoding="utf8") as overview:
        writer = csv.DictWriter(overview,["id","status",*METRICS])
        writer.writeheader()
        for spec in variants:
            if stop and stop.is_set():
                break
            name = spec["id"]
            item = dict(id=name,status="complete")
            trace = []
            with tempfile.TemporaryDirectory(dir=folder) as scratch:
                rows = (fixed_case(scenario,spec,Path(scratch)/"sim",speed,trims,item) if kind==FIXED
                        else rotary_case(data["rotary"],spec,item))
                try:
                    for row in rows:
                        if not all(math.isfinite(x) for x in row):
                            raise ValueError("Nonfinite dynamics")
                        trace.append(row)
                        if stop and stop.is_set():
                            item["status"] = "cancelled"
                            break
                except (ValueError, RuntimeError, ArithmeticError) as exc:
                    item.update(status="incomplete",reason=str(exc))
                finally:
                    rows.close()
            if trace:
                item.update(metrics(trace))
                path = folder/(name+".csv")
                with path.open("x",newline="",encoding="ascii") as stream:
                    table = csv.writer(stream)
                    table.writerow(CHANNELS)
                    table.writerows(trace)
                item["trace_sha256"] = sha256(path)
            results.append(item)
            writer.writerow({key:item.get(key) for key in writer.fieldnames})
            overview.flush()
            write_json(folder/"report.json",report)
    report["complete"] = sum(x["status"]=="complete" for x in results)
    report["state"] = ("cancelled" if len(results)<len(variants) or any(
        x["status"]=="cancelled" for x in results) else
        "complete" if report["complete"]==len(variants) else "partial")
    write_json(folder/"report.json",report)
    return report

def compare(first, second):
    """Exclude interrupted and mismatched tests from numerical differences."""
    a, b = (json.loads((Path(root)/"report.json").read_bytes()) for root in (first,second))
    if (a["schema"]!=SCHEMA or b["schema"]!=SCHEMA or
            any(a[key]!=b[key] for key in ("kind","planned","speed_mps","requested_duration_s"))):
        raise ValueError("Use the same study plan, aircraft class and nominal speed.")
    left, right = ({r["id"]:r for r in doc["results"]} for doc in (a,b))
    results = []
    for variant in a["planned"]:
        key = variant["id"]
        x,y = (index.get(key,{"status":"not run"}) for index in (left,right))
        change = dict(id=key,before=x["status"],after=y["status"])
        if x["status"]==y["status"]=="complete" and x["duration_s"]==y["duration_s"]:
            change["delta"] = {k:number(y[k],k)-number(x[k],k) for k in METRICS}
        results.append(change)
    return dict(before=a["case_sha256"],after=b["case_sha256"],changes=results,
                accuracy="estimated-unvalidated")


def correlate(folder, name, measured):
    """Measured times must be aligned to the same maneuver clock; no fitting."""
    import bisect
    from io import StringIO
    from .flight_cad import pin
    from .producer_inputs import read
    folder = Path(folder)
    report = json.loads((folder/"report.json").read_bytes())
    if (report["schema"]!=SCHEMA or name not in {p["id"] for p in plan(report["kind"],0,100)}):
        raise ValueError("Unrecognized study or maneuver.")
    item = next((r for r in report["results"] if r["id"]==name),None)
    trace = folder/(name+".csv")
    if (not item or item["status"]!="complete" or sha256(trace)!=item["trace_sha256"]):
        raise ValueError("Use an intact, completed simulation trace.")
    with trace.open(encoding="ascii",newline="") as stream:
        source = list(csv.DictReader(stream))
    clock = [float(x["time_s"]) for x in source]
    raw = read(Path(measured),8<<20)
    rows = csv.reader(StringIO(raw.decode("utf-8-sig")),strict=True)
    keys = next(rows,[])
    if (len(keys)<2 or keys[0]!="time_s" or len(keys)!=len(set(keys))
            or not set(keys).issubset(CHANNELS)):
        raise ValueError("Use time_s followed by one or more named trace channels in the same units.")
    residuals = {k:[] for k in keys[1:]}
    last = None
    for row in rows:
        if len(row)!=len(keys):
            raise ValueError("Measured columns do not match header.")
        t = number(float(row[0]),"measurement time",clock[0],clock[-1])
        if last is not None and t<=last:
            raise ValueError("Measured timestamps must increase.")
        last = t
        i = max(1, bisect.bisect_left(clock,t))
        fraction = (t-clock[i-1])/(clock[i]-clock[i-1])
        for k,raw_value in zip(keys[1:],row[1:]):
            a,b = float(source[i-1][k]),float(source[i][k])
            residuals[k].append(a+(b-a)*fraction-number(float(raw_value),k))
    if len(residuals[keys[1]])<2:
        raise ValueError("At least two aligned measurements required.")
    result = {}
    for k,errors in residuals.items():
        result[k] = dict(count=len(errors),bias=math.fsum(errors)/len(errors),
                         rmse=math.hypot(*errors)/math.sqrt(len(errors)),max_abs=max(map(abs,errors)))
    return dict(case_sha256=report["case_sha256"],trace_sha256=item["trace_sha256"],
                reference_sha256=pin(raw),maneuver=name,channels=result,
                residual="simulation minus supplied measurements",accuracy="unvalidated")
