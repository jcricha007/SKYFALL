"""Local loader checks stay distinct from flight and heartbeat evidence."""
import json
from pathlib import Path
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from skyfall import cli, session, sitl_runtime as runtime
from skyfall.heli_sitl import HelicopterObserver
from skyfall.scenario import default_scenario
from skyfall.sitl_discovery import inspect_candidate
from test_sitl_discovery import binary


DENIED = b"*** fatal error - NtCreateDirectoryObject(\\BaseNamedObjects\\cygwin1S5-test): 0xC0000022\n"
HELP = b"Options:\n--model|-M MODEL\n--speedup|-s SPEEDUP\n"


@pytest.mark.parametrize("code,output,status", [
    (0, HELP, "started"),
    (0, b"", "unrecognized-help"),
    (0xc0000142, DENIED, "cygwin-access-denied"),
    (-1073741502, DENIED.lower(), "cygwin-access-denied"),
    (0xc0000142, b"0xc0000022", "dll-init-failed"),
    (0xc0000135, b"", "missing-dll"),
    (0xc000007b, b"", "invalid-image"),
    (1, HELP, "unexpected-exit"),
])
def test_probe_isolated_and_classified(tmp_path, monkeypatch, code, output, status):
    path = tmp_path / "local setup" / "ArduHeli.exe"
    folders = []
    def run(args, **opts):
        assert args == [str(path), "--help"]
        assert opts["stdin"] == subprocess.DEVNULL and opts["stderr"] == subprocess.STDOUT
        assert 0 < opts["timeout"] <= 10 and not opts.get("shell")
        folders.append(Path(opts["cwd"]))
        assert folders[-1] != path.parent
        (folders[-1] / "test.dat").touch()
        opts["stdout"].write(output)
        return SimpleNamespace(returncode=code)
    monkeypatch.setattr(subprocess, "run", run)
    result = runtime.probe_startup(path, "ArduHeli")
    assert result["status"] == status and not folders[0].exists()
    if status == "cygwin-access-denied":
        assert result["exit_hex"] == "0xC0000142"
        assert "desktop" in result["error"] and "ArduHeli" in result["error"]
    assert ("error" in result) == (status != "started")


@pytest.mark.parametrize("error,status", [(subprocess.TimeoutExpired("help", 8), "timeout"),
                                           (PermissionError("denied"), "launch-failed")])
def test_probe_failure_does_not_claim_cygwin(monkeypatch, error, status):
    def refuse(*args, **kwargs):
        raise error
    monkeypatch.setattr(subprocess, "run", refuse)
    assert runtime.probe_startup("program", "ArduPlane")["status"] == status


def test_heli_embedded_firmware_and_indirect_runtime(tmp_path):
    path = binary(tmp_path, "4.8.0-dev", name="ArduHeli.exe", cygwin=False)
    path.write_bytes(path.read_bytes().replace(b"ArduPlane", b"ArduCopter") +
                     b"ArduPlane using JSBSim\0cygstdc++-6.dll\0")
    (tmp_path/"cygstdc++-6.dll").write_bytes(b"MZ cygwin1.dll\0")
    with pytest.raises(ValueError, match="cygwin1.dll"):
        inspect_candidate(path, vehicle="ArduHeli", target="win32", machine="amd64")
    (tmp_path/"cygwin1.dll").touch()
    check = inspect_candidate(path, vehicle="ArduHeli", target="win32", machine="amd64")
    assert check.cygwin and check.version == "4.8.0-dev"
    with pytest.raises(ValueError, match="ArduPlane"):
        inspect_candidate(path, target="win32", machine="amd64")


def test_cli_checks_both_independently_and_never_starts_unchecked_file(tmp_path, monkeypatch, capsys):
    plane = binary(tmp_path/"sitl", cygwin=False)
    heli = tmp_path/"wrong.exe"
    heli.write_bytes(b"not an executable")
    monkeypatch.setenv("SKYFALL_RUNTIME_ROOT", str(tmp_path))
    monkeypatch.setenv("SKYFALL_SITL", str(plane))
    monkeypatch.setenv("SKYFALL_ARDUHELI", str(heli))
    monkeypatch.setattr(runtime, "inspect_candidate", lambda p, **kw:
                        inspect_candidate(p, target="win32", machine="amd64", **kw))
    calls = []
    def started(path, vehicle):
        calls.append((path, vehicle))
        return dict(status="started")
    monkeypatch.setattr(runtime, "probe_startup", started)
    assert cli.main(["check-sitl"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert not result["passed"] and result["scope"] == "startup-only"
    assert [entry["status"] for entry in result["checks"]] == ["started", "configuration-error"]
    assert result["checks"][0]["cygwin"] is False and calls == [(plane, "ArduPlane")]
    assert cli.main(["check-sitl", "--vehicle", "ArduPlane"]) == 0
    assert json.loads(capsys.readouterr().out)["passed"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows SITL launch path")
def test_windows_access_denial_precedes_viewer_bridge_and_observer(tmp_path, monkeypatch):
    def blocked(exe, vehicle):
        return dict(status="cygwin-access-denied", error=f"{vehicle} blocked")
    monkeypatch.setattr(session, "probe_startup", blocked)
    monkeypatch.setattr("skyfall.heli_sitl.probe_startup", blocked)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("unexpected process"))
    exe = binary(tmp_path/"bundle")
    scenario = dict(default_scenario(), sitl_executable=str(exe),
                    require_viewer=True, viewer_command=[str(exe)])
    with pytest.raises(RuntimeError, match="ArduPlane blocked"):
        session.run_session(scenario, tmp_path/"fixed")
    meta = json.loads((tmp_path/"fixed/run.json").read_bytes())
    assert meta["state"] == "failed" and not meta.get("processes")
    assert meta["sitl_startup"]["status"] == "cygwin-access-denied"
    assert not (tmp_path/"fixed/poses.jsonl").exists()
    with pytest.raises(RuntimeError, match="ArduHeli blocked"):
        with HelicopterObserver(exe, threading.Event(), None, [], print, tmp_path/"heli"):
            pytest.fail("observer started")
    assert not (tmp_path/"heli/sitl/observed.jsonl").exists()
    assert json.loads((tmp_path/"heli/sitl/startup.json").read_bytes())["status"] == "cygwin-access-denied"
    session.ports_available()
