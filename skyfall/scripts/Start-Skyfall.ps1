param([switch]$Check)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (!(Test-Path $python)) {
    py -3 -I -m venv (Join-Path $root '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.11+ is required.' }
}
& $python -I -m pip install "${root}[flight]"
if ($LASTEXITCODE -ne 0) { throw 'SKYFALL installation failed.' }
# Keep legacy suite paths inherited from a shell out of the flight interpreter.
if ($Check) { & $python -I -m skyfall doctor } else { & $python -I -m skyfall desktop }
exit $LASTEXITCODE
