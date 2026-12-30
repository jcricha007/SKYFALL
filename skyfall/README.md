# SKYFALL

Open the [flight workspace](docs/FLIGHT_WORKSPACE.md) to fly a fixed-wing
aircraft or a conventional helicopter. The Windows desktop keeps Unreal and
the ArduPilot pane on screen as you load CAD, check parameters and build a case.
Open **Advanced tools** for the original workbench and recording tools.

For the standalone repository, start with [VALINOR and aircraft exchange](integration/valinor/README.md).
For a HELIX aircraft, see [Inspect and fly a linked HELIX design](docs/LINKED_AIRFRAME.md).

## Unified simulator development

The [unified simulator plan](docs/UNIFIED_SIMULATOR.md) brings HELIX design testing
and Cayley reference aircraft into one SKYFALL workflow. Select the aircraft on
Flight, edit initial conditions on Aircraft, and use the shared Start/Stop controls
and embedded Cockpit. Reference flights are computed with Cayley and then played
at recorded speed. Run review opens their saved recordings. The plan records the
remaining continuous-flight, rendering and aircraft-model integration work.

**Mission Profile now lives in SKYFALL Engineering.** Open a received HELIX
workspace to edit the inherited flight conditions, acceleration, dwell, hold and
fuel gate. Changes persist in the SKYFALL working project; HELIX retains its
legacy snapshot. See [ownership, scope and Windows validation](docs/MISSION_PROFILE.md).

## Cesium environments: China Lake and Dorothea Dix Park

Optional real-world scenery now has environment controls, shared geographic
alignment, saved scene settings and Unreal replay. See the
[setup and two-site Windows acceptance guide](docs/CESIUM_ENVIRONMENTS.md).
Run `scripts/Test-UnifiedWorkbench.ps1 -Cesium` for the focused checks, then
`scripts/Configure-Cesium.ps1 -Site china-lake -Open` to build the UE 5.7 viewer.
Native compilation and streamed terrain alignment are pending verification.


**Standalone simulation workbench · 0.1.0**

SKYFALL owns scenario preparation, JSBSim dynamics, ArduPlane SITL process management,
mission upload, telemetry, Unreal pose forwarding, recording, replay and reports.
SKYFALL runs independently of the legacy suite. All implementation
and pinned source snapshots are contained in this directory.

This is an executable first application baseline toward high-fidelity simulation.
The inherited EDF model remains **estimated and unvalidated**. Running a real
6-DOF engine and autopilot does not establish aircraft-model accuracy.

## Start

Python 3.11+ with Tk is required (standard Windows Python includes Tk).
From the repository root:

```powershell
powershell -ExecutionPolicy Bypass -File skyfall/scripts/Start-Skyfall.ps1
```

Or from `skyfall/` on Windows/Linux/macOS:

```sh
python -m pip install '.[flight]'
python -m skyfall desktop
```

On Linux install your distribution's `python3-tk` package if Tk is absent.
The desktop is one application with **Flight**, **Mission setup**, **Engineering**
and **Run review** pages. Flight and the transferred PRISM studies share the same
window. The former `engineering` command opens its Engineering page.
Guided controls cover aircraft/launch, waypoints, landing and steady wind; advanced
JSON remains available. See [original EDF feature reuse and controls](docs/EDF_DEMO_PARITY.md)
for autopilot airshow, assisted/raw manual, aerobatic sequence, narrated demo and
ground-station checks. New native flight modes still require Windows acceptance.
A display server is required only for the desktop. The CLI works headlessly.
No ArduPlane, Unreal or Mission Planner binary is bundled or downloaded automatically.

New EDF demo scenarios set the simulated takeoff throttle cap
(`overrides.autopilot.params.TKOFF_THR_MAX`) to 51% for the box mission.
The overall cap remains 65%. Saved scenarios keep their own settings, including
the 65% takeoff default when the override is absent. Start a fresh scenario
to reproduce the new baseline. These settings apply to the unvalidated simulator only.

