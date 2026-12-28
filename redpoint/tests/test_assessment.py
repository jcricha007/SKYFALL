"""Analytical recording fixtures; these tests do not claim a physical flight."""
import json
import threading

import pytest

from redpoint import assessment
from redpoint.cli import main
from redpoint.model import prepare, write_json
from redpoint.protocol import Pose
from redpoint.scenario import default_scenario
from redpoint.session import report


def snapshot(run):
    return {str(p.relative_to(run)): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in run.rglob("*") if p.is_file()}


def rewrite(run, change):
    path = run / "poses.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    change(rows)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    meta = json.loads((run / "run.json").read_text())
    meta["report"] = report(run)
    write_json(run / "run.json", meta)


@pytest.fixture
def recorded(tmp_path):
    run = prepare(default_scenario(), tmp_path / "synthetic-recording")
    model = json.loads((run / "sim/model_resolved.json").read_text())
    points = [[0, 0, 0], *model["test_mission"]["waypoints"], model["test_mission"]["land"]]
    poses = [Pose(float(i), n, e, -a, 0, 0, 0, 20, 0, 0, 0, .5, 2)
             for i, (n, e, a) in enumerate(points)]
    (run / "poses.jsonl").write_text("".join(json.dumps(p.dict()) + "\n" for p in poses))
    meta = json.loads((run / "run.json").read_text())
    meta.update(state="mission-ended", mode="sitl-mission", mission={"status": "disarmed"}, report=report(run))
    write_json(run / "run.json", meta)
    profile = assessment.load_profile()
    profile.update(name="Synthetic analytical fixture", min_elapsed_s=1, max_elapsed_s=10,
                   max_sample_gap_s=2, waypoint_radius_m=10, waypoint_altitude_tolerance_m=5)
    return run, profile


def failed_checks(result):
    return {check["id"] for check in result["checks"] if not check["passed"]}


def test_assessment_pins_inputs_and_does_not_rewrite_them(recorded):
    run, profile = recorded
    before = snapshot(run)
    result = assessment.assess_run(run, profile)
    assert result["passed"] and result["status"] == "passed"
    assert result["model_status"] == "estimated-unvalidated"
    assert result["metrics"]["elapsed_s"] == 5
    assert result["metrics"]["final_land_distance_m"] == 0
    assert [gate["first_entry_time_s"] for gate in result["waypoints"]] == [1, 2, 3, 4]
    assert set(result["input_sha256"]) == set(assessment.INPUTS)
    assert len(result["profile_sha256"]) == 64
    assert assessment.assess_run(run, profile) == result
    changed = {**profile, "waypoint_radius_m": 11}
    assert assessment.assess_run(run, changed)["profile_sha256"] != result["profile_sha256"]
    assert snapshot(run) == before


def test_110_miss_is_not_hidden_by_disarm_or_a_consistent_summary(recorded):
    run, profile = recorded
    rewrite(run, lambda rows: rows[2].update(north=260))
    result = assessment.assess_run(run, profile)
    assert result["inspection"]["consistent"]
    assert result["status"] == "failed"
    assert "ordered_waypoint_gates" in failed_checks(result)
    assert [gate["status"] for gate in result["waypoints"]] == ["passed", "missed", "blocked", "blocked"]
    assert result["waypoints"][1]["closest_horizontal_m"] == 110


def test_gate_order_altitude_and_phase_are_required(recorded):
    run, profile = recorded
    def swap(rows):
        rows[1], rows[2] = rows[2], rows[1]
        rows[1]["t"], rows[2]["t"] = 1, 2
    rewrite(run, swap)
    assert "ordered_waypoint_gates" in failed_checks(assessment.assess_run(run, profile))
    rewrite(run, swap)
    rewrite(run, lambda rows: rows[2].update(down=-100))
    result = assessment.assess_run(run, profile)
    assert result["waypoints"][1]["closest_horizontal_m"] == 0
    assert result["waypoints"][1]["altitude_error_at_closest_m"] == 65
    assert "ordered_waypoint_gates" in failed_checks(result)
    rewrite(run, lambda rows: rows[2].update(down=-35, phase=0))
    assert "ordered_waypoint_gates" in failed_checks(assessment.assess_run(run, profile))


def test_closest_later_low_pass_is_distinct_from_altitude_eligible_miss(recorded):
    run, profile = recorded
    def change(rows):
        rows[2].update(north=260)  # Intended approach misses by 110 m at target altitude.
        rows[-1].update(north=150, east=250, down=-9)  # Later low pass directly underneath.
    rewrite(run, change)
    result = assessment.assess_run(run, profile)
    gate = result["waypoints"][1]
    assert gate["status"] == "missed" and gate["closest_horizontal_m"] == 0
    assert gate["closest_time_s"] == 5 and gate["altitude_at_closest_m"] == 9
    assert gate["phase_at_closest"] == 2 and gate["altitude_error_at_closest_m"] == 26
    assert gate["closest_eligible_horizontal_m"] == 110 and gate["closest_eligible_time_s"] == 2
    assert result["assessment_version"] == 2
    assert result["profile"] == profile


