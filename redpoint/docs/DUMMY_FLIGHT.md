# ArduPlane dummy flight with an Unreal viewer

The primary REDPOINT path is the [existing native Windows JSBSim stack](NATIVE_WINDOWS.md). This separate WSL/built-in-aircraft case is optional.

This increment establishes a fixed-wing integration baseline. ArduPlane 4.7.2 runs
its built-in `plane-elevrev` dynamics, flies an uploaded AUTO mission, and publishes
MAVLink state. REDPOINT records that estimated state and forwards the existing
52-byte pose protocol to an independent Unreal viewer. The custom JSBSim aircraft
path remains available and unchanged; the dummy flight does not validate that model.

The new viewer is a small REDPOINT-owned C++ project using engine basic meshes,
sockets, a chase camera and a telemetry HUD. It requires no JSBSim Unreal plugin,
reference-app checkout, downloaded aircraft asset or Omniverse connector. It is
source code requiring a local Unreal build, not a prebuilt Windows application.

## Windows prerequisites

- Unreal Engine 5.7 and its matching Visual Studio C++/Windows SDK toolchain.
  Targets use V6 build defaults, Unreal5_7 include order and C++20, matching the
  installed editor's settings reported during Windows verification. Other engine
  versions are not verified. Compilation remains a local gate.
- WSL2 with Ubuntu 24.04, x86_64, `python3` and `python3-venv`. The supplied pinned
  ArduPlane executable is Linux, so Windows runs it inside WSL. Do not run it as a
  Windows executable. Use `wsl --list --verbose` to confirm your distribution name.
- Close other REDPOINT viewers using UDP 9003. Existing application venvs are not
  replaced; the WSL workflow creates `redpoint/.runtime/dummy-venv`.

If Ubuntu lacks venv support, install it in Ubuntu with
`sudo apt update && sudo apt install python3-venv`.

## Build and launch Unreal — PowerShell window 1

From the repository's `redpoint` directory:

```powershell
& .\scripts\Build-DummyViewer.ps1 -BindAddress 0.0.0.0
```

If more than one engine is installed or it is outside the usual Epic Games path,
supply `-Unreal 'C:\Program Files\Epic Games\UE_YOUR_VERSION'`. The script copies
source to a fresh ignored `.runtime/unreal-dummy-*` directory, builds that copy and
launches the editor in game mode. It never edits the engine or original reference
project. On success the HUD initially says WAITING FOR UDP 9003.

`0.0.0.0` permits WSL NAT traffic; use only on your simulation workstation. If
Windows Firewall blocks the viewer, allow the specific UnrealEditor executable on
the private WSL network. The scripts do not change firewall policy. Native localhost
replay can use the default bind address `127.0.0.1` instead.

## Fly — PowerShell window 2

```powershell
& .\scripts\Run-DummyFlight-WSL.ps1
```

Use `-Distro YourDistroName` when Ubuntu has a different registered name. With WSL
mirrored networking use `-ViewerHost 127.0.0.1`; otherwise the script obtains the
Windows host address from the WSL default gateway. An explicit `-ViewerHost` also
supports a manually verified host address. The default speed is real time;
`-Speedup 10` runs the same mission faster for backend checks.

The workflow installs REDPOINT in its isolated WSL venv and fetches two upstream
files against SHA-256 pins in `src/redpoint/resources/dummy-runtime.json`. A changed
or corrupt cached file is refused, never silently replaced. The firmware and
upstream parameter file are not committed or bundled in REDPOINT. The parameter
file is historically named `plane-jsbsim.parm`, but this runner explicitly selects
ArduPilot's internal `plane-elevrev` dynamics, not JSBSim.

Each run exclusively creates a new `.runs/dummy-*` directory. The runner starts its
own SITL child, waits for EKF readiness, uploads the mission, requests normal arming
(no force-arm value, no disabled arming checks), then switches to AUTO. It owns TCP
5860 and RC-input UDP 5601. It will not attach to an arbitrary GCS/vehicle endpoint
or kill an unrelated process. Ctrl+C stops and cleans up the owned simulation.

Mission: northbound takeoff to 60 m, rectangular route, south-side descending
approach, northbound landing at the launch origin. Completion requires all mission
items observed, armed AUTO, altitude above 20 m, simulator touchdown sink rate
0–2 m/s, final altitude within 3 m, speed below 3 m/s, final position within 100 m,
and disarm after flight. These are bounded demo acceptance checks, not aircraft
qualification criteria. A stopped, timed-out or prematurely disarmed run cannot
pass. Unexpected firmware status formats fail closed.

## Evidence and replay

`run.json` records binary/default/model hashes, exact process arguments, mission
checks and final lifecycle. `events.jsonl`, `sitl.log`, `poses.jsonl`, `report.json`
and SITL's own logs are retained. Existing `redpoint inspect RUN` checks file
consistency, and desktop Replay opens `poses.jsonl`. The existing desktop's Start
mission still runs its configured JSBSim scenario; use the new script for this dummy.

For replay on Windows with the viewer bound to localhost or all addresses:

```powershell
& .\.venv\Scripts\python.exe -m redpoint replay 'FULL_RUN_PATH\poses.jsonl'
```

The HUD must show changing time, altitude, airspeed and packet counts. When the
stream stops it must say STALE / STOPPED and freeze the pose. Starting another run
or replay resets the incoming time naturally; no synthetic flight continues without
telemetry. The displayed plane is a stylized 2 m-span shape. NED metres map to Unreal
X north / Y east / Z up in centimetres, with a fixed 1 m visual gear clearance.
This visual offset is not added to logged altitude. Camera and meshes are visual;
Unreal collision, terrain and weather do not feed back into the flight dynamics.

## Local acceptance still required

Unreal compilation/rendering and Windows↔WSL UDP have not been executed in the
cloud. Verify heading, roll and pitch signs, scale, route, touchdown and frozen
stale state on your installed engine. Confirm live and replay follow the same
trajectory. Backend success does not set `viewer_verified` to true. The user has
confirmed Windows build/live flight and visible terrain; detailed appearance and
registration remain open. PR #251 now prioritizes native Windows setup and its
local verification; see [the primary path](NATIVE_WINDOWS.md).
