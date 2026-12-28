# Read-only import of a prepared JSBSim reference viewer into REDPOINT's own workspace.
param(
    [Parameter(Mandatory=$true)][string]$JSBSim,
    [string]$Unreal = 'C:\Program Files\Epic Games\UE_5.8',
    [string]$Destination = (Join-Path (Split-Path -Parent $PSScriptRoot) '.runtime\unreal'),
    [switch]$SkipBuild
)
$ErrorActionPreference = 'Stop'
$source = Join-Path $JSBSim 'UnrealEngine'
$root = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$target = [IO.Path]::GetFullPath($Destination)
if (!$target.StartsWith($root + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Destination must be inside redpoint.'
}
if (Test-Path $target) { throw 'Destination already exists; use a new REDPOINT workspace.' }
if (!(Test-Path (Join-Path $source 'UEReferenceApp.uproject'))) { throw 'Missing JSBSim Unreal reference app.' }
# The reference app must already contain the built JSBSim plugin and DLL; this script never builds into its source.
New-Item -ItemType Directory -Path $target -Force | Out-Null
Copy-Item (Join-Path $source '*') $target -Recurse
$overlay = Join-Path $root 'src\redpoint\_vendor\oxcart\unreal\Source'
$module = Join-Path $target 'Source\UEReferenceApp'
Copy-Item (Join-Path $overlay '*') $module
$buildFile = Join-Path $module 'UEReferenceApp.Build.cs'
$content = Get-Content $buildFile -Raw
if ($content -notmatch 'ProceduralMeshComponent') {
    $content = $content -replace '"Core", "CoreUObject", "Engine", "InputCore"', '"Core", "CoreUObject", "Engine", "InputCore", "ProceduralMeshComponent", "Sockets", "Networking"'
    if ($content -notmatch 'ProceduralMeshComponent') { throw 'Reference Build.cs changed; inspect the copied module.' }
    Set-Content $buildFile $content -NoNewline
}
$project = Join-Path $target 'UEReferenceApp.uproject'
$config = Get-Content $project -Raw | ConvertFrom-Json
if (!($config.Plugins | Where-Object { $_.Name -eq 'ProceduralMeshComponent' })) {
    $config.Plugins += [pscustomobject]@{ Name='ProceduralMeshComponent'; Enabled=$true }
    $config | ConvertTo-Json -Depth 10 | Set-Content $project
}
if (!$SkipBuild) {
    & (Join-Path $Unreal 'Engine\Build\BatchFiles\Build.bat') UEReferenceAppEditor Win64 Development "-Project=$project" -WaitMutex -NoHotReloadFromIDE
    if ($LASTEXITCODE -ne 0) { throw 'Unreal viewer build failed; inspect the copied project.' }
}
Write-Host "REDPOINT viewer prepared: $project"