## Connect local SITL

Choose **Flight → Connect SITL** to start ArduPlane and JSBSim on this computer.
SKYFALL confirms both the autopilot heartbeat and bridge telemetry, then opens
the configured Mission Planner with a local TCP autoconnect profile. This
connection-only session leaves mission upload and arming to a separate action.
Use **Stop session** before switching to **Start flight**. The console equivalent
is `python -m skyfall connect`. See [SITL connection and short Windows check](docs/SITL_CONNECTION.md).

## Assess recorded flights

The [flight assessor](docs/FLIGHT_ASSESSMENT.md) checks a stopped native run
against explicit limits: ordered waypoint gates, timing/recording continuity,
altitude/airspeed and final LAND-position error. Use **Run review → Assess
flight limits…** or `python -m skyfall assess RUN --profile LIMITS.json`.
`python -m skyfall profile-init LIMITS.json` creates an editable example profile.
Reports pin inputs/profile hashes; source recordings are never rewritten.
Passing these checks does not validate aircraft physics or touchdown accuracy.

The [updated roadmap](docs/ROADMAP.md), [OXCART/PRISM reuse audit](docs/OXCART_REUSE_AUDIT.md)
and [resource review](docs/ECOSYSTEM_REVIEW.md) build on the verified native stack.
The original simulation/Unreal stack and other OXCART applications remain unchanged. The authorized PRISM migration adds design handoff and receipt controls; see [PRISM handoff](docs/PRISM_HANDOFF.md).

## Diagnose native flight events

New sessions retain structured mission-item/arm/mode observations, latest-received
pose context and its age, owned process exit codes and cleanup requests. Use
`python -m skyfall flight-events RUN` or `scripts/Inspect-FlightEvents.ps1 -Run RUN`
after a run stops. A consistent event log can describe a failed flight. Old runs
cannot gain missing mission timing retrospectively; assessment version 2 can
still show the time/altitude of their closest waypoint samples.

See [flight event diagnostics](docs/FLIGHT_EVENTS.md) for clock limitations and
the Windows acceptance steps. This uses the existing native stack without an
Unreal rebuild or altered flight limits.

## Repeat native flights

Run `scripts/Run-NativeCampaign.ps1 -Repeats 2` with the existing configured native
stack. The campaign performs one scheduled Stop trial, then two fresh automatic
flights, inspecting evidence and checking process/port cleanup after each trial.
Each flight keeps its full reports in a new campaign archive. The console shows
**integration status** and **flight-profile status** separately; the inherited
waypoint miss remains a failed flight check even when every process runs correctly.

See [native campaigns](docs/NATIVE_CAMPAIGNS.md) for output structure, cancellation,
declared limits and exit codes. No Unreal rebuild or model retuning is involved.

## First engine run (no SITL or Unreal needed)

```sh
skyfall smoke --output .runs/engine-check
skyfall report .runs/engine-check
```

This executes the real JSBSim engine for five simulated seconds, exercises
HOLD → RAMP → FLIGHT, records poses and writes a report. It uses scripted neutral
surfaces/full throttle and sets launch hold to zero in the saved effective
scenario. It is an engine/integration check, not an autopilot mission or a trim test.
Use a new output directory for every run.

## Primary Windows flight workflow

Use the existing **native Windows ArduPlane → JSBSim → Unreal + Mission Planner**
stack. SKYFALL already preserves the OXCART generator, bridge, model and Unreal
overlay; its setup adapter discovers the installed native runtimes and builds a
copied reference viewer under `skyfall/.runtime/`.

From `skyfall/`:

```powershell
& .\scripts\Configure-NativeFlight.ps1 -Check
# Once the required paths are available:
& .\scripts\Configure-NativeFlight.ps1
& .\scripts\Start-NativeFlight.ps1
```

