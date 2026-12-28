param([string]$Distro = "Ubuntu-24.04", [string]$ViewerHost, [double]$Speedup = 1)
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
# --exec bypasses the Linux shell, which otherwise consumes Windows backslashes.
# Keep paths as individual arguments and check exit/output before calling Trim().
$pathOutput = @(& wsl.exe -d $Distro --exec wslpath -a $root)
if ($LASTEXITCODE -ne 0) {
    throw "WSL could not translate '$root' in '$Distro'. Run wsl --list --verbose."
}
if ($pathOutput.Count -ne 1 -or [string]::IsNullOrWhiteSpace([string]$pathOutput[0])) {
    throw "WSL returned no usable Linux path for '$root' in '$Distro'."
}
$linuxRoot = ([string]$pathOutput[0]).Trim()
if (-not $linuxRoot.StartsWith('/')) {
    throw "WSL returned an invalid Linux path: '$linuxRoot'."
}
if (-not $ViewerHost) {
    # WSL NAT default gateway is the Windows host. For mirrored networking pass 127.0.0.1.
    $route = & wsl.exe -d $Distro --exec ip -4 route show default
    if ($LASTEXITCODE -or "$route" -notmatch 'default via ([0-9.]+)') { throw "Supply -ViewerHost with the Windows host IPv4 address." }
    $ViewerHost = $Matches[1]
}
Write-Host "Sending poses to Windows $ViewerHost port 9003. Viewer must bind 0.0.0.0 for WSL NAT."
& wsl.exe -d $Distro --exec bash "$linuxRoot/scripts/Run-DummyFlight.sh" $ViewerHost $Speedup
if ($LASTEXITCODE) { throw "Dummy-flight verification failed. Send the output and run logs." }
