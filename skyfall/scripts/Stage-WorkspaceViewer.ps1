# An opt-in local staging comparison. Leave the editor profile unchanged.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Engine,
    [Parameter(Mandatory=$true)][string]$Project
)
$ErrorActionPreference = 'Stop'
$Root = Split-Path $PSScriptRoot -Parent
$EngineRoot = (Resolve-Path -LiteralPath $Engine).Path
$Descriptor = (Resolve-Path -LiteralPath $Project).Path
$Runtime = (Resolve-Path -LiteralPath (Join-Path $Root '.runtime')).Path
if (!(Split-Path $Descriptor -Leaf).Equals('UEReferenceApp.uproject') -or
    !$Descriptor.StartsWith(($Runtime+'\'),[StringComparison]::OrdinalIgnoreCase)) {
    throw 'Select the prepared local workspace project under .runtime.'
}
$Manifest = Join-Path (Split-Path $Descriptor -Parent) 'redpoint-viewer.json'
$Capabilities = Get-Content -LiteralPath $Manifest -Raw | ConvertFrom-Json
if ($Capabilities.workspace_tiles -ne 1 -or $Capabilities.workspace_pause -ne 1) {
    throw 'Rebuild the editor overlay before staging the comparison.'
}
$Output = Join-Path $Runtime ('cooked-' + [guid]::NewGuid().ToString('N').Substring(0,8))
$Run = Join-Path $EngineRoot 'Engine\Build\BatchFiles\RunUAT.bat'
if (!(Test-Path -LiteralPath $Run -PathType Leaf)) { throw 'Missing AutomationTool.' }
New-Item -ItemType Directory -Path $Output | Out-Null
& $Run BuildCookRun "-project=$Descriptor" -noP4 -installed -unattended -utf8output -platform=Win64 -clientconfig=Development -NoCompileEditor -build -cook -map=/Game/Levels/StartupLevel -stage -pak -archive "-archivedirectory=$Output" "-ubtargs=-MaxParallelActions=2 -NoUBA -NoUBALocal -UBARootDir=`"$Runtime\CookUBA`""
if ($LASTEXITCODE -ne 0) { throw "Cook or stage failed. Check the local AutomationTool log and $Output." }
$Binary = Join-Path $Output 'Windows\UEReferenceApp\Binaries\Win64\UEReferenceApp.exe'
if (!(Test-Path -LiteralPath $Binary -PathType Leaf)) { throw 'Direct staged executable missing.' }
$Capabilities | Add-Member -NotePropertyName cooked_workspace -NotePropertyValue 1
$Sibling = Join-Path (Split-Path $Binary -Parent) 'redpoint-viewer.json'
[IO.File]::WriteAllText($Sibling, ($Capabilities | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
[pscustomobject]@{
    Executable = $Binary
    StagedBytes = (Get-ChildItem -LiteralPath $Output -Recurse -File | Measure-Object -Property Length -Sum).Sum
}