The first command is read only. The second copies/builds the existing prepared
JSBSim reference viewer, and activates a native scenario only after build success.
The third opens the desktop with that scenario loaded. **Start flight** waits
for the viewer listener, starts the existing JSON/JSBSim dynamics and native
ArduPlane, verifies mission upload, and opens Mission Planner with its run-specific
**TCP 127.0.0.1:5762** autoconnect profile. The controller waits for GPS/EKF
readiness, uses normal arming and verifies armed AUTO. Keep other Mission Planner
connections disconnected during upload.

`Start-NativeFlight.ps1 -Fly` runs from the console; `-Manual` starts the same
stack without automatic upload/arming. WSL is not required. See
[native Windows setup](docs/NATIVE_WINDOWS.md) for runtime discovery, path
selection and the exact boundaries of the copied viewer.

Each session uses fresh EEPROM and retains it with generated parameters under `.runs/`. SKYFALL
stops only processes it starts. Legacy launchers that kill processes by name or
write into `software/Simulation` are not executed. A disarmed heartbeat is
recorded as **disarmed**, not proof of a successful landing.

The generic CLI remains available for other local SITL installations:

```sh
skyfall init edf.scenario.json
# Set absolute sitl_executable and optional viewer/GCS commands in the JSON.
skyfall doctor --scenario edf.scenario.json
skyfall run --scenario edf.scenario.json --output .runs/mission-001 --fly
```

## Scenario controls

Use **Mission setup** for routine edits. JSON `overrides` applies to existing keys in the resolved baseline; unknown model
keys fail. For example:

```json
{
  "mass": {"mass_kg": 1.1},
  "environment": {"wind_mps": [2.0, 0.0, 0.0]},
  "test_mission": {
    "takeoff_alt_m": 40,
    "waypoints": [[0, 250, 40], [150, 250, 40], [0, -120, 35]],
    "land": [0, 220, 0]
  }
}
```

Mass changes require appropriate inertia overrides; SKYFALL does not infer a
new mass distribution. NED positions use metres; attitude uses radians; home
heading and launch angle use degrees. `speedup` controls bridge pacing (0.1–20);
`duration_s` is a simulated-time limit. Mission timeout is wall-clock seconds.
Nonzero turbulence is rejected because the inherited bridge does not implement it.
Dynamic scaling is deferred. Baseline ArduPilot parameters, including its simulation
arming-check setting, are snapshotted unchanged. Pilot modes add their declared RC/
ACRO defaults only in the fresh run; numerical and controller fidelity
require independent validation.

## Unreal

The primary viewer reuses the existing OXCART STL aircraft, procedural scenery,
pose interpolation and cameras in a copied JSBSim reference project.
The SKYFALL adapter receives the original 52-byte UDP 9003 pose packet, shows
actual telemetry, and holds position while waiting or stale. It removes the
legacy scripted-flight fallback and keyboard/demo-caption network side channels from
the copy. The immutable source snapshot and original project remain unchanged.

The updated native viewer adds observed ArduPlane mode/arming/mission context,
STATUSTEXT captions, actuator panels, direct **1–4** camera selection, **C** cycling
and **H** HUD visibility. It corrects tree/building instance scale in the copy.
Run `scripts/Configure-NativeFlight.ps1 -ReuseConfigured` to rebuild using your
saved inputs and current scenario, then `scripts/Start-NativeFlight.ps1 -Fly`.
See the [reference-video comparison and visual checklist](docs/VIEWER_PARITY.md).

Unreal is a rendering process; hills do not create physics terrain. The packet
supports live runs and replay but does not distinguish them. The existing EDF
mesh/CG registration is retained; other airframes need explicit registration.
See [native Windows setup](docs/NATIVE_WINDOWS.md) and [Unreal notes](docs/UNREAL.md).

## Recording and replay

```sh
skyfall replay .runs/mission-001/poses.jsonl --speed 1
skyfall report .runs/mission-001
```

**Run review → Replay recording…** opens a recording, draws it and forwards poses to an
already-running Unreal viewer. Replay preserves recorded states; it does not
rerun physics. Default run storage is `~/SKYFALL/runs`; set `SKYFALL_RUNS` or
use `--output` to choose a destination.

