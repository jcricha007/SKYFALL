"""Sequential trials around the existing native supervisor and saved-run checks."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import math
import os
from pathlib import Path
import platform
import threading

from . import __version__
from .assessment import assess_run, load_profile, validate_profile
from .flight_events import bridge_shutdown, inspect_flight_events
from .inspection import inspect_run, _object
from .model import resolve, write_json
from .scenario import validate_scenario
from .session import ports_available, run_session


def _utc():
    return datetime.now(timezone.utc).isoformat()


def _hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _checkpoint(root, result):
    # Only replace the generated index in this exclusively created campaign.
    temporary = root / "campaign.json.tmp"
    write_json(temporary, result)
    os.replace(temporary, root / "campaign.json")


def _check(name, passed, detail=None):
    return {"id": name, "passed": bool(passed), "detail": detail}


def _input_issues(root, result):
    issues = []
    for name, key in (("scenario", "scenario"), ("profile", "profile"), ("model_resolved", "model")):
        try:
            if _hash(root / f"{name}.json") != result["inputs"][f"{key}_sha256"]:
                raise ValueError(f"Archived {name} changed during the campaign")
        except (OSError, ValueError) as exc:
            issues.append(str(exc))
    return issues


def _trial_evidence(run, kind, triggered_at, error, profile, scenario, sitl_hash, model_hash):
    saved = inspect_run(run)
    events = inspect_flight_events(run)
    expected_state = "stopped" if kind == "stop" else "mission-ended"
    try:
        meta = _object(run / "run.json")
    except (OSError, ValueError):
        meta = {}
    try:
        same_scenario = _object(run / "scenario.json") == scenario
    except (OSError, ValueError):
        same_scenario = False
    required = {"bridge", "sitl"}
    if scenario.get("require_viewer"):
        required.add("viewer")
    if kind == "flight" and scenario.get("mission_planner_command"):
        required.add("mission-planner")
    children = events["processes"]
    shutdown = bridge_shutdown(run, events)
    viewer_shutdown = meta.get("viewer_shutdown")
    checks = [
        _check("supervisor_returned", error is None, error),
        _check("expected_state", saved["state"] == expected_state,
               {"expected": expected_state, "actual": saved["state"]}),
        _check("saved_files_consistent", saved["consistent"], saved["issues"]),
        _check("events_consistent", events["consistent"], events["issues"]),
        _check("bridge_shutdown", shutdown["passed"], shutdown),
        _check("poses_digest_verified", saved.get("poses_hash_matches") is True),
        _check("owned_children_reaped", required <= set(children)
               and all(type(p.get("exit_code")) is int for p in children.values()),
               {"required": sorted(required), "recorded": sorted(children)}),
        _check("same_scenario", same_scenario),
        _check("same_model", meta.get("model_sha256") == model_hash),
        _check("same_sitl_binary", meta.get("sitl_sha256") == sitl_hash),
    ]
    if "viewer" in required:
        from .viewer_metrics import clean_shutdown, supports_shutdown
        if supports_shutdown(scenario.get("viewer_command", [])) or (
                isinstance(viewer_shutdown, dict) and viewer_shutdown.get("supported")):
            checks.append(_check("viewer_shutdown", clean_shutdown(viewer_shutdown, children.get("viewer")),
                                 viewer_shutdown))
    if kind == "stop":
        checks.append(_check("scheduled_stop_reached", triggered_at is not None, triggered_at))
    else:
        checks.append(_check("automatic_disarm", saved.get("mission") == {"status": "disarmed"},
                             saved.get("mission")))
    ports_released = False
    try:
        ports_available(viewer=bool(scenario.get("require_viewer")),
                        viewer_status=bool(scenario.get("viewer_status")))
        ports_released = True
        checks.append(_check("ports_released", True))
    except OSError as exc:
        checks.append(_check("ports_released", False, str(exc)))
    assessment = assess_run(run, profile) if kind == "flight" else None
    try:
        bridge = _object(run / "bridge-result.json")
    except (OSError, ValueError):
        bridge = {}
    summary = {
        "state": saved["state"], "error": error, "integration_passed": all(c["passed"] for c in checks),
        "checks": checks, "recording": saved["recording"],
        "sitl_startup": meta.get("sitl_startup"),
        "viewer_shutdown": viewer_shutdown,
        "pose_delivery": {k: bridge[k] for k in ("max_pose_send_gap_s", "gap_after_pose_t",
                                                 "max_servo_gap_s", "max_servo_wait_s") if k in bridge},
        "mission_planner_link": meta.get("mission_planner_link"),
        "processes": {name: {k: process.get(k) for k in
                      ("pid", "exit_code", "exit_context", "stop_requests")}
                      for name, process in children.items()},
        "event_count": events["event_count"], "stop_trigger_sim_time_s": triggered_at,
        "cleanup_verified": events["consistent"] and ports_released,
        "profile_status": assessment["status"] if assessment else "not-assessed",
        "failed_profile_checks": [c["id"] for c in assessment["checks"] if not c["passed"]]
                                 if assessment else [],
        "waypoints": assessment["waypoints"] if assessment else [],
        "metrics": assessment.get("metrics", {}) if assessment else {},
    }
    return summary, saved, events, assessment


def _aggregate(result):
    flights = [t for t in result["trials"] if t["kind"] == "flight"]
    statuses = [t.get("profile_status", "inconclusive") for t in flights]
    # Missing repeats cannot be reported as a passed flight campaign.
    if len(flights) != result["repeats"] or "inconclusive" in statuses:
        profile_status = "inconclusive"
    elif "failed" in statuses:
        profile_status = "failed"
    else:
        profile_status = "passed"
    result["flight_profile_status"] = profile_status
    measured = [t for t in flights if t.get("state") == "mission-ended" and t.get("integration_passed")]
    result["flights_completed"] = len(measured)
    result["metric_trials"] = [t["name"] for t in measured]
    result["accepted"] = result["integration_status"] == "passed" and profile_status == "passed"
    result["metric_ranges"] = {}
    # These ranges are measurements, not a new tolerance or repeatability verdict.
    for field in ("elapsed_s", "max_altitude_m", "max_airspeed_mps", "final_land_distance_m"):
        values = [t.get("metrics", {}).get(field) for t in measured]
        values = [v for v in values if type(v) in (float, int) and math.isfinite(v)]
        if values:
            result["metric_ranges"][field] = {"count": len(values), "min": min(values),
                                              "max": max(values), "spread": max(values) - min(values)}


def campaign_exit_code(result):
    if result["state"] == "cancelled":
        return 130
    if result["integration_status"] == "failed":
        return 1
    if result["state"] != "completed" or result["flight_profile_status"] == "inconclusive":
        return 2
    return 0 if result["accepted"] else 1


def run_campaign(scenario, output, repeats=2, stop_after_s=5., profile=None,
                 stop_event=None, emit=print):
    """Stop at a declared pose time, then run identical fresh automatic flights.

    Native runtimes are never installed, rebuilt or globally terminated here.
    A known spatial failure does not suppress later repeated measurements; a
    lifecycle, evidence, identity or port-release failure stops the campaign.
    """
    scenario = deepcopy(validate_scenario(deepcopy(scenario)))
    profile = validate_profile(profile) if profile is not None else load_profile()
    if type(repeats) is not int or not 2 <= repeats <= 10:
        raise ValueError("Campaign repeats must be an integer from 2 to 10")
    if (type(stop_after_s) not in (float, int) or not math.isfinite(stop_after_s)
            or not 0 < stop_after_s < scenario["duration_s"]):
        raise ValueError("Stop time must be positive and less than the scenario duration")
    exe = Path(scenario.get("sitl_executable", "")).expanduser().resolve()
    if not exe.is_file():
        raise ValueError("Configure a local ArduPlane SITL executable before running a campaign")
    scenario["sitl_executable"] = str(exe)
    for field in ("viewer_command", "mission_planner_command"):
        if scenario.get(field):
            command = Path(scenario[field][0]).expanduser().resolve()
            if not command.is_file():
                raise ValueError(f"{field}: executable is missing")
            scenario[field][0] = str(command)
    model, _ = resolve(scenario)
    sitl_hash = _hash(exe)
    root = Path(output).resolve()
    root.mkdir(parents=True, exist_ok=False)
    (root / "trials").mkdir()
    (root / "diagnostics").mkdir()
    write_json(root / "scenario.json", scenario)
    write_json(root / "profile.json", profile)
    # Use the same writer as prepare(), including Windows newline handling.
    write_json(root / "model_resolved.json", model)
    model_hash = _hash(root / "model_resolved.json")
    outer_stop = stop_event or threading.Event()
    plan = [{"name": "000-stop", "kind": "stop"}] + [
        {"name": f"{i:03d}-flight", "kind": "flight"} for i in range(1, repeats + 1)]
    result = {
        "schema_version": 1, "kind": "native-flight-campaign", "path": str(root),
        "created_utc": _utc(), "state": "running", "integration_status": "running",
        "flight_profile_status": "inconclusive", "accepted": False,
        "repeats": repeats, "stop_after_sim_s": stop_after_s, "plan": plan,
        "trials": [], "issues": [], "model_status": "estimated-unvalidated",
        "inputs": {"scenario_sha256": _hash(root / "scenario.json"),
                   "profile_sha256": _hash(root / "profile.json"),
                   "model_sha256": model_hash, "sitl_sha256": sitl_hash},
        "environment": {"platform": platform.platform(), "python": platform.python_version(),
                        "skyfall": __version__, "packages": {name: importlib.metadata.version(name)
                        for name in ("numpy", "PyYAML", "jsbsim", "pymavlink")}},
        "coverage": {"required_viewer": bool(scenario.get("require_viewer")),
                     "viewer_configured": bool(scenario.get("viewer_command")),
                     "mission_planner_configured": bool(scenario.get("mission_planner_command"))},
        "limitations": [
            "A lifecycle pass and normal disarm do not establish flight performance or model validity.",
            "Saved-file hashes establish consistency, not authenticity.",
            "Repeated metric ranges have no added acceptance tolerance or determinism claim.",
            "Viewer lifecycle is checked. Mission Planner link records the last socket observation only. "
            "Rendering, cameras and GCS telemetry require separate checks.",
            "SITL executable identity does not pin external DLLs, Unreal assets or the host installation.",
        ],
    }
    _checkpoint(root, result)
    try:
        emit(f"Campaign: {root}")
        emit(f"Plan: Stop at {stop_after_s:g} simulation seconds, then {repeats} automatic flights")
        for item in plan:
            if outer_stop.is_set() or (root / "stop.request").exists():
                outer_stop.set()
                break
            run = root / "trials" / item["name"]
            trial = {**item, "run": str(run.relative_to(root)), "state": "running"}
            result["trials"].append(trial)
            _checkpoint(root, result)
            local_stop, finished = threading.Event(), threading.Event()
            trigger = {"time": None}
            monitor_errors = []

            def observe(pose):
                if item["kind"] == "stop" and trigger["time"] is None and pose.t >= stop_after_s:
                    trigger["time"] = pose.t
                    local_stop.set()

            def monitor():
                try:
                    while not finished.wait(.05):
                        if outer_stop.is_set() or (root / "stop.request").exists():
                            outer_stop.set()
                            local_stop.set()
                            return
                except OSError as exc:
                    monitor_errors.append(str(exc))
                    local_stop.set()

            watcher = threading.Thread(target=monitor, name="skyfall-campaign-stop", daemon=True)
            watcher.start()
            error = None
            try:
                emit(f"Starting {item['name']}")
                if _hash(exe) != sitl_hash:
                    raise ValueError("SITL binary changed since campaign preparation; no new session started")
                input_issues = _input_issues(root, result)
                if input_issues:
                    raise ValueError("; ".join(input_issues))
                run_session(deepcopy(scenario), run, fly_mission=True, stop_event=local_stop,
                            on_pose=observe, emit=emit)
            except KeyboardInterrupt:
                outer_stop.set()
                error = "Campaign interrupted by user"
            except Exception as exc:
                error = str(exc)
            finally:
                finished.set()
                watcher.join(timeout=2)
            if watcher.is_alive(): monitor_errors.append("Campaign stop monitor did not finish")
            if monitor_errors:
                error = "; ".join(([error] if error else []) + monitor_errors)
            summary, saved, events, assessment = _trial_evidence(
                run, item["kind"], trigger["time"], error, profile, scenario, sitl_hash, model_hash)
            trial.update(summary)
            directory = root / "diagnostics" / item["name"]
            directory.mkdir()
            reports = {"inspection": saved, "events": events}
            if assessment is not None: reports["assessment"] = assessment
            trial["reports"] = {}
            for name, report in reports.items():
                path = directory / f"{name}.json"
                write_json(path, report)
                trial["reports"][name] = {"path": str(path.relative_to(root)), "sha256": _hash(path)}
            input_issues = _input_issues(root, result)
            trial["checks"].append(_check("campaign_inputs_unchanged", not input_issues, input_issues))
            trial["integration_passed"] = all(c["passed"] for c in trial["checks"])
            _checkpoint(root, result)
            emit(f"{item['name']}: lifecycle {'PASS' if trial['integration_passed'] else 'FAIL'}, "
                 f"flight profile {trial['profile_status']}")
            if outer_stop.is_set() or not trial["integration_passed"]:
                break
        if outer_stop.is_set():
            cleanup_ok = all(t.get("cleanup_verified") for t in result["trials"])
            result.update(state="cancelled" if cleanup_ok else "failed",
                          integration_status="cancelled" if cleanup_ok else "failed")
        elif len(result["trials"]) == len(plan) and all(t.get("integration_passed") for t in result["trials"]):
            result.update(state="completed", integration_status="passed")
        else:
            result.update(state="failed", integration_status="failed")
    except KeyboardInterrupt:
        result.update(state="cancelled", integration_status="cancelled")
    except Exception as exc:
        result.update(state="failed", integration_status="failed")
        result["issues"].append(str(exc))
    finally:
        input_issues = _input_issues(root, result)
        if input_issues:
            result.update(state="failed", integration_status="failed")
            result["issues"].extend(input_issues)
        result["finished_utc"] = _utc()
        _aggregate(result)
        _checkpoint(root, result)
    return result


def console_summary(result):
    """Keep the live console compact; the archive contains complete reports."""
    return {key: result[key] for key in ("path", "state", "integration_status", "flight_profile_status",
            "accepted", "model_status", "coverage", "flights_completed", "repeats", "metric_ranges", "issues")} | {
        "trials": [{key: t.get(key) for key in ("name", "state", "error", "integration_passed", "profile_status",
                    "failed_profile_checks")} | {"failed_integration_checks": [
                        c for c in t.get("checks", []) if not c["passed"]]} for t in result["trials"]]}
