"""Observation/cleanup regressions, including real loopback MAVLink and JSBSim."""
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from redpoint import session
from redpoint.cli import main
from redpoint.flight_events import EVENT_FILE, FlightEvents, inspect_flight_events
from redpoint.mission import ObservedConnection
from redpoint.model import write_json
from redpoint.protocol import Pose
from redpoint.scenario import default_scenario


def test_local_sitl_workspace_preserves_outputs_and_defaults(tmp_path, monkeypatch):
    monkeypatch.setattr(session.tempfile, "gettempdir", lambda: str(tmp_path))
    run = tmp_path / "run"
    destination = run / "sitl"
    destination.mkdir(parents=True)
    defaults = destination / "defaults.parm"
    defaults.write_bytes(b"original")
    work = session._sitl_workspace(run)
    assert work.parent == tmp_path and not list(work.iterdir())
    (work / "logs").mkdir()
    (work / "logs/flight.BIN").write_bytes(b"log")
    (work / "eeprom.bin").write_bytes(b"state")
    session._retain_sitl_files(work, run)
    assert (destination / "logs/flight.BIN").read_bytes() == b"log"
    assert (destination / "eeprom.bin").read_bytes() == b"state"
    assert defaults.read_bytes() == b"original" and not work.exists()

    work = session._sitl_workspace(run)
    (work / defaults.name).write_bytes(b"unexpected")
    with pytest.raises(ValueError, match="archive"):
        session._retain_sitl_files(work, run)
    assert defaults.read_bytes() == b"original"
    assert (work / defaults.name).read_bytes() == b"unexpected"


def sample(t=12):
    return Pose(t, 10, 20, -35, 0, 0, 0, 25, 0, 0, 0, .5, 2)


@pytest.fixture
def journal_run(tmp_path):
    clock = [100.0]
    log = FlightEvents(tmp_path, clock=lambda: clock[0])
    log.record("session.started", {"mode": "sitl-mission"})
    log.record("process.started", {"name": "viewer", "pid": 42})
    clock[0] += 1
    log.observe_pose(sample())
    clock[0] += .25
    log.record("mavlink.message", {"message_type": "MISSION_CURRENT", "source_system": 1,
                                  "source_component": 1, "fields": {"seq": 3}})
    clock[0] += 2  # A stale last pose must retain its measured receipt age.
    log.record("process.exited", {"name": "viewer", "pid": 42, "exit_code": 7,
                                  "context": "running", "stop_requested": False})
    log.record("session.finished", {"state": "failed", "cleanup_errors": []})
    meta = {"state": "failed", "error": "viewer exited", "flight_events": log.close(),
            "processes": {"viewer": {"pid": 42, "exit_code": 7, "stop_requests": []}}}
    write_json(tmp_path / "run.json", meta)
    return tmp_path


def test_failed_run_has_readonly_consistent_observations_with_explicit_clocks(journal_run):
    before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in journal_run.iterdir()}
    result = inspect_flight_events(journal_run)
    assert result["consistent"] and result["state"] == "failed" and result["event_count"] == 5
    current = next(row for row in result["timeline"] if row["kind"] == "mavlink.message")
    assert current["elapsed_wall_s"] == 1.25
    assert current["pose"]["sim_time_s"] == 12 and current["pose"]["age_wall_s"] == .25
    exit_event = next(row for row in result["timeline"] if row["kind"] == "process.exited")
    assert exit_event["pose"]["age_wall_s"] == 2.25
    assert result["processes"]["viewer"]["exit_code"] == 7
    assert before == {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in journal_run.iterdir()}


@pytest.mark.parametrize("damage", ["hash", "sequence", "clock", "pose", "schema", "kind", "finish",
                                      "count", "process", "active", "incomplete", "missing", "truncated"])
