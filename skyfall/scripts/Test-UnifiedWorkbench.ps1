# Focused local acceptance; -Full retains the complete regression gate.
param([switch]$Full, [switch]$Open, [switch]$Sitl, [switch]$Cesium)
if (([int]$Full.IsPresent + [int]$Sitl.IsPresent + [int]$Cesium.IsPresent) -gt 1) { throw 'Choose one of -Full, -Sitl or -Cesium.' }
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Install skyfall/.venv first.' }
$previousPythonPath = $env:PYTHONPATH
$previousRuns = $env:SKYFALL_RUNS
Push-Location $root
try {
    $env:PYTHONPATH = (Join-Path $root 'src') + [IO.Path]::PathSeparator + $previousPythonPath
    $env:SKYFALL_RUNS = Join-Path $root '.runs'
    git rev-parse --short HEAD
    if ($LASTEXITCODE -ne 0) { throw 'This check requires the standalone SKYFALL checkout.' }
    $selection = @('tests/test_sitl_connect.py', 'tests/test_sitl_wind.py', 'tests/test_flight_modes.py', 'tests/test_unified_desktop.py',
        'tests/test_desktop.py', 'tests/test_prism_handoff.py')
    if ($Sitl) { $selection = @('tests/test_sitl_connect.py', 'tests/test_sitl_wind.py', 'tests/test_native.py::test_session_launches_gcs_only_after_upload_and_cleans_owned_processes') }
    if ($Cesium) { $selection = @('tests/test_world.py', 'tests/test_world_replay.py', 'tests/test_world_session.py', 'tests/test_world_ui.py', 'tests/test_native.py', 'tests/test_native_toolchain.py') }
    if ($Full) { $selection = @() }
    & $python -m pytest -q -rs --capture=sys @selection
    if ($LASTEXITCODE -ne 0) { throw 'SKYFALL checks failed. Send the output.' }
    if ($Open) {
        & $python -m skyfall desktop
        if ($LASTEXITCODE -ne 0) { throw 'SKYFALL exited with an error.' }
    }
} finally {
    $env:PYTHONPATH = $previousPythonPath
    $env:SKYFALL_RUNS = $previousRuns
    Pop-Location
}
