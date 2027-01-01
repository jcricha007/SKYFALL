"""Deploy a verified case using local runtimes and the already-owned viewport."""
from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
import shutil
import time

from .flight_case import FIXED, MISSION, TRIM, FREEFLIGHT, FEEDBACK
from .model import write_json
from .rotary import simulate
from .session import run_session
from .sitl_link import local_sitl_scenario
from .workspace_viewer import native_profile


def deploy(case, run, viewer, stop, receive, emit, panel, *, planner=False, heli=None, pilot=None):
    data = case.verify()
    manual = data["profile"] == FREEFLIGHT
    if manual != (pilot is not None) or (manual and (data["kind"] != FIXED or planner or heli)):
        raise ValueError("Freeflight requires a local pilot and a fixed-wing Freeflight case.")
    if manual and pilot.read() is None:
        raise ValueError("Input paused before launch. Check controls and start again.")
    from .workspace_scene import geographic
    if geographic(data.get("scenario")):
        raise ValueError("Geographic missions require a matching Cesium viewer.")
    if bool(heli) != data["observe_heli"]:
        raise ValueError("ArduHeli selection changed. Rebuild the simulation case.")
    if not viewer.ready:
        raise RuntimeError("Unreal has not acknowledged this aircraft.")
    from .flight_cad import pin
    selection = viewer.selection
    if (not selection or pin(selection[0]) != data["mesh_sha256"]
            or list(selection[1]) != data["cg_mm"] or selection[2] != (data["kind"] != FIXED)):
        raise ValueError("The viewport is showing another aircraft. Rebuild the case.")
    if data.get("parts") != getattr(viewer, "parts", None):
        raise RuntimeError("Visual part mapping changed. Rebuild the case.")
    run = Path(run)
    if run.exists():
        raise FileExistsError("Choose a new flight recording directory.")
    generation = viewer.generation
    with ExitStack() as stack:
        channel = stack.enter_context(viewer.sender())
        last_time = interval = None
        def receive_live(pose):
            nonlocal last_time
            if not viewer.ready or viewer.generation != generation:
                raise RuntimeError("Unreal disconnected or the selected aircraft changed.")
            channel.send(pose.encode())
            sent_ns = time.perf_counter_ns()
            if last_time is None and hasattr(viewer, "mark"):
                viewer.mark("first-pose", generation=generation, sequence=viewer.sequence+1)
            last_time = pose.t
            receive(pose)
            return sent_ns

        requested = False
        def finish():
            nonlocal requested, interval
            if requested or last_time is None:
                return
            requested = True
            if not viewer.ready or viewer.generation != generation:
                raise RuntimeError("Viewer disconnected before the last pose was acknowledged.")
            interval = viewer.finish(channel, last_time)

        def pause(held):
            if last_time is not None and getattr(viewer, "pause_supported", False):
                viewer.pause(channel, generation, last_time, held)

        try:
            if data["kind"] == FIXED:
                if manual or data["profile"] == TRIM:
                    from .fixed_screen import fly
                    mode = f"Freeflight · {pilot.source}" if manual else "JSBSim trim"
                    emit(f"{mode} at {data['trim']['speed_mps']:g} m/s, 100 m above home. No autopilot is connected.")
                    return fly(data["scenario"], data["trim"], run, stop, receive_live, pilot=pilot,
                               pause=pause, finish=finish)
                # The native bridge owns the FDM. The desktop forwards the recorded
                # pose to the private workspace listener without launching a second UE.
                scenario = local_sitl_scenario(data["scenario"])
                scenario.update(viewer_command=[], require_viewer=False, viewer_status=False)
                if not planner:
                    scenario["mission_planner_command"] = []
                mission = data["profile"] == MISSION
                return run_session(scenario, run, fly_mission=mission, connect_only=not mission,
                                   stop_event=stop, on_pose=receive_live, emit=emit,
                                   on_observation=panel.observe, on_planner=panel.own,
                                   workspace_relay=True, on_workspace_end=finish)
            link = None
            if heli:
                from .heli_sitl import HelicopterObserver
                command = native_profile().get("mission_planner_command", []) if planner else []
                link = stack.enter_context(HelicopterObserver(heli, stop, panel, command, emit, run,
                                                              feedback=data["profile"] == FEEDBACK))
            else:
                emit("Rotary physics only. No autopilot is connected.")
            from .articulation import RotorAngles
            angles = RotorAngles(data["rotary"])
            def rotors(t, rpm):
                if data.get("parts") and viewer.parts_supported:
                    channel.send(angles.packet(generation, t, rpm))
            return simulate(data["rotary"], data["profile"], data["duration_s"], run, stop,
                            receive_live, link=link, on_rotors=rotors, finish=finish)
        except Exception as exc:
            if run.is_dir() and not (run / "run.json").exists():
                write_json(run / "run.json", dict(schema_version=1, mode=data["profile"],
                           state="stopped" if stop.is_set() else "failed", error=str(exc)))
            raise
        finally:
            try:
                if viewer.ready and viewer.generation == generation:
                    finish()
            finally:
                if run.is_dir():
                    save_workspace(run, case, data, viewer, generation, interval)


def save_workspace(run, case, data, viewer, generation, interval):
    shutil.copyfile(case.directory / "case.json", run / "flight-case.json")
    from .visual_identity import sha256
    recordings = {name:sha256(run / name) for name in ("poses.jsonl", "rotor-loads.jsonl", "controls.jsonl")
                  if (run / name).is_file()}
    write_json(run / "workspace.json", dict(
        recordings=recordings,
        schema_version=1, case_sha256=case.digest, mesh_sha256=data["mesh_sha256"],
        case_directory=str(case.directory), viewport_directory=str(viewer.directory),
        generation=generation, viewer_pid=viewer.process.pid, frames=interval))
