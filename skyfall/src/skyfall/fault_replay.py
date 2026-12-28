"""Cross-check retained simulator fault observations without running a controller."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path

from .faults import validate_faults
from .inspection import _object, inspect_run

FILES = {
    "run.json": 1 << 20, "scenario.json": 1 << 20, "fault-requested.json": 1 << 20,
    "fault-result.json": 1 << 20, "fault-output.csv": 64 << 20,
    "sim/model_resolved.json": 16 << 20, "report.json": 1 << 20, "poses.jsonl": 256 << 20,
}
CSV_HEADER = ["t", "id", "kind", "target", "command_norm", "applied_value",
              "actual_output", "output_unit"]
CSV_ROW_LIMIT = 500_000


def _checkpoint(stop_event):
    if stop_event is not None and stop_event.is_set():
        raise InterruptedError("Fault review cancelled")


def _hash_inputs(root, stop_event=None):
    result = {}
    for name, cap in FILES.items():
        _checkpoint(stop_event)
        path = root / name
        if not path.is_file() or path.stat().st_size > cap:
            raise ValueError(f"Missing or oversized fault evidence: {name}")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            count = 0
            while block := stream.read(1 << 20):
                _checkpoint(stop_event)
                count += len(block)
                if count > cap:
                    raise ValueError(f"Fault evidence grew beyond limit: {name}")
                digest.update(block)
        result[name] = digest.hexdigest()
    return result


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _observations(path, events, stop_event=None):
    evidence = {identity: {"samples": 0} for identity in events}
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        if next(reader, None) != CSV_HEADER:
            raise ValueError("Unexpected fault-output.csv header")
        for index, row in enumerate(reader, 1):
            _checkpoint(stop_event)
            if index > CSV_ROW_LIMIT:
                raise ValueError("Fault output exceeds the row budget")
            if len(row) != len(CSV_HEADER) or row[1] not in events:
                raise ValueError(f"Unrecognized fault output row {index}")
            t, identity, kind, target, command, applied, output, unit = row
            event = events[identity]
            if (kind, target, unit) != (event["kind"], event["target"],
                                        "lbf" if event["target"] == "edf" else "rad"):
                raise ValueError(f"Identity or unit mismatch in fault output row {index}")
            t, command, applied, output = map(float, (t, command, applied, output))
            if not all(math.isfinite(v) for v in (t, command, applied, output)):
                raise ValueError(f"Nonfinite fault output row {index}")
            if not event["start_s"] <= t < event["start_s"] + event["duration_s"]:
                raise ValueError(f"Observation outside the scheduled window in fault output row {index}")
            current = evidence[identity]
            if current["samples"] and t < current["last_applied_s"] - 1e-9:
                raise ValueError(f"Fault observation clock moved backwards in row {index}")
            current.setdefault("first_applied_s", t)
            current["last_applied_s"] = t
            current["samples"] += 1
            current["unit"] = unit
            current["min_actual_output"] = min(output, current.get("min_actual_output", output))
            current["max_actual_output"] = max(output, current.get("max_actual_output", output))
    return evidence


def review_fault_recording(run_dir, *, stop_event=None):
    """Check cross-file agreement, not source authenticity or fault correctness."""
    root = Path(run_dir).resolve()
    before = _hash_inputs(root, stop_event)
    inspection = inspect_run(root, stop_event=stop_event)
    _checkpoint(stop_event)
    if not inspection["consistent"] or not inspection["recording"]:
        raise ValueError("Run evidence is inconsistent or does not contain a stopped recording")
    meta = _object(root / "run.json")
    if meta.get("scenario_sha256") != before["scenario.json"]:
        raise ValueError("The stopped run must bind the saved scenario by SHA-256")
    scenario = _object(root / "scenario.json")
    requested = _object(root / "fault-requested.json")
    validate_faults(requested, scenario["duration_s"])
    if _canonical(requested) != _canonical(scenario.get("fault_schedule")):
        raise ValueError("Fault request differs from the saved scenario")
    events = {event["id"]: event for event in requested["events"]}
    if not events:
        raise ValueError("No scheduled fault events to review")
    measured = _observations(root / "fault-output.csv", events, stop_event)
    summary = _object(root / "fault-result.json")
    records = summary.get("events")
    if type(summary.get("schema_version")) is not int or summary["schema_version"] != 1 or not isinstance(records, list):
        raise ValueError("Unsupported fault result record")
    expected = [
        dict(requested=event, samples=measured[identity]["samples"],
             **({"status": "applied", "first_applied_s": measured[identity]["first_applied_s"],
                 "last_applied_s": measured[identity]["last_applied_s"]}
                if measured[identity]["samples"] else {"status": "not-applied"}))
        for identity, event in events.items()
    ]
    def matches(record, want):
        return (type(record) is dict and record.keys() == want.keys()
                and _canonical(record["requested"]) == _canonical(want["requested"])
                and type(record["samples"]) is int and record["samples"] == want["samples"]
                and record["status"] == want["status"]
                and all(type(record[key]) in (int, float) and record[key] == want[key]
                        for key in ("first_applied_s", "last_applied_s") if key in want))

    if len(records) != len(expected) or not all(matches(record, want)
                                                for record, want in zip(records, expected)):
        raise ValueError("Fault result summary does not match the retained observations")
    if before != _hash_inputs(root, stop_event):
        raise ValueError("Fault evidence changed during review")
    _checkpoint(stop_event)
    return {
        "schema_version": 1, "kind": "redpoint_retained_fault_review",
        "status": "records_consistent", "run_state": inspection["state"],
        "model_status": "estimated-unvalidated", "file_sha256": before,
        "events": [{"requested": event, "observation_status": "observed" if measured[identity]["samples"] else "not_observed",
                    **measured[identity]} for identity, event in events.items()],
        "limitations": ["This verifies agreement between retained files, not authenticity or controller performance.",
                        "Not observed does not identify why a simulated event was not recorded.",
                        "No runtime, controller, hardware, recovery, or flight qualification."],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="Stopped simulator run directory")
    args = parser.parse_args(argv)
    try:
        report = review_fault_recording(args.run)
    except (ValueError, OSError, KeyError, TypeError, csv.Error, OverflowError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