def test_corrupt_or_incomplete_events_never_look_consistent(journal_run, damage):
    meta = json.loads((journal_run / "run.json").read_text())
    path = journal_run / EVENT_FILE
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    if damage == "sequence": rows[2]["sequence"] = 9
    elif damage == "clock": rows[-1]["elapsed_wall_s"] = 0
    elif damage == "pose": rows[2]["pose"]["age_wall_s"] = -1
    elif damage == "schema": rows[2]["schema_version"] = True
    elif damage == "kind": rows[2]["kind"] = "unsupported.event"
    elif damage == "finish": rows[-1]["data"]["state"] = "mission-ended"
    elif damage == "count": meta["flight_events"]["count"] += 1
    elif damage == "process": meta["processes"]["viewer"]["exit_code"] = 0
    elif damage == "active": meta["state"] = "running"
    elif damage == "incomplete": meta["flight_events"]["complete"] = False
    raw = "".join(json.dumps(row) + "\n" for row in rows).encode()
    if damage == "truncated": raw = raw[:-12]
    path.write_bytes(raw)
    if damage != "hash": meta["flight_events"]["sha256"] = hashlib.sha256(raw).hexdigest()
    if damage == "missing": path.unlink()
    write_json(journal_run / "run.json", meta)
    result = inspect_flight_events(journal_run)
    assert not result["consistent"] and result["issues"]


def test_legacy_runs_are_explicitly_unavailable_not_backfilled(tmp_path, capsys):
    write_json(tmp_path / "run.json", {"state": "mission-ended"})
    (tmp_path / "events.jsonl").write_text('{"message":"Mission: 3 WP"}\n')
    assert main(["flight-events", str(tmp_path)]) == 2
    result = json.loads(capsys.readouterr().out)
    assert not result["available"] and not result["consistent"]
    assert not (tmp_path / EVENT_FILE).exists()


def test_cli_diagnostic_consistency_is_not_flight_success(journal_run, capsys):
    assert main(["flight-events", str(journal_run)]) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "failed"


def test_concurrent_mission_and_supervisor_writes_are_serialized(tmp_path):
    log = FlightEvents(tmp_path)
    log.record("session.started", {})
    def write_events(index):
        for number in range(50):
            log.observe_pose(sample(number))
            log.record("session.message", {"message": f"{index}/{number}"})
    threads = [threading.Thread(target=write_events, args=(i,)) for i in range(4)]
    for thread in threads: thread.start()
    for thread in threads: thread.join()
    log.record("session.finished", {"state": "stopped"})
    write_json(tmp_path / "run.json", {"state": "stopped", "flight_events": log.close()})
    result = inspect_flight_events(tmp_path)
    assert result["consistent"] and result["event_count"] == 202
    rows = [json.loads(line) for line in (tmp_path / EVENT_FILE).read_text().splitlines()]
    assert len({row["data"]["message"] for row in rows if row["kind"] == "session.message"}) == 200


def test_real_loopback_mavlink_retains_progress_during_filtered_wait_and_ignores_other_sources():
    from pymavlink import mavutil
    raw = mavutil.mavlink_connection("udpin:127.0.0.1:0", source_system=254)
    source = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    class Wire:
        def write(self, packet): source.sendto(packet, raw.port.getsockname())
    wire = mavutil.mavlink.MAVLink(Wire(), srcSystem=255, srcComponent=190)
    events = []
    link = ObservedConnection(raw, threading.Event(), lambda k, d: events.append((k, d)))
    try:
        wire.heartbeat_send(6, 8, 0, 0, 0)  # Routed GCS cannot select the vehicle.
        wire.srcSystem, wire.srcComponent = 1, 1
        wire.heartbeat_send(1, 3, 128, 10, 4)
        assert link.wait_heartbeat(timeout=2).base_mode == 128
        wire.srcComponent = 190
        wire.heartbeat_send(6, 8, 0, 0, 0)  # Same sysid, wrong component cannot report disarm.
        wire.srcComponent = 1
        wire.mission_current_send(3)
        wire.mission_current_send(3)
        wire.mission_item_reached_send(2)
        wire.heartbeat_send(1, 3, 0, 10, 4)
        assert link.recv_match(type="HEARTBEAT", blocking=True, timeout=2).base_mode == 0
        assert [data["message_type"] for _, data in events] == [
            "HEARTBEAT", "MISSION_CURRENT", "MISSION_ITEM_REACHED", "HEARTBEAT"]
        assert events[1][1]["fields"]["seq"] == 3
        assert all(data["source_component"] == 1 for _, data in events)
    finally:
        link.close()
        source.close()


