# SKYFALL roadmap

## Standalone build plan · 29 December 2026

This plan covers the flight simulator in `jcricha007/SKYFALL`. The audit
started with main at `53fe06e` and the Windows runtime work in
[PR #2](https://github.com/jcricha007/SKYFALL/pull/2) at `3a26ce9`.
The older entries below describe earlier builds. Repeat release checks on
the exact revision intended for distribution.

**Release decision** — Keep the combined Windows release on hold. The
29 December desktop campaign passed scheduled Stop and both EDF flight
profiles. All three live viewer exits were graceful. Replay reached the
end of the recording but required a termination request. The two flights
and replay exceeded the 250 ms maximum pose age. Repeat the full campaign
on the updated supervisor before closing the native integration check.

| Order | Work | Evidence required to close |
| --- | --- | --- |
| 1 | Retain the end of each recording | Stop and both live flights preserved complete frame sequences. Separate full-length replays of both recordings passed timing, final frame verification and clean exit on the revised supervisor. |
| 2 | Run the [Windows acceptance sequence](WINDOWS_VALIDATION.md#run-the-stock-edf-simulation-campaign) | Use one clean revision and an unchanged runtime for scheduled Stop, two fresh automatic SITL flights and replay. Keep lifecycle, mission profile and timing verdicts separate. All three must pass. |
| 3 | Verify recovery and visuals | Interrupt a viewer, test a dropped simulator link, restart immediately and compare the saved aircraft with the live and replay views. Inspect camera alignment, weather and presentation timing separately. |
| 4 | Qualify the [VALINOR workbench](../integration/valinor/README.md) | Test project reopen, failed-save recovery, edits during upload, freeze/resume and Stop from the hosted editor. Repeat through a registered host tile when available. Local runtime paths must stay outside the project. |
| 5 | Test a linked [HELIX aircraft](LINKED_AIRFRAME.md) | Use a matching producer and verify document identity, visual mesh, units, mass, CG and overrides after save, reopen, flight and replay. Verify Mission Planner telemetry and physical controller input separately. |
| 6 | Establish model accuracy | Compare a versioned aircraft and engine model with independent measurements. Keep the EDF example marked `estimated-unvalidated` until those comparisons have defined tolerances and traceable results. |

See [Windows results](WINDOWS_VALIDATION.md) for measured values and
remaining limits. Keep binaries, project files and raw run evidence local.
Preserve machine identifiers used by saved runs, viewer switches and
VALINOR v1 documents.

## Historical Windows release checks - 2026-12-20

The combined desktop release remains on hold. The headless EDF demo
completed a scheduled Stop and two repeat missions after the simulated
takeoff cap changed from 65% to 51%. Each flight passed the existing
ordered gates and the other ten profile checks. The worker stopped
before its peer was disconnected. This covers the example model only.
Saved scenarios retain their previous parameters.

1. Build and check both distributions using the [verification instructions](../README.md#verification-and-next-fidelity-work).
   Run source regression with matching PRISM, then verify the installed wheel
   in a fresh environment. Keep the regression and saved-run receipts separate.
2. Use a matching [native editor and viewer build](NATIVE_WINDOWS.md).
   Run the [current-build acceptance sequence](upgrades/accepted-baseline.md)
   on a clean candidate. Retain Stop, both flights, replay and timing results.
   Test viewer exit, connection loss and restart. A saved-run review alone
   cannot verify this sequence.
3. Confirm the linked HELIX design and its mesh in SKYFALL, live flight
   and replay. Verify visual alignment, weather, controller handling and
   Mission Planner independently. Keep aircraft accuracy marked
   `estimated-unvalidated` pending measured-data correlation.

## Development history through 2026-11-14

## Current direction — one simulator for HELIX design testing

The user requested complete SKYFALL/Cayley integration through one unified UI,
with engineering realism and the quality of the flight experience developed
together. The [unified simulator plan](UNIFIED_SIMULATOR.md) defines the delivery
sequence and acceptance criteria. The first interface increment adds reference
aircraft to the main flight controls and embeds the cockpit. Continuous source
piloting, shared rendering, persistent aircraft projects and model integration
subsequently landed in [#499](https://github.com/Project-Oxcart/Project-Oxcart/pull/499),
[#500](https://github.com/Project-Oxcart/Project-Oxcart/pull/500),
[#501](https://github.com/Project-Oxcart/Project-Oxcart/pull/501), and
[#502](https://github.com/Project-Oxcart/Project-Oxcart/pull/502).
The [acceptance harness](https://github.com/Project-Oxcart/Project-Oxcart/pull/498)
is also merged. These are software milestones: interactive Unreal rendering
and physical-controller operation are not verified by the merge or by a
headless regression run.

The November 7 roadmap and recorded acceptance history below remain the basis for
the native flight, evidence and physics work in that sequence.

**Mission/flight ownership closeout (2026-11-07).** [The handoff boundary](FLIGHT_OWNERSHIP.md) now places mission and flight input authoring, screening execution, wave studies and native flight in SKYFALL. HELIX retains design/CAD checks, immutable export and historical evidence. This closes application ownership; installed acceptance and physical flight qualification remain separate gates.

Build from the existing native Windows **ArduPlane → OXCART JSON bridge →
JSBSim → Unreal + Mission Planner** stack. JSBSim owns aircraft dynamics;
ArduPilot owns flight control; Unreal displays the state. Keep the existing
52-byte pose protocol and immutable vendor snapshot until an explicit versioned
adapter is needed. Simulation implementation lives inside `skyfall/`. The explicitly authorized PRISM migration also adds PRISM export/receipt controls; unrelated design and external-tool code stays in place.

## November 7 priority: mission-profile ownership

The user requested transfer of HELIX's mission-profile tab and data authority to
SKYFALL. [First increment](MISSION_PROFILE.md): eight inherited flight/mission
controls in Engineering, configuration-aware persistence in the SKYFALL working
project, and retirement of HELIX authoring controls. Frozen source projects and
legacy readers remain compatible. Profile inputs, prescribed mission schedules,
native scenarios and flight-assessment limits have explicit separate scopes until
reviewed mappings are implemented. Follow with geometry-revision rebinding, then
schedule/assessment and native-route mappings. Windows desktop acceptance is pending.

## Previous delivery: Cesium increments 1–3

[Cesium environment workflow and Windows gate](CESIUM_ENVIRONMENTS.md) adds
optional UE 5.7 / Cesium 2.31.0 scenery, nominal China Lake and Dorothea Dix Park
presets, shared geographic position/heading/mission markers, explicit visual
ellipsoid height, session token entry, streamed-view status, frozen scene
settings and owned Unreal replay in the unified application. Local scenery
remains selectable. PR #309 is merged; the user confirmed working flights at
China Lake and Dorothea Dix Park. This is user-reported integration acceptance,
not independent terrain/contact or aircraft-model qualification.

PR #303's SITL auto-connection and Stop/reconnect were user-confirmed before
merge. Keep that connection-only workflow independent of the Cesium viewer.
The waypoint miss and aircraft model qualification remain open.

Next after the two-site Windows gate:

1. Correlate ArduPlane logs and recorded truth for the known waypoint miss;
   retain existing acceptance thresholds.
2. Add geographic fence overlays and verified fence upload, followed by a
   second recorded simulated vehicle and separation observations.
3. Qualify terrain elevation/contact and sensor inputs independently of camera
   tile loading. Streamed Google scenery remains a visual layer.

## Established baseline

PR [#251](https://github.com/Project-Oxcart/Project-Oxcart/pull/251) merged at
`c1b923b7bc739a174794c178d4261c8ce18baad0`. User verification covers native
ArduPlane startup, a UE 5.7 reference-viewer build, 15 native Windows tests
(one symlink-permission skip), a full automatic takeoff/route/landing/disarm,
and a Mission Planner TCP connection. The completed Windows run recorded
8,176 poses over 136.250839 simulated seconds. This proves a working integration
example; it does not qualify the estimated aircraft model.

An earlier viewer exit remains unexplained. The autopilot also reported a
waypoint passed at 110 m. These are retained observations, not silently marked
resolved by a subsequent completed flight.

R1 merged in PR [#262](https://github.com/Project-Oxcart/Project-Oxcart/pull/262).
Windows verification at `f83a3f9` passed 140 tests with three platform/permission
skips. The saved flight passed 10/11 example-profile checks; ordered gates failed
at gate 2. Gates 3–4 stayed blocked. Final recorded LAND distance was 6.996 m.
The limit failure remains evidence to investigate, not a reason to relax limits.

R2A merged in PR [#265](https://github.com/Project-Oxcart/Project-Oxcart/pull/265)
at `f137af3f0287fac5e5aa8cc5806ae41ca6db4707`. Windows tests at `c684d03`
passed 165 tests with three expected skips. The user supplied consistent event
journals for completed missions and Stop/restart, then confirmed the deliberate
viewer-close test passed before merging. Detailed output for that final trial
was not supplied; retain it as user-reported acceptance, not an independently
inspected failure journal. The earlier unexplained viewer exit and the model's
waypoint miss are not retroactively resolved by these lifecycle checks.

R2B merged in PR [#275](https://github.com/Project-Oxcart/Project-Oxcart/pull/275)
at `7f8274d0888eaf7647731547c61bb837afcaa2b8`. The supplied Windows campaign
completed its scheduled Stop and both full missions with all integration checks
passed and no issues. Both flights retained only the ordered-waypoint failure.

## Ordered delivery plan

| Increment | Build on | Deliverable | Acceptance evidence |
| --- | --- | --- | --- |
| R1 — Recorded flight assessment (merged) | Existing inspector, telemetry and resolved OXCART mission; PRISM contracts/tests | Versioned limits, ordered spatial waypoint gates, final LAND-position error, timing/envelope checks, CLI/desktop and separate report export | Local Linux and Windows suites, installed-wheel smoke and saved Windows assessment recorded in #262 |
| R2 — Repeatable native acceptance | Existing supervisor/mission adapter, legacy connectivity/mission tests; ArduPilot AutoTest | Structured MAVLink mission/arm/mode events with host receipt timing and pose-age context, process exit diagnostics, repeated trials, live-replay registration and Stop/restart | Successful and interrupted Windows runs; connection loss, early viewer exit and restart leave explicit evidence and no owned processes/ports behind |
| R3 — Aircraft input authority | Existing JSBSim generator, STL/CAD tools and AeroSandbox estimator; read-only PRISM exports | Versioned airframe-data adapter: measured mass/CG/full inertia, geometry reference quantities, control signs/travel/rates, installed thrust maps and bounded aero tables | Explicit SI/frame/origin conversion; no extrapolation; rotated/inertia/sign fixtures; provenance and domain visible in each run |
| R4 — Numerical verification | Existing trim/thrust/glide, spin and yaw probes; PRISM analytical tests; NASA NESC atmospheric cases | Owned headless benchmark runners around the existing JSBSim model path; step-size refinement and reproducible cases | Independent analytical/reference solutions at declared tolerances; solver verification kept separate from aircraft correlation |
| R5 — Environment and sensors | Existing bridge wind and ArduPilot SIM parameters/JSON protocol | Seeded gust/turbulence; sensor noise/bias/delay/dropout; explicit wind/frame/gravity conventions and fault schedules | Repeatability, clock/reset/loss handling and estimator response; verify each parameter affects this external JSON backend |
| R6 — Terrain, assets and cameras | Existing STL overlay, reference level and interpolation | Georeferenced terrain adapter, ground-height/contact interface, camera modes, optional Cesium scenery and separate UE 5.8 trial | Visual/dynamics origin match; physics queries independent of camera tile culling; identical 5.7/5.8 recordings/scenes compared |
| R7 — Validation campaigns | R1–R6 evidence and qualified measured inputs | Maneuver libraries, parameter sweeps, uncertainty reports and bench/wind-tunnel/flight-data comparison | Predeclared trajectory/rate/acceleration/control/energy residuals by envelope; unsupported conditions remain unvalidated |
| R8 — Distribution and projects | Proven native adapters and OXCART data contracts | Reproducible Windows installer/runtime manifests, reusable airframe/scenario projects and headless campaigns | Clean-machine installation, versioned migrations and package verification; independent apps remain independently usable |

R3 can prepare data contracts while R2 is checked locally. Flight qualification
depends on measured inputs and R4/R7 evidence, not visual detail or agreement
between implementations sharing assumptions. Do not retune tolerances merely to
turn an existing failure into a pass.

## Reuse decisions

- **Use now:** native OXCART stack, its existing AeroSandbox VLM estimator, and
  PRISM's input/evidence conventions. PRISM supplies frozen design/evidence handoffs. Its Internal Simulation tools now have a SKYFALL-owned migration; PR290 retires the old PRISM workspace while preserving shared design math and historical readers. Windows acceptance of the combined change remains pending.
- **Next offline data:** NeuralFoil section estimates retaining confidence/coverage;
  existing OpenVSP and WHISPER exports. AeroSandbox is already in the estimator.
- **References:** NASA NESC, ArduPilot AutoTest, LADAC and c4dynamics. Their
  existence does not validate this aircraft.
- **Later when justified:** MCAP multi-stream recordings,
  OpenUSD/Omniverse scene/sensor interchange, usd-brep CAD interchange and
  preCICE offline aeroelastic coupling.
- **Separate study modes:** The transferred PRISM plants, sizing tools and alternative
  autopilots do not replace the real-time native chain.

## Immediate local gate

**R2A (merged):** [structured flight observations](FLIGHT_EVENTS.md), process
exit/cleanup evidence, source-specific MAVLink receipt and timestamped waypoint
diagnostics. Host receipt alignment is not synchronized message generation time.

**R2B (merged):** [repeated native campaigns](NATIVE_CAMPAIGNS.md). One
scheduled Stop followed by repeated fresh automatic flights, frozen scenario and
limits, per-trial saved-file/event/child/port checks, and separate lifecycle and
flight-profile results. The user supplied a passing Windows integration campaign.

**Current viewer increment:** [OXCART video parity](VIEWER_PARITY.md), following
the user's reference clip. Restore native HUD flight context using observed
ArduPlane messages, add direct camera keys, correct scenery instance scale and
reuse saved configuration for the required viewer rebuild. Windows compilation
and visual comparison remain the acceptance gate; this does not close R2 or R6.

**Next within R2:** controlled viewer-fault campaigns and live/replay registration;
use the repeated trajectories and mission observations to investigate the route
miss. R2 is not closed by a campaign that runs correctly but fails flight limits.
Retain verified UE 5.7 until a separate 5.8 comparison passes. No GitHub Actions;
continue local checks and `[skip ci]` commits.

Sources: [repository audit](OXCART_REUSE_AUDIT.md),
[ecosystem research](ECOSYSTEM_REVIEW.md), [validation record](VALIDATION.md).

## Current priority: local SITL

PR290 and PR299 are merged. Flight, Mission setup, Engineering and Run review
share one desktop. Windows acceptance of the new demo modes and the existing
waypoint-profile finding are tracked separately from PR merge status.

| Order | Delivery | Completion evidence |
| --- | --- | --- |
| 1 · Implemented here | Connect SITL from Flight or the CLI. Launch local ArduPlane and JSBSim, observe a vehicle heartbeat and a pose, and autoconnect Mission Planner. Preserve upload ordering during Start flight. | Real loopback protocol and process-fixture tests plus JSBSim smoke. Windows gate: two connect/Stop cycles, visible GCS telemetry and a normal mission, with the run directories retained. |
| 2 · Implemented first check | Validate the steady-wind velocity convention against saved free-flight truth. Exercise calm and opposing three-axis winds using the existing JSBSim bridge. | Inspect maximum/RMS speed residual, model and truth hashes and sample count. Ground-only or malformed recordings are inconclusive. |
| 3 · Next build | Diagnose the ordered-waypoint miss. Add local DataFlash discovery and clock alignment to Run review, overlay active mission item and estimator state on the SKYFALL ground track and altitude trace. Reuse ArduPilot WebTools to cross-check selected events. | Two fresh runs with the same firmware/model/profile hashes. Quantify gate 2's closest eligible approach and altitude error; retain unmatched timestamps and existing limits. |
| 4 · Controlled SITL campaigns | Add one steady-wind perturbation, one GCS-loss case and one sensor-loss case. Use ArduPlane AutoTest as the behavioral reference. | Record requested stimulus, observed application, mode transitions, recovery and resource cleanup. Mark an unsupported JSON-backend stimulus inconclusive. |
| 5 · Numerical and aircraft inputs | Run the NASA/SimuPy verification cases. Map reviewed engineering and UIUC section data to coefficient tables with explicit units, frames and domains. | Independent reference residuals, timestep refinement, measured mass/inertia and installed EDF thrust data with provenance. |
| 6 · HITL | Introduce hardware only after the local SITL cases and their limits are reproducible. | Separate plan for board identity, I/O routing, real sensor calibration, latency/jitter, failsafes and bench acceptance. |

See the [connection workflow](SITL_CONNECTION.md) and [upstream source decisions](ECOSYSTEM_REVIEW.md#sitl-resources-reviewed-on-november-4-2026).

## 2026-11-07 fidelity implementation increments

Aircraft definitions, bounded native tables, timestep comparisons, native weather/sensor effects, local terrain clearance and reference CSV correlation now have owned implementations. See [the six-area completion boundary](ENVIRONMENT_CORRELATION.md#completion-boundary-for-the-six-part-effort). This does not close R2 waypoint diagnosis, qualify aircraft data, or establish Windows/Unreal/sloped-contact acceptance. The next terrain step needs a native ground-normal callback; measured aircraft data is required before R7 correlation can establish accuracy.

## Historical surface-weather increment

Frozen Open-Meteo ERA5 hourly snapshots now drive native wind and atmosphere with offline replay and explicit provenance. See [historical weather](HISTORICAL_WEATHER.md). Surface conditions are held constant; upper-air profiles and real-flight validation remain open.


### Offline archived-hour review

The environment workbench now compares all 24 retained ERA5 surface samples and
stages a selected hour without re-fetching or manual JSON editing. Effective wind
and atmosphere values are visible before Apply. This does not add temporal or
upper-air interpolation; the frozen sample approximation remains explicit.


### Responsive weather-file import

Offline snapshot loading and validation no longer block the desktop event loop.
Cancellation and stale draft/scenario guards keep delayed reads from replacing
newer work. This is a desktop lifecycle improvement, not a change to atmospheric
fidelity, native flight acceptance or unified engineering model mappings.
