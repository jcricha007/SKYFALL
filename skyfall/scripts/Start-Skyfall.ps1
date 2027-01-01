param([switch]$Check, [switch]$UseInstalled, [string]$CookedViewer, [switch]$CheckSitl)
$ErrorActionPreference = 'Stop'
if ($CheckSitl -and ($Check -or $CookedViewer)) { throw 'Use -CheckSitl separately from -Check and -CookedViewer.' }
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
$previousViewer = $env:SKYFALL_BENCH_COOKED
if ($CookedViewer) { $CookedViewer = (Resolve-Path -LiteralPath $CookedViewer).Path }
Push-Location -LiteralPath $root
try {
    if ($CookedViewer) {
        & $python -I -B -m skyfall.viewer_package --binary $CookedViewer
        if ($LASTEXITCODE) { throw 'Staged viewer verification failed.' }
        $env:SKYFALL_BENCH_COOKED = $CookedViewer
    }
    if ($CheckSitl) { & $python -I -B -m skyfall check-sitl }
    elseif ($Check) { & $python -I -m skyfall doctor }
    else { & $python -I -m skyfall desktop }
} finally {
    if ($CookedViewer) { $env:SKYFALL_BENCH_COOKED = $previousViewer }
    Pop-Location
}
exit $LASTEXITCODE
