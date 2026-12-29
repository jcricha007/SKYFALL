"""Binary discovery fixtures are metadata only, never runnable flight evidence."""
import os
from pathlib import Path
import struct
import threading

import pytest

from skyfall.sitl_discovery import discover, inspect_candidate, search_roots


def binary(root, version="4.7.2", *, cygwin=True, machine=0x8664, name="ArduPlane.exe"):
    root.mkdir(parents=True, exist_ok=True)
    path = root / name
    header = bytearray(128)
    header[:2] = b"MZ"
    struct.pack_into("<I", header, 60, 64)
    header[64:68] = b"PE\0\0"
    struct.pack_into("<H", header, 68, machine)
    path.write_bytes(header + f"ArduPlane V{version}\0".encode() + (b"cygwin1.dll\0" if cygwin else b""))
    if cygwin:
        (root / "cygwin1.dll").touch()
    return path


def scan(roots, **kwargs):
    return discover(roots=roots, target="win32", machine="AMD64", **kwargs)


def test_incomplete_windows_runtime_is_not_selected(tmp_path):
    exe = binary(tmp_path / "sim")
    with exe.open("ab") as stream:
        stream.write(b"CYGGCC_S-SEH-1.dll\0cygstdc++-6.dll\0")
    assert scan([tmp_path]).selected is None
    with pytest.raises(ValueError, match="cyggcc_s-seh-1.dll"):
        inspect_candidate(exe, target="win32", machine="amd64")
    for name in ("cyggcc_s-seh-1.dll", "cygstdc++-6.dll"):
        (exe.parent / name).touch()
    assert scan([tmp_path]).selected.path == str(exe)


def test_version_beats_copy_date_and_timestamp_breaks_ties(tmp_path):
    old = binary(tmp_path / "copied old", "4.6.9")
    latest = binary(tmp_path / "latest", "4.10.0")
    same = binary(tmp_path / "same version", "4.10.0")
    os.utime(old, (900, 900)); os.utime(latest, (800, 800)); os.utime(same, (700, 700))
    result = scan([tmp_path])
    assert result.selected.path == str(latest.resolve())
    assert [c.version for c in result.candidates] == ["4.10.0", "4.10.0", "4.6.9"]


def test_nested_cygwin_imports_must_be_present_before_launch(tmp_path):
    from skyfall.sitl_discovery import missing_runtime_files
    exe = binary(tmp_path)
    with exe.open("ab") as stream:
        stream.write(b"cygstdc++-6.dll\0")
    (tmp_path / "cygstdc++-6.dll").write_bytes(b"MZ CYGINTL-8.DLL\0cygwin1.dll\0")
    (tmp_path / "cygintl-8.dll").write_bytes(b"MZ cygiconv-2.dll\0cygstdc++-6.dll\0")
    # An unrelated library is not part of this executable's dependency graph.
    (tmp_path / "cyggcc_s-seh-1.dll").write_bytes(b"MZ cygatomic-1.dll\0")
    assert missing_runtime_files(exe) == ["cygiconv-2.dll"]
    assert scan([tmp_path]).selected is None
    (tmp_path / "cygiconv-2.dll").write_bytes(b"MZ cygwin1.dll\0")
    assert scan([tmp_path]).selected.path == str(exe.resolve())


def test_release_orders_dev_beta_rc_and_unknown(tmp_path):
    for index, version in enumerate(("4.7.0-dev", "4.7.0-beta2", "4.7.0-rc1", "4.7.0", "unknown")):
        binary(tmp_path / str(index), version)
    assert [c.version for c in scan([tmp_path]).candidates] == ["4.7.0", "4.7.0-rc1", "4.7.0-beta2", "4.7.0-dev", "unknown"]


def test_windows_excludes_linux_missing_cygwin_and_wrong_architecture(tmp_path):
    good = binary(tmp_path / "complete")
    bad = binary(tmp_path / "missing dll")
    (bad.parent / "cygwin1.dll").unlink()
    linux = binary(tmp_path / "linux")
    linux.write_bytes(b"\x7fELF" + b"\0" * 100 + b"ArduPlane V9.0.0")
    binary(tmp_path / "wrong architecture", "9.0.0", machine=0xaa64)
    result = scan([tmp_path])
    assert [c.path for c in result.candidates] == [str(good.resolve())]
    assert result.rejected == 3


