# An opt-in local staging comparison. Leave the editor profile unchanged.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Engine,
    [Parameter(Mandatory=$true)][string]$Project,
    [string]$Python,
    [switch]$CookOnly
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
$Run = Join-Path $EngineRoot 'Engine\Build\BatchFiles\RunUAT.bat'
if (!(Test-Path -LiteralPath $Run -PathType Leaf)) { throw 'Missing AutomationTool.' }
New-Item -ItemType Directory -Path $Output | Out-Null
$ProjectRoot = Split-Path $Descriptor -Parent
$Launcher = Join-Path $ProjectRoot 'SkyfallFW05.stl'
if (!(Test-Path -LiteralPath $Launcher -PathType Leaf)) { throw 'Stage the local HARDHOME launcher before cooking.' }
if ($CookOnly) {
    # A cook checks the map without requiring a compiled Development game.
    # Isolate output so yesterday's map cannot satisfy this check.
    $Editor = Join-Path $EngineRoot 'Engine\Binaries\Win64\UnrealEditor-Cmd.exe'
    $Cooked = Join-Path $Output 'Cooked'
    & $Editor $Descriptor -run=Cook -TargetPlatform=Windows -Map=/Game/Levels/StartupLevel `
        "-OutputDir=$Cooked" -NoP4 -Unattended -NoSound -NullRHI -NoAnalytics -DisablePython `
        -NoDDCCleanup -NoZenAutoLaunch -NoZenStore '-ddc=(InstalledEnginePak,Local)' `
        "-LocalDataCachePath=$Runtime\UnrealProbeDDC" "-abslog=$Output\cook.log"
    if ($LASTEXITCODE) { throw "Map cook failed. Check $Output\cook.log" }
    $Maps = @(Get-ChildItem -LiteralPath $Cooked -Recurse -File -Filter StartupLevel.umap |
        Where-Object { $_.FullName.EndsWith('\UEReferenceApp\Content\Levels\StartupLevel.umap', [StringComparison]::OrdinalIgnoreCase) -and $_.Length -gt 0 })
    if ($Maps.Count -ne 1) { throw "Expected exactly one fresh StartupLevel map in $Cooked." }
    [pscustomobject]@{Stage='MapOnly'; Map=$Maps[0].FullName; Executable=$null}
    return
}
& $Run BuildCookRun "-project=$Descriptor" -noP4 -installed -unattended -utf8output -platform=Win64 -clientconfig=Development -NoCompileEditor -build -cook -map=/Game/Levels/StartupLevel -stage -pak -archive "-archivedirectory=$Output" "-ubtargs=-MaxParallelActions=2 -NoUBA -NoUBALocal -UBARootDir=`"$Runtime\CookUBA`""
if ($LASTEXITCODE -ne 0) { throw "Cook or stage failed. Check the local AutomationTool log and $Output." }
$Binary = Join-Path $Output 'Windows\UEReferenceApp\Binaries\Win64\UEReferenceApp.exe'
if (!(Test-Path -LiteralPath $Binary -PathType Leaf)) { throw 'Direct staged executable missing.' }
& $Python -I -B (Join-Path $Root 'src\skyfall\viewer_package.py') --project $ProjectRoot --binary $Binary
if ($LASTEXITCODE) { throw "Game archive verification failed in $Output." }
[pscustomobject]@{
    Executable = $Binary
    StagedBytes = (Get-ChildItem -LiteralPath $Output -Recurse -File | Measure-Object -Property Length -Sum).Sum
}
