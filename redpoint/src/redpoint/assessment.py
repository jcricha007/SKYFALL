"""Assess saved native-flight evidence against explicit limits; never run physics.

PRISM's explicit contracts and analytical tests inform this adapter. The existing
REDPOINT recording, consistency inspector and OXCART mission remain authoritative.
No PRISM module or second dynamics solver is imported.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path

from .inspection import _object, inspect_run
from .telemetry import read_poses

PROFILE_PATH = Path(__file__).parent / "resources/flight-profile.json"
INPUTS = ("run.json", "sim/model_resolved.json", "report.json", "poses.jsonl")
LIMITS = (
    "min_elapsed_s", "max_elapsed_s", "max_sample_gap_s", "min_peak_altitude_m",
    "max_peak_altitude_m", "max_airspeed_mps", "waypoint_radius_m",
    "waypoint_altitude_tolerance_m", "final_land_distance_m",
    "final_land_altitude_tolerance_m",
)


def validate_profile(profile):
    keys = {"schema_version", "name", "purpose", "frame", *LIMITS}
    if not isinstance(profile, dict) or set(profile) != keys:
        raise ValueError("Flight profile requires exactly the schema-1 fields; no unknown limits")
    if type(profile["schema_version"]) is not int or profile["schema_version"] != 1:
        raise ValueError("Flight profile requires schema_version 1")
    if profile["frame"] != "home_north_east_altitude_m":
        raise ValueError("Flight profile requires home north/east and altitude in metres")
    for key in ("name", "purpose"):
        if not isinstance(profile[key], str) or not profile[key].strip() or len(profile[key]) > 1000:
            raise ValueError(f"Flight profile {key} must be a nonempty label")
    for key in LIMITS:
        value = profile[key]
        if type(value) not in (int, float) or not 0 < value <= 1e6 or not math.isfinite(value):
            raise ValueError(f"Flight profile {key} must be finite, positive and at most 1000000")
    for low, high in (("min_elapsed_s", "max_elapsed_s"),
                      ("min_peak_altitude_m", "max_peak_altitude_m")):
        if profile[low] > profile[high]:
            raise ValueError(f"Flight profile {low} exceeds {high}")
    return deepcopy(profile)


def load_profile(path=None):
    return validate_profile(_object(Path(path) if path is not None else PROFILE_PATH))


def _checkpoint(stop_event):
    if stop_event is not None and stop_event.is_set():
        raise InterruptedError("Flight assessment cancelled")


def _fingerprints(run, stop_event):
    result = {}
    for name in INPUTS:
        digest = hashlib.sha256()
        with (run / name).open("rb") as stream:
            while block := stream.read(1024 * 1024):
                _checkpoint(stop_event)
                digest.update(block)
        result[name] = digest.hexdigest()
    return result


def _mission(model):
    mission = model.get("test_mission")
    if not isinstance(mission, dict):
        raise ValueError("Resolved model has no test_mission")
    waypoints, land = mission.get("waypoints"), mission.get("land")
    if not isinstance(waypoints, list) or not 1 <= len(waypoints) <= 1000:
        raise ValueError("Resolved mission requires 1–1000 waypoints")
    for point in [*waypoints, land]:
        if (not isinstance(point, list) or len(point) != 3 or
            any(type(x) not in (int, float) or abs(x) > 1e6 or not math.isfinite(x) for x in point)
            or point[2] < 0):
            raise ValueError("Mission points require finite [north, east, altitude] metres; altitude >= 0")
    return waypoints, land


def assess_run(run_dir, profile=None, stop_event=None):
    """Read stopped native-run files without changing them or starting a runtime.

    Ordered gates consume separate recorded samples. Later waypoints cannot
    silently pass after a missed gate, and no interpolation fills telemetry gaps.
    Gate positions come from the hash-checked resolved model, not a live scenario.
    """
    profile = load_profile() if profile is None else validate_profile(profile)
    run = Path(run_dir).resolve()
    canonical = json.dumps(profile, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    result = {
        "schema_version": 1, "assessment_version": 2, "run": str(run),
        "status": "inconclusive", "passed": False,
        "model_status": "estimated-unvalidated", "profile": profile,
        "profile_sha256": hashlib.sha256(canonical).hexdigest(),
        "input_sha256": {}, "checks": [], "waypoints": [], "issues": [],
        "limitations": [
            "Passing means these recorded samples meet this profile, not aircraft-model validation.",
            "Waypoint gates use recorded home-relative N/E and -down altitude, not MAVLink command acknowledgements.",
            "Final LAND distance is the final recorded position, not a measured touchdown point or sink rate.",
            "No Unreal rendering, terrain contact, Mission Planner operation or control stability is assessed.",
            "Hashes establish consistency, not authenticity. Files are not locked; inspect a stopped run.",
        ],
    }

    def check(name, passed, measured, required):
        result["checks"].append({"id": name, "passed": bool(passed),
                                 "measured": measured, "required": required})

    try:
        _checkpoint(stop_event)
        before = _fingerprints(run, stop_event)
        result["input_sha256"] = before
        inspection = inspect_run(run, stop_event=stop_event)
        result["inspection"] = inspection
        _checkpoint(stop_event)
        check("saved_evidence_consistent", inspection["consistent"], inspection["issues"], [])
        if not inspection["consistent"]:
            result["issues"].append({"code": "evidence", "message": "Saved evidence is incomplete or inconsistent"})
            return result
        _checkpoint(stop_event)
        meta = _object(run / "run.json")
        waypoints, land = _mission(_object(run / "sim/model_resolved.json"))
        check("automatic_mission_completed", meta.get("mode") == "sitl-mission" and
              meta.get("state") == "mission-ended" and meta.get("mission") == {"status": "disarmed"}
              and not meta.get("error"),
              {key: meta.get(key) for key in ("mode", "state", "mission", "error")},
              "sitl-mission / mission-ended / disarmed / no error")
        result["waypoints"] = [
            {"index": index + 1, "target_ne_alt_m": point, "status": "blocked",
             "first_entry_time_s": None, "closest_horizontal_m": None,
             "altitude_error_at_closest_m": None, "closest_time_s": None,
             "altitude_at_closest_m": None, "phase_at_closest": None,
             "closest_eligible_horizontal_m": None, "closest_eligible_time_s": None}
            for index, point in enumerate(waypoints)
        ]
        next_gate = 0
        first = last = None
        duplicate_times = 0
        gap = 0.0
        max_alt = max_speed = -math.inf
        negative_airspeed = False
        crashed = False
        for pose in read_poses(run / "poses.jsonl"):
            _checkpoint(stop_event)
            if first is None:
                first = pose
            if last is not None:
                gap = max(gap, pose.t - last.t)
                duplicate_times += int(pose.t == last.t)
            last = pose
            altitude = -pose.down
            max_alt, max_speed = max(max_alt, altitude), max(max_speed, pose.airspeed)
            negative_airspeed = negative_airspeed or pose.airspeed < 0
            crashed = crashed or pose.phase == 3
            if next_gate < len(waypoints):
                gate = result["waypoints"][next_gate]
                target = waypoints[next_gate]
                distance = math.hypot(pose.north - target[0], pose.east - target[1])
                altitude_error = abs(altitude - target[2])
                if gate["closest_horizontal_m"] is None or distance < gate["closest_horizontal_m"]:
                    gate.update(closest_horizontal_m=distance, altitude_error_at_closest_m=altitude_error,
                                closest_time_s=pose.t, altitude_at_closest_m=altitude, phase_at_closest=pose.phase)
                eligible = pose.phase == 2 and altitude_error <= profile["waypoint_altitude_tolerance_m"]
                if eligible and (gate["closest_eligible_horizontal_m"] is None or distance < gate["closest_eligible_horizontal_m"]):
                    gate.update(closest_eligible_horizontal_m=distance, closest_eligible_time_s=pose.t)
                gate["status"] = "missed"
                if eligible and distance <= profile["waypoint_radius_m"]:
                    gate.update(status="passed", first_entry_time_s=pose.t)
                    next_gate += 1
        if first is None:
            raise ValueError("No poses to assess")
        elapsed = last.t - first.t
        final_distance = math.hypot(last.north - land[0], last.east - land[1])
        final_altitude_error = abs(-last.down - land[2])
        result["metrics"] = {
            "elapsed_s": elapsed, "max_sample_gap_s": gap, "duplicate_timestamps": duplicate_times,
            "max_altitude_m": max_alt, "max_airspeed_mps": max_speed,
            "final_land_distance_m": final_distance, "final_land_altitude_error_m": final_altitude_error,
            "land_target_ne_alt_m": land, "final_ne_alt_m": [last.north, last.east, -last.down],
        }
        check("strictly_increasing_time", duplicate_times == 0, duplicate_times, 0)
        check("sample_gap", gap <= profile["max_sample_gap_s"], gap, {"max_s": profile["max_sample_gap_s"]})
        check("elapsed_time", profile["min_elapsed_s"] <= elapsed <= profile["max_elapsed_s"],
              elapsed, {"min_s": profile["min_elapsed_s"], "max_s": profile["max_elapsed_s"]})
        check("peak_altitude", profile["min_peak_altitude_m"] <= max_alt <= profile["max_peak_altitude_m"],
              max_alt, {"min_m": profile["min_peak_altitude_m"], "max_m": profile["max_peak_altitude_m"]})
        check("airspeed", not negative_airspeed and max_speed <= profile["max_airspeed_mps"],
              {"max_mps": max_speed, "negative_sample": negative_airspeed},
              {"min_mps": 0, "max_mps": profile["max_airspeed_mps"]})
        check("no_recorded_crash", not crashed, crashed, False)
        check("ordered_waypoint_gates", next_gate == len(waypoints), next_gate, len(waypoints))
        check("final_land_position", final_distance <= profile["final_land_distance_m"], final_distance,
              {"max_m": profile["final_land_distance_m"]})
        check("final_land_altitude", final_altitude_error <= profile["final_land_altitude_tolerance_m"],
              final_altitude_error, {"max_error_m": profile["final_land_altitude_tolerance_m"]})
        after = _fingerprints(run, stop_event)
        if before != after:
            raise ValueError("Input files changed during assessment; stop the run and retry")
        result["passed"] = all(item["passed"] for item in result["checks"])
        result["status"] = "passed" if result["passed"] else "failed"
    except (OSError, ValueError) as exc:
        result["issues"].append({"code": "cancelled" if isinstance(exc, InterruptedError) else "input",
                                  "message": str(exc)})
    return result


def save_assessment(result, output):
    """Export a new report outside the original run; never replace saved evidence."""
    output = Path(output).resolve()
    if output.is_relative_to(Path(result["run"]).resolve()):
        raise ValueError("Save the assessment outside the source run directory")
    text = json.dumps(result, indent=2, allow_nan=False) + "\n"
    with output.open("x", encoding="utf-8") as stream:
        stream.write(text)
    return output
