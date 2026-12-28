# Run once from PowerShell with Python 3.12 and Git available.
[CmdletBinding()]
param([ValidateSet("Both","SUAVE","AeroSandbox")][string]$Backend = "Both")
$ErrorActionPreference = "Stop"
function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed (exit $LASTEXITCODE)." }
}
$workerRoot = Join-Path $env:LOCALAPPDATA "REDPOINT Engineering\wave-workers"
$selected = if ($Backend -eq "Both") { "SUAVE", "AeroSandbox" } else { $Backend }
foreach ($name in $selected) {
    $folder = Join-Path $workerRoot $name.ToLowerInvariant()
    $python = Join-Path $folder "Scripts\python.exe"
    if (!(Test-Path $python)) { Invoke-Checked py @("-3.12","-m","venv",$folder) }
    if ($name -eq "AeroSandbox") {
        Invoke-Checked $python @("-m","pip","install","aerosandbox==4.2.9")
        Invoke-Checked $python @("-I","-c","from aerosandbox.library.aerodynamics.transonic import approximate_CD_wave")
    } else {
        Invoke-Checked $python @("-m","pip","install","setuptools==80.9.0","wheel","numpy==1.26.4","scipy==1.13.1","scikit-learn","matplotlib","plotly")
        $source = Join-Path ([System.IO.Path]::GetTempPath()) ("redpoint-suave-" + [guid]::NewGuid())
        $revision = "f551a684812cce532752a211e8da2cc89960d401"
        try {
            Invoke-Checked git @("init","--quiet",$source)
            Invoke-Checked git @("-C",$source,"remote","add","origin","https://github.com/suavecode/SUAVE.git")
            Invoke-Checked git @("-C",$source,"sparse-checkout","set","trunk")
            Invoke-Checked git @("-C",$source,"fetch","--depth=1","--filter=blob:none","origin",$revision)
            Invoke-Checked git @("-C",$source,"checkout","--quiet","--detach","FETCH_HEAD")
            Invoke-Checked $python @("-m","pip","install","--no-deps","--no-build-isolation",(Join-Path $source "trunk"))
            Invoke-Checked $python @("-I","-c","from SUAVE.Methods.Aerodynamics.Supersonic_Zero.Drag import wave_drag_volume_raymer")
        } finally {
            if (Test-Path $source) { Remove-Item -LiteralPath $source -Recurse -Force }
        }
    }
    Write-Host "$name worker ready at $python"
}
