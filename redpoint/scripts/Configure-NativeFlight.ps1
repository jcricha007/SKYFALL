# Reuse the native Windows stack; all generated files belong to REDPOINT.
param(
    [switch]$Check,
    [switch]$ReuseConfigured,
    [string]$Sitl,
    [string]$UProject,
    [string]$Unreal,
    [string]$MissionPlanner,
    [string]$Stl,
    [string]$CesiumPlugin
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Create redpoint/.venv and install .[flight,test] first; see docs/NATIVE_WINDOWS.md.' }
# Use this checkout's adapter during setup, even before reinstalling its package.
$previousPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = (Join-Path $root 'src') + [IO.Path]::PathSeparator + $previousPythonPath
try {
    $arguments = @('--root', $root)
    $options = @{ 'sitl'=$Sitl; 'uproject'=$UProject; 'unreal'=$Unreal; 'mission-planner'=$MissionPlanner; 'stl'=$Stl }
    foreach ($name in $options.Keys) {
        if ($options[$name]) { $arguments += @("--$name", $options[$name]) }
    }
    if ($CesiumPlugin) { $arguments += @('--cesium-plugin', $CesiumPlugin) }
    if ($ReuseConfigured) {
        if ($Check -or @($options.Values | Where-Object { $_ }).Count -gt 0) {
            throw '-ReuseConfigured cannot be combined with -Check or explicit runtime paths.'
        }
        $arguments += '--reuse-configured'
    }
    if ($Check) {
        & $python -m redpoint.native check @arguments
        if ($LASTEXITCODE -ne 0) { throw 'Native setup is incomplete. Send the JSON above; no runtimes were changed.' }
        return
    }
    $setupOutput = @(& $python -m redpoint.native prepare @arguments)
    if ($LASTEXITCODE -ne 0) { throw 'Native viewer preparation failed; the current configuration was not replaced.' }
    if ($setupOutput.Count -ne 1) { throw 'Expected one setup manifest path.' }
    $setupPath = $setupOutput[0].Trim()
    $setup = Get-Content -LiteralPath $setupPath -Raw | ConvertFrom-Json
    $build = $setup.build.executable
    $buildArguments = @($setup.build.arguments)
    if ($setup.build.toolchain) {
        Write-Host "Building Cesium viewer with $($setup.build.toolchain.compiler) MSVC $($setup.build.toolchain.version)."
    }
    & $build @buildArguments
    if ($LASTEXITCODE -ne 0) { throw "Native viewer build failed. Send the output. Copy retained at $($setup.project)." }
    & $python -m redpoint.native activate --root $root --setup $setupPath
    if ($LASTEXITCODE -ne 0) { throw 'Native configuration activation failed.' }
    Write-Host 'Configured. Start with: .\scripts\Start-NativeFlight.ps1'
}
finally { $env:PYTHONPATH = $previousPythonPath }
