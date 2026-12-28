# Cesium environments — increments 1–3

REDPOINT can display live flights and saved recordings in Cesium for Unreal
2.31.0 on UE 5.7. Select **Mission setup → Environment** for scenery mode,
site, home coordinates, visual ellipsoid height and ion asset. The original
local demonstration scenery remains available without a token.

## Nominal sites

| Preset | Latitude | Longitude | Simulation elevation | Visual ellipsoid height |
| --- | ---: | ---: | ---: | ---: |
| China Lake, California | 35.68639 | -117.69000 | 696 m | 669 m |
| Dorothea Dix Park, Raleigh, NC | 35.77280 | -78.66390 | 100 m | 66 m |

These are editable, unsurveyed simulation origins, not surveyed takeoff points.
The height estimates require visual alignment at each site. Preset provenance
and qualifications are in `src/redpoint/resources/world-sites.json`.

## First Windows setup

Close REDPOINT, Unreal and Mission Planner. Use the checkout that already passed
the native SITL setup. In **Visual Studio Installer**, update Visual Studio
2022 to **17.14**, then select **Modify → Individual components → MSVC v143 -
VS 2022 C++ x64/x86 build tools (v14.44-17.14)**. The component ID is
`Microsoft.VisualStudio.Component.VC.14.44.17.14.x86.x64`. Keep the existing
Windows SDK. From `OXCART\redpoint`, run:

```powershell
& .\scripts\Test-UnifiedWorkbench.ps1 -Cesium
& .\scripts\Configure-Cesium.ps1 -Site china-lake -Open
```

The setup reuses native runtime paths, downloads the pinned UE 5.7 plugin
(approximately 1.4 GB), verifies its published SHA-256, and builds a new viewer
copy under `.runtime`. Activation follows a successful build. An existing
plugin can be supplied with `-PluginDirectory C:\path\CesiumForUnreal`.
Installed plugin binaries and precompiled build metadata are retained.
The source project, engine installation and vendor snapshot are not edited.

The setup checks for MSVC **14.44** before downloading or copying the viewer.
It queries VS 2022 installations with `vswhere`, including custom installation
paths and standalone Build Tools, and requires the x64 compiler, linker,
headers and C++ import library. It chooses the newest installed complete
14.44 toolset and records it in the build manifest. Each Cesium build receives
`-Compiler=VisualStudio2022 -CompilerVersion=14.44.<installed revision>`;
refreshing a configured Cesium viewer repeats the check. Global Unreal build
configuration is not changed. Local-scenery builds retain their existing
compiler selection.

If an earlier build fails linking `CesiumEditor.dll` with `__std_search_1`,
`__std_remove_8`, `_Thrd_sleep_for` or related unresolved symbols, its selected
MSVC toolset may be older than Cesium's prebuilt libraries. The pinned UE 5.7
package is built with 14.44, while the earlier local REDPOINT viewer used
14.38. Install the component above and rerun `Configure-Cesium.ps1` after
updating this checkout. The cached plugin is reused; a fresh viewer is built
and the active configuration is replaced only after success. Check Unreal's
opening `Using Visual Studio 2022 ... toolchain` line for **14.44**. The toolset
check reports missing prerequisites with installation instructions before
starting another compile.

