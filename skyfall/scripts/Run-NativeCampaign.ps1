# Reuse the configured native stack; do not rebuild or install runtimes.
param(
    [ValidateRange(2, 10)][int]$Repeats = 2,
    [double]$StopAfter = 5.0,
    [Alias('Profile')][string]$LimitsProfile,
    [string]$Output
)
$ErrorActionPreference = 'Stop'
$skyfallRoot = Split-Path $PSScriptRoot -Parent
$python = Join-Path $skyfallRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Missing skyfall/.venv.' }
$oldPythonPath = $env:PYTHONPATH
$campaignExit = 1
try {
    $env:PYTHONPATH = (Join-Path $skyfallRoot 'src') + [IO.Path]::PathSeparator + $oldPythonPath
    $configured = @(& $python -m skyfall.native configured --root $skyfallRoot)
    if ($LASTEXITCODE -ne 0 -or $configured.Count -ne 1) { throw 'Run Configure-NativeFlight.ps1 first.' }
    if (-not $Output) {
        $Output = Join-Path $skyfallRoot ('.runs\campaign-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff') + '-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
    }
    $arguments = @('-m', 'skyfall', 'campaign', '--scenario', $configured[0].Trim(),
                   '--output', $Output, '--repeats', $Repeats.ToString(), '--stop-after',
                   $StopAfter.ToString([Globalization.CultureInfo]::InvariantCulture))
    if ($LimitsProfile) { $arguments += @('--profile', $LimitsProfile) }
    Write-Host 'Campaign will Stop once, then run repeated automatic flights. Keep each viewer open.'
    Write-Host 'Keep Mission Planner disconnected until each mission upload finishes.'
    Write-Host "Archive: $Output"
    & $python @arguments
    $campaignExit = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $oldPythonPath
}
if ($campaignExit -eq 1) {
    Write-Warning 'Review integration_status and flight_profile_status separately. A completed campaign can retain the known waypoint failure; do not relax limits to pass.'
} elseif ($campaignExit -eq 2) {
    Write-Warning 'Campaign evidence is incomplete or inconclusive. See campaign.json.'
} elseif ($campaignExit -eq 130) {
    Write-Warning 'Campaign cancelled; partial evidence was retained. No further trials were started.'
}
exit $campaignExit
