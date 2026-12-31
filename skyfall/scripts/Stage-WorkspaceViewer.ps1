# An opt-in local staging comparison. Leave the editor profile unchanged.
[CmdletBinding(DefaultParameterSetName='Game')]
param(
    [Parameter(Mandatory=$true)][string]$Engine,
    [Parameter(Mandatory=$true)][string]$Project,
    [string]$Python,
    [Parameter(ParameterSetName='Game')][string]$AutomationTool,
    [Parameter(ParameterSetName='Map')][switch]$CookOnly,
    [Parameter(ParameterSetName='Game')][switch]$PrebuiltGame
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path $PSScriptRoot -Parent
if (!$Python) { $Python = Join-Path $Root '.venv\Scripts\python.exe' }
$EngineRoot = (Resolve-Path -LiteralPath $Engine).Path
$Descriptor = (Resolve-Path -LiteralPath $Project).Path
$Runtime = (Resolve-Path -LiteralPath (Join-Path $Root '.runtime')).Path
if (!(Split-Path $Descriptor -Leaf).Equals('UEReferenceApp.uproject') -or
    !$Descriptor.StartsWith(($Runtime+'\'),[StringComparison]::OrdinalIgnoreCase)) {
    throw 'Select the prepared local workspace project under .runtime.'
}
$Manifest = Join-Path (Split-Path $Descriptor -Parent) 'redpoint-viewer.json'
$Capabilities = Get-Content -LiteralPath $Manifest -Raw | ConvertFrom-Json
if ($Capabilities.workspace_tile_budget -ne 1 -or $Capabilities.workspace_reply_retry -ne 1) {
    throw 'Rebuild the editor overlay before staging the comparison.'
}
$Output = Join-Path $Runtime ('cooked-' + [guid]::NewGuid().ToString('N').Substring(0,8))
$Run = if ($AutomationTool) { (Resolve-Path -LiteralPath $AutomationTool).Path } else {
    Join-Path $EngineRoot 'Engine\Build\BatchFiles\RunUAT.bat'
}
if (!(Test-Path -LiteralPath $Run -PathType Leaf)) { throw 'Missing AutomationTool.' }
New-Item -ItemType Directory -Path $Output | Out-Null
$ProjectRoot = Split-Path $Descriptor -Parent
$Launcher = Join-Path $ProjectRoot 'SkyfallFW05.stl'
if (!(Test-Path -LiteralPath $Launcher -PathType Leaf)) { throw 'Stage the local HARDHOME launcher before cooking.' }
# Runtime LoadObject calls do not create asset references in StartupLevel.
$PackageTool = Join-Path $Root 'src\skyfall\viewer_package.py'
$Assets = @(& $Python -I -B $PackageTool --engine-assets)
if ($LASTEXITCODE -ne 0 -or !$Assets.Count) { throw 'Cannot determine required game assets.' }
$Packages = '-Package=' + (($Assets | ForEach-Object {
    $_.Replace('Engine/Content/', '/Engine/').Replace('.uasset', '')
}) -join '+')
if ($CookOnly) {
    # A cook checks the map without requiring a compiled Development game.
    # Isolate output so yesterday's map cannot satisfy this check.
    $Editor = Join-Path $EngineRoot 'Engine\Binaries\Win64\UnrealEditor-Cmd.exe'
    $Cooked = Join-Path $Output 'Cooked'
    & $Editor $Descriptor -run=Cook -TargetPlatform=Windows -Map=/Game/Levels/StartupLevel $Packages `
        "-OutputDir=$Cooked" -NoP4 -Unattended -NoSound -NullRHI -NoAnalytics -DisablePython `
        -NoDDCCleanup -NoZenAutoLaunch -SkipZenStore '-ddc=(InstalledEnginePak,Local)' `
        "-LocalDataCachePath=$Runtime\UnrealProbeDDC" "-abslog=$Output\cook.log"
    if ($LASTEXITCODE) { throw "Map cook failed. Check $Output\cook.log" }
    $Maps = @(Get-ChildItem -LiteralPath $Cooked -Recurse -File -Filter StartupLevel.umap |
        Where-Object { $_.FullName.EndsWith('\UEReferenceApp\Content\Levels\StartupLevel.umap', [StringComparison]::OrdinalIgnoreCase) -and $_.Length -gt 0 })
    if ($Maps.Count -ne 1) { throw "Expected exactly one fresh StartupLevel map in $Cooked." }
    $CookRoot = $Maps[0].Directory.Parent.Parent.Parent.FullName
    foreach ($Asset in $Assets) {
        if (!(Test-Path -LiteralPath (Join-Path $CookRoot $Asset) -PathType Leaf)) {
            throw "Missing runtime asset from the map cook. Check $Asset."
        }
    }
    [pscustomobject]@{Stage='MapOnly'; Map=$Maps[0].FullName; Executable=$null}
    return
}
$BuildAction = '-build'
if ($PrebuiltGame) {
    # Builds performed separately by UBT must match this Development project.
    $Binaries = Join-Path $ProjectRoot 'Binaries\Win64'
    $Receipt = Get-Content -LiteralPath (Join-Path $Binaries 'UEReferenceApp.target') -Raw | ConvertFrom-Json
    $Version = Get-Content -LiteralPath (Join-Path $EngineRoot 'Engine\Build\Build.version') -Raw | ConvertFrom-Json
    $Built = Get-Item -LiteralPath (Join-Path $Binaries 'UEReferenceApp.exe')
    if ($Receipt.TargetName -ne 'UEReferenceApp' -or $Receipt.Platform -ne 'Win64' -or
        $Receipt.TargetType -ne 'Game' -or $Receipt.Configuration -ne 'Development' -or
        $Receipt.Launch -ne '$(ProjectDir)/Binaries/Win64/UEReferenceApp.exe' -or
        $Receipt.Project -ne '../../UEReferenceApp.uproject' -or $Built.Length -eq 0) {
        throw 'Expected a Win64 Development executable and matching build receipt.'
    }
    foreach ($Field in 'MajorVersion', 'MinorVersion', 'PatchVersion', 'Changelist') {
        if ($null -eq $Version.$Field -or $Receipt.Version.$Field -ne $Version.$Field) {
            throw 'The game and selected Unreal installation have different build versions.'
        }
    }
    $Inputs = @(Get-Item -LiteralPath $Descriptor, $Manifest)
    $Inputs += Get-ChildItem -LiteralPath (Join-Path $ProjectRoot 'Source') -Recurse -File
    foreach ($Plugin in (Get-ChildItem -LiteralPath (Join-Path $ProjectRoot 'Plugins') -Directory)) {
        $Inputs += Get-ChildItem -LiteralPath $Plugin.FullName -File -Filter '*.uplugin'
        $Source = Join-Path $Plugin.FullName 'Source'
        if (Test-Path -LiteralPath $Source) {
            $Inputs += Get-ChildItem -LiteralPath $Source -Recurse -File
        }
    }
    if ($Inputs | Where-Object { $_.LastWriteTimeUtc -gt $Built.LastWriteTimeUtc }) {
        throw 'Rebuild the game after updating its source or overlay.'
    }
    $BuildAction = '-skipbuild'
}
$CookOptions = "-AdditionalCookerOptions=$Packages -NoDDCCleanup -NoAnalytics -DisablePython -NoZenAutoLaunch -SkipZenStore -ddc=(InstalledEnginePak,Local) -LocalDataCachePath=$Runtime\UnrealProbeDDC"
# Keep UAT's commandlet scratch and logs beside the generated project.
$LocalUat = Join-Path $Output 'Automation'
$Previous = @{}
try {
    foreach ($Name in 'uebp_EngineSavedFolder', 'uebp_LogFolder', 'uebp_FinalLogFolder') {
        $Previous[$Name] = [Environment]::GetEnvironmentVariable($Name)
        $Folder = if ($Name -eq 'uebp_EngineSavedFolder') { $LocalUat } else { Join-Path $LocalUat 'Logs' }
        [void][IO.Directory]::CreateDirectory($Folder)
        [Environment]::SetEnvironmentVariable($Name, $Folder)
    }
    & $Run BuildCookRun "-project=$Descriptor" -noP4 -installed -unattended -utf8output `
        -platform=Win64 -clientconfig=Development -NoCompileEditor $BuildAction -cook $CookOptions `
        -map=/Game/Levels/StartupLevel -SkipZenStore -stage -pak -archive "-archivedirectory=$Output" `
        "-ubtargs=-MaxParallelActions=2 -NoUBA -NoUBALocal -UBARootDir=`"$Runtime\CookUBA`""
    if ($LASTEXITCODE -ne 0) { throw "Cook or stage failed. Check $LocalUat\Logs." }
} finally {
    foreach ($Name in $Previous.Keys) {
        [Environment]::SetEnvironmentVariable($Name, $Previous[$Name])
    }
}
$Binary = Join-Path $Output 'Windows\UEReferenceApp\Binaries\Win64\UEReferenceApp.exe'
if (!(Test-Path -LiteralPath $Binary -PathType Leaf)) { throw 'Direct staged executable missing.' }
& $Python -I -B $PackageTool --project $ProjectRoot --binary $Binary
if ($LASTEXITCODE) { throw "Game archive verification failed in $Output." }
[pscustomobject]@{
    Executable = $Binary
    StagedBytes = (Get-ChildItem -LiteralPath (Join-Path $Output 'Windows') -Recurse -File | Measure-Object -Property Length -Sum).Sum
}
