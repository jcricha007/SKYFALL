"""Exercise both desktop flight paths and one native viewport. SITL is opt-in."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time
import tkinter as tk


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def swaps(viewer, drafts, count, wait):
    """Measure request through first stable frames with preloaded geometry."""
    import math
    choices = [(d.selection(), d.parts) for d in drafts]
    original = viewer.selection, viewer.parts
    times = []
    try:
        for i in range(count+2):
            start = time.perf_counter()
            viewer.select(*choices[i%2])
            expected = viewer.generation
            wait(lambda: viewer.ready and viewer.ack == expected, 60)
            if i >= 2:
                times.append((time.perf_counter()-start)*1000)
        result = dict(ms=times, p95_ms=sorted(times)[math.ceil(len(times)*.95)-1],
                      max_ms=max(times), scope="preloaded mesh to generation drawn")
        (viewer.directory/"swaps.json").write_text(json.dumps(result, indent=2), encoding="ascii")
        print("Swaps", result, flush=True)
        require(result["p95_ms"] < 2000, "Preset switch p95 reached 2 s.")
    finally:
        viewer.select(*original)
        wait(lambda: viewer.ready, 60)


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rotary", type=Path, default=root/".runtime/samples/DF-01-SKYFALL.zip")
    parser.add_argument("--installed", action="store_true", help="Use the isolated installed SKYFALL wheel.")
    parser.add_argument("--endurance", action="store_true",
                        help="Run a 600 s fixed trim and replay with periodic tool and window changes.")
    parser.add_argument("--run", action="store_true", help="Start the desktop and the configured Unreal viewer.")
    parser.add_argument("--sitl", action="store_true", help="Also check disarmed ArduHeli and ArduPlane links.")
    parser.add_argument("--startup-report", type=Path, help="Fresh JSON file for the --sitl startup results.")
    parser.add_argument("--replay", action="store_true",
                        help="Replay each offline recording and verify independent frame receipts.")
    parser.add_argument("--swaps", type=int, default=0, help="Alternating warm preset selections.")
    parser.add_argument("--cache", help="Isolated alphanumeric cache label. Reuse for a warm run.")
    parser.add_argument("--cooked", type=Path, help="Staged direct Win64 binary with sibling manifest.")
    parser.add_argument("--size", choices=("embedded","1080p","1440p"), default="embedded")
    parser.add_argument("--trace", action="store_true", help="Retain a local Unreal Insights file.")
    parser.add_argument("--no-shadows", action="store_true", help="Isolate shadow cost in this run only.")
    parser.add_argument("--orbit", action="store_true", help="Move the camera on the rendered clock.")
    parser.add_argument("--flat", action="store_true", help="Compare the flat local ground fallback.")
    parser.add_argument("--leg", type=int, default=600,
                        help="Seconds in each leg at 50 m/s. Use 600 for full coverage.")
    parser.add_argument("--route-rate", type=int, choices=range(1,21),
                        help="After Vulcan, run a synthetic 30 km out and back at this clock multiplier.")
    args = parser.parse_args()
    if not 20 <= args.leg <= 600 or (args.leg != 600 and not args.route_rate):
        parser.error("Use a leg of 20 to 600 seconds with --route-rate.")
    if args.route_rate and (args.sitl or not args.run):
        parser.error("The visual route requires --run without --sitl.")
    os.environ["SKYFALL_BENCH_NO_SHADOWS"] = str(int(args.no_shadows))
    os.environ["SKYFALL_BENCH_FLAT"] = str(int(args.flat))
    os.environ["SKYFALL_BENCH_SIZE"] = args.size
    os.environ["SKYFALL_BENCH_TRACE"] = str(int(args.trace))
    os.environ["SKYFALL_BENCH_ORBIT"] = str(int(args.orbit))
    if not 0 <= args.swaps <= 100:
        parser.error("Use up to 100 swaps.")
    if args.cache:
        os.environ["SKYFALL_BENCH_CACHE"] = args.cache
    if args.cooked:
        os.environ["SKYFALL_BENCH_COOKED"] = str(args.cooked)
    if args.replay and not args.run:
        parser.error("Use --run with --replay.")
    if args.sitl and not args.run:
        parser.error("Use --run with --sitl.")
    if args.startup_report and not args.sitl:
        parser.error("Use --sitl with --startup-report.")
    if args.endurance and (not args.run or not args.replay or args.sitl or args.route_rate
                           or args.size != "embedded"):
        parser.error("Use --endurance with --run --replay and the embedded viewport.")
    if args.installed:
        import skyfall
        if not sys.flags.isolated or Path(skyfall.__file__).resolve().is_relative_to(root/"src"):
            parser.error("Use -I with an installed SKYFALL wheel.")
        os.environ["SKYFALL_RUNTIME_ROOT"] = str(root)
    else:
        sys.path.insert(0, str(root/"src"))
    if args.sitl:
        from skyfall.sitl_runtime import check_runtimes
        startup = check_runtimes()
        if args.startup_report:
            with args.startup_report.open("x", encoding="utf-8") as stream:
                json.dump(startup, stream, indent=2)
        print("SITL startup", json.dumps(startup), flush=True)
        if not startup["passed"]:
            print("Stopped before creating the Unreal viewport. Omit --sitl for physics and replay.")
            return 1
    from skyfall.desktop import Workbench
    from skyfall.flight_case import FIXED, ROTARY, TRIM, CHECK, vulcan_aircraft, load_cad
    from skyfall.flight_workspace import available_runtimes
    from skyfall.rotary import CLIMB
    from skyfall.viewer_dock import prepare_process
    from skyfall.sitl_link import project_root

    if not args.rotary.is_file():
        parser.error("Supply a complete helicopter handoff with --rotary.")
    print("Runtimes", available_runtimes())
    fixed = vulcan_aircraft(project_root()/".runtime/samples")
    helicopter = load_cad(args.rotary, ROTARY)
    for draft in (fixed, helicopter):
        missing = [row.label for row in draft.rows() if row.state == "Missing"]
        require(not missing, f"{draft.name} needs {missing}")
        fallbacks = [row.label for row in draft.rows() if row.state == "Fallback"]
        if fallbacks:
            print("Screening only. Provisional EDF values for", fallbacks)
        print("Checked", draft.name, flush=True)
    if not args.run:
        return 0

    prepare_process()
    window = tk.Tk()
    desktop_start = time.monotonic_ns()
    app = Workbench(window)
    desk = app.flight_workspace()
    window.geometry("1250x790")
    window.after_idle(lambda:desk.viewer.mark("desktop-usable", construction_ns=desktop_start))
    errors = []
    window.report_callback_exception = lambda _, exc, tb: errors.append(str(exc))

    def wait(condition, seconds=45):
        limit = time.monotonic() + seconds
        while True:
            window.update()
            require(not errors, str(errors))
            require("Offline" not in desk.dock.status.get(), desk.placeholder.cget("text"))
            if condition():
                return
            if time.monotonic() >= limit:
                raise TimeoutError(f"{app.status.get()} / {desk.notice.get()} / {desk.dock.status.get()}")
            time.sleep(.015)

    exercises = []

    def finish_task(duration, phase):
        if duration != 600 or not args.endurance:
            wait(lambda:not app.task_active, 125 if phase=="flight" else 90)
            return
        started = time.monotonic()
        switches = 0
        def complete():
            nonlocal switches
            elapsed = time.monotonic()-started
            if not app.task_active:
                return True
            if elapsed >= (switches+1)*30:
                desk.toggle_tools()
                window.geometry("1150x760" if switches%2==0 else "1250x790")
                switches += 1
            return False
        wait(complete, duration+150)
        elapsed = time.monotonic()-started
        exercises.append(dict(phase=phase, switches=switches, elapsed_s=elapsed))
        if desk.advanced:
            desk.toggle_tools()
        window.geometry("1250x790")
        require(switches > 0 and (phase != "flight" or elapsed >= 599.),
                "Endurance run did not cover live UI changes and wall time.")

    failures = []
    intervals = []
    pid = None
    profiles = [(ROTARY, CLIMB, False), (FIXED, TRIM, False)]
    if args.sitl:
        profiles.extend([(ROTARY, CLIMB, True), (FIXED, CHECK, True)])
    try:
        for kind, profile, live in profiles:
            title = f"{kind} / {profile} / " + ("SITL" if live else "physics")
            print(title, flush=True)
            try:
                desk.switch(kind)
                if kind == ROTARY:
                    desk.load(args.rotary)
                else:
                    desk.sample()
                wait(lambda: not desk.working)
                require(desk.draft.mesh, desk.notice.get())
                expected = fixed if kind == FIXED else helicopter
                require(desk.draft.mesh == expected.mesh and desk.draft.pins == expected.pins,
                        "Aircraft identity mismatch.")
                desk.flight.set(profile)
                if kind == FIXED:
                    desk.accept.set(True)
                if live and kind == ROTARY:
                    require(desk.runtimes["ArduHeli"], "Missing local ArduHeli executable.")
                desk.use_heli.set(live and kind == ROTARY)
                desk.planner.set(False)
                duration = 30 if live else (600 if args.endurance and kind == FIXED else 10)
                desk.duration.set(str(duration))
                desk.make.invoke()
                wait(lambda: not desk.working)
                require(desk.built, desk.notice.get())
                wait(lambda: desk.viewer.ready and desk.fly.instate(["!disabled"]), 600)
                if not pid and args.swaps:
                    swaps(desk.viewer, (fixed, helicopter), args.swaps, wait)
                    wait(lambda: desk.viewer.ready and desk.fly.instate(["!disabled"]), 60)
                pid = pid or desk.viewer.process.pid
                require(desk.viewer.process.pid == pid, "Unreal was replaced during an aircraft change.")
                require(desk.dock.current and desk.dock.current["process"].pid == pid,
                        "The viewport does not own the viewer process.")
                require(desk.panel.winfo_rooty() > desk.dock.winfo_rooty(), "ArduPilot must be below Unreal.")
                print("Viewer", pid, "case", desk.built.digest, flush=True)
                desk.fly.invoke()
                require(app.task_active, desk.notice.get())
                finish_task(duration, "flight")
                desk.panel.poll(False, app.display_pose)
                print("Recording", desk.run, flush=True)
                require(app.status.get() == "COMPLETE", app.director_text.get())
                workspace = json.loads((desk.run/"workspace.json").read_bytes())
                intervals.append((title, desk.viewer.generation, workspace["frames"], desk.run))
                report = json.loads((desk.run/"report.json").read_bytes())
                if live:
                    require(desk.panel.seen and report["samples"] > 0, "Missing heartbeat or telemetry.")
                else:
                    require(not desk.panel.seen and report["samples"] == duration*50
                            and report["sim_time_s"] == duration,
                            f"Incomplete physics recording {report}")
                print("Passed", title, report, flush=True)
                if args.replay and not live:
                    from skyfall.visual_identity import sha256
                    folder = desk.run
                    before = {k:sha256(folder/k) for k in ("flight-case.json", "workspace.json",
                                                           "poses.jsonl", "report.json", "run.json")}
                    sequence = desk.viewer.sequence
                    desk.replay()
                    require(app.task_active,desk.notice.get())
                    finish_task(duration, "replay")
                    require(app.status.get()=="COMPLETE",app.director_text.get())
                    require(desk.viewer.process.pid==pid and not desk.panel.seen,
                            "Viewer or autopilot ownership changed during replay.")
                    receipt = desk.viewer.directory/"viewer-frames.csv.finished"
                    gen, seq, start, end = map(int,receipt.read_text(encoding="ascii").split())
                    require((gen,seq)==(desk.viewer.generation,sequence+1) and
                            workspace["frames"][1]<=start<end, "Replay reused prior frames.")
                    require(all(sha256(folder/k)==v for k,v in before.items()),
                            "Replay modified the original recording.")
                    intervals.append((kind+" replay", gen, [start,end], None))
                    print("Replayed",kind,start,end,flush=True)
            except (OSError, ValueError, RuntimeError) as exc:
                failures.append((title, str(exc)))
                print("Failed", title, str(exc), flush=True)
                if app.task_active or not desk.viewer.running:
                    break
        if args.route_rate and not failures:
            from skyfall.viewer_route import excursion
            try:
                bounds = excursion(desk.viewer, window.update, args.route_rate, args.leg)
                intervals.append(("Visual out and back", desk.viewer.generation, list(bounds), None))
                print("Route complete", args.route_rate, bounds, flush=True)
            except (OSError, RuntimeError, ValueError, TypeError) as exc:
                failures.append(("Visual route", str(exc)))
    finally:
        app.close()
        end = time.monotonic()+60
        while time.monotonic() < end:
            try:
                if not window.winfo_exists():
                    break
                window.update()
                time.sleep(.025)
            except tk.TclError:
                break
        shutdown = getattr(desk.viewer, "shutdown", {})
        print("Shutdown", shutdown, flush=True)
        if getattr(desk.viewer, "directory", None):
            desktop = app.stats.report()
            desktop["exercises"] = exercises
            if args.endurance and (len(exercises) != 2 or not desktop["hidden_skips"]
                                   or not desktop["draw_ms"]["n"] or desktop["draw_ms"]["p95"] >= 8):
                failures.append("Desktop endurance evidence missing or draw budget exceeded")
            (desk.viewer.directory/"desktop-timing.json").write_text(
                json.dumps(desktop, indent=2), encoding="ascii")
    if not pid or desk.viewer.process.poll() is None:
        print("Cannot verify an absent viewer or read an active writer.")
        return 1
    from skyfall.workspace_audit import audit
    if len(intervals) != len(profiles) + 2*int(args.replay) + int(bool(args.route_rate)):
        failures.append("Missing flight or replay")
    result = audit(desk.viewer.directory, pid, shutdown, intervals, failures + errors)
    from skyfall.profile_capture import verify_capture, record_run
    try:
        record_run(desk.viewer.directory, pid, args)
        verify_capture(desk.viewer.directory, result["intervals"])
    except ValueError as exc:
        result["failures"].append(str(exc))
        result["status"] = "failed"
        (desk.viewer.directory/"workspace-audit.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print("Evidence", desk.viewer.directory, flush=True)
    for item in result["intervals"]:
        metrics = item.get("metrics", {})
        print(item["name"], metrics.get("status"), metrics.get("frame_ms"),
              metrics.get("hitches"), item.get("error"))
    if result["failures"]:
        print("Failed", result["failures"])
        return 1
    print("Verified both aircraft in one Unreal process. Aircraft accuracy remains unvalidated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