def test_heartbeat_silence_and_stop_are_bounded():
    clock = [0.0]
    heartbeat = SimpleNamespace(get_type=lambda: "HEARTBEAT", get_srcSystem=lambda: 1,
                               get_srcComponent=lambda: 1, autopilot=3, base_mode=0,
                               get_fieldnames=lambda: ["autopilot", "base_mode"])
    class Connection:
        def recv_match(self, **_):
            clock[0] += .25
            if clock[0] == .25: return heartbeat
    stop = threading.Event()
    link = ObservedConnection(Connection(), stop, clock=lambda: clock[0], heartbeat_timeout=1)
    assert link.wait_heartbeat() is heartbeat
    with pytest.raises(TimeoutError, match="heartbeat silent"):
        link.recv_match(type="MISSION_CURRENT", blocking=True, timeout=15)
    assert clock[0] < 2
    stop.set()
    with pytest.raises(InterruptedError): link.wait_heartbeat()


def test_stop_while_waiting_for_initial_heartbeat_closes_connection(monkeypatch):
    from pymavlink import mavutil
    from redpoint.mission import fly
    stop = threading.Event()
    closed = []
    class Connection:
        def recv_match(self, **_): stop.set()
        def close(self): closed.append(True)
    monkeypatch.setattr(mavutil, "mavlink_connection", lambda *_, **__: Connection())
    assert fly({}, stop) == "cancelled"
    assert closed == [True]


@pytest.mark.parametrize("cleanup_fails", [False, "terminate", "journal"])
def test_unexpected_viewer_exit_records_code_and_cleanup_attempts_every_child(tmp_path, monkeypatch, cleanup_fails):
    scenario = default_scenario()
    scenario.update(sitl_executable=sys.executable, viewer_command=[sys.executable, "fixture-viewer"], require_viewer=True)
    monkeypatch.setattr(session.subprocess, "ABOVE_NORMAL_PRIORITY_CLASS", 0x8000, raising=False)
    processes = []
    keeper_closed = []
    class Process:
        def __init__(self, argv, stdout, **options):
            self.name = "bridge" if "redpoint.worker" in argv else "viewer" if "fixture-viewer" in argv else "sitl"
            assert options["creationflags"] == (0 if self.name == "viewer" else 0x8000)
            self.pid, self.returncode, self.stopped = len(processes) + 101, None, False
            processes.append(self)
            if self.name == "bridge": stdout.write("BRIDGE_READY\n"); stdout.flush()
        def poll(self):
            if self.name == "viewer" and len(processes) == 3: self.returncode = 71
            return self.returncode
        def terminate(self):
            assert keeper_closed  # Our client is closed before the SITL listener.
            if self.name == "sitl":
                assert next(p for p in processes if p.name == "bridge").stopped
            self.stopped = True
            if self.name == "sitl" and cleanup_fails == "terminate": raise OSError("simulated terminate failure")
            self.returncode = 0
        def wait(self, **_): self.stopped = True; self.returncode = 0; return 0
    monkeypatch.setattr(session.subprocess, "Popen", Process)
    monkeypatch.setattr(session, "wait_for_viewer", lambda *_, **__: True)
    monkeypatch.setattr(session, "Recorder", lambda run, cb, *, viewer_port: SimpleNamespace(
        error=None, start=lambda: cb(sample()), close=lambda: None))
    monkeypatch.setattr(session.socket, "create_connection", lambda *_, **__: SimpleNamespace(
        settimeout=lambda _: None, recv=lambda _: b"", shutdown=lambda _: None,
        close=lambda: keeper_closed.append(True)))
    if cleanup_fails == "journal":
        record = FlightEvents.record
        def fail_stop_event(self, kind, data):
            if kind == "process.stop_requested": raise OSError("simulated journal write failure")
            return record(self, kind, data)
        monkeypatch.setattr(FlightEvents, "record", fail_stop_event)
    run = tmp_path / "viewer-failure"
    with pytest.raises(RuntimeError, match="viewer exited.*71"):
        session.run_session(scenario, run, emit=lambda _: None)
    meta = json.loads((run / "run.json").read_text())
    assert meta["state"] == "failed" and "71" in meta["error"]
    assert meta["processes"]["viewer"]["exit_code"] == 71
    assert meta["processes"]["viewer"]["stop_requests"] == []
    assert all(p.stopped for p in processes if p.name != "viewer")
    assert meta["processes"]["bridge"]["exit_code"] == 0
    result = inspect_flight_events(run)
    assert result["consistent"] == (not cleanup_fails)
    if cleanup_fails:
        assert any("sitl" in error for error in meta["cleanup_errors"])
        assert not meta["flight_events"]["complete"]


