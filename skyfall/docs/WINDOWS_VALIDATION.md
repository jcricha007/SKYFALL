# SKYFALL on Windows

## Local results on 28 December 2026

The clean source baseline was `3a8d541`. The verification below includes the
SKYFALL changes developed against it. All tests ran locally on Windows x64.

| Check | Observation |
| --- | --- |
| Installed wheel | Python 3.12 loaded SKYFALL 0.1.0 and JSBSim 1.3.3. Dependency and distribution checks passed. |
| Live Unreal 5.9 | 251 of 251 poses agreed over 5.004 simulated seconds. The offscreen editor loaded 214,436 EDF triangles. In the final 128 by 128 depth capture 645 pixels returned to background after removing the aircraft. |
| VALINOR | The staged bridge used the installed project library. It saved a new document, reopened it and preserved the project digest across 120 polls and eight freeze/resume cycles. Median idle poll time was about 40 ms before avoiding redundant model generation and 18–19 ms afterward. These are local observations for the default aircraft. |
| Live ArduPlane | Incomplete. The loader lacked `cyggcc_s-seh-1.dll` and `cygstdc++-6.dll`. Cygwin initialization was also denied in a separate process check. No real heartbeat or mission was observed. |
| Native viewer and launcher | The reference viewer project was unavailable and the C++ build stopped at the missing .NET Framework SDK. The installed VALINOR catalog lacked a SKYFALL entry. The signed tile and production flight remain unverified. |

## Reproduce the checks

Run each simulation separately. Use PowerShell in the standalone `skyfall`
directory with the flight dependencies installed. The Unreal check uses the
installed package in isolated mode. Install the revision you want to test.

```powershell
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $py -m pip install ".[flight,test]"
$run = Join-Path $PWD (".runs\checks-" + [guid]::NewGuid().ToString("N"))
& $py -I -m skyfall smoke --output "$run\engine"
```

## Check the Unreal stream

Set `$ue` to the local engine installation. Close other flight sessions using
UDP 9003. The first command checks actor transforms in a headless Unreal Editor.
The second uses a separate offscreen Direct3D 11 editor and the baseline EDF
mesh. It may take several minutes to compile shaders.

```powershell
$ue = Join-Path $HOME 'Epic Games\UE_5.9'
& $py -I scripts\check_unreal_stream.py --unreal $ue --output "$run\actor"
$stl = (Resolve-Path .\.runtime\native-windows\assets\edf_demo_assembly.stl).Path
& $py -I scripts\check_unreal_stream.py --unreal $ue --edf-stl $stl --output "$run\edf"
```

Each invocation creates a disposable Unreal project and runs a five-second
JSBSim flight. The verifier compares every actor readback against the saved
pose sequence. It checks timestamps, HOLD/RAMP/FLIGHT order, coordinates
within 0.01 cm and wrapped angles within 0.01 degree. The EDF path requires
Geometry Scripting, checks the triangle count and compares the last frame's
depth with and without the aircraft. Its millimetre scale and origin apply
only to the baseline EDF. A successful run writes `verified.json`. Keep the
project, mesh copy and logs local.

This exercises the pose protocol and the editor. The C++ flight viewer,
camera controls, weather, scenery, Mission Planner and ArduPlane need separate
tests. For those follow [Native Windows](NATIVE_WINDOWS.md). The reference
project must include its JSBSim plugin and startup level. UnrealBuildTool
also requires its Windows build prerequisites, including the .NET Framework
SDK for SwarmInterface.

## Check ArduPlane independently

Use a complete local Windows x64 SITL installation if available. To prepare a
new one, the following optional command downloads the executable and matching
support files from the [ArduPilot stable Windows directory](https://firmware.ardupilot.org/Tools/MissionPlanner/sitl/Stable/).
For an offline copy of those files replace `--download` with `--source $localFolder`.
Use a new destination. Existing installations are preserved.

```powershell
$dest = Join-Path $PWD (".runtime\sitl-" + [guid]::NewGuid().ToString("N"))
& $py -I scripts\stage_arduplane.py --download --output $dest
if ($LASTEXITCODE) { throw "SITL staging failed" }
$env:SKYFALL_SITL = Join-Path $dest 'ArduPlane.exe'
```

Staging records local SHA-256 digests in `receipt.json` and checks the
Windows headers, ArduPlane identity and known adjacent dependencies. It
does not execute the files or authenticate their publisher. Review the source
and recorded hashes before proceeding. Keep DLLs from the same distribution
together. A blocked Cygwin startup requires a Windows session that supports
Cygwin.

```powershell
.\scripts\Start-NativeFlight.ps1 -Connect
```

Look for a fixed-wing heartbeat and decoded JSBSim telemetry. Confirm that
Mission Planner displays live telemetry if enabled. Stop the session before
launching the full stack. See [SITL connection](SITL_CONNECTION.md) and
[Native Windows](NATIVE_WINDOWS.md) for separate connection and mission checks.
A successful connection alone does not demonstrate a completed mission or
validate the aircraft model.

### Record a bounded, disarmed connection check

To check an explicitly trusted local simulation binary, set
`SKYFALL_SITL` to its absolute path. Stop any other flight or viewer
first. From the same PowerShell and installed build run

```powershell
$check = Join-Path $PWD (".runs\sitl-" + [guid]::NewGuid().ToString("N"))
& $py -I -m skyfall.sitl_check --sitl $env:SKYFALL_SITL --output $check
Get-Content -Raw (Join-Path $check "sitl-check.json")
```

The check launches the selected simulator and JSBSim. It sends no mission,
mode change, arm request or control override. It requires at least three
disarmed fixed-wing ArduPilot heartbeats with advancing JSBSim samples,
checks the event journal and recording, then reports the result. A nonzero
exit indicates failure. Startup errors such as missing adjacent libraries
are recorded even if no flight session could be created. A passing result
covers the controller connection only. Mission Planner and Unreal stay
closed during this check.

## Check VALINOR

Use [the bridge instructions](../integration/valinor/README.md) with the
installed host project library. Set `SKYFALL_RUNTIME_ROOT` to the directory
containing `.runtime` before starting the host. Test new and existing
documents, save acknowledgement, freeze, resume and exit. Check that a running
flight keeps responding to polls and an unchanged flight leaves the stored
aircraft untouched. Catalog registration and signed installation belong to
the host release.

To include a saved VALINOR project in the live Unreal check, point
`SKYFALL_VALINOR_BRIDGE` at the staged `SkyfallBridge.exe`. Run this with
the same `$py`, `$ue`, `$stl` and `$run` as above.

```powershell
& $py -I scripts\check_unreal_stream.py --valinor --unreal $ue --edf-stl $stl --output "$run\hosted"
```

The bridge writes a new scratch project through the VALINOR project library.
The check reopens its aircraft in SKYFALL's hosted Tk editor and runs Engine
smoke while polling the editor. It requires the saved document ID, revision,
input digest and project snapshot to remain intact. The Unreal probe compares
the actual recording from this run. The editor is driven in process, so this
does not check launcher registration or a signed installation.
