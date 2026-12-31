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
    manifest.write_text(json.dumps(dict(workspace_version=1, shutdown_version=1,
                                        cooked_workspace=1, window_receipt_version=1)))
    cmd, _ = viewer_command(profile, tmp_path, 12345)
    assert cmd[:2] == [str(exe), "/Game/Levels/StartupLevel"] and "-game" not in cmd
    assert supports_shutdown(cmd)
    assert f"-LocalDataCachePath={tmp_path/'.runtime/BenchmarkDDC/reference5'}" in cmd
    monkeypatch.setenv("SKYFALL_BENCH_CACHE", "../user")
    with pytest.raises(ValueError):
        local_cache()