def test_final_distance_uses_recorded_position_not_a_touchdown_claim(recorded):
    run, profile = recorded
    rewrite(run, lambda rows: rows[-1].update(north=3, east=224, down=-3))
    result = assessment.assess_run(run, {**profile, "final_land_distance_m": 4.9})
    assert result["metrics"]["final_land_distance_m"] == 5
    assert result["metrics"]["final_land_altitude_error_m"] == 3
    assert {"final_land_position", "final_land_altitude"} <= failed_checks(result)


@pytest.mark.parametrize("kind", ["gap", "duplicate", "crash", "negative-speed", "high-speed"])
def test_recording_faults_do_not_pass(recorded, kind):
    run, profile = recorded
    def change(rows):
        if kind == "gap": rows[-1]["t"] = 9
        elif kind == "duplicate": rows[2]["t"] = rows[1]["t"]
        elif kind == "crash": rows[-1]["phase"] = 3
        elif kind == "negative-speed": rows[0]["airspeed"] = -1
        elif kind == "high-speed": rows[0]["airspeed"] = 81
    rewrite(run, change)
    result = assessment.assess_run(run, profile)
    expected = {"gap": "sample_gap", "duplicate": "strictly_increasing_time", "crash": "no_recorded_crash",
                "negative-speed": "airspeed", "high-speed": "airspeed"}[kind]
    assert expected in failed_checks(result) and result["status"] == "failed"


@pytest.mark.parametrize("values", [
    {"state": "failed", "error": "Native Unreal viewer exited during the session"},
    {"state": "stopped"}, {"state": "duration-reached"},
    {"mode": "engine-smoke"}, {"mission": {"status": "cancelled"}},
])
def test_completion_claim_requires_automatic_mission_and_disarm(recorded, values):
    run, profile = recorded
    path = run / "run.json"
    write_json(path, {**json.loads(path.read_text()), **values})
    result = assessment.assess_run(run, profile)
    assert result["inspection"]["consistent"]
    assert "automatic_mission_completed" in failed_checks(result)


@pytest.mark.parametrize("kind", ["model", "report", "missing", "active", "malformed-mission"])
def test_incomplete_or_inconsistent_evidence_is_inconclusive(recorded, kind):
    run, profile = recorded
    if kind == "model": (run / "sim/model_resolved.json").write_text("{}")
    elif kind == "report": (run / "report.json").write_text("{}")
    elif kind == "missing": (run / "poses.jsonl").unlink()
    elif kind == "active":
        meta = json.loads((run / "run.json").read_text()); meta["state"] = "running"
        write_json(run / "run.json", meta)
    else:
        # A rehashed model with an invalid contract still cannot qualify a run.
        import hashlib
        path = run / "sim/model_resolved.json"
        data = json.loads(path.read_text()); data["test_mission"]["waypoints"] = [[True, 0, 35]]
        write_json(path, data)
        meta = json.loads((run / "run.json").read_text())
        meta["model_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        write_json(run / "run.json", meta)
    before = snapshot(run)
    result = assessment.assess_run(run, profile)
    assert not result["passed"] and result["status"] == "inconclusive"
    assert snapshot(run) == before


@pytest.mark.parametrize("value", [True, 0, -1, float("nan"), float("inf"), "50", 1e7, 10**400])
def test_invalid_limit_is_rejected(value):
    profile = assessment.load_profile(); profile["waypoint_radius_m"] = value
    with pytest.raises(ValueError): assessment.validate_profile(profile)


def test_unknown_frame_schema_keys_and_reversed_limits():
    profile = assessment.load_profile()
    for update in ({"frame": "ENU"}, {"schema_version": True}, {"extra": 1},
                   {"min_elapsed_s": 500}, {"min_peak_altitude_m": 200}):
        with pytest.raises(ValueError): assessment.validate_profile({**profile, **update})


def test_stop_and_mid_read_change_are_inconclusive(recorded, monkeypatch):
    run, profile = recorded
    stop = threading.Event(); stop.set()
    result = assessment.assess_run(run, profile, stop)
    assert result["issues"][0]["code"] == "cancelled" and not result["passed"]
    original = assessment.read_poses
    def mutating(path):
        yield from original(path)
        with (run / "run.json").open("a") as stream: stream.write(" ")
    monkeypatch.setattr(assessment, "read_poses", mutating)
    result = assessment.assess_run(run, profile)
    assert result["status"] == "inconclusive" and not result["passed"]
    assert "changed during assessment" in result["issues"][0]["message"]


def test_cli_report_exit_codes_and_exclusive_export(recorded, tmp_path, capsys):
    run, profile = recorded
    profile_path = tmp_path / "profile.json"
    assert main(["profile-init", str(profile_path)]) == 0
    assert assessment.load_profile(profile_path)["name"].startswith("Example")
    write_json(profile_path, profile)
    output = tmp_path / "assessment.json"
    args = ["assess", str(run), "--profile", str(profile_path)]
    capsys.readouterr()
    assert main([*args, "--output", str(output)]) == 0
    assert json.loads(capsys.readouterr().out) == json.loads(output.read_text())
    before = snapshot(run)
    assert main([*args, "--output", str(run / "new-report.json")]) == 1
    assert "outside the source run" in capsys.readouterr().err
    assert snapshot(run) == before
    assert main([*args, "--output", str(output)]) == 1  # no overwrite
    assert capsys.readouterr().err
    rewrite(run, lambda rows: rows[-1].update(north=1000))
    assert main(args) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "failed"
    (run / "poses.jsonl").unlink()
    assert main(args) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "inconclusive"
