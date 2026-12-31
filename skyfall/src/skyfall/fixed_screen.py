"""Trim and piloted still-air JSBSim flights independent of an autopilot."""
from __future__ import annotations

from contextlib import ExitStack
import json
import math
from pathlib import Path
import time

from .model import prepare, write_json
from .physics_runtime import check_envelope
from .protocol import Pose
from .session import report


def equilibrium(directory, scenario, speed=25.):
    from .physics_cases import trim
    if scenario.get("flight_environment") or scenario.get("fault_schedule"):
        raise ValueError("Use the ArduPlane mission for weather and faults.")
    model = json.loads((Path(directory)/"sim/model_resolved.json").read_bytes())
    if any(model["environment"]["wind_mps"]):
        raise ValueError("Trim screening requires zero wind. Use the ArduPlane mission for wind.")
    altitude = model["environment"]["home"]["alt_m"] + 100.
    result = trim(directory, speed, altitude)
    if result["status"] != "converged":
        raise ValueError(f"JSBSim could not trim this aircraft at {speed:g} m/s. Check mass, CG, thrust and aerodynamic data.")
    return dict(result, speed_mps=speed, altitude_msl_m=altitude)


def fly(scenario, point, run, stop, receive, *, realtime=True, pilot=None, finish=None, pause=None):
    from .physics_cases import engine, initialize
    run = prepare(scenario, run)
    meta = json.loads((run/"run.json").read_bytes())
    meta.update(mode="jsbsim-trim", trim=point, autopilot="offline", state="running")
    if pilot is not None:
        from .freeflight import RATES
        meta.update(mode="freeflight", input_source=pilot.source, control_rate=pilot.rate,
                    air_start=True)
    write_json(run/"run.json", meta)
    try:
        f, model = engine(run, .004)
        initialize(f, model, speed=point["speed_mps"], altitude=point["altitude_msl_m"],
                   alpha=point["alpha_deg"], elevator=point["elevator_norm"],
                   throttle=point["throttle_norm"])
        home = model["environment"]["home"]
        deadline = time.monotonic()
        with ExitStack() as files:
            out = files.enter_context((run/"poses.jsonl").open("x"))
            if pilot is not None:
                log = files.enter_context((run/"controls.jsonl").open("x"))
            for step in range(1, round(scenario["duration_s"]*250)+1):
                if stop.is_set():
                    break
                if pilot is not None and step % 5 == 1:
                    # Only simulation time advances the flight. Never catch up paused time.
                    sticks, timing = pilot.command()
                    held = sticks is None
                    if held and pause:
                        pause(True)
                    while sticks is None and not stop.wait(.02):
                        sticks, timing = pilot.command()
                    if stop.is_set():
                        break
                    if held:
                        deadline = time.monotonic()
                        if pause:
                            pause(False)
                    aileron, elevator, rudder, throttle = sticks.commands(
                        point["elevator_norm"], RATES[pilot.rate])
                    f["fcs/aileron-cmd-norm"] = aileron
                    f["fcs/elevator-cmd-norm"] = elevator
                    f["fcs/rudder-cmd-norm"] = rudder
                    f["edf/throttle-cmd-norm"] = throttle
                    timing["applied_ns"] = time.perf_counter_ns()
                if not f.run():
                    raise RuntimeError("JSBSim stopped during flight.")
                check_envelope(f, scenario.get("aircraft_definition"), model["reference"]["cbar_m"])
                if step % 5:
                    continue
                controls = [f[f"fcs/{name}-pos-rad"]/math.radians(model["controls"][name]["max_deg"])
                            for name in ("aileron", "elevator", "rudder")]
                pose = Pose(f.get_sim_time(), (f["position/lat-geod-deg"]-home["lat"])*111319.5,
                            (f["position/long-gc-deg"]-home["lon"])*111319.5*math.cos(math.radians(home["lat"])),
                            home["alt_m"]-f["position/h-sl-meters"], f["attitude/phi-rad"],
                            f["attitude/theta-rad"], f["attitude/psi-rad"], f["velocities/vt-fps"]*.3048,
                            *controls, f["propulsion/edf-throttle"], 2)
                if pose.down >= 0:
                    if pilot is None:
                        raise RuntimeError("Trimmed flight reached ground level.")
                    from dataclasses import replace
                    pose = replace(pose, down=0., phase=3)
                    meta["end_reason"] = "ground-contact"
                Pose.decode(pose.encode())
                out.write(json.dumps(pose.dict(), allow_nan=False)+"\n")
                sent_ns = receive(pose)
                if pilot is not None:
                    if type(sent_ns) is int:
                        timing["pose_sent_ns"] = sent_ns
                    log.write(json.dumps(dict(t=pose.t, roll=sticks.roll, pitch=sticks.pitch,
                        yaw=sticks.yaw, throttle=throttle, aileron_cmd=aileron,
                        elevator_cmd=elevator, rudder_cmd=rudder, timing=timing), allow_nan=False)+"\n")
                if pose.phase == 3 or step == round(scenario['duration_s']*250):
                    break
                if realtime:
                    now = time.monotonic()
                    deadline = max(now, deadline+.02)
                    stop.wait(deadline-now)
        meta["state"] = "stopped" if stop.is_set() else "completed"
    except Exception:
        meta["state"] = "failed"
        raise
    finally:
        if pilot is not None:
            meta["pauses"] = pilot.status()[2]
            pilot.close()
        try:
            if finish:
                finish()
        finally:
            write_json(run/"run.json", meta)
            report(run)
    return run
