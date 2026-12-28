param([switch]$Open)
$ErrorActionPreference = 'Stop'
if (-not $env:SKYFALL_HELIX_ROOT -or -not [IO.Path]::IsPathRooted($env:SKYFALL_HELIX_ROOT)) {
    throw 'Set SKYFALL_HELIX_ROOT to the absolute path of a standalone HELIX checkout.'
}
$prism = (Resolve-Path -LiteralPath (Join-Path $env:SKYFALL_HELIX_ROOT 'software\prism')).Path
$root = Split-Path $PSScriptRoot -Parent
Push-Location $root
try {
    $python = Join-Path $root '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) { throw 'Install the SKYFALL Python environment first.' }
    git rev-parse --short HEAD
    if ($LASTEXITCODE -ne 0) { throw 'Run this script from the standalone SKYFALL checkout.' }
    & $python -m pytest -q -rs --capture=sys
    if ($LASTEXITCODE -ne 0) { throw 'SKYFALL checks failed. Send the output.' }
    # Use the selected HELIX producer's PRISM source in a separate process: the two suites
    # contain legacy test-module names and must not share pytest's import cache.
    @'
import os, sys
from pathlib import Path
import pytest
prism = Path(os.environ["SKYFALL_HELIX_ROOT"]) / "software" / "prism"
sys.path.insert(0, str(prism / "src"))
tests = [str(prism / "tests" / name) for name in (
    "test_simulation_retirement.py", "test_application_shell.py",
    "test_ansys_ui.py", "test_ansys_setup_ui.py", "test_pressure_mapping_view_ui.py",
)]
tests += [str(prism / "tests" / "test_integrated_workflow_ui.py") + "::" + name for name in (
    "test_stage_status_and_existing_actions_remain_visible_on_resize",
    "test_saved_failed_stage_displays_original_error_without_execution",
)]
raise SystemExit(pytest.main(["-q", "-rs", "--capture=sys", "-o", "addopts="] + tests))
'@ | & $python -
    if ($LASTEXITCODE -ne 0) { throw 'PRISM retirement checks failed. Send the output.' }
    if ($Open) {
        & $python -m skyfall engineering
        if ($LASTEXITCODE -ne 0) { throw 'SKYFALL Engineering exited with an error.' }
    }
} finally {
    Pop-Location
}
