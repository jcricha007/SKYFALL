"""Native-run observations with explicit host/pose clocks, not flight acceptance."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import threading
import time

from .inspection import _finite_json, _object

EVENT_FILE = "flight-events.jsonl"
KINDS = {"session.started", "session.message", "session.finished", "process.started",
         "process.exited", "process.stop_requested", "process.cleanup_failed",
         "mission.plan", "mission.uploaded", "mission.result", "mavlink.message",
         "pilot.phase", "pilot.command", "pilot.mode_confirmed", "pilot.sign_calibration",
         "pilot.maneuver", "connectivity.check", "gcs.transport", "viewer.world"}


def bridge_shutdown(run, events):
    """A terminated SITL can exit nonzero. Its cooperative bridge must stop cleanly."""
    bridge = events["processes"].get("bridge", {})
    code = bridge.get("exit_code")
    try:
        status = _object(Path(run) / "bridge-result.json")["status"]
    except (OSError, ValueError, KeyError) as exc:
        status = f"Missing or invalid bridge result: {exc}"
    return {"passed": type(code) is int and code == 0 and status == "stopped",
            "exit_code": code, "status": status}


class FlightEvents:
    """One serialized journal shared by supervisor, recorder and mission thread.

    Pose context is the latest *received* pose, not a synchronized MAVLink clock.
    Age is measured on the host monotonic clock and remains visible even if stale.
    """
    def __init__(self, run, clock=time.monotonic):
        self.clock = clock
        self.origin = clock()
        self.lock = threading.Lock()
        self.pose = None
        self.sequence = 0
        self.digest = hashlib.sha256()
        self.stream = (Path(run) / EVENT_FILE).open("xb")

    def observe_pose(self, pose):
        with self.lock:
            self.pose = (self.clock(), {"sim_time_s": pose.t, "north_m": pose.north,
                "east_m": pose.east, "altitude_m": -pose.down, "phase": pose.phase})

    def record(self, kind, data):
        if kind not in KINDS or not isinstance(data, dict):
            raise ValueError("Unsupported flight event")
        with self.lock:
            if self.stream.closed: raise RuntimeError("Flight event journal is closed")
            now = self.clock()
            row = {"schema_version": 1, "sequence": self.sequence + 1,
                   "utc": datetime.now(timezone.utc).isoformat(),
                   "elapsed_wall_s": now - self.origin, "kind": kind, "data": data,
                   "pose": None if self.pose is None else
                       {**self.pose[1], "age_wall_s": now - self.pose[0]}}
            raw = (json.dumps(row, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8")
            self.stream.write(raw)
            self.stream.flush()
            self.digest.update(raw)
            self.sequence += 1

    def close(self, complete=True):
        with self.lock:
            self.stream.close()
            return {"schema_version": 1, "path": EVENT_FILE, "sha256": self.digest.hexdigest(),
                    "count": self.sequence, "complete": bool(complete)}


def _number(value, nonnegative=False):
    return (type(value) in (int, float) and abs(value) <= 1e15 and math.isfinite(value)
            and (not nonnegative or value >= 0))


def _validate(row, count, elapsed):
    required = {"schema_version", "sequence", "utc", "elapsed_wall_s", "kind", "data", "pose"}
    if not isinstance(row, dict) or set(row) != required:
        raise ValueError("Invalid flight event fields")
    _finite_json(row)
    if type(row["schema_version"]) is not int or row["schema_version"] != 1:
        raise ValueError("Unsupported flight event schema")
    if type(row["sequence"]) is not int or row["sequence"] != count:
        raise ValueError("Flight event sequence is missing, repeated or out of order")
    if not _number(row["elapsed_wall_s"], True) or row["elapsed_wall_s"] < elapsed:
        raise ValueError("Flight event host clock moved backwards or is invalid")
    if not isinstance(row["utc"], str) or datetime.fromisoformat(row["utc"]).utcoffset() is None:
        raise ValueError("Flight event UTC time requires an offset")
    if not isinstance(row["kind"], str) or row["kind"] not in KINDS or not isinstance(row["data"], dict):
        raise ValueError("Invalid flight event kind/data")
    pose = row["pose"]
    if pose is not None:
        fields = {"sim_time_s", "age_wall_s", "north_m", "east_m", "altitude_m", "phase"}
        if not isinstance(pose, dict) or set(pose) != fields:
            raise ValueError("Invalid event pose context")
        if any(not _number(pose[k], k in ("sim_time_s", "age_wall_s")) for k in fields - {"phase"}):
            raise ValueError("Invalid event pose number")
        if type(pose["phase"]) is not int or pose["phase"] not in (0, 1, 2, 3):
            raise ValueError("Invalid event pose phase")


def inspect_flight_events(run_dir):
    """Check a stopped journal against its manifest and expose mission/exit evidence.

    Older recordings cannot gain missing event timing retrospectively. Consistent
    failed-run diagnostics are valid evidence; consistency is not mission success.
    """
    run = Path(run_dir).resolve()
    result = {"schema_version": 1, "run": str(run), "available": False, "consistent": False,
              "state": None, "session_error": None, "event_count": 0, "processes": {},
              "mission_plan": None, "timeline": [], "issues": [], "limitations": [
                  "Host receipt observations; pose time is not MAVLink message generation time.",
                  "Pose age uses host wall seconds; stale context is never treated as synchronization.",
                  "An autopilot reached/current event does not establish spatial gate passage.",
                  "An exit code and stop request do not prove whether a user closed or a process crashed.",
                  "Hashes establish consistency, not authenticity or aircraft-model validation.",
              ]}
    try:
        before = (run / "run.json").read_bytes()
        meta = _object(run / "run.json")
        result.update(state=meta.get("state"), session_error=meta.get("error"))
        manifest = meta.get("flight_events")
        if manifest is None:
            raise ValueError("No finalized structured flight events; this may be an older or active run")
        if (not isinstance(manifest, dict) or type(manifest.get("schema_version")) is not int
                or manifest["schema_version"] != 1 or manifest.get("path") != EVENT_FILE
                or type(manifest.get("count")) is not int or manifest["count"] < 1):
            raise ValueError("Invalid flight_events manifest")
        if meta.get("state") not in {"stopped", "failed", "mission-ended", "checks-completed", "engine-smoke-completed", "duration-reached"}:
            raise ValueError("Inspect a stopped run")
        result["available"] = True
        digest = hashlib.sha256()
        elapsed, last = -1, None
        processes = {}
        with (run / EVENT_FILE).open("rb") as stream:
            for count, raw in enumerate(stream, 1):
                if len(raw) > 1024 * 1024 or count > 1000000:
                    raise ValueError("Flight event journal exceeds inspection limits")
                digest.update(raw)
                row = json.loads(raw)
                _validate(row, count, elapsed)
                elapsed, last = row["elapsed_wall_s"], row
                result["event_count"] = count
                kind, data = row["kind"], row["data"]
                if count == 1 and kind != "session.started": raise ValueError("Missing session start")
                if kind == "session.finished" and count != manifest["count"]:
                    raise ValueError("Events follow session finish")
                if kind == "process.started":
                    name = data.get("name")
                    if (not isinstance(name, str) or not name or name in processes
                            or type(data.get("pid")) is not int or data["pid"] <= 0):
                        raise ValueError("Invalid or duplicate process start")
                    processes[name] = {"pid": data["pid"], "exit_code": None, "stop_requests": []}
                elif kind in ("process.exited", "process.stop_requested"):
                    name = data.get("name")
                    if not isinstance(name, str) or name not in processes or data.get("pid") != processes[name]["pid"]:
                        raise ValueError("Process event has no matching start")
                    item = processes[name]
                    if kind == "process.exited":
                        if type(data.get("exit_code")) is not int or item["exit_code"] is not None:
                            raise ValueError("Invalid or repeated process exit")
                        item["exit_code"] = data["exit_code"]
                    else:
                        if data.get("method") not in {"stop-file", "terminate", "kill"}:
                            raise ValueError("Invalid stop request")
                        item["stop_requests"].append(data["method"])
                if kind == "mission.plan": result["mission_plan"] = data
                if kind not in {"session.message", "process.started", "mission.plan"}:
                    result["timeline"].append(row)
        if digest.hexdigest() != manifest.get("sha256") or result["event_count"] != manifest["count"]:
            raise ValueError("Flight event bytes/count do not match run.json")
        if not last or last["kind"] != "session.finished" or last["data"].get("state") != meta["state"]:
            raise ValueError("Missing or inconsistent session finish")
        if manifest.get("complete") is not True:
            raise ValueError("Flight event recording or cleanup was incomplete")
        saved = meta.get("processes", {})
        if not isinstance(saved, dict) or set(saved) != set(processes):
            raise ValueError("Process inventory differs from run.json")
        for name, item in processes.items():
            if (not isinstance(saved[name], dict) or item["exit_code"] is None
                    or any(type(saved[name].get(k)) is not type(v) or saved[name][k] != v for k, v in item.items())):
                raise ValueError(f"Process lifecycle differs from run.json: {name}")
        result["processes"] = saved
        if before != (run / "run.json").read_bytes(): raise ValueError("Run changed during inspection")
        if hashlib.sha256((run / EVENT_FILE).read_bytes()).hexdigest() != digest.hexdigest():
            raise ValueError("Flight event journal changed during inspection")
        result["consistent"] = True
    except (OSError, ValueError, TypeError) as exc:
        result["issues"].append(str(exc))
    return result
