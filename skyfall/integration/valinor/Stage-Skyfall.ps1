[CmdletBinding()]
param(
    [Parameter(Mandatory, ParameterSetName='Source')][string]$ValinorRoot,
    [Parameter(Mandatory, ParameterSetName='Installed')][string]$ProjectsAssembly,
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$Output,
    [string]$Dotnet = "dotnet",
    [switch]$BundledRuntime
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$repo = (Resolve-Path -LiteralPath "$PSScriptRoot\..\..\..").Path
if ($PSCmdlet.ParameterSetName -eq 'Installed') {
    $library = Get-Item -LiteralPath $ProjectsAssembly
    if ($library.PSIsContainer -or $library.Name -ne 'Valinor.Projects.dll' -or $library.FullName.StartsWith('\\')) {
        throw 'Select Valinor.Projects.dll from a trusted local installation.'
    }
    $hostSource = $library.DirectoryName
    $reference = "-p:ProjectsPath=$($library.FullName)"
} else {
    $hostSource = (Resolve-Path -LiteralPath $ValinorRoot).Path
    $reference = "-p:ValinorRoot=$hostSource"
}
$interpreter = (Resolve-Path -LiteralPath $Python).Path
$folder = [IO.Path]::GetFullPath($Output)
if ($interpreter.StartsWith('\\') -or [IO.Path]::GetFileName($interpreter) -ne 'python.exe') {
    throw 'Use a trusted local python.exe with the SKYFALL flight dependencies.'
}
if ($folder.StartsWith('\\') -or (Test-Path -LiteralPath $folder)) { throw 'Choose a fresh local folder.' }
foreach ($root in $repo,$hostSource) {
    if ($folder.StartsWith("$root\", [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Stage outside both checkouts to keep the local interpreter binding private.'
    }
}
$files = git -C $repo -c core.quotepath=false ls-files -- skyfall/src skyfall/LICENSE skyfall/THIRD_PARTY_NOTICES.md skyfall/integration/valinor/linked.py skyfall/integration/valinor/view
if ($LASTEXITCODE -or !$files) { throw 'Cannot enumerate tracked SKYFALL files.' }
$options = @()
if ($BundledRuntime) {
    $options = @('-p:AppHostDotNetSearch=AppRelative', '-p:AppHostRelativeDotNet=runtime')
}
& $Dotnet publish "$PSScriptRoot\SkyfallBridge.csproj" -c Release -m:1 --no-self-contained -o $folder `
    $reference '-p:UseSharedCompilation=false' @options
if ($LASTEXITCODE) { throw 'Cannot publish SkyfallBridge. Build the VALINOR project library first.' }
foreach ($file in $files) {
    $item = Get-Item -LiteralPath (Join-Path $repo $file) -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Linked package input $file" }
    $target = Join-Path $folder ($file -replace '^skyfall/integration/valinor/','')
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($target))
    [IO.File]::Copy($item.FullName, $target)
}
# Use the same tracked image for the local web view and the flight windows.
[IO.File]::Copy("$folder\skyfall\src\skyfall\resources\branding\skyfall.png", "$folder\view\skyfall.png")
$binding = @{Path=$interpreter; Sha256=(Get-FileHash -LiteralPath $interpreter -Algorithm SHA256).Hash.ToLowerInvariant()}
[IO.File]::WriteAllText("$folder\python.json", ($binding | ConvertTo-Json -Compress))
& $Dotnet "$folder\SkyfallBridge.dll" --probe
if ($LASTEXITCODE) { throw 'SKYFALL probe failed. Verify dependencies and local Python binding.' }
