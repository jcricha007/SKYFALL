"""Stop independent release runs if the previous native process was not verified."""
import importlib.util
import json
import sys
from types import SimpleNamespace
from pathlib import Path

import pytest


spec = importlib.util.spec_from_file_location("phase_l", Path(__file__).resolve().parents[1]/"scripts/check_release_candidate.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def test_matching_terrain_and_shadow_cases():
    terrain = dict(runner.cases(["terrain"], 600))
    for rate in (1,12):
        detail = terrain[f"{rate}x-streamed"]
        assert terrain[f"{rate}x-flat"] == detail+["--flat"]
        assert detail[-3:] == [str(rate),"--leg","600"]
    mixed = dict(runner.cases(["terrain"], 40, 600))
    for mode in ("flat", "streamed"):
        assert mixed[f"12x-{mode}"] == terrain[f"12x-{mode}"]
        assert "40" in mixed[f"1x-{mode}"]
    with pytest.raises(ValueError):
        list(runner.cases(["terrain"], 40, 601))
    graphics = dict(runner.cases(["graphics"], 600))
    assert graphics["1440p-low-shadows"] == graphics["1440p"] + ["--no-shadows"]
    assert len(list(runner.cases(["cycles"], 600))) == 5
    with pytest.raises(ValueError):
        list(runner.cases(["terrain"], 10))


@pytest.mark.parametrize("failure", ["none", "hitch", "forced", "wrong-pid", "missing", "count", "command", "partial", "stale"])
def test_audit_keeps_independent_cleanup_and_performance_verdicts(tmp_path, failure):
    def write(name, data):
        (tmp_path/name).write_text(json.dumps(data))
    closed = dict(status="forced" if failure=="forced" else "graceful", exit_code=0,
                  released=True, frames=720, stop_requests=["stop-file"])
    write("lifecycle.json",dict(pid=123,shutdown=closed))
    write("benchmark.json",dict(pid=124 if failure=="wrong-pid" else 123))
    metric = dict(status="passed", frame_ms={"p95":17,"max":126 if failure=="hitch" else 18},
                  hitches={"over_100_ms":int(failure=="hitch")},
                  pose_age_diagnostics={"over_budget_frames":int(failure=="stale")})
    flights = [dict(name="DF-01",metrics=metric)] if failure!="missing" else []
    write("workspace-audit.json",dict(pid=123, shutdown=closed, endplay_frames=721 if failure=="count" else 720,
                                      intervals=flights, failures=[], status="passed"))
    row = runner.read_result(tmp_path, int(failure=="command"), 2 if failure=="partial" else 1)
    assert row["clean"] == (failure not in ("forced", "wrong-pid", "count"))
    assert (row["status"] == "passed") == (failure == "none")


def test_staged_comparison_requires_matching_overlay_and_launcher(tmp_path, monkeypatch):
    from skyfall import viewer_package
    local = tmp_path/viewer_package.LAUNCHER
    local.write_bytes(b"asset")
    caps = {"workspace_scene_ready": 1, "workspace_finish": 1}
    (tmp_path/"redpoint-viewer.json").write_text(json.dumps(caps))
    game = {"launcher": {"sha256": runner.digest(local)}}
    staged = {**caps, "game": game}
    monkeypatch.setattr(viewer_package, "verify_game", lambda path: staged)
    assert runner.game_identity("test", tmp_path) == game
    staged.pop("workspace_finish")
    with pytest.raises(ValueError, match="capabilities"):
        runner.game_identity("test", tmp_path)
    staged.update(caps)
    local.write_bytes(b"new")
    with pytest.raises(ValueError, match="launcher"):
        runner.game_identity("test", tmp_path)


def test_power_metadata_distinguishes_battery_ac_and_unavailable(monkeypatch):
    sensor = SimpleNamespace(Error=RuntimeError)
    monkeypatch.setitem(sys.modules, "psutil", sensor)
    assert runner.system_power() == {}
    sensor.sensors_battery = lambda: None
    assert runner.system_power() == {}
    for ac in (True, False):
        sensor.sensors_battery = lambda: SimpleNamespace(percent=22.5, power_plugged=ac)
        assert runner.system_power() == {"ac": ac, "percent": 22.5}
    monkeypatch.setitem(sys.modules, "psutil", None)
    assert runner.system_power() == {}
