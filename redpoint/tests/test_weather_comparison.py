"""Synthetic civilian simulator records exercise the review, not weather accuracy."""
from copy import deepcopy
import hashlib
import json

import pytest

from redpoint.assessment import load_profile
from redpoint.historical_weather import attach
from redpoint.model import prepare, write_json
from redpoint.protocol import Pose
from redpoint.scenario import default_scenario
from redpoint.session import report
from redpoint.weather_comparison import compare_runs, main
from test_historical_weather import snapshot


def _run(path, scenario, speed):
    root = prepare(scenario, path)
    model = json.loads((root / "sim/model_resolved.json").read_text())
    points = [[0, 0, 0], *model["test_mission"]["waypoints"], model["test_mission"]["land"]]
    poses = [Pose(float(i), n, e, -alt, 0, 0, 0, speed, 0, 0, 0, .5, 2)
             for i, (n, e, alt) in enumerate(points)]
    (root / "poses.jsonl").write_text("".join(json.dumps(p.dict()) + "\n" for p in poses))
    meta = json.loads((root / "run.json").read_text())
    meta.update(state="mission-ended", mode="sitl-mission", mission={"status": "disarmed"},
                sitl_sha256="1" * 64, report=report(root))
    write_json(root / "run.json", meta)
    return root


@pytest.fixture
def paired(tmp_path):
    calm = default_scenario()
    weather = attach(deepcopy(calm), snapshot())
    weather["name"] = "Frozen historical weather"
    profile = load_profile()
    profile.update(min_elapsed_s=1, max_elapsed_s=10, max_sample_gap_s=2)
    return _run(tmp_path / "calm", calm, 20), _run(tmp_path / "weather", weather, 23), profile


def test_same_setup_replays_with_deltas_and_does_not_write(paired, monkeypatch):
    calm, weather, profile = paired
    before = {p: p.read_bytes() for run in (calm, weather) for p in run.rglob("*") if p.is_file()}

    def forbidden(*args, **kwargs):
        pytest.fail("Retained review must not launch a runtime or query weather")

    monkeypatch.setattr("subprocess.Popen", forbidden)
    monkeypatch.setattr("redpoint.historical_weather.urlopen", forbidden)
    result = compare_runs(calm, weather, profile=profile)
    assert result["status"] == "matched_saved_evidence"
    assert result["engineering_qualification"] == "not_assessed"
    assert result["weather_input"]["kind"] == "historical_weather"
    assert next(m for m in result["metrics"] if m["metric"] == "max_airspeed_mps") == {
        "metric": "max_airspeed_mps", "unit": "m/s", "calm": 20, "weather": 23,
        "weather_minus_calm": 3,
    }
    assert before == {p: p.read_bytes() for p in before}


def _edit(path, transform):
    data = json.loads(path.read_text())
    transform(data)
    write_json(path, data)


def test_rejects_runtime_mismatch_and_reversed_runs(paired):
    calm, weather, profile = paired
    with pytest.raises(ValueError, match="calm baseline first"):
        compare_runs(weather, calm, profile=profile)
    _edit(weather / "run.json", lambda data: data.update(sitl_sha256="2" * 64))
    with pytest.raises(ValueError, match="non-weather scenario settings"):
        compare_runs(calm, weather, profile=profile)


def test_rejects_environment_sidecar_changed(paired):
    calm, weather, profile = paired
    _edit(weather / "flight-environment.json", lambda data: data.update(seed=12))
    with pytest.raises(ValueError, match="flight environment differs"):
        compare_runs(calm, weather, profile=profile)


def test_rejects_changed_nonweather_scenario_even_with_resealed_hash(paired):
    calm, weather, profile = paired
    path = weather / "scenario.json"
    _edit(path, lambda data: data.update(duration_s=data["duration_s"] + 1))
    _edit(weather / "run.json",
          lambda data: data.update(scenario_sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    with pytest.raises(ValueError, match="non-weather scenario settings"):
        compare_runs(calm, weather, profile=profile)


def test_cli_refuses_missing_telemetry_without_partial_report(paired, capsys):
    calm, weather, profile = paired
    (weather / "poses.jsonl").unlink()
    path = weather.parent / "profile.json"
    write_json(path, profile)
    assert main([str(calm), str(weather), "--profile", str(path)]) == 2
    captured = capsys.readouterr()
    assert not captured.out and "Weather comparison refused:" in captured.err


def test_forecast_snapshot_matches_the_frozen_home_wind(tmp_path, paired):
    from redpoint import forecast_weather
    from test_forecast_weather import snapshot as forecast

    calm, _, profile = paired
    snapshot = forecast()
    other = _run(tmp_path / "forecast", forecast_weather.attach(default_scenario(), snapshot), 25)
    result = compare_runs(calm, other, profile=profile)
    assert result["weather_input"]["kind"] == "forecast_weather"
    assert result["runs"]["weather"]["environment_sha256"]


def test_changed_simulator_defaults_refuse_deltas(paired):
    calm, weather, profile = paired
    defaults = weather / "sitl/defaults.parm"
    defaults.write_bytes(defaults.read_bytes() + b"FIXTURE_PARAM 1\n")
    with pytest.raises(ValueError, match="non-weather scenario settings"):
        compare_runs(calm, weather, profile=profile)
