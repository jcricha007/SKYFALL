"""Read-only comparison of matched retained calm and frozen-weather simulator runs."""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import re
import sys

from .assessment import assess_run
from .flight_environment import default_environment, validate_environment
from .performance_scorecard import UNITS

WEATHER = ("historical_weather", "forecast_weather")
MAX_METADATA = 8 * 1024 * 1024
HEX = re.compile(r"[0-9a-f]{64}\Z")
METRICS = ("elapsed_s", "max_altitude_m", "max_airspeed_mps",
           "final_land_distance_m", "final_land_altitude_error_m")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate metadata key")
        result[key] = value
    return result


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _bounded(path):
    with path.open("rb") as stream:
        data = stream.read(MAX_METADATA + 1)
    if len(data) > MAX_METADATA:
        raise ValueError(f"{path.name}: metadata exceeds the review limit")
    return data


def _read(path):
    data = _bounded(path)
    value = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(value, dict):
        raise ValueError(f"{path.name}: expected an object")
    _canonical(value)  # Reject all non-finite numbers, including overflowing exponents.
    return value, _digest(data)


def _pin(value, label):
    if type(value) is not str or not HEX.fullmatch(value):
        raise ValueError(f"Missing or invalid recorded {label}")
    return value


def _run(path, profile):
    scenario, scenario_sha = _read(path / "scenario.json")
    meta, run_sha = _read(path / "run.json")
    model, model_sha = _read(path / "sim/model_resolved.json")
    defaults_file = path / "sitl/defaults.parm"
    defaults_sha = _digest(_bounded(defaults_file))
    environment_sha = None
    recorded_environment = scenario.get("flight_environment")
    environment = deepcopy(recorded_environment) if recorded_environment is not None else default_environment()
    if recorded_environment is not None:
        sidecar, environment_sha = _read(path / "flight-environment.json")
        if _canonical(sidecar) != _canonical(recorded_environment):
            raise ValueError("Saved flight environment differs from the scenario")
    elif (path / "flight-environment.json").exists():
        raise ValueError("Undeclared saved flight environment")
    validate_environment(environment)
    snapshots = {key: environment.pop(key) for key in WEATHER if key in environment}
    active = [(key, value) for key, value in snapshots.items() if value is not None]

    wind = model["environment"].get("wind_mps")
    if (type(wind) is not list or len(wind) != 3 or
            any(type(value) not in (int, float) for value in wind)):
        raise ValueError("Missing resolved N/E/D wind")
    weather = None
    if active:
        kind, snapshot = active[0]
        if kind == "forecast_weather":
            from . import forecast_weather as reader
            home = model["environment"]["home"]
            expected_wind = reader.wind_at_altitude(snapshot, home["alt_m"])
        else:
            from . import historical_weather as reader
            home = model["environment"]["home"]
            expected_wind = reader.conditions(snapshot)["wind_ned_mps"]
        reader.validate_home(snapshot, home)
        if wind != expected_wind:
            raise ValueError("Resolved wind does not match the frozen weather input")
        weather = {"kind": kind, "snapshot_sha256": _digest(_canonical(snapshot)),
                   "resolved_home_wind_ned_mps": wind}
    elif (any(wind) or any(environment["shear_ned_per_m"]) or environment["gusts"] or
          environment["turbulence"]["model"] != "disabled"):
        raise ValueError("Calm baseline has wind, shear, gusts, or turbulence")

    if not active and (environment["temperature_offset_c"] != 0 or
                       environment["pressure_sl_pa"] != 101325):
        raise ValueError("Calm baseline does not use the reference atmosphere")
    if scenario.get("fault_schedule") is not None:
        raise ValueError("Fault scenarios are out of scope for this weather-only review")
    # No path from the scenario is executed or followed. The existing assessment
    # checks retained artifacts, completion and telemetry against the same profile.
    for key, digest in (("scenario_sha256", scenario_sha), ("model_sha256", model_sha)):
        if meta.get(key) != digest:
            raise ValueError(f"Saved {key} does not match the recorded bytes")
    _pin(meta.get("model_xml_sha256"), "model XML digest")
    sitl_sha = _pin(meta.get("sitl_sha256"), "simulator binary digest")
    assessment = assess_run(path, profile=profile)
    hashes = assessment["input_sha256"]
    if hashes.get("run.json") != run_sha or hashes.get("sim/model_resolved.json") != model_sha:
        raise ValueError("Recorded run changed or is not readable")
    checks = {check["id"]: check["passed"] for check in assessment["checks"]}
    if (assessment["status"] == "inconclusive" or not all(
        checks.get(name) for name in ("automatic_mission_completed", "strictly_increasing_time", "sample_gap")
    )):
        raise ValueError("Expected consistent, completed automated-simulator evidence without gaps")
    if _read(path / "scenario.json")[1] != scenario_sha:
        raise ValueError("Scenario changed during review")
    if _digest(_bounded(defaults_file)) != defaults_sha:
        raise ValueError("Simulator defaults changed during review")
    sidecar_path = path / "flight-environment.json"
    if environment_sha is not None:
        if _read(sidecar_path)[1] != environment_sha:
            raise ValueError("Saved flight environment changed during review")
    elif sidecar_path.exists():
        raise ValueError("Undeclared saved flight environment appeared during review")

    overrides = scenario["overrides"].get("environment", {})
    if "wind_mps" in overrides:
        raise ValueError("Manual steady-wind overrides are out of scope")
    common_scenario = {key: value for key, value in scenario.items()
                       if key not in ("name", "flight_environment")}
    common_scenario["flight_environment"] = environment
    common_model = deepcopy(model)
    del common_model["environment"]["wind_mps"]
    return {
        "setup": _digest(_canonical([common_scenario, common_model, sitl_sha, defaults_sha,
                                      meta["model_xml_sha256"], meta.get("upstream"),
                                      meta.get("redpoint_version")])),
        "weather": weather, "assessment": assessment, "scenario_sha256": scenario_sha,
        "environment_sha256": environment_sha, "simulator_defaults_sha256": defaults_sha,
    }


