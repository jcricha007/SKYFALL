"""A straight, still-air JSBSim flight independent of an autopilot installation."""
from __future__ import annotations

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


def fly(scenario, point, run, stop, receive, *, realtime=True):
    from .physics_cases import engine, initialize
    run = prepare(scenario, run)
    meta = json.loads((run/"run.json").read_bytes())
    meta.update(mode="jsbsim-trim", trim=point, autopilot="offline", state="running")
    write_json(run/"run.json", meta)
    try:
        f, model = engine(run, .004)
        initialize(f, model, speed=point["speed_mps"], altitude=point["altitude_msl_m"],
                   alpha=point["alpha_deg"], elevator=point["elevator_norm"],
                   throttle=point["throttle_norm"])
        home = model["environment"]["home"]
        start = time.monotonic()
        with (run/"poses.jsonl").open("x") as out:
            for step in range(1, round(scenario["duration_s"]*250)+1):
                if stop.is_set():
                    break
                if not f.run():
                    raise RuntimeError("JSBSim stopped during trimmed flight.")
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
                    raise RuntimeError("Trimmed flight reached ground level.")
                Pose.decode(pose.encode())
                out.write(json.dumps(pose.dict(), allow_nan=False)+"\n")
                receive(pose)
                if realtime:
                    stop.wait(max(0., start+pose.t-time.monotonic()))
        meta["state"] = "stopped" if stop.is_set() else "completed"
    except Exception:
        meta["state"] = "failed"
        raise
    finally:
        write_json(run/"run.json", meta)
        report(run)
    return run
