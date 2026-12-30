param([switch]$Check, [switch]$UseInstalled)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (!(Test-Path $python)) {
    if ($UseInstalled) { throw 'Run Start-Skyfall.ps1 once without -UseInstalled to install SKYFALL.' }
    py -3 -I -m venv (Join-Path $root '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.11+ is required.' }
}
if (!$UseInstalled) {
    & $python -I -m pip install "${root}[flight,cad]"
    if ($LASTEXITCODE -ne 0) { throw 'SKYFALL installation failed.' }
}
# Keep legacy suite paths inherited from a shell out of the flight interpreter.
Push-Location -LiteralPath $root
try {
    if ($Check) { & $python -I -m skyfall doctor } else { & $python -I -m skyfall desktop }
} finally {
    Pop-Location
}
exit $LASTEXITCODE