For a separate opt-in experiment in decoding a synthetic telemetry recording,
see the [offline MAVForge pilot](docs/MAVFORGE_OFFLINE_PILOT.md). This does not
change Run review, its saved recordings, or the live telemetry runtime.

Owned Unreal replay uses the current configured executable, project and startup
arguments, but takes only the STL, scale and Vulcan visual flag from the saved
scenario. Current visual selectors are removed even for a saved plain viewer;
unrelated saved arguments such as execution hooks are not used. Legacy local
engine-smoke recordings with no saved viewer command use the current runtime
without explicit visual selectors. The viewer resolves its default mesh, including
any current `OXCART_STL` environment fallback; these runs have no frozen visual
identity. An explicitly recorded STL must still exist at its original
absolute path; a missing or ambiguous asset, duplicate visual selector, or a
viewer without the required Vulcan capability is rejected before launch. Restore
the original asset rather than selecting a different current aircraft. Saved run
files are never rewritten by replay. Older recordings did not freeze STL hashes:
this preserves the recorded selection, not proof that external mesh bytes are
unchanged. The separate Vulcan `import.json` hash is import provenance, not a
hash retained in the saved run. Model and geographic scene hash checks remain in
force, including frozen weather when present.

Each run includes the effective scenario, resolved model + SHA-256, generated
JSBSim XML and SITL parameters, upstream provenance, process argv/PIDs, executable
hash, logs, truth CSV, pose JSONL, events, state and report. Failures retain their
run directory and error. Reusing an output directory is refused.

## Verification and next fidelity work

Run from `skyfall/` in a full checkout with the matching `software/prism/src`
producer for the integration tests. Install Node.js for Cayley and use a Python
installation with Tk for desktop checks. The base package supports read-only
workflows. Install `.[flight]` for flight and engine smoke.

On Windows, use `scripts/Test-CurrentBuild.ps1 -RegressionOnly -Output .runs/check-01`
with a fresh directory for regression alone. Supply `-Run` instead to also
review saved missions. Fresh viewer acceptance uses `python -m skyfall.native_acceptance`.

```sh
python -m pip install '.[flight,test]'
python -m pytest
python -m build --outdir .runs/dist-01
python scripts/check_distributions.py .runs/dist-01
```

See [validation evidence](docs/VALIDATION.md), [architecture](docs/ARCHITECTURE.md)
and [development roadmap](docs/ROADMAP.md). A native engine smoke and automated
protocol/lifecycle checks are available now. Windows desktop, real SITL mission,
Unreal compilation and flight-data correlation require their respective runtimes
and have not been certified by these checks.

Source remains under the repository's proprietary license. The pinned snapshot
and external dependencies are described in [notices](THIRD_PARTY_NOTICES.md).

GitHub Actions checks are intentionally not used for this PR while the monthly
minutes budget is exhausted. Verification is local. PR #229 was merged after the user-reported Windows
desktop acceptance; see its recorded evidence for exact tested commits.

The first Windows run identified CRLF provenance and UDP/socket cleanup issues.
See [validation evidence](docs/VALIDATION.md) and PR #229 for the fixes and
subsequent Windows acceptance.
Snapshot files remain unchanged in Git. Existing CRLF checkouts can now be
verified without manually restoring them. An absent Unreal viewer no longer
shares its output socket with incoming telemetry.

Desktop checks are in `tests/test_desktop.py`. They run with a normal Tk display
on Windows, or with `xvfb-run -a python -m pytest` on a Linux machine with Xvfb.
The desktop retains the most recent 5,000 samples for plotting even when smoke
finishes between redraws; full recordings remain in each run directory. Use
Replay for playback at the recorded time rate, and Stop to cancel the active task.

## Inspect saved evidence without modifying it

```sh
skyfall inspect .runs/engine-check
skyfall inspect .runs/engine-check/run.json --brief
```