def compare_runs(calm, weather, *, profile=None):
    """Return weather−calm metric deltas, never a physical validation verdict."""
    calm, weather = Path(calm).resolve(), Path(weather).resolve()
    if calm == weather:
        raise ValueError("Select two separate retained runs")
    a, b = (_run(path, profile) for path in (calm, weather))
    if a["weather"] is not None or b["weather"] is None:
        raise ValueError("Select a calm baseline first and a frozen-weather run second")
    if a["setup"] != b["setup"]:
        raise ValueError("Model, simulator, or non-weather scenario settings do not match")
    assessments = [row["assessment"] for row in (a, b)]
    if assessments[0]["profile_sha256"] != assessments[1]["profile_sha256"]:
        raise ValueError("The two assessments used different profiles")
    if assessments[0]["input_sha256"]["poses.jsonl"] == assessments[1]["input_sha256"]["poses.jsonl"]:
        raise ValueError("The files contain the same recording; expected independent recordings")
    metrics = []
    for key in METRICS:
        before, after = (row["metrics"].get(key) for row in assessments)
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in (before, after)):
            raise ValueError(f"Missing finite reviewed metric: {key}")
        delta = after - before
        if not math.isfinite(delta):
            raise ValueError(f"Metric delta exceeds the finite range: {key}")
        metrics.append({"metric": key, "unit": UNITS[key], "calm": before,
                        "weather": after, "weather_minus_calm": delta})
    return {
        "schema_version": 1, "kind": "redpoint-saved-weather-comparison",
        "status": "matched_saved_evidence", "engineering_qualification": "not_assessed",
        "common_setup_sha256": a["setup"], "weather_input": b["weather"], "metrics": metrics,
        "runs": {label: {"assessment_status": item["assessment"]["status"],
                         "input_sha256": item["assessment"]["input_sha256"],
                         "scenario_sha256": item["scenario_sha256"],
                         "environment_sha256": item["environment_sha256"],
                         "simulator_defaults_sha256": item["simulator_defaults_sha256"],
                         "failed_checks": [check["id"] for check in item["assessment"]["checks"]
                                           if not check["passed"]]}
                 for label, item in (("calm", a), ("weather", b))},
        "assessment_profile_sha256": assessments[0]["profile_sha256"],
        "scope": "Observed retained simulator metrics only; hashes are not authenticity, "
                 "and matching settings do not isolate weather as the sole causal effect.",
    }


def main(argv=None):
    from .assessment import load_profile

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("calm", type=Path)
    parser.add_argument("weather", type=Path)
    parser.add_argument("--profile", type=Path, help="Apply an existing assessment profile to both runs")
    args = parser.parse_args(argv)
    try:
        result = compare_runs(args.calm, args.weather, profile=load_profile(args.profile))
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError, RuntimeError) as exc:
        print(f"Weather comparison refused: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