In your [Cesium ion account](https://ion.cesium.com/), add the desired asset and
create an asset-read token. In **Mission setup → Environment**, choose
**Set token for this session…** and paste it into the masked dialog. The token
is held in the app process environment and inherited by Unreal; REDPOINT does
not place it in scenario JSON, command arguments or its scene/status evidence.
Treat native Unreal/plugin diagnostic logs as private when sharing them.

The default asset `2275207` is Google Photorealistic 3D Tiles. Coverage and
account authorization must be checked at each site. Asset `1` is Cesium World
Terrain, an alternative elevation surface without a separate imagery overlay.
The native Cesium attribution widget remains enabled. Imagery is streamed;
recordings contain poses and scene settings, not an offline copy of the tiles.

## Live and replay workflow

1. Select a site and **Apply environment**. Save the scenario if it should
   persist for the next app launch. Selecting a preset sets both simulation
   home and visual home; editing coordinates marks it as a custom site.
2. **Start flight** starts the configured viewer and native flight chain.
   **Connect SITL** retains its disarmed, connection-only behavior without
   launching scenery. Use Start flight to view a Cesium flight.
3. Check aircraft heading, home and cyan mission markers against Mission
   Planner. The camera keys remain **1–4**, **C**, and **H** for the flight HUD.
4. Observe the environment status in REDPOINT and the viewer: `streaming`,
   `view-loaded`, `load-error`, or `status-stale`. Progress describes the
   current camera view, not guaranteed ground coverage or dynamics readiness.
5. Stop, restart, then use **Run review → Replay in Unreal…** and select the
   completed run's `poses.jsonl`. Replay launches only the viewer, restores the
   recorded geographic settings and uses the current local viewer executable.
   It does not connect or arm ArduPilot. **Stop session** also stops replay.

Scene JSON and its SHA-256 are saved with flight evidence. Replay verifies the
resolved model and scene, rejects changed/active/malformed inputs before
launch, and writes separate replay evidence without modifying the source run.
Changing the currently selected site does not relocate a saved flight.
Legacy local-scene recordings remain supported. Engine smoke runs made with
Cesium selected have no native scene capture; use native flight recordings for
Cesium replay.

If an older checkout stops with **Unsupported flight event** immediately after
the Unreal listener and SITL become ready, update REDPOINT and restart the app.
The live scenery status event was missing from the flight journal's accepted
event types. This Python correction reuses the already-built viewer; it does
not require another `Configure-Cesium.ps1` build. Set the session token again
after restarting, then apply the environment and start the flight.

## Coordinate and physics contract

The adapter inverts the pinned bridge's local location convention:
`latitude = home latitude + north / 111319.5` and
`longitude = home longitude + east / (111319.5 cos(home latitude))`.
Visual height is `visual home ellipsoid height - down`. This matches the
existing MAVLink mission conversion; it does not claim geodesic integration
accuracy. Mission markers use the uploaded coordinates and relative altitude.
N/E/up heading is converted to Cesium's east/south/up basis, then transformed
into the fixed geographic frame. Aircraft and markers use the same georeference.

Visual home height explicitly declares the ellipsoid datum; simulation home
elevation remains the existing model input. Their offset is recorded. There is
no automatic geoid lookup or terrain snapping. Keep nominal flights local;
long-distance propagation and origin rebasing need separate qualification.

JSBSim still owns dynamics and the flat ground at simulation home. Cesium
physics meshes are disabled. Hills/buildings do not change collisions,
ground altitude, sensors, flight control or avoidance. Google tiles are used
for visualization. Terrain-aware dynamics and sensors are later roadmap work
using appropriate terrain inputs independent of streamed camera tiles.

## Acceptance gate

Automated checks cover both geographic presets, a compiled portable C++
coordinate/heading test, mission-marker alignment, invalid settings, token
omission, native project preparation, stale/foreign status rejection, Tk
controls, and real UDP/process replay with Stop/restart. The live-session
regression runs both sites through the production scene writer, status reader,
session supervisor and flight journal, with external native processes and
mission upload simulated. Loading, load-error and loaded observations must
reach the UI callback and remain readable in finalized flight evidence without
interrupting the mission. Unknown event kinds still fail inspection.

Local verification on 2026-11-06 after the live-event correction: all **954**
full-suite cases passed, as did **60** focused Cesium cases and both live-session
regressions against the installed wheel. Before the correction, both regressions
failed with the reported **Unsupported flight event** exception. The wheel and
source package built successfully; an installed-wheel JSBSim smoke recorded **251** samples with
consistent evidence. The environment/replay UI was previously inspected at
1120×760.

Windows retest follow-up: a viewer that exits before REDPOINT requests shutdown
now fails replay even if it exits between background polls or returns code zero.
`replay.json` retains `exit_before_stop`, the actual exit code and shutdown
requests; the error points to `viewer.log`. The Python viewer fixture retries
temporary status-file replacement denial, matching the native status writer's
next-update behavior. Its healthy Stop/restart check still requires an actual
termination request, and fixture crashes now print the fixture's diagnostic log.
Added regression cases cover file-sharing denial and late viewer exit during
both Stop and completion.
The supplied Windows failure did not include the child log, so file-sharing
denial is a plausible cause, not a confirmed diagnosis of that specific run.

The subsequent Windows build reached the Cesium editor link and failed on
MSVC standard-library symbols. The toolset follow-up adds 14 regression cases
for discovery, mixed versions, incomplete installations, actionable failures,
and stopping before workspace creation while retaining the active setup. The
native-copy test also verifies explicit compiler arguments and rediscovery on
refresh.

On the Windows follow-up, **56 focused cases passed and 2 were skipped**
(portable C++ compiler and symlink permission). After installing
**MSVC 14.44.35207**, configuration completed and the native viewer opened UDP
9003 and 9006. The subsequent live session exposed the missing `viewer.world`
journal kind, now covered by the live-session regression. These observations
confirm build/startup progress; successful tile rendering and a live mission
after the journal correction still require a Windows retest.

**Unexecuted here:** UE 5.7 compilation, actual Cesium tile streaming and
attribution, Windows PowerShell execution and native flight/replay at both
sites. Before merge, verify the above workflow at China Lake and Dix Park,
including missing-token failure, local-scenery fallback, visible attribution,
ground/heading alignment, Stop/restart and replay after switching sites.
Correct visual-height estimates explicitly and retain those settings with the
run. A successful scenery test does not qualify aircraft fidelity or close the
existing waypoint-gate failure.

## Upstream references (checked 2026-11-05)

- [Cesium 2.31.0 release](https://github.com/CesiumGS/cesium-unreal/releases/tag/v2.31.0),
  UE 5.7 archive SHA-256: `f6e6b57b78055919047a2f8d939faadf1e1b3be9226ea062106e06fd5a998205`.
- [Pinned Windows57 build toolset](https://github.com/CesiumGS/cesium-unreal/blob/v2.31.0/.github/workflows/build.yml)
  and [Cesium Windows compiler compatibility](https://cesium.com/learn/cesium-unreal/ref-doc/developer-setup-windows-gotchas.html).
- [Unreal compiler selection arguments](https://dev.epicgames.com/documentation/en-us/unreal-engine/use-clang-to-build-microsoft-platforms-in-unreal-engine?application_version=5.7).
- [Georeference position and rotation API](https://cesium.com/learn/cesium-unreal/ref-doc/classACesiumGeoreference.html).
- [Photorealistic 3D Tiles setup](https://cesium.com/learn/unreal/unreal-photorealistic-3d-tiles/).
- [Object placement and streamed terrain](https://cesium.com/learn/unreal/unreal-placing-objects/).
- [Google Map Tiles policies](https://developers.google.com/maps/documentation/tile/policies).
