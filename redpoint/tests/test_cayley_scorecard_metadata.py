"""Exercise the scorecard launcher with synthetic version probe responses."""
import json
import subprocess

import pytest

from redpoint import cayley_scorecard


@pytest.mark.parametrize(("code", "stdout", "message"), [
    (1, "v24.3.0\n", "exited with status 1"),
    (0, "\n", "usable version label"),
    (0, "version one\nversion two", "usable version label"),
])
def test_reports_unavailable_toolchain_without_starting_suites(tmp_path, monkeypatch, code, stdout, message):
    source = tmp_path / "source"
    source.mkdir()
    output = tmp_path / "report.json"
    monkeypatch.setattr(cayley_scorecard, "verify_source", lambda path: {"files_verified": 0})
    invocations = []

    def process(command, **kwargs):
        invocations.append(command)
        assert command == ["synthetic-node", "--version"]
        return subprocess.CompletedProcess(command, code, stdout, "")

    monkeypatch.setattr(cayley_scorecard.subprocess, "run", process)
    assert cayley_scorecard.main([str(output), "--source", str(source), "--node", "synthetic-node"]) == 2
    report = json.loads(output.read_text())
    assert report["status"] == "inconclusive"
    assert message in report["error"]
    assert report["suites"] == {}
    assert invocations == [["synthetic-node", "--version"]]
