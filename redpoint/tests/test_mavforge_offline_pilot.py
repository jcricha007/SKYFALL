"""Exercise the standalone check without adding a REDPOINT runtime dependency."""

import importlib.util
import json
import socket
import subprocess
import sys
import tempfile
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_mavforge_offline.py"
spec = importlib.util.spec_from_file_location("check_mavforge_offline", SCRIPT)
pilot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pilot)


@pytest.mark.parametrize("installed", [None, "0.2.0"])
def test_missing_or_wrong_version_fails_without_importing(monkeypatch, capsys, installed):
    def reported_version(name):
        assert name == "mavforge"
        if installed is None:
            raise PackageNotFoundError(name)
        return installed

    monkeypatch.setattr(pilot, "version", reported_version)
    assert pilot.main([]) == 1
    result = capsys.readouterr()
    assert result.out == ""
    assert f"mavforge=={pilot.MAVFORGE_VERSION}" in result.err


def test_cli_does_not_accept_an_external_log(tmp_path):
    existing = tmp_path / "saved.tlog"
    existing.write_bytes(b"do not open or change")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(existing)],
        capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 2
    assert "unrecognized arguments" in result.stderr
    assert not result.stdout
    assert existing.read_bytes() == b"do not open or change"


def test_fixture_decodes_and_diagnoses_mismatch_without_a_live_link(monkeypatch, tmp_path, capsys):
    try:
        installed = version("mavforge")
    except PackageNotFoundError:
        pytest.skip("MAVForge pilot is opt-in; install the pinned version in a separate environment.")
    if installed != pilot.MAVFORGE_VERSION:
        pytest.skip(f"The opt-in check targets MAVForge {pilot.MAVFORGE_VERSION}, not {installed}.")

    def forbidden(*_args, **_kwargs):
        pytest.fail("The offline fixture must not open a socket or start another process.")

    # Preserve a class for ssl.SSLSocket to subclass on a cold import.
    class ForbiddenSocket(socket.socket):
        def __init__(self, *_args, **_kwargs):
            forbidden()

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(socket, "socket", ForbiddenSocket)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    assert pilot.main([]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "passed"
    assert result["matching_definition"] == {
        "frames": 3, "decoded": 3, "checksum_mismatches": 0, "findings": [],
    }
    assert result["different_definition"] == {
        "frames": 3, "decoded": 0, "checksum_mismatches": 3,
        "findings": ["CRC_MISMATCH"],
    }
    assert list(tmp_path.iterdir()) == []
