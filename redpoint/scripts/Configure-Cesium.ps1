# Installs the pinned binary plugin inside REDPOINT and rebuilds a fresh native viewer copy.
param(
    [ValidateSet('china-lake', 'dix-park')][string]$Site = 'china-lake',
    [string]$PluginDirectory,
    [switch]$Open
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Create redpoint/.venv and install .[flight,test] first.' }
$pointerPath = Join-Path $root '.runtime\native.json'
if (-not (Test-Path -LiteralPath $pointerPath)) { throw 'Configure the native viewer with Configure-NativeFlight.ps1 first.' }
$pointer = Get-Content -LiteralPath $pointerPath -Raw | ConvertFrom-Json
$setup = Get-Content -LiteralPath $pointer.setup -Raw | ConvertFrom-Json
$version = Get-Content -LiteralPath (Join-Path $setup.paths.unreal 'Engine\Build\Build.version') -Raw | ConvertFrom-Json
if ($version.MajorVersion -ne 5 -or $version.MinorVersion -ne 7) { throw 'This build requires Unreal 5.7.' }
$previousPythonPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = (Join-Path $root 'src') + [IO.Path]::PathSeparator + $previousPythonPath
    # Check before downloading/extracting the plugin or copying the viewer.
    $toolchainOutput = @(& $python -m redpoint.native_toolchain)
    if ($LASTEXITCODE -ne 0) { throw 'Cesium toolset check failed. Follow the installation instructions above, then rerun this command.' }
    $toolchain = ($toolchainOutput -join "`n") | ConvertFrom-Json
    Write-Host "Cesium toolset ready: MSVC $($toolchain.version) at $($toolchain.directory)"
    if (-not $PluginDirectory) {
        $installed = Join-Path $setup.paths.unreal 'Engine\Plugins\Marketplace\CesiumForUnreal'
        $descriptor = Join-Path $installed 'CesiumForUnreal.uplugin'
        if ((Test-Path -LiteralPath $descriptor) -and ((Get-Content -LiteralPath $descriptor -Raw | ConvertFrom-Json).VersionName -eq '2.31.0')) {
            $PluginDirectory = $installed
        } else {
            $cache = Join-Path $root '.runtime\cesium-2.31.0-57'
            $archive = Join-Path $root '.runtime\CesiumForUnreal-57-v2.31.0.zip'
            $expected = 'F6E6B57B78055919047A2F8D939FAADF1E1B3BE9226EA062106E06FD5A998205'
            if (-not (Test-Path -LiteralPath $cache)) {
                if (-not (Test-Path -LiteralPath $archive)) {
                    Write-Host 'Downloading Cesium 2.31.0 for UE 5.7 (about 1.4 GB).'
                    $part = "$archive.part"
                    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
                    $client = New-Object Net.WebClient
                    try { $client.DownloadFile('https://github.com/CesiumGS/cesium-unreal/releases/download/v2.31.0/CesiumForUnreal-57-v2.31.0.zip', $part) }
                    finally { $client.Dispose() }
                    if ((Get-FileHash -LiteralPath $part -Algorithm SHA256).Hash -ne $expected) { throw 'Cesium download hash mismatch. Download was not installed.' }
                    Move-Item -LiteralPath $part -Destination $archive
                }
                if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $expected) { throw 'Cached Cesium archive hash mismatch.' }
                $stage = "$cache-$([Guid]::NewGuid().ToString('N').Substring(0,8))"
                Expand-Archive -LiteralPath $archive -DestinationPath $stage
                Move-Item -LiteralPath $stage -Destination $cache
            }
            $plugins = @(Get-ChildItem -LiteralPath $cache -Filter 'CesiumForUnreal.uplugin' -Recurse -File)
            if ($plugins.Count -ne 1) { throw 'Expected exactly one Cesium plugin in the downloaded package.' }
            $PluginDirectory = $plugins[0].Directory.FullName
        }
    }
    & (Join-Path $PSScriptRoot 'Configure-NativeFlight.ps1') -ReuseConfigured -CesiumPlugin $PluginDirectory
    if ($LASTEXITCODE) { throw 'Cesium viewer configuration failed.' }
    $scenario = @(& $python -m redpoint.world configure --root $root --site $Site)
    if ($LASTEXITCODE) { throw 'Site configuration failed.' }
    Write-Host "Configured $Site. Set your Cesium token in Mission setup > Environment before Start flight."
    if ($Open) {
        & $python -m redpoint desktop --scenario $scenario[-1]
        if ($LASTEXITCODE) { throw 'REDPOINT exited with an error.' }
    }
} finally { $env:PYTHONPATH = $previousPythonPath }
