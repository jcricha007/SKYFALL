"""Versioned scenarios and strict numerical input validation."""
from __future__ import annotations
import copy
import json
import math
from pathlib import Path
from . import __version__

PACKAGE = Path(__file__).resolve().parent
VENDOR = PACKAGE / "_vendor" / "oxcart"


def default_scenario():
    return json.loads((PACKAGE / "resources/default.json").read_text())


def number(value, label, low=None, high=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    if (low is not None and value < low) or (high is not None and value > high):
        raise ValueError(f"{label} outside [{low}, {high}]")
    return value


def load_scenario(path=None):
    data = default_scenario() if path is None else json.loads(Path(path).read_text())
    return validate_scenario(data)


def validate_scenario(data):
    if not isinstance(data, dict): raise ValueError("Scenario must be an object")
    if data.get("schema_version") != 1:
        raise ValueError("Unsupported scenario schema_version; expected 1")
    if not isinstance(data.get("name"), str) or not data["name"].strip():
        raise ValueError("Scenario name is required")
    number(data.get("speedup"), "speedup", 0.1, 20)
    number(data.get("duration_s"), "duration_s", 1, 86400)
    number(data.get('viewer_playback_delay_s',.05),'Viewer playback delay',0,.25)
    if not isinstance(data.get("overrides"), dict):
        raise ValueError("overrides must be an object")
    if not isinstance(data.get("sitl_executable", ""), str):
        raise ValueError("sitl_executable must be a path string")
    if "sitl_terrain" in data and type(data["sitl_terrain"]) is not bool:
        raise ValueError("sitl_terrain must be boolean")
    for field in ("viewer_command", "mission_planner_command"):
        cmd = data.get(field, [])
        if not isinstance(cmd, list) or not all(isinstance(x, str) and x for x in cmd):
            raise ValueError(f"{field} must be a list of nonempty arguments")
    if not isinstance(data.get("require_viewer", False), bool):
        raise ValueError("require_viewer must be boolean")
    if data.get("require_viewer") and not data.get("viewer_command"):
        raise ValueError("require_viewer needs a viewer_command")
    if not isinstance(data.get("viewer_status", False), bool):
        raise ValueError("viewer_status must be boolean")
    if data.get("viewer_status") and not data.get("require_viewer"):
        raise ValueError("viewer_status requires the configured native viewer")
    from .flight_modes import MODES, MANEUVERS
    if not isinstance(data.get("flight_mode", "mission"), str) or data.get("flight_mode", "mission") not in MODES:
        raise ValueError("Unknown flight_mode")
    if data.get("flight_mode") in {"manual-assist", "manual-raw", "acro", "demo"} and data["speedup"] != 1:
        raise ValueError("Manual and maneuver flights require speedup 1 (real time)")
    maneuvers = data.get("maneuvers")
    if maneuvers is not None and (not isinstance(maneuvers, list) or not 1 <= len(maneuvers) <= 32
            or any(not isinstance(name, str) or name not in MANEUVERS for name in maneuvers)):
        raise ValueError("maneuvers must contain 1–32 known maneuver names")
    from .world import validate_world
    validate_world(data.get("world"))
    if data.get("aircraft_definition") is not None:
        from .aircraft_definition import validate_definition
        validate_definition(data["aircraft_definition"])
    from .engineering_inputs import validate_snapshot
    validate_snapshot(data)
    from .flight_environment import validate_environment
    validate_environment(data.get("flight_environment"))
    from .faults import validate_faults
    validate_faults(data.get("fault_schedule"), data["duration_s"])
    return data


def merge(base, overrides, prefix="overrides"):
    """Only existing model keys may be overridden; spelling mistakes fail visibly."""
    result = copy.deepcopy(base)
    for key, value in overrides.items():
        if key not in base:
            raise ValueError(f"Unknown model field: {prefix}.{key}")
        if isinstance(base[key], dict):
            if not isinstance(value, dict):
                raise ValueError(f"{prefix}.{key} must be an object")
            result[key] = merge(base[key], value, f"{prefix}.{key}")
        else:
            result[key] = copy.deepcopy(value)
    return result


def validate_model(p):
    def finite_tree(v, name):
        if isinstance(v, dict):
            for k, item in v.items(): finite_tree(item, f"{name}.{k}")
        elif isinstance(v, list):
            for i, item in enumerate(v): finite_tree(item, f"{name}[{i}]")
        elif isinstance(v, (int, float)) and not isinstance(v, bool): number(v, name)
    finite_tree(p, "model")
    for group, keys in {
        "mass": ["mass_kg"], "reference": ["S_m2", "b_m", "cbar_m"],
        "launch": ["ramp_length_m", "exit_speed_mps"],
        "propulsion": ["static_thrust_n", "exit_velocity_mps", "spool_time_const_s"],
    }.items():
        for key in keys: number(p[group][key], f"{group}.{key}", 1e-9)
    number(p["launch"]["hold_before_launch_s"], "launch hold", 0)
    number(p["launch"]["ramp_angle_deg"], "ramp angle", 0, 85)
    number(p["propulsion"]["battery"]["capacity_mah"], "battery capacity", 1e-9)
    inertia = p["mass"].get("inertia_kgm2") or p["mass_properties"]["inertia_kgm2_about_mesh_centroid"]
    for key in ("Ixx", "Iyy", "Izz"): number(inertia[key], key, 1e-12)
    if inertia["Ixx"] * inertia["Izz"] <= inertia.get("Ixz", 0)**2:
        raise ValueError("Inertia tensor must be positive definite")
    h = p["environment"]["home"]
    number(h["lat"], "home latitude", -85, 85)
    number(h["lon"], "home longitude", -180, 180)
    wind = p["environment"]["wind_mps"]
    if not isinstance(wind, list) or len(wind) != 3: raise ValueError("wind_mps needs N/E/D")
    for item in wind: number(item, "wind", -100, 100)
    if p["environment"].get("turbulence", 0) != 0:
        raise ValueError("Turbulence is not implemented by the inherited bridge")
    for surface in ("aileron", "elevator", "rudder"):
        for key in ("max_deg", "rate_deg_s"): number(p["controls"][surface][key], f"{surface}.{key}", 1e-9)
    mission = p["test_mission"]
    number(mission["takeoff_alt_m"], "takeoff altitude", 1)
    number(mission["timeout_s"], "mission timeout", 1)
    if not mission["waypoints"]: raise ValueError("Mission needs at least one waypoint")
    for point in [*mission["waypoints"], mission["land"]]:
        if not isinstance(point, list) or len(point) != 3: raise ValueError("Mission points need [N,E,AGL]")
        for v in point: number(v, "mission coordinate", -100000, 100000)
        number(point[2], "mission altitude AGL", 0)
    for key, value in p["autopilot"]["params"].items():
        if not isinstance(key, str) or not key.replace("_", "").isalnum():
            raise ValueError("Invalid autopilot parameter name")
        number(value, f"autopilot.{key}")
    for xs, ys in [("alpha_deg", "CL"), ("alpha_deg", "CD"), ("alpha_deg", "Cm"),
                   ("beta_deg", "CY_beta"), ("beta_deg", "Cl_beta"), ("beta_deg", "Cn_beta")]:
        x, y = p["tables"][xs], p["tables"][ys]
        if len(x) != len(y) or len(x) < 2 or any(b <= a for a,b in zip(x,x[1:])):
            raise ValueError(f"Invalid aerodynamic table: {xs}/{ys}")
    if not isinstance(p["name"], str) or not p["name"].replace("_", "").isalnum():
        raise ValueError("Aircraft name must contain only letters, digits or underscores")
    return p
