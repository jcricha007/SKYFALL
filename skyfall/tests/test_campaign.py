"""Analytical native-run archives exercise orchestration; no fake flight physics."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import threading

import pytest

from skyfall import campaign
from skyfall.assessment import load_profile
from skyfall.cli import main
from skyfall.flight_events import FlightEvents
from skyfall.model import prepare, resolve, write_json
from skyfall.protocol import Pose
from skyfall.scenario import default_scenario, load_scenario
from skyfall.session import report


def test_new_demo_changes_only_simulated_takeoff_cap(tmp_path):
    saved = tmp_path / "previous-demo.json"
    write_json(saved, dict(default_scenario(), overrides={}))
    previous, previous_xml = resolve(load_scenario(saved))
    current, current_xml = resolve(default_scenario())
    assert previous["autopilot"]["params"]["TKOFF_THR_MAX"] == 65
    previous["autopilot"]["params"]["TKOFF_THR_MAX"] = 51
    assert current == previous
    assert current_xml == previous_xml


@pytest.fixture
def native_trials(tmp_path, monkeypatch):
    scenario = default_scenario()
    executable = tmp_path / "synthetic SITL fixture"
    executable.write_bytes(b"fixture only; never executed")
    scenario["sitl_executable"] = str(executable)
    profile = load_profile()
    profile.update(name="Analytical campaign fixture", min_elapsed_s=1, max_elapsed_s=10,
                   max_sample_gap_s=2, waypoint_radius_m=10, waypoint_altitude_tolerance_m=5)
    calls, probes = [], []
    controls = {"miss": False, "after": None, "stop_callback": True}

    def session(scenario, run, fly_mission, stop_event, on_pose, emit):
        assert fly_mission
        calls.append((run, deepcopy(scenario)))
        run = prepare(scenario, run)
        model = json.loads((run / "sim/model_resolved.json").read_text())
        points = [[0, 0, 0], *model["test_mission"]["waypoints"], model["test_mission"]["land"]]
        if controls["miss"]: points[2] = [260, 250, 35]
        log = FlightEvents(run)
        log.record("session.started", {"mode": "sitl-mission"})
        children = {"bridge": 101, "sitl": 102}
        if scenario.get("require_viewer"): children["viewer"] = 103
        if scenario.get("mission_planner_command") and run.name != "000-stop":
            children["mission-planner"] = 104
        for name, pid in children.items(): log.record("process.started", {"name": name, "pid": pid})
        with (run / "poses.jsonl").open("w") as stream:
            for i, (n, e, altitude) in enumerate(points):
                pose = Pose(float(i), n, e, -altitude, 0, 0, 0, 20, 0, 0, 0, .5, 2)
                stream.write(json.dumps(pose.dict()) + "\n")
                log.observe_pose(pose)
                if controls["stop_callback"]: on_pose(pose)
                if stop_event.is_set(): break
        state = "stopped" if stop_event.is_set() else "mission-ended"
        processes = {}
        for name, pid in children.items():
            # Windows termination codes are valid cleanup evidence, not a new failure.
            method, code = ("stop-file", controls.get("bridge_code", 0)) if name == "bridge" else ("terminate", 1)
            log.record("process.stop_requested", {"name": name, "pid": pid, "method": method})
            log.record("process.exited", {"name": name, "pid": pid, "exit_code": code,
                                         "context": "cleanup", "stop_requested": True})
            processes[name] = {"pid": pid, "exit_code": code, "stop_requests": [method], "exit_context": "cleanup"}
        meta = json.loads((run / "run.json").read_text())
        log.record("session.finished", {"state": state})
        meta.update(state=state, mode="sitl-mission", mission={"status": "cancelled" if state == "stopped" else "disarmed"},
                    report=report(run), processes=processes, flight_events=log.close(),
                    sitl_sha256=hashlib.sha256(executable.read_bytes()).hexdigest())
        meta["poses_sha256"] = hashlib.sha256((run / "poses.jsonl").read_bytes()).hexdigest()
        write_json(run / "bridge-result.json", {"status": "stopped"})
        write_json(run / "run.json", meta)
        stop_event.set()  # The real supervisor always sets its per-session Event in finally.
        if controls["after"]: controls["after"](run)
        return run

    monkeypatch.setattr(campaign, "run_session", session)
    monkeypatch.setattr(campaign, "ports_available", lambda **kw: probes.append(kw))
    return scenario, profile, calls, probes, controls


def run_fixture(native_trials, tmp_path, **kwargs):
    scenario, profile, *_ = native_trials
    return campaign.run_campaign(scenario, tmp_path / "campaign", profile=profile, emit=lambda _: None, **kwargs)


def test_stop_then_two_fresh_flights_keep_inputs_and_archive_evidence(native_trials, tmp_path):
    scenario, profile, calls, probes, _ = native_trials
    before = deepcopy((scenario, profile))
    result = run_fixture(native_trials, tmp_path)
    assert result["state"] == "completed" and result["accepted"]
    assert result["integration_status"] == result["flight_profile_status"] == "passed"
    assert campaign.campaign_exit_code(result) == 0
    assert [p.name for p, _ in calls] == ["000-stop", "001-flight", "002-flight"]
    assert [t["state"] for t in result["trials"]] == ["stopped", "mission-ended", "mission-ended"]
    assert len(probes) == 3
    assert (scenario, profile) == before
    root = Path(result["path"])
    assert json.loads((root / "campaign.json").read_text()) == result
    assert json.loads((root / "profile.json").read_text()) == profile
    for trial in result["trials"]:
        assert trial["integration_passed"] and trial["cleanup_verified"]
        for info in trial["reports"].values():
            assert hashlib.sha256((root / info["path"]).read_bytes()).hexdigest() == info["sha256"]
    assert result["metric_ranges"]["max_altitude_m"] == {"count": 2, "min": 35., "max": 35., "spread": 0.}


def test_saved_mission_cannot_pass_with_truncated_journal(native_trials, tmp_path, monkeypatch):
    from skyfall.acceptance import acceptance_verdict, audit_run
    from skyfall.flight_events import EVENT_FILE

    _, profile, calls, _, _ = native_trials
    run_fixture(native_trials, tmp_path)
    monkeypatch.setattr("skyfall.assessment.load_profile", lambda: profile)
    run, _ = calls[-1]
    build = {"exact_clean_source": True}
    assert acceptance_verdict(build, [audit_run(run)])["status"] == "passed"
    journal = run / EVENT_FILE
    journal.write_bytes(b"".join(journal.read_bytes().splitlines(keepends=True)[:-1]))
    damaged = audit_run(run)
    assert damaged["mission"]["passed"] and damaged["integrity"]["consistent"]
    verdict = acceptance_verdict(build, [damaged])
    assert verdict["status"] == "incomplete"
    assert not verdict["checks"]["journals_consistent"]


def test_known_waypoint_failure_does_not_relax_limits_or_suppress_repeats(native_trials, tmp_path):
    scenario, profile, calls, _, controls = native_trials
    controls["miss"] = True
    result = run_fixture(native_trials, tmp_path)
    assert result["integration_status"] == "passed" and result["flight_profile_status"] == "failed"
    assert result["state"] == "completed" and not result["accepted"]
    assert campaign.campaign_exit_code(result) == 1 and len(calls) == 3
    assert all(t["failed_profile_checks"] == ["ordered_waypoint_gates"] for t in result["trials"][1:])
    assert all(t["waypoints"][1]["closest_horizontal_m"] == 110 for t in result["trials"][1:])
    assert all(s == scenario for _, s in calls)
    assert json.loads((Path(result["path"]) / "profile.json").read_text()) == profile


def test_model_identity_uses_saved_bytes_with_windows_newlines(native_trials, tmp_path, monkeypatch):
    from skyfall import model
    def crlf_write(path, value):
        text = json.dumps(value, indent=2, allow_nan=False) + "\n"
        Path(path).write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
    monkeypatch.setattr(campaign, "write_json", crlf_write)
    monkeypatch.setattr(model, "write_json", crlf_write)
    result = run_fixture(native_trials, tmp_path)
    assert result["accepted"]
    assert b"\r\n" in (Path(result["path"]) / "model_resolved.json").read_bytes()


@pytest.mark.parametrize("damage", ["events", "model", "sitl", "scenario", "report", "viewer-failure"])
def test_invalid_trial_stops_before_another_runtime_is_started(native_trials, tmp_path, damage):
    _, _, calls, _, controls = native_trials
    def corrupt(run):
        meta = json.loads((run / "run.json").read_text())
        if damage == "events": (run / "flight-events.jsonl").write_text("bad event bytes")
        elif damage == "model": meta["model_sha256"] = "0" * 64
        elif damage == "sitl": meta["sitl_sha256"] = "0" * 64
        elif damage == "scenario": (run / "scenario.json").write_text("broken JSON")
        elif damage == "report": (run / "report.json").unlink()
        else:
            meta.update(state="failed", error="Native Unreal viewer exited during the session")
        write_json(run / "run.json", meta)
    controls["after"] = corrupt
    result = run_fixture(native_trials, tmp_path)
    assert result["state"] == "failed" and result["integration_status"] == "failed"
    assert len(calls) == 1 and not result["accepted"]
    assert campaign.campaign_exit_code(result) == 1
    assert result["flight_profile_status"] == "inconclusive"
    assert any(not c["passed"] for c in result["trials"][0]["checks"])


def test_owned_viewer_and_gcs_are_required_when_configured(native_trials, tmp_path):
    scenario, _, _, _, _ = native_trials
    scenario.update(require_viewer=True, viewer_command=[scenario["sitl_executable"]],
                    mission_planner_command=[scenario["sitl_executable"]])
    result = run_fixture(native_trials, tmp_path)
    assert result["accepted"] and all(result["coverage"].values())
    assert "viewer" in result["trials"][0]["processes"]
    assert "mission-planner" in result["trials"][1]["processes"]


def test_capable_viewer_terminated_during_stop_blocks_flights(native_trials, tmp_path):
    scenario = native_trials[0]
    (tmp_path / "redpoint-viewer.json").write_text('{"shutdown_version":1}')
    scenario.update(require_viewer=True, viewer_command=[scenario["sitl_executable"], str(tmp_path / "v.uproject")])
    result = run_fixture(native_trials, tmp_path)
    assert not result["accepted"] and len(result["trials"]) == 1
    failed = [c["id"] for c in result["trials"][0]["checks"] if not c["passed"]]
    assert failed == ["viewer_shutdown"]


@pytest.mark.parametrize("damage", ["missing", "failed", "exit", "poses"])
def test_failed_bridge_or_unpinned_recording_cannot_pass_cleanup(native_trials, tmp_path, damage):
    controls = native_trials[4]
    if damage == "exit":
        controls["bridge_code"] = 1
    elif damage == "missing":
        controls["after"] = lambda run: (run / "bridge-result.json").unlink()
    elif damage == "failed":
        controls["after"] = lambda run: write_json(run / "bridge-result.json", {"status": "failed"})
    else:
        def remove_pin(run):
            meta = json.loads((run / "run.json").read_bytes())
            del meta["poses_sha256"]
            write_json(run / "run.json", meta)
        controls["after"] = remove_pin
    result = run_fixture(native_trials, tmp_path)
    trial, = result["trials"]
    assert trial["cleanup_verified"] and not trial["integration_passed"]
    assert result["integration_status"] == "failed" and not result["accepted"]
    assert [c["id"] for c in trial["checks"] if not c["passed"]] == [
        "poses_digest_verified" if damage == "poses" else "bridge_shutdown"]


def test_busy_port_after_trial_blocks_restart(native_trials, tmp_path, monkeypatch):
    def busy(**_): raise OSError("UDP 9003 remains busy")
    monkeypatch.setattr(campaign, "ports_available", busy)
    result = run_fixture(native_trials, tmp_path)
    assert result["state"] == "failed" and len(native_trials[2]) == 1
    assert not result["trials"][0]["cleanup_verified"]
    assert any(c["id"] == "ports_released" and not c["passed"] for c in result["trials"][0]["checks"])


def test_missing_stop_observation_does_not_pass_as_a_stop_trial(native_trials, tmp_path):
    native_trials[4]["stop_callback"] = False
    result = run_fixture(native_trials, tmp_path)
    assert result["state"] == "failed" and len(native_trials[2]) == 1
    assert result["trials"][0]["stop_trigger_sim_time_s"] is None


def test_cancellation_during_startup_reaches_session_and_prevents_next_trial(native_trials, tmp_path, monkeypatch):
    original = campaign.run_session
    observed = []
    def wait_for_cancel(scenario, run, **kwargs):
        (run.parent.parent / "stop.request").write_text("cancel\n")
        observed.append(kwargs["stop_event"].wait(2))
        return original(scenario, run, **kwargs)
    monkeypatch.setattr(campaign, "run_session", wait_for_cancel)
    result = run_fixture(native_trials, tmp_path)
    assert observed == [True] and len(native_trials[2]) == 1
    assert result["state"] == result["integration_status"] == "cancelled"
    assert campaign.campaign_exit_code(result) == 130 and not result["accepted"]
    assert not any(t.name == "skyfall-campaign-stop" for t in threading.enumerate())


def test_cancellation_does_not_hide_incomplete_cleanup(native_trials, tmp_path, monkeypatch):
    stop = threading.Event()
    native_trials[4]["after"] = lambda run: stop.set()
    monkeypatch.setattr(campaign, "ports_available", lambda **_: (_ for _ in ()).throw(OSError("busy")))
    result = run_fixture(native_trials, tmp_path, stop_event=stop)
    assert result["state"] == result["integration_status"] == "failed"
    assert campaign.campaign_exit_code(result) == 1


def test_pre_cancelled_campaign_never_starts_a_runtime(native_trials, tmp_path):
    stop = threading.Event(); stop.set()
    result = run_fixture(native_trials, tmp_path, stop_event=stop)
    assert result["state"] == "cancelled" and not result["trials"] and not native_trials[2]
    assert result["flight_profile_status"] == "inconclusive"


def test_changed_archived_limits_are_not_accepted(native_trials, tmp_path):
    native_trials[4]["after"] = lambda run: (run.parent.parent / "profile.json").write_text("{}")
    result = run_fixture(native_trials, tmp_path)
    assert result["state"] == "failed" and not result["accepted"]
    assert "Archived profile changed" in result["issues"][0]
    assert len(native_trials[2]) == 1


def test_changed_sitl_is_rejected_before_executing_the_next_trial(native_trials, tmp_path):
    scenario, _, calls, _, controls = native_trials
    controls["after"] = lambda run: Path(scenario["sitl_executable"]).write_bytes(b"different runtime")
    result = run_fixture(native_trials, tmp_path)
    assert result["integration_status"] == "failed" and len(calls) == 1
    assert "SITL binary changed" in result["trials"][1]["error"]


def test_startup_exception_retains_diagnostics_and_never_starts_next_trial(native_trials, tmp_path, monkeypatch):
    def fail(*args, **kwargs): raise OSError("SITL launch unavailable")
    monkeypatch.setattr(campaign, "run_session", fail)
    result = run_fixture(native_trials, tmp_path)
    assert result["integration_status"] == "failed" and len(result["trials"]) == 1
    assert result["trials"][0]["error"] == "SITL launch unavailable"
    assert "inspection" in result["trials"][0]["reports"]


def test_keyboard_interrupt_preserves_trial_and_closes_stop_monitor(native_trials, tmp_path):
    def interrupt(run): raise KeyboardInterrupt
    native_trials[4]["after"] = interrupt
    result = run_fixture(native_trials, tmp_path)
    assert result["state"] == "cancelled" and len(native_trials[2]) == 1
    assert not result["accepted"] and campaign.campaign_exit_code(result) == 130
    assert not any(t.name == "skyfall-campaign-stop" for t in threading.enumerate())


def test_existing_output_is_never_reused(native_trials, tmp_path):
    root = tmp_path / "campaign"; root.mkdir()
    keep = root / "keep.txt"; keep.write_text("existing evidence")
    with pytest.raises(FileExistsError): run_fixture(native_trials, tmp_path)
    assert list(root.iterdir()) == [keep] and keep.read_text() == "existing evidence"
    assert not native_trials[2]


@pytest.mark.parametrize("options", [{"repeats": 1}, {"repeats": 11}, {"repeats": True},
                                     {"stop_after_s": 0}, {"stop_after_s": float("nan")},
                                     {"stop_after_s": 480}])
def test_invalid_plan_is_rejected_before_output_or_runtime(native_trials, tmp_path, options):
    with pytest.raises(ValueError): run_fixture(native_trials, tmp_path, **options)
    assert not (tmp_path / "campaign").exists() and not native_trials[2]


def test_cli_reports_profile_failure_separately_from_lifecycle(native_trials, tmp_path, capsys):
    scenario, profile, _, _, controls = native_trials
    controls["miss"] = True
    write_json(tmp_path / "scenario.json", scenario)
    write_json(tmp_path / "limits.json", profile)
    code = main(["campaign", "--scenario", str(tmp_path / "scenario.json"),
                 "--profile", str(tmp_path / "limits.json"), "--output", str(tmp_path / "cli-campaign")])
    assert code == 1
    text = capsys.readouterr().out
    assert '"integration_status": "passed"' in text and '"flight_profile_status": "failed"' in text
    assert '"accepted": false' in text
