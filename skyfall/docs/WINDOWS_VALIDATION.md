# SKYFALL on Windows

## Workspace performance on 30 December 2026

The [candidate audit](PERFORMANCE_AUDIT.md) covers three desktop cycles
with one native viewer per cycle, both aircraft and recorded replay.
All twelve timing intervals met the existing budgets. One viewer
required a termination request. A separate run recorded a 400 ms
Vulcan tick. See the [current plan](ROADMAP.md) for the new checks.
The independent EDF and live autopilot checks below remain open.

## Desktop campaign on 29 December 2026

On `99059be`, the scheduled Stop and both automatic EDF missions passed.
Both flights completed the route and disarmed automatically. Their recorded
durations were 141.23 and 141.12 simulated seconds. The source and all
tracked runtime inputs stayed unchanged. The complete run remains **incomplete**.

| Session | p95 actor tick | Peak pose age | Finding |
| --- | ---: | ---: | --- |
| Flight 1 | 15.41 ms | 416 ms | All 16 late frames held the final pose after telemetry stopped. |
| Flight 2 | 16.74 ms | 405 ms | 52 late frames preceded the final pose. The bridge reported a 419 ms send gap after 94.901 simulated seconds. Another 12 late frames held the last pose. |
| Replay | 19.20 ms | 855 ms | 187 frames exceeded the age limit. EndPlay wrote a matching receipt for 12,294 frames, but the supervisor requested termination at the 12-second deadline. |

All three p95 tick measurements met the 33.34 ms limit. The 250 ms
maximum pose age applies to every active frame, including the final hold.
The updated checker reports both counts and the longest sender gap.
A verified EndPlay receipt cannot turn a forced exit into a pass.

### Follow-up with the same recordings

The revised supervisor replayed both complete recordings through native
Unreal 5.9 in offscreen D3D11 at 1600 by 900. The source recording digests
and the 19 runtime file hashes matched the desktop campaign. Both runs
released their ports and exited with code zero after a single stop request.

| Source | Poses | Frames | p95 tick | Peak pose age | Longest send gap |
| --- | ---: | ---: | ---: | ---: | ---: |
| Flight 1 | 8,475 | 7,715 | 27.01 ms | 213.17 ms | 239.52 ms |
| Flight 2 | 8,468 | 7,918 | 24.00 ms | 229.54 ms | 236.98 ms |

Both replays passed the existing budgets. Replay follows simulation
timestamps, so it cannot reproduce the original wall-clock delay between
JSBSim sends. The updated live campaign still needs a desktop run.

A separate loopback check used the real JSBSim worker and Unreal viewer
with a synthetic disarmed controller. The repeat check verified the saved
receipt against the returned values, a single graceful stop, all 840
frames, a consistent event journal and released ports. Peak pose age was
167.69 ms. This check exercises process cleanup without running ArduPlane.

## Local results on 28 December 2026

The clean source baseline was `3a8d541`. The verification below includes the
SKYFALL changes developed against it. All tests ran locally on Windows x64.

| Check | Observation |
| --- | --- |
| Installed wheel | Python 3.12 loaded SKYFALL 0.1.0 and JSBSim 1.3.3. Dependency and distribution checks passed. |
| Live Unreal 5.9 | 251 of 251 poses agreed over 5.004 simulated seconds. The offscreen editor loaded 214,436 EDF triangles. In the final 128 by 128 depth capture 645 pixels returned to background after removing the aircraft. |
| VALINOR | The staged bridge used the installed project library. It saved a new document, reopened it and preserved the project digest across 120 polls and eight freeze/resume cycles. Median idle poll time was about 40 ms before avoiding redundant model generation and 18–19 ms afterward. These are local observations for the default aircraft. |
| VALINOR native profile | The staged editor opened a saved project, resolved the local ArduPlane executable and built viewer, and omitted Unreal from Connect SITL. Both file digests and the editor's clean state were preserved. |
| Live ArduPlane | The executable identified itself as 4.7.4-beta1. A standard desktop session recorded three disarmed heartbeats and 125 JSBSim samples over 2.067 seconds. Both processes exited with code zero. The recording digest and flight event journal matched. |
| Native Unreal viewer | Built the JSBSim 1.3.3 plugin dependencies and UE 5.9 C++ viewer. Offscreen D3D11 replay of the 125 poses reached 2.067 seconds at 960 by 540. The viewer recorded 338 active frames with an 8.18 ms p95 actor tick interval. This measures actor timing, not GPU presentation. |
| Simultaneous disarmed run | ArduPlane, JSBSim and the native C++ viewer passed together on the desktop. Five advancing heartbeats and 490 poses spanned 8.10 simulated seconds. All six status sends succeeded. The viewer recorded 656 active frames at 1600 by 900, covering 7.92 seconds. Its p95 actor tick interval was 18.13 ms and maximum pose age was 28.70 ms. Both passed the configured limits of 33.34 ms and 250 ms. |
| Combined run shutdown | The journal and recording digests checked out. The bridge and controller returned zero. The old viewer was terminated with exit code one. |
| Rebuilt viewer and restart | Two offscreen D3D11 replays of the same 490 poses at 1600 by 900 retained 1,298 and 1,294 frames. Both reported the matching PID, exited with code zero and released the ports. The final partial batches held 98 and 94 frames. The p95 actor tick intervals were 8.43 and 8.48 ms. Peak pose ages were 133.63 and 55.64 ms. The 19 listed runtime files matched before and after each replay. |
| VALINOR retest | The staged editor resolved the rebuilt viewer, kept local commands out of the aircraft and reopened the same project without changing its digest. A new and a reopened document completed 120 polls and eight freeze/resume cycles. Injected packing and verification failures preserved an explicit Save request. |
| Scope | Replay used the real Unreal viewer and the earlier desktop recording. The managed process denied Cygwin named-object creation. The full simulated campaign, Mission Planner telemetry and a signed VALINOR tile remain unverified. The installed VALINOR development catalogs contained no SKYFALL entry. The aircraft remains estimated and unvalidated. |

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

