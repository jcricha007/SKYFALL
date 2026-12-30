"""Exercise both desktop flight paths and one native viewport. SITL is opt-in."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import sys
import time
import tkinter as tk


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rotary", type=Path, default=root/".runtime/samples/DF-01-SKYFALL.zip")
    parser.add_argument("--run", action="store_true", help="Start the desktop and the configured Unreal viewer.")
    parser.add_argument("--sitl", action="store_true", help="Also check disarmed ArduHeli and ArduPlane links.")
    parser.add_argument("--replay", action="store_true",
                        help="Replay each offline recording and verify independent frame receipts.")
    args = parser.parse_args()
    if args.replay and not args.run:
        parser.error("Use --run with --replay.")
    if args.sitl and not args.run:
        parser.error("Use --run with --sitl.")
    sys.path.insert(0, str(root/"src"))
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
    app = Workbench(window)
    desk = app.flight_workspace()
    window.geometry("1250x790")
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

    failures = []
    recorded = []
    replays = []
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
                desk.duration.set("30" if live else "10")
                desk.make.invoke()
                wait(lambda: not desk.working)
                require(desk.built, desk.notice.get())
                wait(lambda: desk.viewer.ready and desk.fly.instate(["!disabled"]), 600)
                pid = pid or desk.viewer.process.pid
                require(desk.viewer.process.pid == pid, "Unreal was replaced during an aircraft change.")
                require(desk.dock.current and desk.dock.current["process"].pid == pid,
                        "The viewport does not own the viewer process.")
                require(desk.panel.winfo_rooty() > desk.dock.winfo_rooty(), "ArduPilot must be below Unreal.")
                print("Viewer", pid, "case", desk.built.digest, flush=True)
                desk.fly.invoke()
                require(app.task_active, desk.notice.get())
                wait(lambda: not app.task_active, 125)
                desk.panel.poll(False, app.display_pose)
                print("Recording", desk.run, flush=True)
                require(app.status.get() == "COMPLETE", app.director_text.get())
                recorded.append(desk.run)
                report = json.loads((desk.run/"report.json").read_bytes())
                if live:
                    require(desk.panel.seen and report["samples"] > 0, "Missing heartbeat or telemetry.")
                else:
                    require(not desk.panel.seen and report["samples"] == 500 and report["sim_time_s"] == 10.,
                            f"Incomplete physics recording {report}")
                print("Passed", title, report, flush=True)
                if args.replay and not live:
                    from skyfall.visual_identity import sha256
                    folder = desk.run
                    workspace = json.loads((folder/"workspace.json").read_bytes())
                    before = {k:sha256(folder/k) for k in ("flight-case.json", "workspace.json",
                                                           "poses.jsonl", "report.json", "run.json")}
                    sequence = desk.viewer.sequence
                    desk.replay()
                    require(app.task_active,desk.notice.get())
                    wait(lambda:not app.task_active,90)
                    require(app.status.get()=="COMPLETE",app.director_text.get())
                    require(desk.viewer.process.pid==pid and not desk.panel.seen,
                            "Viewer or autopilot ownership changed during replay.")
                    receipt = desk.viewer.directory/"viewer-frames.csv.finished"
                    gen, seq, start, end = map(int,receipt.read_text(encoding="ascii").split())
                    require((gen,seq)==(desk.viewer.generation,sequence+1) and
                            workspace["frames"][1]<=start<end, "Replay reused prior frames.")
                    require(all(sha256(folder/k)==v for k,v in before.items()),
                            "Replay modified the original recording.")
                    replays.append((kind,[start,end]))
                    print("Replayed",kind,start,end,flush=True)
            except (OSError, ValueError, RuntimeError) as exc:
                failures.append((title, str(exc)))
                print("Failed", title, str(exc), flush=True)
                if app.task_active or not desk.viewer.running:
                    break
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
    if failures or errors:
        return 1
    require(shutdown.get("status") == "graceful", "Unreal shutdown was not confirmed.")
    from skyfall.viewer_metrics import summarize
    for directory in recorded:
        workspace = json.loads((directory/"workspace.json").read_bytes())
        require(workspace.get("frames"), "Rebuild the viewport for per-flight final frame receipts.")
        metrics = summarize(desk.viewer.directory/"viewer-frames.csv", frame_range=workspace["frames"])
        (directory/"viewport-timing.json").write_text(json.dumps(metrics, indent=2))
        print(directory.name, metrics["status"], metrics["frame_ms"], metrics["pose_age_s"])
        if metrics["status"] != "passed":
            failures.append((directory.name, metrics["status"]))
    for name, bounds in replays:
        metrics = summarize(desk.viewer.directory/"viewer-frames.csv",frame_range=bounds)
        print("Replay", name, metrics["status"], metrics["frame_ms"], metrics["pose_age_s"])
        if metrics["status"]!="passed":
            failures.append((name+" replay",metrics["status"]))
    require(not failures, f"Frame timing or coverage failed {failures}")
    with (desk.viewer.directory/"viewer-frames.csv").open() as stream:
        last = -1
        completed = 0
        for frame in csv.DictReader(stream):
            rendered = float(frame["rendered_t"])
            if last < 9.9 <= rendered:
                completed += 1
            last = rendered
    require(completed >= 2+len(replays), "Unreal did not render every ten-second profile to completion.")
    print("Verified both aircraft in one Unreal process. Aircraft accuracy remains unvalidated.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
