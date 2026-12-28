"""Cancellation remains distinct from missing or invalid saved evidence."""
from pathlib import Path
from threading import Event

from redpoint.inspection import inspect_run


def test_cancellation_prevents_opening_a_run(tmp_path, monkeypatch):
    stop = Event()
    stop.set()

    def unexpected_read(_path):
        raise AssertionError("Must not read any evidence when already cancelled")

    monkeypatch.setattr(Path, "read_bytes", unexpected_read)
    result = inspect_run(tmp_path / "synthetic", stop_event=stop)
    assert not result["consistent"]
    assert [issue["code"] for issue in result["issues"]] == ["cancelled"]


def test_cancellation_after_manifest_skips_remaining_files(tmp_path, monkeypatch):
    stop = Event()
    (tmp_path / "run.json").write_bytes(b'{"schema_version":1}')
    captured = []
    read = Path.read_bytes

    def read_one_file(path):
        captured.append(path.name)
        data = read(path)
        stop.set()
        return data

    monkeypatch.setattr(Path, "read_bytes", read_one_file)
    result = inspect_run(tmp_path, stop_event=stop)
    assert captured == ["run.json"]
    assert not result["consistent"]
    assert [issue["code"] for issue in result["issues"]] == ["cancelled"]
