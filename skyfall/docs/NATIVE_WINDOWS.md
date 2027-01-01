# Primary workflow: the existing native Windows stack

SKYFALL uses OXCART's **Windows ArduPlane → JSBSim → Unreal + Mission Planner**
implementation as its primary simulation path. The generator, aircraft parameters,
JSON dynamics bridge and six Unreal overlay files already preserved in SKYFALL
match the corresponding files on `main` when reviewed on 2026-10-29. The new setup
and launch adapters make that existing path usable without hand-editing a scenario.

The first scenario is the existing unscaled EDF model and box mission. It is not
the built-in dummy aircraft and remains **estimated-unvalidated**. WSL, Omniverse
and new physics/viewer frameworks are not prerequisites for this path.

## 1. Check the installed stack

Run from the `skyfall/` directory in the checkout you intend to test.
Use the same Unreal Editor build for compilation, flight and replay.
When the Win64 editor and project both provide `UnrealEditor.modules`,
SKYFALL checks their build IDs before launching a required viewer.
If they differ, rebuild a fresh viewer with the selected editor before
running the native acceptance sequence.

```powershell
& .\scripts\Configure-NativeFlight.ps1 -Check
```

This read-only check uses explicit command options first, then the SKYFALL
environment settings and the following default paths.

- `$env:SKYFALL_SITL` or `.runtime/native-windows/sitl/ArduPlane.exe` with its required DLLs.
- `$env:SKYFALL_STL` or `.runtime/native-windows/assets/edf_demo_assembly.stl` in binary STL format.
- `$env:SKYFALL_UPROJECT`, the already prepared JSBSim `UEReferenceApp.uproject`.
  An explicit option or SKYFALL setting takes precedence. Next comes
  `.runtime/jsbsim/UnrealEngine/UEReferenceApp.uproject` in this checkout.
- Unreal under `Program Files/Epic Games` or the user's `Epic Games` folder, preferring the project's engine
  association. Multiple unmatched engines require an explicit selection.
- Mission Planner under Program Files or Program Files (x86).

For compatibility the adapter also recognizes a sibling `software/Simulation`
folder and the earlier `OXCART_UPROJECT` setting. No other repository is required.
Provision the reference project, startup level, JSBSim plugin and SITL binaries
locally. To override their locations, run the check with the options below.

```powershell
& .\scripts\Configure-NativeFlight.ps1 -Check `
    -UProject 'C:\Tools\jsbsim\UnrealEngine\UEReferenceApp.uproject' `
    -Unreal 'C:\Program Files\Epic Games\UE_5.7' `
    -Sitl 'C:\path\to\sitl\ArduPlane.exe' `
    -MissionPlanner 'C:\Program Files (x86)\Mission Planner\MissionPlanner.exe'
```

Use actual installed paths. An explicit `-Stl` is also supported. Other models
need separate CG/mesh registration; selecting a different STL does not change
the flight dynamics. All Cygwin DLLs required by the native executable must be
present. Discovery checks for known adjacent Cygwin libraries referenced by
the executable and its adjacent libraries. Follow [Windows validation](WINDOWS_VALIDATION.md) to stage a
complete Windows bundle and test the connection before starting a flight.

