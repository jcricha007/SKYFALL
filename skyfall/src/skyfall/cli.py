from __future__ import annotations
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from .inspection import inspect_run
from .flight_events import inspect_flight_events
from .assessment import assess_run, load_profile, save_assessment
from .model import prepare
from .scenario import default_scenario, load_scenario
from .session import doctor, report, run_session
from .sitl_link import connect_scenario, local_sitl_scenario
from .telemetry import replay


def run_path():
    root = Path(os.getenv("SKYFALL_RUNS") or os.getenv("REDPOINT_RUNS") or Path.home() / "SKYFALL" / "runs")
    return root / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")


def _print_inspection_brief(result):
    print("Saved evidence is consistent." if result["consistent"] else "Saved evidence did not pass inspection.")
    recording = result.get("recording")
    if recording is not None:
        print(f"Recorded samples: {recording['samples']}; duration: {recording['elapsed_s']:.6g} s.")
    elif result["consistent"]:
        print("No recording was saved for this prepared run.")
    for issue in result["issues"]:
        print(f"- [{issue['code']}] {issue['message']}")
    print("Checks saved-file consistency only; no flight or engineering qualification.")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv: argv = ["desktop"]
    if argv[0] == "cayley-lab":
        from .cayley_lab import main as cayley_main
        return cayley_main(argv[1:])
    ap = argparse.ArgumentParser(prog="skyfall", description="SKYFALL standalone simulation workbench")
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("cayley-lab", help="Open the independent Cayley reference browser lab; offline by default")
    init = sub.add_parser("init", help="Create an editable JSON scenario")
    init.add_argument("path")
    startup = sub.add_parser("check-sitl", help="Run --help on configured local simulators without starting a flight")
    startup.add_argument("--vehicle", choices=("ArduPlane", "ArduHeli", "both"), default="both")
    for name in ("doctor", "prepare", "run", "smoke"):
        command = sub.add_parser(name)
        command.add_argument("--scenario")
        if name != "doctor": command.add_argument("--output", type=Path)
        if name == "run": command.add_argument("--fly", action="store_true", help="Upload mission and start normal armed AUTO in SITL")
    connect = sub.add_parser("connect", help="Connect local ArduPlane SITL and JSBSim without loading a mission")
    connect.add_argument("--scenario", help="Optional scenario with local runtime paths")
    connect.add_argument("--output", type=Path, help="New session directory")
    rp = sub.add_parser("replay")
    rp.add_argument("recording", type=Path)
    rp.add_argument("--speed", type=float, default=1)
    rp.add_argument("--viewer-scenario", help="Launch owned Unreal replay using these local runtime paths")
    rp.add_argument("--output", type=Path)
    rep = sub.add_parser("report")
    rep.add_argument("run", type=Path)
    inspect = sub.add_parser("inspect", help="Read-only saved-run consistency inspection (not validation)")
    inspect.add_argument("run", type=Path, help="Saved run directory or its run.json file")
    inspect.add_argument("--brief", action="store_true", help="Show a human-readable summary instead of JSON")
    inspect.add_argument("--output", type=Path, help="Save a NEW JSON copy outside the inspected directory")
    wind = sub.add_parser("wind-check", help="Compare true airspeed with ground velocity minus steady wind in a stopped run")
    wind.add_argument("run", type=Path)
    events = sub.add_parser("flight-events", help="Inspect stopped native mission/process observations (not flight acceptance)")
    events.add_argument("run", type=Path)
    assess = sub.add_parser("assess", help="Assess a saved native flight against explicit limits (not model validation)")
    assess.add_argument("run", type=Path)
    assess.add_argument("--profile", type=Path, help="JSON limits; default is the packaged example box-flight profile")
    assess.add_argument("--output", type=Path, help="New report outside the source run; no overwrite")
    campaign = sub.add_parser("campaign", help="Run a Stop trial followed by repeated fresh SITL missions")
    campaign.add_argument("--scenario", required=True, help="Configured local native scenario")
    campaign.add_argument("--output", type=Path, help="New campaign directory; no overwrite")
    campaign.add_argument("--profile", type=Path, help="Declared flight limits; defaults to the packaged example")
    campaign.add_argument("--repeats", type=int, default=2, help="Number of complete flights, 2–10")
    campaign.add_argument("--stop-after", type=float, default=5., help="Simulation seconds before the initial Stop trial")
    profile_init = sub.add_parser("profile-init", help="Write an editable example flight assessment profile")
    profile_init.add_argument("path", type=Path)
    desktop_parser = sub.add_parser("desktop")
    desktop_parser.add_argument("--scenario", help="Open the workbench with a configured scenario")
    desktop_parser.add_argument("--workspace", type=Path, help="Open a received engineering workspace in the same app")
    receive = sub.add_parser("helix-receive", aliases=["prism-receive"], help="Receive a HELIX handoff and write an acknowledgment receipt")
    receive.add_argument("handoff", type=Path)
    receive.add_argument("--output", type=Path, required=True)
    engineering = sub.add_parser("engineering", help="Open the Engineering page in the unified SKYFALL app")
    engineering.add_argument("--workspace", type=Path, help="Previously received handoff workspace")
    aircraft = sub.add_parser("aircraft-capture", help="Capture effective native inputs into a SKYFALL aircraft definition")
    aircraft.add_argument("path", type=Path)
    aircraft.add_argument("--scenario")
    bind = sub.add_parser("aircraft-attach", help="Freeze an aircraft definition into a new scenario")
    bind.add_argument("definition", type=Path)
    bind.add_argument("output", type=Path)
    bind.add_argument("--scenario")
    physics = sub.add_parser("physics-cases", help="Native trim/glide/control/time-step comparisons; not aircraft validation")
    physics.add_argument("--scenario")
    physics.add_argument("--output", type=Path)
    physics.add_argument("--speed", type=float, default=25.)
    physics.add_argument("--altitude", type=float, default=1000.)
    environment = sub.add_parser('environment-init',help='Write explicit weather/sensor settings into a new scenario')
    environment.add_argument('output',type=Path)
    environment.add_argument('--scenario')
    correlation_init = sub.add_parser('correlation-init',help='Write an editable reference comparison profile')
    correlation_init.add_argument('output',type=Path)
    correlation = sub.add_parser('correlate',help='Compare a stopped run with a declared reference CSV')
    correlation.add_argument('run',type=Path)
    correlation.add_argument('measurement',type=Path)
    correlation.add_argument('--profile',required=True,type=Path)
    correlation.add_argument('--output',type=Path)
    inputs = sub.add_parser("engineering-compile", help="Freeze optional CAD/aero/structures mappings into a new flight scenario")
    inputs.add_argument("bundle", type=Path)
    inputs.add_argument("output", type=Path)
    inputs.add_argument("--scenario")
    fidelity = sub.add_parser("engineering-fidelity", help="Review mapped and baseline capabilities without starting a flight")
    fidelity.add_argument("--scenario", required=True)
    weather = sub.add_parser("weather-fetch", help="Fetch a frozen ERA5 day from Open-Meteo (network required)")
    weather.add_argument("output", type=Path)
    weather.add_argument("--latitude", type=float, required=True)
    weather.add_argument("--longitude", type=float, required=True)
    weather.add_argument("--date", required=True)
    weather.add_argument("--hour", type=int, required=True, help="Selected UTC hour, 0-23; held constant in flight")
    weather_attach = sub.add_parser("weather-attach", help="Attach a saved weather snapshot offline")
    weather_attach.add_argument("snapshot", type=Path)
    weather_attach.add_argument("output", type=Path)
    weather_attach.add_argument("--scenario")
    forecast = sub.add_parser('forecast-fetch', help='Explicitly fetch frozen GFS forecast (sends coordinates to Open-Meteo)')
    forecast.add_argument('output', type=Path)
    forecast.add_argument('--latitude', type=float, required=True)
    forecast.add_argument('--longitude', type=float, required=True)
    forecast.add_argument('--sample-utc', required=True, help='Hourly ISO UTC timestamp, e.g. 2026-11-11T12:00Z')
    forecast_attach = sub.add_parser('forecast-attach', help='Attach a frozen GFS snapshot offline')
    forecast_attach.add_argument('snapshot', type=Path)
    forecast_attach.add_argument('output', type=Path)
    forecast_attach.add_argument('--scenario')
    a = ap.parse_args(argv)
    try:
        if a.command == "check-sitl":
            from .sitl_runtime import check_runtimes
            result = check_runtimes(a.vehicle)
            print(json.dumps(result, indent=2))
            return int(not result["passed"])
        if a.command == 'forecast-fetch':
            from .forecast_weather import fetch
            if a.output.exists(): raise ValueError('Output already exists')
            result=fetch(a.latitude, a.longitude, a.sample_utc)
            with a.output.open('x', encoding='utf-8') as stream: json.dump(result, stream, indent=2, allow_nan=False)
            print(a.output)
            return 0
        if a.command == 'forecast-attach':
            from .forecast_weather import attach, load
            result=attach(load_scenario(a.scenario), load(a.snapshot))
            with a.output.open('x', encoding='utf-8') as stream: json.dump(result, stream, indent=2, allow_nan=False)
            print(a.output)
            return 0
        if a.command == "weather-fetch":
            from .historical_weather import fetch
            if a.output.exists(): raise ValueError("Output already exists")
            result=fetch(a.latitude,a.longitude,a.date,a.hour)
            with a.output.open("x",encoding="utf-8") as stream: json.dump(result,stream,indent=2,allow_nan=False)
            print(a.output)
            return 0
        if a.command == "weather-attach":
            from .historical_weather import attach, load
            result=attach(load_scenario(a.scenario),load(a.snapshot))
            with a.output.open("x",encoding="utf-8") as stream: json.dump(result,stream,indent=2,allow_nan=False)
            print(a.output)
            return 0
        if a.command == "engineering-compile":
            from .engineering_inputs import compile_inputs, load_bundle, fidelity_report
            scenario = compile_inputs(load_scenario(a.scenario), load_bundle(a.bundle))
            with a.output.open("x", encoding="utf-8") as stream:
                json.dump(scenario, stream, indent=2, allow_nan=False)
            print(json.dumps(fidelity_report(scenario), indent=2))
        elif a.command == "engineering-fidelity":
            from .engineering_inputs import fidelity_report
            print(json.dumps(fidelity_report(load_scenario(a.scenario)), indent=2))
        elif a.command == 'environment-init':
            from .flight_environment import default_environment
            scenario=load_scenario(a.scenario);scenario['flight_environment']=default_environment()
            with a.output.open('x',encoding='utf-8') as stream:json.dump(scenario,stream,indent=2,allow_nan=False)
            print(a.output)
        elif a.command == 'correlation-init':
            from .correlation import default_profile
            with a.output.open('x',encoding='utf-8') as stream:json.dump(default_profile(),stream,indent=2)
            print(a.output)
        elif a.command == 'correlate':
            from .correlation import compare_run
            output=a.output or run_path()
            result=compare_run(a.run,a.measurement,json.loads(a.profile.read_text(encoding='utf-8-sig')),output)
            print(json.dumps(dict(status=result['status'],output=str(output),matched=result['matched_samples'],
                                 unmatched=result['unmatched_samples'],aircraft_accuracy='unvalidated')))
            return {'passed':0,'failed':1,'inconclusive':2}[result['status']]
        elif a.command == "aircraft-capture":
            from .aircraft_definition import capture
            definition = capture(load_scenario(a.scenario))
            with a.path.open("x", encoding="utf-8") as stream: json.dump(definition, stream, indent=2, allow_nan=False)
            print(a.path)
        elif a.command == "aircraft-attach":
            from .aircraft_definition import attach, load_definition
            from .model import resolve
            scenario = attach(load_scenario(a.scenario), load_definition(a.definition))
            resolve(scenario)
            with a.output.open("x", encoding="utf-8") as stream: json.dump(scenario, stream, indent=2, allow_nan=False)
            print(a.output)
        elif a.command == "physics-cases":
            from .physics_cases import run_cases
            output = a.output or run_path()
            result = run_cases(load_scenario(a.scenario), output, speed=a.speed, altitude=a.altitude)
            print(json.dumps(dict(status=result["status"], output=str(output), aircraft_accuracy="unvalidated")))
            return {"passed":0, "failed":1, "inconclusive":2}[result["status"]]
        elif a.command in ("helix-receive", "prism-receive"):
            from .prism_handoff import receive_handoff
            print(json.dumps(receive_handoff(a.handoff, a.output), indent=2))
        elif a.command == "engineering":
            from .engineering_ui import main as engineering_main
            engineering_main(a.workspace)
        elif a.command == "init":
            with Path(a.path).open("x") as stream: json.dump(default_scenario(), stream, indent=2)
            print(a.path)
        elif a.command == "desktop":
            from .desktop import main as desktop
            desktop(a.scenario, workspace=a.workspace)
        elif a.command == "connect":
            scenario = connect_scenario(load_scenario(a.scenario))
            print(run_session(scenario, a.output or run_path(), connect_only=True))
        elif a.command == "inspect":
            run = a.run
            if not run.is_dir() and (run.is_file() or run.is_symlink()):
                if run.name != "run.json" or run.is_symlink():
                    raise ValueError(
                        "Select a saved-run directory or its regular run.json file, "
                        f"not {run.name!r}"
                    )
                run = run.parent
            if a.output is not None and a.output.resolve().is_relative_to(run.resolve()):
                raise ValueError("Inspection output must be outside the saved-run directory")
            result = inspect_run(run)
            encoded = json.dumps(result, indent=2, allow_nan=False)
            if a.output is not None:
                with a.output.open("x", encoding="utf-8", newline="\n") as stream:
                    stream.write(encoded + "\n")
            if a.brief:
                _print_inspection_brief(result)
            else:
                print(encoded)
            return 0 if result["consistent"] else 1
        elif a.command == "wind-check":
            from .wind_check import check_wind
            result = check_wind(a.run)
            print(json.dumps(result, indent=2, allow_nan=False))
            return {"matched": 0, "mismatch": 1, "inconclusive": 2}[result["status"]]
        elif a.command == "flight-events":
            result = inspect_flight_events(a.run)
            print(json.dumps(result, indent=2, allow_nan=False))
            return 0 if result["consistent"] else 2
        elif a.command == "profile-init":
            with a.path.open("x", encoding="utf-8") as stream:
                json.dump(load_profile(), stream, indent=2, allow_nan=False)
            print(a.path)
        elif a.command == "campaign":
            from .campaign import campaign_exit_code, console_summary, run_campaign
            result = run_campaign(load_scenario(a.scenario), a.output or run_path(),
                                  repeats=a.repeats, stop_after_s=a.stop_after, profile=load_profile(a.profile))
            print(json.dumps(console_summary(result), indent=2, allow_nan=False))
            return campaign_exit_code(result)
        elif a.command == "assess":
            result = assess_run(a.run, load_profile(a.profile))
            if a.output: save_assessment(result, a.output)
            print(json.dumps(result, indent=2, allow_nan=False))
            return {"passed": 0, "failed": 1, "inconclusive": 2}[result["status"]]
        elif a.command == "replay":
            if a.viewer_scenario:
                if a.speed != 1: raise ValueError('Owned Unreal replay currently uses real-time speed 1')
                from .world_replay import replay_in_viewer
                print(replay_in_viewer(a.recording, load_scenario(a.viewer_scenario), a.output or run_path()))
            else: replay(a.recording, a.speed)
        elif a.command == "report": print(json.dumps(report(a.run), indent=2))
        else:
            scenario = load_scenario(a.scenario)
            if a.command == "doctor":
                checks = doctor(local_sitl_scenario(scenario, allow_missing=True))
                print(json.dumps(checks, indent=2))
                return int(any("MISSING" in v or "BUSY" in v for k,v in checks.items()
                               if k != "Unreal" or scenario.get("require_viewer")))
            output = a.output or run_path()
            if a.command == "run": scenario = local_sitl_scenario(scenario)
            if a.command == "prepare": print(prepare(scenario, output))
            else: print(run_session(scenario, output, smoke=a.command=="smoke", fly_mission=getattr(a,"fly",False)))
        return 0
    except (ValueError, OSError, RuntimeError, TimeoutError) as exc:
        print(f"SKYFALL: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt: return 130
