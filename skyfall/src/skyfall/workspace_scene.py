"""Carry mission weather and scenery into a fixed-wing workspace flight."""
from copy import deepcopy
from pathlib import Path
import shutil

from .flight_case import FIXED, MISSION
from .model import resolve
from .scenario import validate_scenario
from .world import scene_document, validate_viewer


def transfer(draft, settings):
    """Bring over weather, ground and site without changing the flight model."""
    if draft.kind != FIXED or not draft.mesh:
        raise ValueError("Load fixed-wing CAD before applying Mission setup.")
    result = deepcopy(draft)
    scenario = result.scenario
    for name in ("world", "flight_environment"):
        scenario.pop(name, None)
        if name in settings:
            scenario[name] = deepcopy(settings[name])
    overrides = scenario["overrides"]
    overrides.pop("environment", None)
    if "environment" in settings["overrides"]:
        overrides["environment"] = deepcopy(settings["overrides"]["environment"])
    validate_scenario(scenario)
    model, _ = resolve(scenario)
    scene_document(scenario, model)
    return result


def geographic(scenario):
    return ((scenario or {}).get("world") or {}).get("mode") == "cesium-ion"


def geographic_launch(case, runtime, planner=False):
    """Preflight before releasing the local viewport. Only local runtime owns argv."""
    from .visual_identity import capture, resolved_cg_flags
    from .sitl_link import local_sitl_scenario
    data = case.verify()
    if data["kind"] != FIXED or data["profile"] != MISSION or not geographic(data["scenario"]):
        raise ValueError("Build a geographic ArduPlane mission first.")
    config = local_sitl_scenario(data["scenario"])
    command = runtime.get("viewer_command") or []
    if len(command) < 2:
        raise ValueError("Select a local Cesium viewer before deployment.")
    model, _ = resolve(config)
    command = [arg for arg in command if not arg.lower().startswith((
        "-oxcartstl=", "-oxcartscale=", "-redpoint", "-skyfall"))]
    command.extend(["-OxcartStl=" + str((case.directory/"aircraft.stl").resolve()),
                    "-OxcartScale=1", *resolved_cg_flags(model)])
    if capture(command)["sha256"] != data["mesh_sha256"]:
        raise ValueError("Geographic visual changed. Rebuild this case.")
    config.update(viewer_command=command, require_viewer=True)
    if not planner:
        config["mission_planner_command"] = []
    validate_viewer(config)
    return config


def fly(case, scenario, run, viewer, stop, receive, emit, panel, director):
    from .session import run_session
    viewer.close()
    if viewer.thread:
        viewer.thread.join(25)
        if viewer.thread.is_alive():
            raise TimeoutError("Wait for the local viewer to close before launching Cesium.")
    if stop.is_set():
        return
    case.verify()
    try:
        return run_session(scenario, run, fly_mission=True, stop_event=stop, on_pose=receive,
                           on_viewer=viewer.dock.attach, emit=emit, on_observation=panel.observe,
                           on_planner=panel.own, on_director_event=director)
    finally:
        if Path(run).is_dir():
            shutil.copyfile(case.directory/"case.json", Path(run)/"flight-case.json")
