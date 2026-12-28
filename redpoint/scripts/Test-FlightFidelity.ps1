[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{40}$')][string]$ExpectedHead,
    [Parameter(Mandatory=$true)][string]$PythonExe,
    [switch]$Full,
    [switch]$Open
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$repo = Split-Path $root -Parent
$head = git -C $repo rev-parse HEAD
if ($LASTEXITCODE -ne 0 -or $head -ne $ExpectedHead) { throw 'Checkout differs from the reviewed commit.' }
$dirty = git -C $repo status --porcelain -- redpoint
if ($LASTEXITCODE -ne 0 -or $dirty) { throw 'Use a clean REDPOINT checkout.' }
if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) { throw 'Supply the existing REDPOINT Python environment.' }
$PythonExe = (Resolve-Path -LiteralPath $PythonExe).Path
$output = Join-Path $env:LOCALAPPDATA ('REDPOINT\checks\fidelity-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $output -Force | Out-Null
$previousPath = $env:PYTHONPATH
$summary = [ordered]@{ head=$head; status='failed'; native_unreal_sitl='not-run'; aircraft_accuracy='unvalidated'; output=$output }
$transcript = $false
Push-Location $root
try {
    Start-Transcript -Path (Join-Path $output 'transcript.txt') | Out-Null
    $transcript = $true
    $env:PYTHONPATH = Join-Path $root 'src'
    & $PythonExe -c 'import tkinter as tk; import redpoint; r=tk.Tk(); r.update(); r.destroy(); print(redpoint.__file__)'
    if ($LASTEXITCODE -ne 0) { throw 'Tk/Python preflight failed; UI checks must not be skipped.' }
    $selection = @('tests/test_aircraft_definition.py', 'tests/test_aircraft_ui.py', 'tests/test_flight_environment.py',
        'tests/test_correlation.py', 'tests/test_fidelity_viewer.py', 'tests/test_native.py',
        'tests/test_world_ui.py', 'tests/test_unified_desktop.py')
    if ($Full) { $selection = @() }
    & $PythonExe -m pytest -q -rs --capture=sys @selection ('--junitxml=' + (Join-Path $output 'tests.xml'))
    if ($LASTEXITCODE -ne 0) { throw 'REDPOINT tests failed.' }
    [xml]$tests = Get-Content -LiteralPath (Join-Path $output 'tests.xml') -Raw
    $summary.tests = @($tests.SelectNodes('//testcase')).Count
    $summary.skipped = @($tests.SelectNodes('//testcase/skipped')).Count
    if ($summary.skipped -gt 0 -and -not $Full) { throw 'Focused acceptance skipped checks. Inspect tests.xml.' }
    $definition = Join-Path $output 'aircraft.json'
    $scenario = Join-Path $output 'scenario.json'
    & $PythonExe -m redpoint aircraft-capture $definition
    if ($LASTEXITCODE -ne 0) { throw 'Aircraft capture failed.' }
    & $PythonExe -m redpoint aircraft-attach $definition $scenario
    if ($LASTEXITCODE -ne 0) { throw 'Aircraft attachment failed.' }
    & $PythonExe -m redpoint physics-cases --scenario $scenario --output (Join-Path $output 'physics')
    if ($LASTEXITCODE -ne 0) { throw 'Physics cases failed or were inconclusive. Retain the report.' }
    $weather = Join-Path $output 'weather-scenario.json'
    & $PythonExe -m redpoint environment-init $weather --scenario $scenario
    if ($LASTEXITCODE -ne 0) { throw 'Environment initialization failed.' }
    & $PythonExe -m redpoint smoke --scenario $weather --output (Join-Path $output 'smoke')
    if ($LASTEXITCODE -ne 0) { throw 'Native JSBSim smoke failed.' }
    & $PythonExe -m redpoint inspect (Join-Path $output 'smoke')
    if ($LASTEXITCODE -ne 0) { throw 'Recorded smoke consistency failed.' }
    & $PythonExe -m redpoint wind-check (Join-Path $output 'smoke')
    if ($LASTEXITCODE -ne 0) { throw 'Native wind/velocity consistency failed.' }
    $profile = Join-Path $output 'synthetic-correlation.json'
    & $PythonExe -m redpoint correlation-init $profile
    if ($LASTEXITCODE -ne 0) { throw 'Correlation profile creation failed.' }
    & $PythonExe -m redpoint correlate (Join-Path $output 'smoke') (Join-Path $output 'smoke\truth.csv') `
        --profile $profile --output (Join-Path $output 'synthetic-comparison')
    if ($LASTEXITCODE -ne 0) { throw 'Synthetic comparison plumbing failed.' }
    $summary.status = 'passed'
    Write-Host ('AUTOMATED FIDELITY CHECKS PASSED. Results: ' + $output)
    Write-Host 'Review physics\physics-cases.png. These checks do not establish real-aircraft accuracy.'
} catch {
    $summary.error = $_.Exception.Message
    throw
} finally {
    $summary | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $output 'validation-summary.json') -Encoding UTF8
    if ($transcript) { Stop-Transcript | Out-Null }
    $env:PYTHONPATH = $previousPath
    Pop-Location
}
if ($Open) {
    try {
        $env:PYTHONPATH = Join-Path $root 'src'
        & $PythonExe -m redpoint desktop --scenario (Join-Path $output 'weather-scenario.json')
        if ($LASTEXITCODE -ne 0) { throw 'REDPOINT exited with an error.' }
    } finally { $env:PYTHONPATH = $previousPath }
}
