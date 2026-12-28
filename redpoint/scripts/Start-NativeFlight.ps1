# Primary Windows launch: existing ArduPlane + JSBSim + copied Unreal + Mission Planner.
param([switch]$Fly, [switch]$Manual, [switch]$Connect)
$ErrorActionPreference = 'Stop'
if (([int][bool]$Fly + [int][bool]$Manual + [int][bool]$Connect) -gt 1) { throw 'Choose one of -Fly, -Manual or -Connect.' }
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Missing redpoint/.venv; see docs/NATIVE_WINDOWS.md.' }
$previousPythonPath = $env:PYTHONPATH
$previousRuns = $env:REDPOINT_RUNS
$env:PYTHONPATH = (Join-Path $root 'src') + [IO.Path]::PathSeparator + $previousPythonPath
$env:REDPOINT_RUNS = Join-Path $root '.runs'
try {
    if ($Connect) {
        Push-Location $root
        try {
            & $python -m redpoint connect
            if ($LASTEXITCODE -ne 0) { throw 'SITL connection failed. See the run log.' }
        } finally { Pop-Location }
        return
    }
    $output = @(& $python -m redpoint.native configured --root $root)
    if ($LASTEXITCODE -ne 0 -or $output.Count -ne 1) { throw 'Run scripts/Configure-NativeFlight.ps1 first.' }
    $scenario = $output[0].Trim()
    Write-Host 'Native Windows chain. REDPOINT opens the configured ground station when ready.'
    if ($Fly) { & $python -m redpoint run --scenario $scenario --fly }
    elseif ($Manual) { & $python -m redpoint run --scenario $scenario }
    else { & $python -m redpoint desktop --scenario $scenario }
    if ($LASTEXITCODE -ne 0) { throw 'REDPOINT stopped with an error; send the console output and run log.' }
}
finally {
    $env:PYTHONPATH = $previousPythonPath
    $env:REDPOINT_RUNS = $previousRuns
}
