param(
    [Parameter(Mandatory = $true)][string]$Run,
    [string]$Profile,
    [string]$Output
)

$ErrorActionPreference = 'Stop'
$skyfallRoot = Split-Path $PSScriptRoot -Parent
$python = Join-Path $skyfallRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'SKYFALL Python environment is missing. Install SKYFALL first.'
}
$oldPythonPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = (Join-Path $skyfallRoot 'src') + [IO.Path]::PathSeparator + $oldPythonPath
    $arguments = @('-m', 'skyfall', 'assess', $Run)
    if ($Profile) { $arguments += @('--profile', $Profile) }
    if ($Output) { $arguments += @('--output', $Output) }
    & $python @arguments
    $assessmentExit = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $oldPythonPath
}
if ($assessmentExit -eq 1) {
    Write-Warning 'Flight limits were not met, or the request/export failed. Review the diagnostics above; do not relax limits merely to get a pass.'
} elseif ($assessmentExit -eq 2) {
    Write-Warning 'Assessment is inconclusive. Review missing, changing or inconsistent evidence above.'
}
exit $assessmentExit
