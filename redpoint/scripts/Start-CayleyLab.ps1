param(
    [ValidateSet('offline', 'scenery', 'live-weather')][string]$Network = 'offline',
    [switch]$NoBrowser,
    [switch]$Verify
)
$ErrorActionPreference = 'Stop'
$Python = Join-Path (Split-Path $PSScriptRoot -Parent) '.venv\Scripts\python.exe'
if (-not (Test-Path $Python)) { $Python = 'python' }
$Arguments = @('-m', 'redpoint.cayley_lab', '--network', $Network)
if ($NoBrowser) { $Arguments += '--no-browser' }
if ($Verify) { $Arguments += '--verify' }
& $Python @Arguments
exit $LASTEXITCODE