The CLI accepts the saved run folder or its regular `run.json` file. To use
the desktop, open **Run review → Inspect saved run…** and select the run folder. Unlike `report`, inspection never rewrites `report.json`, starts a
simulation, or forwards packets to Unreal. It checks the resolved model's exact
SHA-256 against `run.json`, validates every recorded pose, and compares both saved
reports with recomputed metrics. Malformed poses identify their file and line.
Inspection shows lifecycle state, run mode, session error/mission status, first
and last timestamps, elapsed recording span and largest sample gap. A sample gap
is descriptive, not an automatic dropped-packet or numerical-quality verdict.

CLI exit 0 means the inspected files are internally consistent; exit 1 means
missing, malformed, inconsistent, cancelled or active-run evidence. A prepared
run can be consistent **without any trajectory**, and a failed/stopped run can
have consistent evidence **without a successful mission**. The original state
and error remain visible. Unknown/active states are inconclusive; inspect after
the session stops. Files are not locked against concurrent writes.

This is not a signed manifest, comprehensive artifact-integrity check, or fidelity
gate: only the existing resolved-model hash is checked, not every generated XML,
executable or truth log. Changing a manifest together with its files is not
prevented or authenticated. The model remains **estimated-unvalidated**, and
native ArduPlane/Unreal, landing, terrain and flight-data acceptance remain open.

## Optional dummy integration test

The optional [dummy-flight workflow](docs/DUMMY_FLIGHT.md) runs a pinned ArduPlane 4.7.2
built-in fixed-wing model through takeoff, a waypoint route and landing/disarm.
A SKYFALL-owned Unreal project renders live/replayed poses without the JSBSim
reference app or an Omniverse connector. Windows uses WSL2 for the pinned Linux
SITL binary. This is a protocol/landing test fixture; the native Windows JSBSim chain above is the primary development path.

See [ecosystem review](docs/ECOSYSTEM_REVIEW.md) for the starred-repository assessment
and the roles of Omniverse and usd-brep. Unreal build/render and Windows/WSL link
acceptance remain explicit local gates. No GitHub Actions are required.

## PRISM engineering handoff

Use the **Engineering** page to receive PRISM's design, solver inputs and saved
simulation evidence. The transferred tools run in an isolated working copy
inside the same SKYFALL app. See [the handoff and retirement guide](docs/PRISM_HANDOFF.md).
PR290 is merged and retired PRISM's simulation workspace and execution controls,
while preserving design tools and historical results. Receiving a handoff does
not automatically replace the native flight model.

For a shorter local desktop/handoff check, run `scripts/Test-UnifiedWorkbench.ps1 -Open`.
Use `-Full` for the complete SKYFALL regression suite. No GitHub Actions are used.

## Flight fidelity workbench

Mission setup now provides native Aircraft definition and Flight environment pages, plus Physics checks. Run review supports declared reference CSV comparisons. See [native aircraft and numerical checks](docs/FLIGHT_FIDELITY.md) and [environment, terrain and correlation scope](docs/ENVIRONMENT_CORRELATION.md). Use `scripts/Test-FlightFidelity.ps1` for retained Windows validation.

## Engineering input review

Mission setup now includes an **Engineering inputs** tab. Import a versioned
CAD/aero/structures JSON bundle, review exactly which native capabilities are
mapped or retained from baseline, then explicitly apply it to the scenario.
Compilation runs in the background; applying is blocked during active work and
when the scenario changed after review. Save the scenario before leaving.
See [input contract and fidelity limitations](docs/ENGINEERING_INPUTS.md).

### Historical weather

Use [frozen ERA5 weather snapshots](docs/HISTORICAL_WEATHER.md) for reproducible native wind and atmosphere. Fetch explicitly, review location/UTC hour, then import offline in Flight environment. This surface approximation does not validate aircraft performance.

See [Vulcan Unreal import](docs/VULCAN_UNREAL.md) for the existing aircraft mesh. Flight dynamics are not replaced by the visual import.
## Frozen current/forecast weather

