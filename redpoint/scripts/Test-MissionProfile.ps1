# Local acceptance for the HELIX-to-REDPOINT mission profile transfer.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{40}$')][string]$ExpectedHead,
    [string]$PythonExe,
    [string]$Workspace,
    [switch]$Full,
    [switch]$Open
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$repo = Split-Path $root -Parent
if (-not $PythonExe) { $PythonExe = Join-Path $root '.venv\Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) { throw 'Supply -PythonExe with the REDPOINT virtual environment Python.' }
$PythonExe = (Resolve-Path -LiteralPath $PythonExe).Path
$head = git -C $repo rev-parse HEAD
if ($LASTEXITCODE -ne 0 -or $head -ne $ExpectedHead) { throw 'Checkout differs from the reviewed commit.' }
$dirty = git -C $repo status --porcelain -- redpoint software/prism
if ($LASTEXITCODE -ne 0 -or $dirty) { throw 'Use a clean checkout for retained acceptance results.' }
$output = Join-Path $root ('.runs\verify-mission-profile-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8))
New-Item -ItemType Directory -Path $output | Out-Null
$previousPythonPath = $env:PYTHONPATH
$previousRuns = $env:REDPOINT_RUNS
$summary = [ordered]@{ expected_head=$ExpectedHead; head=$head; status='failed'; full=$Full.IsPresent; native_flight='not-run'; output=$output }
$transcript = $false
Push-Location $root
try {
    Start-Transcript -Path (Join-Path $output 'transcript.txt') | Out-Null
    $transcript = $true
    $env:PYTHONPATH = (Join-Path $root 'src') + [IO.Path]::PathSeparator + (Join-Path $repo 'software\prism\src')
    $env:REDPOINT_RUNS = $output
    $preflight = Join-Path $output 'desktop-preflight.py'
    @'
import tkinter as tk
import redpoint
root = tk.Tk()
root.update()
root.destroy()
print('Tk desktop available; REDPOINT:', redpoint.__file__)
'@ | Set-Content -LiteralPath $preflight -Encoding UTF8
    & $PythonExe $preflight
    if ($LASTEXITCODE -ne 0) { throw 'The desktop preflight failed. UI acceptance must not be skipped.' }
    $selection = @('tests/engineering/test_mission_profile.py', 'tests/test_mission_profile_ui.py', 'tests/test_prism_handoff.py', 'tests/test_unified_desktop.py')
    if ($Full) { $selection = @() }
    & $PythonExe -m pytest -q -rs --capture=sys @selection ('--junitxml=' + (Join-Path $output 'redpoint.xml'))
    if ($LASTEXITCODE -ne 0) { throw 'REDPOINT mission-profile checks failed.' }
    Set-Location (Join-Path $repo 'software\prism')
    # Separate Tk lifetimes from the existing threaded CAD-preview stress check.
    & $PythonExe -m pytest -q -rs --capture=sys tests/test_mission_profile_retirement.py tests/test_configuration_editor.py `
        -k 'not test_desktop_configuration_editor' ('--junitxml=' + (Join-Path $output 'helix.xml'))
    if ($LASTEXITCODE -ne 0) { throw 'HELIX ownership or configuration checks failed.' }
    & $PythonExe -m pytest -q -rs --capture=sys tests/test_configuration_editor.py::test_desktop_configuration_editor `
        ('--junitxml=' + (Join-Path $output 'helix-preview.xml'))
    if ($LASTEXITCODE -ne 0) { throw 'HELIX preview compatibility check failed.' }
    & $PythonExe -m pytest -q -rs --capture=sys `
        tests/test_horizontal_te_constraint.py::test_retired_minimum_lift_area_preserves_horizontal_te_lock `
        tests/test_workflow_planform_edit.py::test_retired_minimum_lift_area_preserves_unapplied_geometry `
        tests/test_workflow_planform_edit.py::test_explicit_area_conflict_preserves_target_and_current_draft_for_review `
        tests/test_integrated_workflow_ui.py::test_wing_choice_with_remaining_conflicts_stays_in_draft `
        ('--junitxml=' + (Join-Path $output 'helix-wing.xml'))
    if ($LASTEXITCODE -ne 0) { throw 'HELIX retained launch-speed compatibility checks failed.' }
    foreach ($name in @('redpoint', 'helix', 'helix-preview', 'helix-wing')) {
        [xml]$report = Get-Content -LiteralPath (Join-Path $output ($name + '.xml')) -Raw
        $skipped = @($report.SelectNodes('//testcase/skipped')).Count
        $summary[$name] = [ordered]@{ tests=@($report.SelectNodes('//testcase')).Count; skipped=$skipped }
        if ($skipped -gt 0 -and (-not $Full -or $name -ne 'redpoint')) { throw 'Focused acceptance skipped checks; inspect the XML before claiming completion.' }
    }
    $summary.status = 'passed'
    Write-Host ('Checks passed. Retained results: ' + $output)
} catch {
    $summary.error = $_.Exception.Message
    throw
} finally {
    $summary | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $output 'validation-summary.json') -Encoding UTF8
    if ($transcript) { Stop-Transcript | Out-Null }
    $env:PYTHONPATH = $previousPythonPath
    $env:REDPOINT_RUNS = $previousRuns
    Pop-Location
}
if ($Open) {
    $previousPythonPath = $env:PYTHONPATH
    try {
        $env:PYTHONPATH = Join-Path $root 'src'
        $arguments = @('-m', 'redpoint', 'engineering')
        if ($Workspace) { $arguments += @('--workspace', $Workspace) }
        & $PythonExe @arguments
        if ($LASTEXITCODE -ne 0) { throw 'REDPOINT exited with an error.' }
    } finally { $env:PYTHONPATH = $previousPythonPath }
}
