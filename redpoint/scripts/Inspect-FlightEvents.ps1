param([Parameter(Mandatory = $true)][string]$Run)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Missing redpoint/.venv.' }
$previousPythonPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = (Join-Path $root 'src') + [IO.Path]::PathSeparator + $previousPythonPath
    & $python -m redpoint flight-events $Run
    $result = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $previousPythonPath
}
if ($result -eq 2) { Write-Warning 'Event evidence is absent, incomplete or inconsistent; see issues above.' }
exit $result