def test_unknown_version_can_be_selected_and_duplicates_removed(tmp_path):
    path = binary(tmp_path / "installed", "unknown")
    result = scan([path, path.parent, path])
    assert len(result.candidates) == 1 and result.selected.version == "unknown"


def test_pointer_invalid_header_and_unidentified_program_rejected(tmp_path):
    path = binary(tmp_path)
    for data in (b"version https://git-lfs.github.com/spec/v1\n", b"MZ" + b"\xff" * 126):
        path.write_bytes(data)
        with pytest.raises(ValueError):
            inspect_candidate(path, target="win32", machine="amd64")
    path = binary(tmp_path)
    path.write_bytes(path.read_bytes().replace(b"ArduPlane", b"OtherTool"))
    assert scan([path]).selected is None


def test_budget_and_cancellation_do_not_claim_complete_scan(tmp_path):
    binary(tmp_path)
    assert scan([tmp_path], max_entries=0).incomplete
    event = threading.Event(); event.set()
    with pytest.raises(InterruptedError):
        scan([tmp_path], stop=event)


def test_search_seeds_current_env_path_and_onedrive_checkout(tmp_path):
    checkout = tmp_path / "OneDrive/Desktop/SKYFALL"
    path = binary(checkout / "skyfall/.runtime/native-windows/sitl")
    env = dict(PATH=str(path.parent), ARDUPILOT_HOME=str(tmp_path / "custom"), OneDrive=str(tmp_path / "OneDrive"))
    roots = search_roots(str(path), environ=env, home=tmp_path, cwd=tmp_path / "other")
    assert path in roots
    assert path.parent in roots
    assert tmp_path / "custom" in roots


def test_staged_discovery_uses_runtime_and_ignores_exchange_directory(tmp_path):
    exchange = tmp_path / "project"
    binary(exchange / ".runtime/native-windows/sitl", "8.0.0")
    binary(tmp_path / "software/Simulation/sitl", "9.0.0")
    root = tmp_path / "tool"
    local = binary(root / ".runtime/sitl-release", "4.7.2")
    env = dict(PATH=str(exchange), SKYFALL_RUNTIME_ROOT=str(root), ARDUPILOT_HOME=".")
    roots = search_roots("./ArduPlane.exe", environ=env, home=tmp_path, cwd=exchange)
    assert roots and all(p.is_relative_to(root) for p in roots)
    assert scan(roots).selected.path == str(local.resolve())


def test_linux_requires_native_cpu_and_executable_permission(tmp_path):
    path = tmp_path / "arduplane"
    header = bytearray(64); header[:4] = b"\x7fELF"; header[4:6] = b"\x02\x01"
    struct.pack_into("<H", header, 18, 62)
    path.write_bytes(header + b"ArduPlane V4.7.2\0"); path.chmod(0o755)
    assert inspect_candidate(path, target="linux", machine="x86_64").version == "4.7.2"
    with pytest.raises(ValueError, match="Incompatible"):
        inspect_candidate(path, target="linux", machine="aarch64")


def test_startup_diagnostics_and_failed_receipt(tmp_path):
    from skyfall.session import sitl_startup_error
    from skyfall.sitl_check import check
    log = tmp_path / "sitl.log"
    assert "DLL" in sitl_startup_error(-1073741515, log)
    assert "architecture" in sitl_startup_error(0xc000007b, log)
    assert "code 4" in sitl_startup_error(4, log)
    log.write_text("fatal error - NtCreateDirectoryObject: 0xC0000022")
    assert "denied Cygwin" in sitl_startup_error(1, log)
    out = tmp_path / "out"
    result = check(tmp_path / "absent.exe", out)
    assert not result["passed"] and result["error"]
    assert not (out / "session").exists()
    with pytest.raises(FileExistsError):
        check(tmp_path / "absent.exe", out)