@pytest.mark.parametrize('during_stop', [False, True])
def test_bridge_failure_is_attributed_to_flight_or_shutdown(tmp_path, monkeypatch, during_stop):
    stop = threading.Event()

    class Bridge:
        pid = 123
        returncode = None

        def __init__(self, argv, stdout, **kwargs):
            stdout.write("BRIDGE_READY\n")
            stdout.flush()
            if during_stop:
                stop.set()
            else:
                self.returncode = 1

        def poll(self):
            return self.returncode

        def wait(self, **kwargs):
            self.returncode = 1
            return self.returncode

    monkeypatch.setattr(session.subprocess, "Popen", Bridge)
    run = tmp_path / "bridge-failed"
    with pytest.raises(RuntimeError, match="Dynamics worker"):
        session.run_session(default_scenario(), run, smoke=True, stop_event=stop, emit=lambda _: None)
    meta = json.loads((run / "run.json").read_bytes())
    assert meta["state"] == "failed"
    assert meta["processes"]["bridge"]["exit_code"] == 1
    assert meta["processes"]["bridge"]["exit_context"] == ("cleanup" if during_stop else "running")
    assert bool(meta.get("cleanup_errors")) == during_stop
    assert inspect_flight_events(run)["consistent"] == (not during_stop)


def test_stop_and_restart_real_engine_release_resources_and_finalize_events(tmp_path):
    stop = threading.Event()
    first = session.run_session(default_scenario(), tmp_path / "stopped", smoke=True, stop_event=stop,
                                on_pose=lambda p: stop.set() if p.t >= 1 else None, emit=lambda _: None)
    assert json.loads((first / "run.json").read_text())["state"] == "stopped"
    assert inspect_flight_events(first)["consistent"]
    session.ports_available()
    second = session.run_session(default_scenario(), tmp_path / "restarted", smoke=True, emit=lambda _: None)
    result = inspect_flight_events(second)
    assert result["consistent"] and result["state"] == "engine-smoke-completed"
    assert result["processes"]["bridge"]["exit_code"] == 0
    assert not result["processes"]["bridge"]["stop_requests"]
    session.ports_available()


def test_prestart_stop_has_complete_empty_process_lifecycle(tmp_path):
    stop = threading.Event(); stop.set()
    run = session.run_session(default_scenario(), tmp_path / "prestop", smoke=True, stop_event=stop, emit=lambda _: None)
    result = inspect_flight_events(run)
    assert result["consistent"] and result["state"] == "stopped" and result["processes"] == {}
