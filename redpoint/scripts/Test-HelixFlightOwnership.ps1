[CmdletBinding()]
param([switch]$Launch)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$out = Join-Path $env:LOCALAPPDATA ('HELIX\flight-handoff\' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8))
function Invoke-Checked([string]$Program, [string[]]$Argv) {
    & $Program @Argv
    if ($LASTEXITCODE -ne 0) { throw "$Program exited with code $LASTEXITCODE. Retained evidence: $out" }
}
function Assert-Tests([string]$Report, [int]$Expected) {
    [xml]$tests = Get-Content -LiteralPath $Report -Raw
    if ($tests.SelectNodes('//testcase').Count -ne $Expected -or $tests.SelectNodes('//skipped | //failure | //error').Count) {
        throw "Expected $Expected passing checks without skips. See $Report"
    }
}
Push-Location $root
$previousPath = $env:PYTHONPATH
try {
    $head = (Invoke-Checked git @('rev-parse', 'HEAD')).Trim()
    $venv = Join-Path $env:LOCALAPPDATA ('HELIX\flight-review-envs\' + $head.Substring(0,12))
    $python = Join-Path $venv 'Scripts\python.exe'
    New-Item -ItemType Directory -Path $out | Out-Null
    Start-Transcript -Path (Join-Path $out 'validation.log') | Out-Null
    Write-Host "Retained mission/flight handoff evidence: $out"
    if (!(Test-Path -LiteralPath $python)) { Invoke-Checked py @('-3.12', '-m', 'venv', $venv) }
    Invoke-Checked $python @('-m', 'pip', 'install', '-e', '.\software\prism[test]', '-e', '.\redpoint[flight,test]')
    $env:PYTHONPATH = (Join-Path $root 'software\prism\src') + [IO.Path]::PathSeparator + (Join-Path $root 'redpoint\src')
    $head | Set-Content -LiteralPath (Join-Path $out 'revision.txt')
    Invoke-Checked $python @('-m', 'pip', 'freeze') | Set-Content -LiteralPath (Join-Path $out 'environment.txt')
    Invoke-Checked $python @((Join-Path $root 'software\prism\tools\check_tk.py'), (Join-Path $out 'tk-preflight.json'))
    $checks = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'flight-ownership-checks.json') -Raw | ConvertFrom-Json
    $xml = Join-Path $out 'boundary.xml'
    Invoke-Checked $python (@('-m', 'pytest', '-q', '-rs', '--capture=sys', "--junitxml=$xml", ('--basetemp=' + (Join-Path $out 'boundary'))) + @($checks.native))
    Assert-Tests $xml $checks.native_count
    $index = 0
    foreach ($test in $checks.desktop) {
        $index++
        $xml = Join-Path $out "desktop-$index.xml"
        # Fresh interpreter per desktop test avoids shared Tcl lifecycle state.
        Invoke-Checked $python @('-m', 'pytest', '-q', '-rs', '--capture=sys', "--junitxml=$xml", ('--basetemp=' + (Join-Path $out "desktop-$index")), $test)
        Assert-Tests $xml 1
    }
    $received = @(Get-ChildItem -LiteralPath (Join-Path $out 'boundary') -Filter receipt.json -Recurse |
        Where-Object { $_.Directory.Name -eq 'received' -and (Test-Path -LiteralPath (Join-Path $_.Directory.FullName 'source.prismbundle')) })
    if ($received.Count -ne 1) { throw 'Expected one retained modern-CAD handoff workspace.' }
    $received[0].Directory.FullName | Set-Content -LiteralPath (Join-Path $out 'sample-workspace.txt')
    Write-Host "Mission/flight ownership checks passed. Keep the complete evidence folder: $out"
    if ($Launch) { Invoke-Checked $python @('-m', 'redpoint', 'engineering', '--workspace', $received[0].Directory.FullName) }
} finally {
    $env:PYTHONPATH = $previousPath
    Stop-Transcript -ErrorAction SilentlyContinue | Out-Null
    Pop-Location
}