def test_sitl_check_requires_disarmed_heartbeats_and_advancing_poses():
    from types import SimpleNamespace
    from skyfall.sitl_check import Evidence
    evidence = Evidence()
    heartbeat = dict(type=1, autopilot=3, base_mode=0)
    for t in (0, 0, 0, .2, .5):
        evidence.pose(SimpleNamespace(t=t))
        evidence.observe("HEARTBEAT", heartbeat)
    assert not evidence.complete and not evidence.stop.is_set()
    with pytest.raises(RuntimeError, match="disarmed"):
        evidence.observe("HEARTBEAT", dict(heartbeat, base_mode=128))
    with pytest.raises(RuntimeError, match="fixed-wing"):
        evidence.observe("HEARTBEAT", dict(heartbeat, type=2))
    evidence.pose(SimpleNamespace(t=1.5))
    evidence.observe("HEARTBEAT", heartbeat)
    assert evidence.complete and evidence.stop.is_set()


@pytest.mark.parametrize("value", ["0", "1201", "nan", "2.5"])
def test_invalid_native_viewer_timeout_is_rejected(monkeypatch, value):
    from skyfall.session import wait_for_viewer
    monkeypatch.setenv("SKYFALL_VIEWER_TIMEOUT_S", value)
    with pytest.raises(ValueError, match="SKYFALL_VIEWER_TIMEOUT_S"):
        wait_for_viewer(None, threading.Event())


@pytest.mark.parametrize("shutdown", ["legacy", "graceful", "forced", "missing", "count-mismatch"])
def test_combined_check_keeps_ground_station_closed_and_requires_moving_frames(tmp_path, monkeypatch, shutdown):
    import json
    from types import SimpleNamespace
    from skyfall import sitl_check, viewer_metrics
    exe = binary(tmp_path)
    monkeypatch.setattr(sitl_check, "inspect_candidate", lambda p: SimpleNamespace(version="test"))
    monkeypatch.setattr(sitl_check, "viewer_command", lambda root: ["test-viewer"])
    monkeypatch.setattr(viewer_metrics, "supports_shutdown", lambda cmd: shutdown != "legacy")
    monkeypatch.setattr(sitl_check, "inspect_flight_events", lambda run: {"consistent": True})
    monkeypatch.setattr(sitl_check, "recording_digest", lambda *args: "test")

    def connect(scenario, run, *, on_pose, on_observation, stop_event, connect_only, **kwargs):
        assert connect_only and not kwargs.get("fly_mission")
        assert scenario["mission_planner_command"] == []
        assert scenario["viewer_command"] == ["test-viewer"]
        assert scenario["viewer_status"] and scenario["require_viewer"]
        for t in range(9):
            assert not stop_event.is_set()
            on_pose(SimpleNamespace(t=t))
            on_observation("HEARTBEAT", dict(base_mode=0, type=1, autopilot=3))
        assert stop_event.is_set()
        run.mkdir()
        meta = dict(mode="sitl-connect", state="stopped", report=dict(samples=90),
                    sitl_link=dict(ready=True, pose_received=True, heartbeats=9),
                    viewer_status=dict(sent=80, send_errors=0),
                    processes={k: dict(exit_code=0) for k in ("bridge", "viewer", "sitl")},
                    sitl_sha256=sitl_check.hashlib.sha256(exe.read_bytes()).hexdigest())
        if shutdown not in ("legacy", "missing"):
            viewer = meta["processes"]["viewer"]
            viewer["stop_requests"] = ["stop-file"]
            if shutdown == "forced":
                viewer.update(exit_code=1, stop_requests=["stop-file", "terminate"])
            meta["viewer_shutdown"] = dict(viewer, supported=True,
                                           frames=125 if shutdown != "count-mismatch" else 124,
                                           status="forced" if shutdown == "forced" else "graceful")
        (run / "run.json").write_text(json.dumps(meta))

    monkeypatch.setattr(sitl_check, "run_session", connect)
    for span in (0, 7):
        monkeypatch.setattr(viewer_metrics, "summarize", lambda path: dict(
            rendered_span_s=span, frames=125, resolutions=[(1600, 900)]))
        receipt = sitl_check.check(exe, tmp_path / str(span), viewer_root=tmp_path)
        assert receipt == json.loads((tmp_path / str(span) / "sitl-check.json").read_bytes())
        assert receipt["passed"] is (bool(span) and shutdown in ("legacy", "graceful")), receipt
        assert not receipt["mission_requested"]
        if shutdown in ("forced", "missing", "count-mismatch"):
            assert "clean shutdown" in receipt["error"]
