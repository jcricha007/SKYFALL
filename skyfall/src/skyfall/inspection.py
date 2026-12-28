"""Read-only consistency checks for saved evidence, not flight qualification."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from .telemetry import read_poses


def _finite_json(value):
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Nonfinite JSON number")
    if isinstance(value, dict):
        for item in value.values(): _finite_json(item)
    elif isinstance(value, list):
        for item in value: _finite_json(item)


def _unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError("Duplicate field in retained JSON")
        fields[key] = value
    return fields


def _decode_object(raw, filename):
    try:
        value = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_unique_fields,
            parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"Nonfinite JSON constant: {value}")),
        )
        _finite_json(value)
    except UnicodeDecodeError as exc:
        raise ValueError(f"{filename}: invalid UTF-8 at byte offset {exc.start}") from None
    except json.JSONDecodeError as exc:
        raise ValueError(f"{filename}: {exc.msg} (line {exc.lineno}, column {exc.colno})") from None
    except RecursionError:
        raise ValueError(f"{filename}: retained JSON is nested too deeply") from None
    except ValueError as exc:
        raise ValueError(f"{filename}: {exc}") from None
    if not isinstance(value, dict):
        raise ValueError(f"{filename}: expected a JSON object")
    return value


def _object(path):
    return _decode_object(path.read_bytes(), path.name)


def inspect_run(run_dir, stop_event=None):
    """Inspect existing files without rewriting reports or starting any runtime.

    Hash matching establishes consistency with the saved manifest only, not its
    authenticity. Active runs are inconclusive: their files can still change.
    """
    run = Path(run_dir)
    issues = []
    result = {
        "schema_version": 1, "run": str(run.resolve()),
        "consistent": False, "state": None, "mode": None,
        "manifest_sha256": None,
        "model_status": "estimated-unvalidated", "model_hash_matches": False,
        "recording": None, "issues": issues,
        "limitations": [
            "Consistency with saved files is not authenticity or aircraft-model validation.",
            "No dynamics, ArduPlane, Unreal, terrain or landing acceptance is performed.",
            "Inspect a stopped run; files are not locked against concurrent changes.",
        ],
    }
    def problem(code, message):
        issues.append({"code": code, "message": message})
    def cancelled():
        if stop_event is None or not stop_event.is_set():
            return False
        problem("cancelled", "Inspection cancelled; saved evidence was not fully checked")
        return True

    if cancelled():
        return result
    try:
        raw_manifest = (run / "run.json").read_bytes()
        result["manifest_sha256"] = hashlib.sha256(raw_manifest).hexdigest()
        meta = _decode_object(raw_manifest, "run.json")
    except (OSError, ValueError) as exc:
        problem("manifest", str(exc))
        return result
    if cancelled():
        return result
    result["state"], result["mode"] = meta.get("state"), meta.get("mode")
    if type(meta.get("schema_version")) is not int or meta["schema_version"] != 1:
        problem("manifest-schema", "Expected run schema_version 1")
    terminal = {"prepared", "stopped", "failed", "mission-ended", "checks-completed", "engine-smoke-completed", "duration-reached"}
    if not isinstance(result["state"], str) or result["state"] not in terminal:
        problem("lifecycle", "Run is active or has an unknown state; inspection is inconclusive")
    if meta.get("model_status") != "estimated-unvalidated":
        problem("model-status", "Unsupported model status; no fidelity promotion is accepted")
    result["session_error"] = meta.get("error")
    result["mission"] = meta.get("mission")
    for key in ("sitl_link", "mission_planner_link"):
        if key in meta:
            result[key] = meta[key]
    try:
        digest = hashlib.sha256((run / "sim/model_resolved.json").read_bytes()).hexdigest()
        result["model_hash_matches"] = digest == meta.get("model_sha256")
        if not result["model_hash_matches"]:
            problem("model-hash", "Resolved model bytes do not match run.json model_sha256")
    except OSError as exc:
        problem("model-hash", str(exc))
    if cancelled():
        return result
    # New manifests bind the actual XML and scenario as well as resolved numbers.
    try:
        if 'scenario_sha256' in meta:
            if hashlib.sha256((run/'scenario.json').read_bytes()).hexdigest() != meta['scenario_sha256']:
                problem('scenario-hash','Scenario bytes do not match the saved manifest')
        if meta.get('model_xml_sha256'):
            model = _object(run/'sim/model_resolved.json')
            name = model.get('name')
            if not isinstance(name,str) or not name.replace('_','').isalnum():
                raise ValueError('Invalid model name in recorded model')
            xml = run/'jsbsim_root/aircraft'/name/(name+'.xml')
            if hashlib.sha256(xml.read_bytes()).hexdigest()!=meta['model_xml_sha256']:
                problem('xml-hash','Native aircraft XML differs from the saved manifest')
        if meta.get('aircraft_sha256'):
            from .aircraft_definition import digest
            definition = _object(run/'aircraft-definition.json')
            if digest(definition)!=meta['aircraft_sha256']:
                problem('aircraft-hash','Aircraft definition differs from the saved manifest')
    except (OSError,ValueError,TypeError) as exc:
        problem('input-hash',str(exc))
    if cancelled():
        return result
    path = run / "poses.jsonl"
    if not path.exists() and result["state"] == "prepared":
        if (run / "report.json").exists() or "report" in meta:
            problem("report", "Prepared run has a saved report but no recording to verify it against")
        result["consistent"] = not issues
        return result
    count, first, last, gap = 0, None, None, 0.0
    max_alt, max_speed, phases = None, None, set()
    try:
        recording_hash = hashlib.sha256()
        for pose in read_poses(path, digest=recording_hash):
            if cancelled():
                return result
            count += 1
            if first is None: first = pose.t
            if last is not None: gap = max(gap, pose.t - last)
            last = pose.t
            max_alt = max(-pose.down, max_alt if max_alt is not None else -pose.down)
            max_speed = max(pose.airspeed, max_speed if max_speed is not None else pose.airspeed)
            phases.add(pose.phase)
    except (OSError, ValueError) as exc:
        problem("recording", str(exc))
        return result
    if cancelled():
        return result
    result["poses_hash_matches"] = None
    if "poses_sha256" in meta:
        result["poses_hash_matches"] = recording_hash.hexdigest() == meta["poses_sha256"]
        if not result["poses_hash_matches"]:
            problem("poses-hash", "Recording bytes differ from run.json poses_sha256")
    else:
        result["limitations"].append("No pose digest recorded. Only summary consistency was checked.")
    result["recording"] = {
        "samples": count, "first_time_s": first, "last_time_s": last,
        "elapsed_s": last - first if count else 0.0, "max_sample_gap_s": gap,
        "max_altitude_agl_m": max_alt, "max_airspeed_mps": max_speed,
        "phases": sorted(phases),
    }
    if not count:
        problem("recording-empty", "No recorded poses; no trajectory evidence is available")
    expected = {"schema_version": 1, "samples": count, "sim_time_s": last or 0,
                "max_altitude_agl_m": max_alt, "max_airspeed_mps": max_speed,
                "phases": sorted(phases), "model_status": "estimated-unvalidated"}
    for name, saved in [("report.json", None), ("run.json report", meta.get("report"))]:
        if name == "report.json":
            try: saved = _object(run / name)
            except (OSError, ValueError) as exc:
                problem("report", str(exc))
                continue
        if not isinstance(saved, dict):
            problem("report", f"{name}: missing report object")
        else:
            for key, value in expected.items():
                # JSON true must not pass as the numeric value 1.
                actual = saved.get(key)
                invalid_type = isinstance(actual, bool)
                if key in ("schema_version", "samples"):
                    invalid_type = type(actual) is not int
                if key == "phases":
                    invalid_type = not isinstance(actual, list) or any(type(p) is not int for p in actual)
                if key not in saved or actual != value or invalid_type:
                    problem("report-mismatch", f"{name}: {key} differs from the recorded poses")
    if not cancelled():
        result["consistent"] = not issues
    return result
