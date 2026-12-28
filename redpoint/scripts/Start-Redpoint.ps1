param([switch]$Check)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (!(Test-Path $python)) {
    py -3 -m venv (Join-Path $root '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.11+ is required.' }
}
& $python -m pip install "${root}[flight]"
if ($LASTEXITCODE -ne 0) { throw 'REDPOINT installation failed.' }
if ($Check) { & $python -m redpoint doctor } else { & $python -m redpoint desktop }
exit $LASTEXITCODE
