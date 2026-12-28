"""Review an operator-selected interval from an existing REDPOINT simulator run."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from .assessment import _checkpoint, _fingerprints, _mission, save_assessment
from .inspection import _object, inspect_run
from .protocol import PHASES
from .telemetry import read_poses

MAX_DURATION_S = 120
MAX_WINDOW_SAMPLES = 10_000
MAX_RECORDING_BYTES = 256 * 1024 * 1024


def _bounded(value, low, high, label):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f"{label} must be in [{low}, {high}]")
    return float(value)


def review_landing_window(run_dir, start_s, end_s, *, max_gap_s, stop_event=None):
    """Describe simulator telemetry, not flare, contact, or landing success.

    Input times are simulation clock seconds, not offsets from the recording
    start. No interpolation occurs at the window boundaries or across gaps.
    """
    start_s = _bounded(start_s, 0, 1e7, "Window start (s)")
    end_s = _bounded(end_s, 0, 1e7, "Window end (s)")
    max_gap_s = _bounded(max_gap_s, 0.001, 5, "Max sample gap (s)")
    if not 0 < end_s - start_s <= MAX_DURATION_S:
        raise ValueError(f"Window duration must be positive and at most {MAX_DURATION_S} s")
    run = Path(run_dir).resolve()
    result = {
        "schema_version": 1, "kind": "redpoint_landing_replay", "run": str(run),
        "status": "inconclusive", "model_status": "estimated-unvalidated",
        "requested_interval_s": [start_s, end_s], "max_gap_s": max_gap_s,
        "input_sha256": {}, "samples": [], "issues": [], "observations": None,
        "limitations": [
            "This is simulator replay only; there is no landing acceptance or pass/fail.",
            "The selected interval is not an inferred flare window.",
            "Poses cannot establish touchdown, weight-on-wheels, flare mode, or commanded control.",
            "Down-position changes give interval-average rates, not touchdown sink rate.",
            "Recorded altitude is relative to home, not terrain or runway height.",
            "Input hashes establish file consistency, not authenticity.",
        ],
    }
    try:
        _checkpoint(stop_event)
        source = run / "poses.jsonl"
        if source.stat().st_size > MAX_RECORDING_BYTES:
            raise ValueError("Recording exceeds the replay inspection byte limit")
        before = _fingerprints(run, stop_event)
        result["input_sha256"] = before
        inspection = inspect_run(run, stop_event=stop_event)
        _checkpoint(stop_event)
        if not inspection["consistent"]:
            result["issues"].extend(inspection["issues"])
            return result
        if inspection["recording"] is None:
            raise ValueError("No poses to review")
        _, land = _mission(_object(run / "sim/model_resolved.json"))
        samples = []
        previous = None
        invalid_interval = False
        for pose in read_poses(source):
            _checkpoint(stop_event)
            if pose.t < start_s:
                continue
            if pose.t > end_s:
                break
            if len(samples) >= MAX_WINDOW_SAMPLES:
                raise ValueError("Window exceeds the sample limit; select a shorter interval")
            rate = None
            if previous is not None:
                gap = pose.t - previous.t
                if not 0 < gap <= max_gap_s:
                    invalid_interval = True
                elif PHASES[previous.phase] == PHASES[pose.phase] == "FLIGHT":
                    rate = (pose.down - previous.down) / gap
            samples.append({
                "time_s": pose.t, "phase": PHASES[pose.phase],
                "north_m": pose.north, "east_m": pose.east,
                "home_relative_altitude_m": -pose.down,
                "pitch_deg": math.degrees(pose.pitch), "airspeed_mps": pose.airspeed,
                "distance_to_land_target_m": math.hypot(pose.north - land[0], pose.east - land[1]),
                "average_down_rate_mps_from_previous": rate,
            })
            previous = pose
        if before != _fingerprints(run, stop_event):
            raise ValueError("Input files changed during replay review; stop the run and retry")
        result["samples"] = samples
        if len(samples) < 2:
            raise ValueError("Selected window has fewer than two recorded poses")
        if samples[0]["time_s"] - start_s > max_gap_s or end_s - samples[-1]["time_s"] > max_gap_s:
            raise ValueError("Selected window extends beyond the observed sample coverage")
        if invalid_interval:
            raise ValueError("Selected window contains a sample gap or duplicate timestamp")
        result["observations"] = {
            "sample_count": len(samples),
            "observed_interval_s": [samples[0]["time_s"], samples[-1]["time_s"]],
            "land_target_home_ne_alt_m": land,
            "pitch_change_deg": samples[-1]["pitch_deg"] - samples[0]["pitch_deg"],
            "recorded_crash_in_window": any(sample["phase"] == "CRASHED" for sample in samples),
        }
        result["status"] = "observations_available"
    except (OSError, ValueError) as exc:
        result["issues"].append({
            "code": "cancelled" if isinstance(exc, InterruptedError) else "input",
            "message": str(exc),
        })
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--start-s", type=float, required=True)
    parser.add_argument("--end-s", type=float, required=True)
    parser.add_argument("--max-gap-s", type=float, required=True)
    parser.add_argument("--output", type=Path, help="New JSON file outside the source run")
    args = parser.parse_args(argv)
    try:
        result = review_landing_window(args.run, args.start_s, args.end_s, max_gap_s=args.max_gap_s)
        if args.output is not None:
            save_assessment(result, args.output)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, allow_nan=False))
    return 0 if result["status"] == "observations_available" else 2


if __name__ == "__main__":
    raise SystemExit(main())