The helicopter observer uses `SKYFALL_ARDUHELI` or
`.runtime/native-windows/heli/ArduHeli.exe`. Keep that build's DLLs
beside it. Select **Check SITL** in Flight setup to
[test startup](WINDOWS_VALIDATION.md#check-sitl-startup) on either aircraft.
Discovery and the ordinary doctor command leave both executables closed.

The scripts use the current checkout's `src` via a temporary process environment,
so setup cannot silently use an older installed SKYFALL adapter. The existing
`skyfall/.venv` and dependencies are required. For a fresh checkout:

```powershell
& {
    $ErrorActionPreference = 'Stop'
    py -3.12 -m venv .venv
    if ($LASTEXITCODE) { throw 'Environment creation failed.' }
    & .\.venv\Scripts\python.exe -m pip install '.[flight,test]'
    if ($LASTEXITCODE) { throw 'Installation failed.' }
}
```

### Prepare the reference project from JSBSim 1.3.3

Use a fresh `.runtime/jsbsim` folder for the
[upstream source](https://github.com/JSBSim-Team/jsbsim/tree/v1.3.3).
From a Visual Studio 2022 Developer PowerShell with MSVC v143, a Windows SDK
and the .NET Framework 4.8 SDK installed, run the following from `skyfall/`.
If you already have a prepared viewer, skip this step.

```powershell
git clone --depth 1 --branch v1.3.3 https://github.com/JSBSim-Team/jsbsim.git .runtime\jsbsim
if ($LASTEXITCODE) { throw "Cannot clone JSBSim into a fresh directory" }
$revision = git -C .runtime\jsbsim rev-parse HEAD
if ($revision -ne "66f7fafc07fe13e7ede9db20873030fed2881713") { throw "Unexpected JSBSim revision" }
MSBuild.exe .runtime\jsbsim\JSBSimForUnreal.sln /p:Configuration=1_Release /p:Platform=x64 /m:1
if ($LASTEXITCODE) { throw "JSBSim dependency build failed" }
.\scripts\Configure-NativeFlight.ps1 -Check
```

This solution calls its release configuration `1_Release`. Its post-build
step stages the DLL, import library, headers and model files inside the plugin.
If compiler error C1902 occurs during this step, try `$env:_CL_ = '/Z7'`
in a fresh Developer PowerShell for this build only. That places debug
information in the object files. Close that shell before building the viewer.
The SKYFALL adapter prepares a separate copy for UE 5.9.

## 2. Copy and build the existing viewer

When discovery succeeds, run the same configuration command without `-Check`:

```powershell
& .\scripts\Configure-NativeFlight.ps1
```

It creates a fresh `skyfall/.runtime/n-<8-character-id>/viewer` copy of the
prepared reference project. Plugin binaries/content are retained; old editor
binaries and temporary build/log/cache directories are excluded. Source links
and junctions are rejected. It applies the unchanged pinned OXCART overlay plus
small SKYFALL adaptations **only to that copy**, then builds with the detected
engine. It does not introduce the separate `SkyfallDummy` project here.

The short workspace name leaves room for Unreal's generated JSBSim plugin paths
under Windows' 260-character build limit. At the desktop OXCART checkout shown
above, the longest path reported in the UE 5.7 failure is reduced from 268 to 247
characters. Windows setup checks that known editor action before copying files;
an excessively deep checkout stops with a path-length error. Other plugins or
engine versions can generate different paths. Existing configurations and failed
build copies remain intact; rerun configuration to create a fresh short workspace.

The copy retains the original STL aircraft, procedural terrain, startup-level
lighting, pose interpolation and cameras. The adapter removes
scripted pre-telemetry flight and keyboard/demo-caption network side channels. Its HUD
shows received pose/servo data, waiting/stale state and the model limitation.
It binds UDP 9003 on loopback without address reuse. The packet cannot distinguish
a live run from replay, so the HUD labels it as received telemetry.

The updated viewer adds source-filtered ArduPlane mode/arm/mission observations
and STATUSTEXT captions through structured loopback UDP 9006. Keys **1–4** choose
chase/close/cockpit/far, **C** cycles, and **H** hides/shows the HUD. Existing native
installations can rebuild a fresh copy with
`Configure-NativeFlight.ps1 -ReuseConfigured`; current scenario settings and original runtime paths are
retained. See [the video comparison and visual gate](VIEWER_PARITY.md).

Only a successful build is activated. `setup.json` records input paths/hashes
and the produced viewer DLL hash; `scenario.json` contains absolute command
arguments. `.runtime/native.json` points to that scenario. Failed setup retains
its copy for diagnosis and leaves the previous active configuration intact.
Reconfigure after changing the prepared viewer, engine or runtime binaries.

## 3. Open SKYFALL or launch a flight

```powershell
& .\scripts\Start-NativeFlight.ps1
```

This opens the desktop with the native scenario loaded. **Start flight** runs
the existing SKYFALL supervisor: prepare JSBSim model/defaults, wait for the
Unreal listener, start native ArduPlane in a fresh EEPROM/run directory, verify
mission upload, and launch Mission Planner with a **TCP 127.0.0.1:5762**
autoconnect profile after the upload-ready event. SKYFALL holds 5760 open and uses
5763 for mission control. Keep any existing Mission Planner connection disconnected
until that event; another GCS can disrupt mission transfer.

The mission controller waits for GPS/EKF readiness, requests normal arming and
confirms armed AUTO. It does not wait for a human to connect Mission Planner.
For console operation use `Start-NativeFlight.ps1 -Fly`. Use `-Manual` to start
the same stack and Mission Planner without automatic mission upload or arming.

For Windows viewer sessions, the supervisor starts only its own bridge and
ArduPlane children at Above Normal priority to reduce lockstep scheduling
delays under CPU load. The setting expires when the children exit.
The supervisor uses a fresh local temporary
directory for active SITL logs, terrain cache and EEPROM when it is on the
same drive as the run. This keeps synchronous simulator writes out of synced
folders. Once SITL exits the supervisor moves the files into the run's
`sitl/` directory. An archive error fails cleanup and reports the temporary
path in `run.json`. Other sessions write directly to the run directory.

New native EDF demo scenarios use `"sitl_terrain": false`. Their automatic
route uses home-relative altitudes over flat ground. ArduPlane can otherwise
request terrain tiles from Mission Planner during the lockstep flight. This
setting controls only the simulator's `TERRAIN_ENABLE` parameter. Unreal
terrain and the JSBSim surface model are independent. Set the flag to
`true` for terrain-enabled SITL exercises. Existing scenarios without the
flag keep their simulator defaults, including after a viewer refresh.

For a viewer-independent session, choose **Connect SITL** or use
`Start-NativeFlight.ps1 -Connect`. See [SITL connection](SITL_CONNECTION.md).

The baseline AUTO route omits `DO_LAND_START` while `RTL_AUTOLAND` is disabled;
ArduPlane 4.7.2 rejects normal arming with that incompatible marker. The takeoff,
waypoints and landing coordinates remain unchanged. The controller also allows
up to 30 seconds for normal arming, retaining the autopilot's rejection messages
while startup gyros settle; it never sends a force-arm value.

Each run is stored in `skyfall/.runs/`. **Stop** or Ctrl+C stops the owned
processes and releases their sockets. Existing processes are never killed by
name. Close the separate dummy viewer before launching this native viewer because
both use UDP 9003. A busy required port stops startup. Closing the required viewer
ends the session with an error instead of silently continuing a hidden flight.

The UDP readiness check establishes only that the viewer opened its listener;
it does not certify rendered frames. A disarmed heartbeat is recorded as
`disarmed`, not qualified landing success. The reference scenery is visual;
JSBSim still uses flat ground. Replay, frame/CG registration, landing behavior,
Windows shutdown/restart and aircraft accuracy remain separate validation gates.

## Local verification

```powershell
& .\.venv\Scripts\python.exe -m pytest -q -rs -s
```

Use capture-off (`-s`) for the Windows Tk suite, as established during earlier
desktop verification. Run inspection on a stopped flight's output directory:
`python -m skyfall inspect <run>`. Record the tested commit, source runtime
hashes, native build output and actual visual/flight results. No GitHub Actions
are needed or triggered by SKYFALL checks.

The [dummy flight](DUMMY_FLIGHT.md) remains an optional ArduPilot protocol and
landing test with built-in dynamics. It is not the main development path.
