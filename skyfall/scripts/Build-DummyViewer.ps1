param(
    [string]$Unreal,
    [string]$BindAddress = "127.0.0.1",
    [switch]$BuildOnly
)
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
if (-not $Unreal) {
    $engines = @(Get-ChildItem -Path "$env:ProgramFiles\Epic Games","$env:USERPROFILE\Epic Games" -Directory -Filter "UE_*" -ErrorAction SilentlyContinue |
        Where-Object { Test-Path (Join-Path $_.FullName "Engine\Build\BatchFiles\Build.bat") } |
        Sort-Object FullName -Unique)
    if ($engines.Count -ne 1) { throw "Supply -Unreal with your UE installation directory. Found: $($engines.FullName -join ', ')" }
    $Unreal = $engines[0].FullName
}
$build = Join-Path $Unreal "Engine\Build\BatchFiles\Build.bat"
$editor = Join-Path $Unreal "Engine\Binaries\Win64\UnrealEditor.exe"
if (-not (Test-Path $build) -or -not (Test-Path $editor)) { throw "Unreal build tools/editor not found in $Unreal" }
$address = $null
if (-not [System.Net.IPAddress]::TryParse($BindAddress, [ref]$address) -or $address.AddressFamily -ne 'InterNetwork') { throw "BindAddress must be IPv4" }
$tag = (Get-Date -Format "yyyyMMdd-HHmmss") + "-" + [guid]::NewGuid().ToString('N').Substring(0,8)
$workspace = Join-Path $root ".runtime\unreal-dummy-$tag"
New-Item -ItemType Directory -Path $workspace | Out-Null
Copy-Item (Join-Path $root "unreal\SkyfallDummy\*") $workspace -Recurse
$project = Join-Path $workspace "SkyfallDummy.uproject"
& $build SkyfallDummyEditor Win64 Development "-Project=$project" -WaitMutex -NoHotReloadFromIDE
if ($LASTEXITCODE) { throw "Unreal build failed. Send the build output." }
Write-Host "Project: $project"
if (-not $BuildOnly) {
    & $editor $project "/Engine/Maps/Entry" -game -windowed -ResX=1280 -ResY=800 "-SkyfallBind=$BindAddress" -log
    if ($LASTEXITCODE) { throw "Unreal viewer exited with an error." }
}
