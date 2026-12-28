"""Exercise the package review CLI on setup-only archives (no native launch)."""
import hashlib
import json
import subprocess
import sys

import pytest

from skyfall.portable_workspace import write_workspace_package
from skyfall.workspace import ProjectWorkspace


@pytest.mark.parametrize("has_setup", [True, False])
def test_package_review_cli_can_require_redpoint_setup(tmp_path, has_setup):
    original = tmp_path / "editor input.redpoint.json"
    workspace = ProjectWorkspace()
    workspace.new("test", tmp_path / "source.skyfall.json")
    if has_setup:
        try:
            from redpoint.aircraft_project import create
        except ModuleNotFoundError as exc:
            if exc.name != "redpoint":
                raise
            pytest.skip("Portable REDPOINT setup review requires the matching REDPOINT Python runtime")

        setup = create("Synthetic editor fixture", {
            "schema_version": 1, "name": "Fixture", "speedup": 1.0,
            "duration_s": 5.0, "overrides": {},
        })
        original.write_text(json.dumps(setup, allow_nan=False), encoding="utf-8")
        workspace.add_native("editor-setup", "REDPOINT", original)
    workspace.save()
    package = tmp_path / "Offline package.skyfall"
    write_workspace_package(workspace, package)
    if has_setup:
        original.unlink()
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    pin = "sha256:" + hashlib.sha256(before[package.name]).hexdigest()
    result = subprocess.run(
        [sys.executable, "-m", "skyfall.package_review", str(package),
         "--require-setup", "REDPOINT", "--expect-package-revision", pin],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == (0 if has_setup else 1), result.stderr
    assert not result.stderr
    report = json.loads(result.stdout)
    assert report["package_revision"] == pin
    assert report["required_setups"] == ["REDPOINT"]
    assert report["present_setups"] == (["REDPOINT"] if has_setup else [])
    assert report["blocked"] == ([] if has_setup else [
        {"code": "missing_required_setup", "application": "REDPOINT"},
    ])
    assert report["native_reopen"] == "not_run"
    assert report["engineering_qualification"] == "not_assessed"
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == before
