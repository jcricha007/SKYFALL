param(
    [string]$PythonExe = 'python',
    [Parameter(Mandatory=$true)][string]$Output,
    [string[]]$Run = @(),
    [switch]$RegressionOnly
)
$ErrorActionPreference = 'Stop'
if ($RegressionOnly -and $Run.Count) { throw 'Choose regression only or supply saved runs.' }
if (-not $RegressionOnly -and -not $Run.Count) { throw 'Supply -Run for saved evidence or use -RegressionOnly.' }
$SourceRoot = Split-Path $PSScriptRoot -Parent
if (Test-Path -LiteralPath $Output) { throw 'Choose a fresh acceptance output directory.' }
New-Item -ItemType Directory -Path $Output | Out-Null
$Output = (Resolve-Path -LiteralPath $Output).Path
Push-Location $SourceRoot
$PreviousPythonPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = (Join-Path $SourceRoot 'src')
    if ($PreviousPythonPath) { $env:PYTHONPATH += [IO.Path]::PathSeparator + $PreviousPythonPath }
    & $PythonExe -m pytest --capture=sys -q -rs "--junitxml=$Output\regression.xml" *> "$Output\regression.txt"
    $RegressionExit = $LASTEXITCODE
    if ($RegressionOnly) {
        [ordered]@{ regression_exit=$RegressionExit; audit_exit=$null; physical_qualification='not_assessed' } |
            ConvertTo-Json | Set-Content -LiteralPath "$Output\summary.json"
        if ($RegressionExit -ne 0) { throw "Regression failed; retain $Output" }
        return
    }
    $AuditArgs = @('-m','redpoint.acceptance','--source',$SourceRoot,'--output',"$Output\audit.json")
    foreach ($SavedRun in $Run) { $AuditArgs += @('--run',$SavedRun) }
    & $PythonExe @AuditArgs *> "$Output\audit.txt"
    $AuditExit = $LASTEXITCODE
    [ordered]@{ regression_exit=$RegressionExit; audit_exit=$AuditExit; physical_qualification='not_assessed' } |
        ConvertTo-Json | Set-Content -LiteralPath "$Output\summary.json"
    if ($RegressionExit -ne 0 -or $AuditExit -ne 0) { throw "Acceptance incomplete; retain $Output" }
} finally { $env:PYTHONPATH = $PreviousPythonPath; Pop-Location }