`forecast-fetch OUTPUT --latitude LAT --longitude LON --sample-utc YYYY-MM-DDTHH:00Z`
explicitly sends the chosen coordinates to Open-Meteo and saves a bounded two-day
GFS Global response. Fetch is never called during a flight. Select the current
UTC hour for current model conditions, or another returned hourly timestamp for
forecast conditions. These are model estimates, not live station observations.
`forecast-attach SNAPSHOT OUTPUT --scenario SCENARIO` validates and attaches the
saved data offline. Existing outputs are never overwritten. Remove historical
weather before attaching forecast weather; the two sources are mutually exclusive.

The snapshot retains request, response, units, retrieval time, selected UTC sample,
and response SHA-256. Replay uses no wall-clock freshness test and no network.
Wind is interpolated in N/E/D components, using returned pressure-level geopotential
heights as ASL altitude coordinates, not nominal pressure-altitude labels or AGL.
The surface anchor uses provider elevation, held to 10 m above that elevation.
Below-surface pressure levels are excluded. Missing required selected wind or height
values fail validation; optional visual values and upper-air temperature remain
unknown when null. Flights stop outside vertical coverage rather than extrapolate.
Home must match the requested coordinates and lie inside vertical coverage; provider
terrain elevation may prevent using a snapshot with a lower simulation home.

The selected profile is held constant over flight time and horizontal position.
Surface temperature sets the existing ISA offset, and sea-level pressure is applied.
Upper-air temperature is metadata only. Synthetic shear, gusts and turbulence remain
explicit additional disturbances. Rain (mm) and snowfall (cm) retain preceding-hour
sums, gust speed the preceding-hour maximum, and solar irradiance the preceding-hour
mean. Visibility and cloud fractions are instantaneous model fields. These fields
are visual preparation metadata, not icing, precipitation forces, fog sensors,
thermal lift or a measured gust time series. Visibility alone is not a fog diagnosis.

Provider references (verified 2026-11-11):
- https://open-meteo.com/en/docs/gfs-api
- https://open-meteo.com/en/docs

A public synthetic-location API probe (0 latitude, 0 longitude, no user location)
verified `models=gfs_global`, field availability, and response units. Offline fixtures
verify plumbing only; they do not establish meteorological or aircraft accuracy.
No Unreal renderer or live SITL acceptance is implied.

## Cayley reference source and browser lab

The complete pinned MIT Cayley flight simulator is available through the owned
[local reference lab](docs/CAYLEY_LAB.md): `skyfall cayley-lab` or the Flight
page button. It defaults to offline and keeps its physics separate from native
JSBSim/ArduPlane/Unreal. See the [feature inventory](docs/CAYLEY_FEATURE_PARITY.md)
for native capabilities, lab-only features and remaining work. Source retention
and test results are not aircraft-model validation.

Native preflight fault schedules are available under Configuration → Fault tests.
See [Native fault tests](docs/NATIVE_FAULT_TESTS.md) for EDF thrust loss/derating,
control jam/runaway, evidence semantics, limitations and Windows acceptance.

### Cayley scenario and telemetry bridge

The reference lab accepts explicit preset scenarios and downloads single-epoch flight
telemetry. Review/import with `python -m skyfall.cayley_bridge recording.json`.
[Bridge contract and limitations](docs/CAYLEY_BRIDGE.md) explain coordinates, TAS/IAS,
neutral unavailable controls, and why these files are not native engineering runs.

### Offline headless Cayley aircraft

`python -m skyfall.cayley_headless_ui` opens a native Tk controller for all nine
unchanged-source Cayley aircraft, with run/cancel/summary/save. It does not select
or convert a JSBSim aircraft. For explicit control schedules and conversion-gap
reports, see [CAYLEY_HEADLESS.md](docs/CAYLEY_HEADLESS.md). Reference recordings
use the Cayley bridge contract and cannot masquerade as native engineering runs.

## Legacy suite saved-run integration

See [the bounded read-only integration and remaining readiness gates](docs/SKYFALL_INTEGRATION.md).