## Check SITL startup

The Mission Planner Windows builds used here link against
[Cygwin](https://www.cygwin.com/). Its DLL supplies POSIX functions
to the simulated autopilot. JSBSim, rotary physics and Unreal run
independently. Keep the matching DLLs beside each executable. A compatible
Windows build without those imports can also pass the file check.

Use **Start-Skyfall.cmd** in a regular Windows desktop session. Choose
**Fixed wing** or **Rotary wing** in Flight setup and press **Check SITL**.
The check runs the selected local executable with `--help` in a temporary
directory. It leaves the selected case, recording and flight mode intact.
Only run trusted local builds. To check both installed runtimes from
PowerShell in `skyfall/`, use the following command.

```powershell
.\scripts\Start-Skyfall.ps1 -UseInstalled -CheckSitl
```

For one vehicle use `.\.venv\Scripts\python.exe -I -m skyfall check-sitl --vehicle ArduPlane`
or select `ArduHeli`. Each probe has an eight-second timeout. A
`started` result means the program returned SITL help. Confirm the actual
aircraft type and telemetry with the disarmed connection tests below.

| Observation | Next action |
| --- | --- |
| `cygwin-access-denied` | Windows refused `NtCreateDirectoryObject` with `0xC0000022`. Close the restricted launch and start SKYFALL from the regular desktop. Keep protection settings unchanged. If denial continues there, retain the startup result for the Windows administrator. |
| Missing adjacent file or `0xC0000135` | Restore the complete matching bundle for that vehicle. |
| `0xC000007B` | Check the architecture of the executable and its support files. |
| `0xC0000142` alone | A DLL failed to initialize. Look for the specific cause before changing runtimes. |

### Windows desktop results on 31 December 2026

The managed terminal denied Cygwin named-object creation for both ArduPlane
4.7.4-beta1 and ArduHeli 4.8.0-dev. Both executables ran from the regular
Windows desktop with the existing DLLs and account permissions. The separate
ArduPlane check recorded three advancing disarmed heartbeats and 189 JSBSim
samples. The packaged workspace then recorded 31 heartbeats per vehicle
over 30 simulated seconds each. ArduHeli observed the rotary model and
ArduPlane stayed in connection mode. These checks exclude mission control,
Mission Planner and hardware input.

The first desktop run passed five of six rendering intervals. All 28 late
frames in the fixed-wing connection interval occurred at the final pose.
Maximum pose age rose from 67 ms during the stream to 808 ms during cleanup.
The worker now signals completion on the recorder socket before cleanup.
Two separate real-time replays of all 1,801 recorded poses through the
updated relay and packaged Unreal held the producer open for an extra
second. Neither exceeded the unchanged 250 ms limit. Peak ages were 52 ms
and 51 ms. Repeat the live desktop check to verify the full path.

[ArduPilot recommends WSL for development](https://ardupilot.org/dev/docs/building-setup-windows.html).
A Linux SITL build would need a separate launch and shutdown path plus
verification of UDP 9002 and TCP 5760, 5762 and 5763 across the Windows
boundary. The managed session also returned `Wsl/E_ACCESSDENIED`. Keep the
Windows executables for this desktop setup. While troubleshooting, select
JSBSim trim, Freeflight, or a rotary physics profile with the observer off.
SKYFALL never substitutes those modes for a requested autopilot run.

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

### Offline alternative for the December 9 build

If individual DLL downloads are unavailable, put the December 9, 2026
`ArduPlane.elf` from the stable directory and these Cygwin archives into
one folder. Use Windows tar with XZ and Zstandard support.

| Cygwin archive | Runtime |
| --- | --- |
| [cygwin-3.6.12-1-x86_64.tar.xz](https://cygwin.osuosl.org/x86_64/release/cygwin/cygwin-3.6.12-1-x86_64.tar.xz) | Cygwin |
| [libintl8-1.0-1-x86_64.tar.xz](https://cygwin.osuosl.org/x86_64/release/gettext/libintl8/libintl8-1.0-1-x86_64.tar.xz) | Internationalization |
| [libiconv2-1.19-2-x86_64.tar.xz](https://cygwin.osuosl.org/x86_64/release/libiconv/libiconv2/libiconv2-1.19-2-x86_64.tar.xz) | Character conversion |
| [libgcc1-14.4.0-1-x86_64.tar.zst](https://cygwin.osuosl.org/x86_64/release/gcc/libgcc1/libgcc1-14.4.0-1-x86_64.tar.zst) | GCC |
| [libstdc++6-14.4.0-1-x86_64.tar.zst](https://cygwin.osuosl.org/x86_64/release/gcc/libstdc++6/libstdc++6-14.4.0-1-x86_64.tar.zst) | C++ |

```powershell
& $py -I scripts\stage_arduplane.py --packages $localFolder --output $dest
if ($LASTEXITCODE) { throw "SITL staging failed" }
$env:SKYFALL_SITL = Join-Path $dest 'ArduPlane.exe'
```

This mode pins the tested executable by SHA-256 and checks each package
against its Cygwin SHA-512 digest before reading the expected DLL. It will
reject a newer executable. For a different release, use the full matching
bundle from the vendor. On a fresh installation, choose
`.runtime\native-windows\sitl` as the new destination for automatic
discovery. The staging command never overwrites an existing installation.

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

### Test the controller and native viewer together

After activating a trusted native build with `Configure-NativeFlight.ps1`,
run the following in an ordinary Windows PowerShell session from `skyfall/`.
Keep the other simulator windows closed. If Cygwin reports Windows error
`0xC0000022` for `NtCreateDirectoryObject` in an isolated session, use a
normal desktop session and leave the security settings unchanged.

```powershell
$check = Join-Path $PWD (".runs\combined-" + [guid]::NewGuid().ToString("N"))
& $py -I -B -m skyfall.sitl_check --sitl .\.runtime\native-windows\sitl\ArduPlane.exe --viewer-root . --output $check
Get-Content -Raw (Join-Path $check "sitl-check.json")
```

This check uses the configured viewer with D3D11 and the local probe shader
cache. It requires disarmed heartbeats over at least eight simulated seconds,
status packets sent without errors and at least one second of advancing
rendered time. The separate `viewer.status` field evaluates the timing
budget. A connection pass alone does not certify performance.

The native viewer can open both UDP ports while still preparing shaders.
Instrumented sessions and replay wait for a complete frame entry before
streaming poses. This takes up to ten minutes by default. Set
`SKYFALL_VIEWER_TIMEOUT_S` to 1–1200 seconds to adjust the startup limit.
Stop remains available while waiting.

## Run the stock EDF simulation campaign

Run from `skyfall/` in a clean git checkout. Use the local Python
environment and the trusted active native setup. If the viewer predates
shutdown receipts, rebuild it with
`.\scripts\Configure-NativeFlight.ps1 -ReuseConfigured` first.
The first command checks the runtime without launching a simulation.

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -I -B .\scripts\check_simulated_missions.py
if ($LASTEXITCODE) { throw "Simulation preflight failed" }
```

Close other simulator sessions before starting the campaign. This command
executes simulated missions on the local ArduPlane process and leaves
Mission Planner closed. It uses the stock EDF profile, the activated mesh
and the D3D11 viewer settings from the combined check. It leaves saved
projects and the active scenario unchanged.

```powershell
& $py -I -B .\scripts\check_simulated_missions.py --run
```

The validation viewer uses a 60 Hz cap to leave CPU time for simulation
and replay. This setting applies only to the desktop verification commands.
The script loads this checkout's source and prints the path to a new
`.runs/acceptance-*/acceptance.json`. It verifies the configured SITL,
viewer DLL and mesh against their activation hashes. During the campaign,
it also checks the startup map, DLLs and other listed runtime files for
changes. A scheduled Stop comes first, followed by two fresh simulated
flights and a replay of the first flight. A lifecycle failure stops the
sequence. Check the recorded failure before retrying in a new directory.

| Report field | Required result |
| --- | --- |
| `viewer_lifecycle` | Four graceful exits with the correct PID and complete frame count. Any forced exit or missing receipt fails this check. |
| `integration_status` | Consistent event journals, completed replay, released campaign ports and unchanged source and runtime inputs. |
| `mission_status` | Both flights meet the existing profile checks, including the ordered route gates. |
| `viewer_timing` | Both flights and replay meet the actor timing and pose-age budgets. The short Stop trial is excluded from timing. |

The viewer checks a per-run stop file every 100 ms. It flushes the final
frame batch in EndPlay and records the PID and count in
`viewer-frames.csv.closed`. The supervisor requests the viewer stop before
waiting for the bridge to exit. It waits up to 12 seconds for Unreal to
exit, then allows another 18 seconds only with a verified receipt.
The exit code and complete log are checked again after exit. Any forced
termination fails the lifecycle check. Older viewer builds remain usable
for ordinary sessions. Full acceptance requires the updated overlay.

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
