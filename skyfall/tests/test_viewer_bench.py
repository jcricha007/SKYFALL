import json

import pytest

from skyfall.viewer_metrics import supports_shutdown
from skyfall.workspace_viewer import local_cache, viewer_command


def test_alternate_launch_uses_direct_binary_and_sibling_manifest(tmp_path, monkeypatch):
    monkeypatch.setattr("skyfall.workspace_viewer.project_root", lambda:tmp_path)
    monkeypatch.setenv("SKYFALL_BENCH_CACHE", "reference5")
    exe = tmp_path/"Binaries"/"Win64"/"UEReferenceApp.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    monkeypatch.setenv("SKYFALL_BENCH_COOKED", str(exe))
    manifest = exe.with_name("redpoint-viewer.json")
    profile = dict(viewer_command=["Editor", "old.uproject", "/Game/Levels/StartupLevel", "-game"])
    manifest.write_text("{}")
    with pytest.raises(ValueError, match="manifest"):
        viewer_command(profile, tmp_path, 12345)
    # Isolate command construction. test_viewer_package checks real archive layout and file hashes.
    manifest.write_text(json.dumps(dict(workspace_version=1, shutdown_version=1,
                                        cooked_workspace=1, window_receipt_version=1)))
    checked = []
    monkeypatch.setattr("skyfall.viewer_package.verify_game", checked.append)
    cmd, _ = viewer_command(profile, tmp_path, 12345)
    assert cmd[:2] == [str(exe), "/Game/Levels/StartupLevel"] and "-game" not in cmd
    assert checked == [exe.resolve()]
    assert supports_shutdown(cmd)
    assert f"-LocalDataCachePath={tmp_path/'.runtime/BenchmarkDDC/reference5'}" in cmd
    monkeypatch.setenv("SKYFALL_BENCH_CACHE", "../user")
    with pytest.raises(ValueError):
        local_cache()


def test_workspace_editor_does_not_need_engine_python(tmp_path, monkeypatch):
    monkeypatch.delenv("SKYFALL_BENCH_COOKED", raising=False)
    monkeypatch.setattr("skyfall.workspace_viewer.project_root", lambda:tmp_path)
    command = ["UnrealEditor", str(tmp_path/"demo.uproject"), "-game"]
    (tmp_path/"redpoint-viewer.json").write_text('{"workspace_version":1,"window_receipt_version":1}')
    actual, _ = viewer_command(dict(viewer_command=command), tmp_path, 4001)
    assert "-DisablePython" in actual and "-DisablePython" not in command
    assert "-NoDDCCleanup" in actual


def test_series_continues_gpu_samples_without_optional_process_counters(tmp_path, monkeypatch):
    import importlib.util
    from pathlib import Path
    import sys
    from types import SimpleNamespace
    from unittest.mock import Mock

    path = Path(__file__).resolve().parents[1]/"scripts/check_viewer_series.py"
    spec = importlib.util.spec_from_file_location("viewer_series", path)
    series = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(series)
    monkeypatch.setattr(series, "__file__", str(tmp_path/"scripts/check_viewer_series.py"))
    monkeypatch.setitem(sys.modules, "psutil", None)
    monkeypatch.setattr(sys, "argv", ["checker", "--run", "--pairs", "1"])
    clock = iter(range(0, 1000, 6))
    series.time = SimpleNamespace(monotonic=lambda:next(clock), sleep=lambda _:None)

    def launch(*args, **kwargs):
        target = Path(kwargs["env"]["SKYFALL_RUNS"])
        (target/"viewport-test").mkdir()
        return SimpleNamespace(poll=Mock(side_effect=[None, None, 0]), wait=lambda:0)

    series.subprocess = SimpleNamespace(Popen=launch, STDOUT=series.subprocess.STDOUT)
    series.gpu_sample = lambda:["board"]
    series.score = lambda _:dict(status="passed", windows=4, shutdown={"released":True})
    assert series.main() == 0
    samples = list((tmp_path/".runs").glob("series-*/*/gpu.jsonl"))
    assert len(samples) == 2
    assert all(len(p.read_text().splitlines()) == 2 for p in samples)
    for path in samples:
        columns = json.loads(path.read_text().splitlines()[0])["columns"]
        assert columns[-4:] == ["pstate", "clocks.gr", "power.draw", "enforced.power.limit"]
