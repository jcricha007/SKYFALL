"""Compare installed SKYFALL to Unreal actor transforms and optionally check EDF depth."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time


def verify(points, poses):
    if len(points) != len(poses) or len(points) < 200:
        raise ValueError(f"Unreal received {len(points)} poses for {len(poses)} recorded samples")
    phases = [p["phase"] for p in poses]
    if (set(phases) != {0, 1, 2} or phases != sorted(phases)
            or poses[-1]["t"] < 5
            or any(b["t"] <= a["t"] for a, b in zip(poses, poses[1:]))):
        raise ValueError("Expected the full five-second HOLD, RAMP and FLIGHT sequence")
    for n, (point, pose) in enumerate(zip(points, poses)):
        expected = [100 * pose["north"], 100 * pose["east"], -100 * pose["down"]]
        angles = [math.degrees(pose[k]) for k in ("roll", "pitch", "yaw")]
        if (len(point) != 8 or not all(map(math.isfinite, point + expected + angles))
                or point[0] != pose["t"] or point[-1] != pose["phase"]
                or any(abs(a - b) > .01 for a, b in zip(point[1:4], expected))
                or any(abs(math.remainder(a - b, 360)) > .01 for a, b in zip(point[4:7], angles))):
            raise ValueError(f"Actor transform, time or phase differs at sample {n}")


def hosted_flight(folder):
    """Use the installed VALINOR library and SKYFALL hosted Tk editor on a new project."""
    import tkinter as tk
    from skyfall import aircraft_project as aircraft, valinor_bundle as bundle
    from skyfall.desktop import Workbench
    from skyfall.scenario import default_scenario
    from skyfall.valinor import transfer
    from skyfall.valinor_live import Editor

    exchange = folder / "exchange"
    exchange.mkdir()
    native = exchange / bundle.NATIVE
    project = exchange / "check.valinor"
    doc = aircraft.create("EDF validation", default_scenario())
    aircraft.save(native, doc)
    saved = transfer("create", aircraft_file=native, output=project)
    restored = exchange / "restored"
    selected = transfer("extract", source=project, expected=saved["snapshot"],
                        document=saved["document"], output=restored)
    payload = bundle.pack_native(restored / bundle.NATIVE, exchange / "input.redpoint")
    if selected != payload or selected["aircraft_id"] != doc["id"]:
        raise ValueError("The VALINOR round trip changed the baseline aircraft")

    old_runs = os.environ.get("SKYFALL_RUNS")
    root = tk.Tk()
    root.withdraw()
    app = None
    try:
        os.environ["SKYFALL_RUNS"] = str(folder / "flights")
        app = Workbench(root, hosted=True)
        editor = Editor(app, exchange, exchange)

        def request(action, **fields):
            msg = dict(id=editor.request + 1, action=action, **fields)
            return editor.handle(msg, lambda fn, *args: fn(*args))

        request("open", name=doc["name"], sha256=payload["sha256"])
        root.withdraw()
        if request("poll")["dirty"]:
            raise ValueError("The restored aircraft has pending edits")
        app.smoke()
        deadline = time.monotonic() + 55
        polls = 0
        while app.task_active:
            if time.monotonic() >= deadline:
                raise TimeoutError("Hosted flight exceeded 55 seconds")
            if request("poll") != dict(dirty=True, save=False, close=False):
                raise ValueError("Unexpected update during hosted flight")
            polls += 1
            root.update()
            time.sleep(.04)
        if not polls or request("freeze")["dirty"] or not request("quit")["quit"]:
            raise ValueError("Hosted editor did not return to the saved aircraft")
        run = app.last_run
        binding = json.loads((run / "scenario.json").read_bytes())["aircraft_project_binding"]
        if (binding["project_id"] != doc["id"] or binding["inputs_sha256"] != aircraft.binding(doc)
                or binding["unsaved_changes"] or binding["project_revision"] != doc["revision"]
                or transfer("list", source=project)["snapshot"] != saved["snapshot"]):
            raise ValueError("Project identity, inputs or saved project changed during flight")
        return run, dict(snapshot=saved["snapshot"], aircraft_id=doc["id"], active_polls=polls,
                         project_unchanged=True, signed_tile_tested=False)
    finally:
        if old_runs is None:
            os.environ.pop("SKYFALL_RUNS", None)
        else:
            os.environ["SKYFALL_RUNS"] = old_runs
        if app is not None:
            app.request_stop()
            if app.thread:
                app.thread.join(timeout=10)
            app._project_close_accepted = True
            app.close()
        else:
            root.destroy()


def check(engine, folder, *, edf_stl=None, valinor=False):
    editor = engine / "Engine/Binaries/Win64/UnrealEditor-Cmd.exe"
    if not editor.is_file():
        raise FileNotFoundError(editor)
    if edf_stl and not 84 < edf_stl.stat().st_size <= 84 + 50 * 500000:
        raise ValueError("Expected a bounded binary EDF mesh")
    folder.mkdir(parents=True, exist_ok=False)
    for name in ("Content", "Config", "user"):
        (folder / name).mkdir()
    project = folder / "FlightProbe.uproject"
    plugins = [{"Name": k, "Enabled": True} for k in ("PythonScriptPlugin", "EditorScriptingUtilities")]
    if edf_stl:
        plugins.append(dict(Name="GeometryScripting", Enabled=True))
        shutil.copyfile(edf_stl, folder / "baseline.stl")
    project.write_text(json.dumps(dict(FileVersion=3, Plugins=plugins)), encoding="utf8")
    (folder / "Config/DefaultEngine.ini").write_text(
        "[/Script/EngineSettings.GameMapsSettings]\nEditorStartupMap=/Engine/Maps/Entry\n"
        "GameDefaultMap=/Engine/Maps/Entry\n", encoding="utf8")
    probe = Path(shutil.copyfile(Path(__file__).with_name("unreal_pose_probe.py"), folder / "receiver.py"))
    renderer = ([f"-ExecutePythonScript={probe}", "-RenderOffscreen", "-d3d11", "-NoXGE",
                 "-NoUBA", "-NoShaderWorker"] if edf_stl else
                ["-run=pythonscript", f"-script={probe}", "-NullRHI", "-NoShaderCompile"])
    cache = Path(__file__).resolve().parents[1] / ".runtime/UnrealProbeDDC"
    cache.mkdir(parents=True, exist_ok=True)
    command = [str(editor), str(project), *renderer,
               "-unattended", "-NoAnalytics", "-NoSplash", "-nosound", "-NoP4", "-NoLiveCoding",
               "-NoCrashDialog", "-NoZenAutoLaunch", "-ddc=(InstalledEnginePak,Local)",
               f"-LocalDataCachePath={cache}",
               f"-UserDir={folder / 'user'}", f"-abslog={folder / 'engine.log'}",
               "-stdout", "-FullStdOutLogOutput"]
    with (folder / "console.log").open("wb") as log:
        proc = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + (1200 if edf_stl else 180)
            while not (folder / "ready").is_file():
                if proc.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(f"Unreal did not open UDP 9003. See {folder / 'console.log'}")
                time.sleep(.2)
            if valinor:
                run, hosted = hosted_flight(folder)
            else:
                run = folder / "flight"
                subprocess.run([sys.executable, "-I", "-B", "-m", "skyfall", "smoke",
                                "--output", str(run)], check=True, timeout=55)
            if proc.wait(timeout=90):
                raise RuntimeError(f"Unreal commandlet failed. See {folder / 'console.log'}")
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=20)
    if json.loads((run / "run.json").read_bytes())["state"] != "engine-smoke-completed":
        raise ValueError("JSBSim did not complete")
    report = json.loads((folder / "unreal.json").read_bytes())
    points = report.pop("points")
    poses = [json.loads(line) for line in (run / "poses.jsonl").read_bytes().splitlines()]
    verify(points, poses)
    if valinor:
        report.update(valinor=hosted, recording=run.relative_to(folder).as_posix())
    if edf_stl:
        engine_log = (folder / "engine.log").read_text(encoding="utf8", errors="replace")
        if "LogD3D11RHI:" not in engine_log or report.get("depth", {}).get("visible_pixels", 0) < 100:
            raise ValueError("Unreal did not confirm the offscreen EDF depth check")
        report.update(mesh_sha256=hashlib.sha256((folder / "baseline.stl").read_bytes()).hexdigest())
    report.update(samples=len(points), duration_s=poses[-1]["t"], depth_verified=bool(edf_stl), sitl=False)
    (folder / "verified.json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(json.dumps(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--unreal", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--edf-stl", type=Path, help="Render the baseline EDF with D3D11 and verify depth.")
    parser.add_argument("--valinor", action="store_true", help="Run the saved project through SKYFALL's hosted editor")
    args = parser.parse_args()
    check(args.unreal.resolve(), args.output.resolve(), edf_stl=args.edf_stl, valinor=args.valinor)
