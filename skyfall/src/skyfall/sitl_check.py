"""Bounded, connection-only validation of a local ArduPlane simulator."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import threading

from .flight_events import inspect_flight_events
from .model import write_json
from .scenario import default_scenario
from .session import run_session
from .sitl_discovery import inspect_candidate
from .telemetry import recording_digest


class Evidence:
    """Require new simulation time between heartbeats on the same controller link."""

    def __init__(self):
        self.stop = threading.Event()
        self.start = self.latest = self.previous = None
        self.advancing = 0
        self.complete = False

    def pose(self, sample):
        if self.start is None:
            self.start = sample.t
        self.latest = sample.t

    def observe(self, kind, fields):
        if kind != "HEARTBEAT":
            return
        if fields.get("type") != 1 or fields.get("autopilot") != 3:
            raise RuntimeError("Expected the fixed-wing ArduPilot controller")
        mode = fields.get("base_mode")
        if type(mode) is not int or mode & 128:
            raise RuntimeError("Expected a disarmed SITL heartbeat")
        latest = self.latest
        if latest is None or (self.previous is not None and latest <= self.previous):
            return
        self.previous = latest
        self.advancing += 1
        if self.advancing >= 3 and latest - self.start >= 1:
            self.complete = True
            self.stop.set()


def check(executable, output):
    """Run in a new output directory with no mission, viewer or ground station."""
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    result = dict(schema_version=1, passed=False, check="sitl-connect", mission_requested=False)
    try:
        exe = Path(executable).resolve(strict=True)
        candidate = inspect_candidate(exe)
        result["version"] = candidate.version
        with exe.open("rb") as stream:
            result["sitl_sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
        scenario = dict(default_scenario(), sitl_executable=str(exe), duration_s=30,
                        speedup=1, flight_mode="mission", mission_planner_command=[],
                        viewer_command=[], require_viewer=False, viewer_status=False)
        evidence = Evidence()
        run = output / "session"
        run_session(scenario, run, connect_only=True, stop_event=evidence.stop,
                    on_observation=evidence.observe, on_pose=evidence.pose,
                    emit=lambda line: print(line, file=sys.stderr))
        meta = json.loads((run / "run.json").read_bytes())
        link = meta.get("sitl_link", {})
        result.update(heartbeats=link.get("heartbeats", 0), advancing_heartbeats=evidence.advancing,
                      source=link.get("source"), samples=meta["report"]["samples"])
        if (not evidence.complete or not link.get("ready") or not link.get("pose_received")
                or result["heartbeats"] < 3 or result["samples"] < 3):
            raise RuntimeError("No sustained disarmed ArduPlane and JSBSim connection")
        if (meta["mode"] != "sitl-connect" or meta["state"] != "stopped" or "mission" in meta
                or meta.get("cleanup_errors") or set(meta["processes"]) != {"bridge", "sitl"}
                or any(p["exit_code"] is None for p in meta["processes"].values())
                or meta["sitl_sha256"] != result["sitl_sha256"]):
            raise RuntimeError("Unexpected session, executable or process cleanup")
        if not inspect_flight_events(run)["consistent"]:
            raise RuntimeError("Inconsistent flight event journal")
        result["poses_sha256"] = recording_digest(run / "poses.jsonl", meta)
        result["observed_span_s"] = evidence.previous - evidence.start
        result["passed"] = True
    except Exception as exc:
        result["error"] = str(exc)
    write_json(output / "sitl-check.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sitl", required=True, type=Path, help="Trusted local ArduPlane SITL executable")
    parser.add_argument("--output", required=True, type=Path, help="Fresh local folder")
    args = parser.parse_args()
    try:
        receipt = check(args.sitl, args.output)
    except OSError as exc:
        parser.error(str(exc))
    print(json.dumps(receipt, indent=2))
    return 0 if receipt["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
