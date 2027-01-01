# SKYFALL roadmap

## Standalone build plan · 31 December 2026

**Keep the combined Windows release on hold.** The implementation stack
now covers F–K and part of L. The release gates below still apply. For measured results,
repeatable commands and outstanding verification see the
[viewer performance guide](VIEWER_PERFORMANCE.md). Run integration on
the exact merged revision before distributing it.

### Follow-up work · 31 December 2026

The current Windows candidate is stacked on #28. The editor remains the
default. Keep CPU-intensive regressions separate from performance runs.

| Work | Candidate changes | Decision |
| --- | --- | --- |
| 1 · First flight | #29, #33, #36. Retry Windows file contention, track mailbox stalls, finish the terrain grid before Fly and allow 24 stable ticks. | All four normal-shadow 1440p intervals passed once. Keep first-flight timing open because the flat control still starts slowly. |
| 2 · Terrain | #30, #33. Limit fine tile generation to 12 rows per tick and update equal-resolution sections in place. | Both surfaces passed the 4 km real-time and 60 km accelerated tracks. Repeat the entire 60 km at 1× and inspect seams and camera clearance. |
| 3 · Standalone viewer | #31, #34, #37. Stage a Win64 Development game, require dynamically loaded assets and verify the archive on launch. | On AC all 12 graphics windows and 20 restart windows passed. Keep the earlier startup and shutdown failures in the record. Compare matched cold and warm starts before changing the default. The game remains a local build. |
| 4 · Physical pilot | Deferred at the owner's request. | Leave TX16S calibration, channel direction, disconnect and handover checks to a hardware session. |
| 5 · Phase L | #32, #35, #38, #39. Compare installed sources and viewer identities, record power conditions, checkpoint each result and run native math under Visual Studio. | Keep combined acceptance open for SITL, registered VALINOR, presentation, endurance and independent model validation. |

**Next run order**

1. Keep the AC power and GPU samples with every comparison. Run matched
   editor and packaged cold and warm starts. Complete the full 1× terrain
   comparison, the 600 s desktop flight and replay and the display capture.
   Recheck the five clean restart cycles on the integrated revision.
2. Repeat the [desktop SITL checks](WINDOWS_VALIDATION.md#check-sitl-startup)
   with the fixed-wing stream completion change. Both Cygwin autopilots
   reported live disarmed heartbeats on Windows. The original fixed-wing
   rendering check failed during cleanup. Two recorded replays passed.
   Verify all six live workspace and replay intervals in one process, then
   check Mission Planner and the stock EDF campaign with scheduled Stop,
   two automatic missions, replay and port release.
3. Register the tool in a development VALINOR feed, then repeat the HELIX
   handoff, edit during save, freeze, resume, Stop and reopen through the
   host. Record linked airframe revisions and overrides.
4. Rebuild from the integrated revision before qualification. Keep
   presentation timing, real controller input and physical correlation
   independent of the offline software checks.

### F–K candidates

| Candidate | Change | Next decision |
| --- | --- | --- |
| [F · #22](https://github.com/jcricha007/SKYFALL/pull/22) | Keep each finish interval and trace stop, receipt, exit and port release. Flag ticks over 100 ms separately. | Requalify all 20 windows with the final viewer. Inspect any failed window even when exit passes. |
| [G · #23](https://github.com/jcricha007/SKYFALL/pull/23) | Acknowledge the last pose before reporting. Rebase after deliberate resume and record both input and native clocks. | Compare physical TX16S samples with the simulated reader and measure display latency separately. |
| [H · #24](https://github.com/jcricha007/SKYFALL/pull/24) | Trace launch milestones and reuse exact aircraft bytes and transforms in a bounded cache. | Run five isolated cold and warm pairs, then compare staged game and editor. |
| [I · #25](https://github.com/jcricha007/SKYFALL/pull/25) | Skip hidden plots, reuse canvas items, review imports in the worker and enforce the frame limit. | Check the moving chart timing during the full desktop endurance trial. |
| [J · #26](https://github.com/jcricha007/SKYFALL/pull/26) | Capture Insights, move the camera and check requested versus observed viewport dimensions. | Collect presented intervals and VRAM separately before selecting a graphics preset. |
| [K · #27](https://github.com/jcricha007/SKYFALL/pull/27) | Derive camera clearance from the mesh, interpolate controls and stream local terrain. | Inspect visual seams, replay alignment, rotor clearance and weather. Keep contact validation separate. |

The earlier audit compares [main at #14](https://github.com/jcricha007/SKYFALL/commit/88d7a46a3309f0be870dcf55540e7562ec39eb43)
and the combined [#20 candidate](https://github.com/jcricha007/SKYFALL/commit/2e04109e08b47dda145127025929ac86f33b3a1b).
The original measurements remain the pre-change baseline. The follow-up
includes rolling chart data, series and pilot probes and packaging checks.

See the [performance audit](PERFORMANCE_AUDIT.md) for measurements,
code locations, reproduction steps and limits. The [workspace guide](FLIGHT_WORKSPACE.md)
covers simulator operation. The [Windows checks](WINDOWS_VALIDATION.md)
cover the separate EDF campaign. Earlier plans are retained below as history.

### What shipped to main and what still needs evidence

| Track | Implemented on main | Additional candidate work and remaining checks |
| --- | --- | --- |
| A · Desktop and viewer | #4–6, #11, #14. One docked Unreal process, CAD swaps, separate mesh and frame readiness, per-flight finish receipts and replay checks. | #17 updates the desktop and HUD. Prove clean exit and immediate restart under repeated load. |
| B · Fixed wing | #7. Installed propulsion, contact, control and stability data with source checks. | #18 adds the HARDHOME FW05 visual reference. #19–20 add fixed-wing Freeflight and local USB or keyboard controls. Validate the physical TX16S and aircraft-specific inputs separately. |
| C · Rotary wing | #8, #13. Rigid-body flight, drive dynamics and optional ArduHeli feedback with synchronized servo timing. | #15–16 add hover balance, revision-bound mass data and response comparisons. Verify a matching plant, hover behavior and feedback against independent evidence. |
| D · Visuals and replay | #9, #11, #14. Mapped parts, rotor angles, pinned replay, geographic mission handoff and rendered generation checks. | Align surface motion, camera and body time. Test geographic weather and terrain separately from the local field. |
| E · Studies | #10. Bounded response trials, revision comparisons and residuals. | Keep numerical verification and independent aircraft correlation open. |
| VALINOR | #12. Standby viewer and portable fixed and rotary snapshots. | Exercise the registered tile, save failure and recovery, host focus, Stop and reopen with the updated tool. Staging alone covers only the bridge. |

### Acceptance checks in delivery order

The acceptance targets below are proposed engineering goals. Preserve the
existing evidence requirements, including every active frame, while
collecting the additional measurements.

#### F · Catch hitches and make restart reliable

1. **F1 — Separate the results of each check.** In the workspace checker,
   keep the receipt for every flight and replay. After the writer exits,
   evaluate each complete interval even if shutdown failed. Record the
   stop request, EndPlay receipt, PID exit, port release and any forced
   action with monotonic timestamps. Keep the overall verdict failed on a
   lifecycle failure. Report p99 and maximum tick as well as p95. Add a
   separate investigation flag for ticks over 100 ms. Test a synthetic
   400 ms stall with fresh telemetry, a slow final sample and a missing
   receipt. Never let a missing or mismatched receipt count as a pass.
2. **F2 — Find and fix the wait after EndPlay.** Trace the owned editor
   process, dock teardown, outstanding worker activity and shutdown waits.
   Reproduce a slow exit with a valid receipt, a hung process, an early
   exit, a bad receipt and a lost viewer. Preserve bounded cleanup. Avoid
   widening the timeout to hide a failure.
3. **F3 — Reproduce the Vulcan stall.** Replay the same case, trace the
   live flight around 6–8 s and compare the game, render, GPU and sender
   timelines. Repeat under matched load. Retain the trace even on a p95 pass.
4. **Exit check.** Run five consecutive open → DF-01 → replay → Vulcan →
   replay → close cycles. Require one owned PID per cycle, a single stop
   request, verified frame count, zero exit code, released ports, and a
   working immediate restart. Record both typical and slowest close.
   For the same five cycles, require all 20 timing windows to pass and
   no active tick over 100 ms before clearing the hitch flag.

#### G · Consistent pilot response and recording

- **G1 — Separate pause from packet loss.** Add versioned pause and resume
  events bound to the flight and aircraft generation. Rebase interpolation
  on the first fresh sample after explicit Resume. Keep the aircraft still
  while paused. Preserve the 52-byte pose format and the existing raw timing
  verdict. Report pause-aware timing separately. Unknown gaps still fail.
- **G2 — Finish the final pose promptly.** Hand off the last sample before
  expensive reporting, or compute equivalent aggregates incrementally.
  Preserve validation of saved data, final-frame acknowledgement, errors,
  Stop and replay hashes. Check 10 s, 60 s and 600 s recordings. Compare
  every summary field with a fresh read. Target under 100 ms from final
  sample to finish request on the reference system.
- **G3 — Measure the whole control path.** Timestamp WinMM read, accepted
  command, JSBSim application, pose send, receipt and render selection.
  Measure display latency independently. Test neutral drift, directional
  inputs, a 2 s pause, focus loss, reconnect and wrong-device rejection
  with simulated inputs and a real TX16S. Keep the 350 ms input watchdog
  and deliberate throttle handover. Require an explicit resume and no
  catch-up jump.

#### H · Startup and aircraft switching

- Mark desktop usable, engine start, window attached, listener up, mesh
  accepted, first ready generation and first live pose. Compare at least
  five launches with a fresh isolated cache and five with a reused cache.
  Record power mode, background load, device, engine build and actual
  viewport. Keep the working user cache intact.
- Compare the current editor launch with a cooked Windows viewer using the
  same assets, camera and transport. Check installed package size, missing
  assets, startup and exit. Preserve standalone launch and VALINOR standby.
  Target a 30% reduction in median warm time to ready against a matched
  baseline, with no regression on the slowest run.
- Profile mesh decoding, normal generation, part partitioning and upload.
  Test a bounded cache keyed by geometry, CG, scale, part mapping and
  viewer version. Retain selection checks and generation-specific
  readiness. Target p95 under 2 s for 20 alternating preset swaps after
  warmup. Reject stale results during rapid changes.

#### I · Desktop responsiveness and long sessions

- Skip hidden plot construction. Update visible charts with pixel-bounded
  samples that preserve peaks. Reuse canvas items. Keep full flight
  recordings, source identity, and the existing review history.
- Profile CAD review, parameter calculation and validation before moving
  pure computation off Tk. Apply only the current revision on the UI
  thread. Keep Stop, disconnect and stale-input handling responsive.
- Measure redraw, event-loop gaps and input polls during a ten-minute
  flight, replay, resize and tab changes. Proposed targets are p95 below
  8 ms per visible draw, zero hidden redraws, p95 poll intervals below
  35 ms and no spurious watchdog pause. Track memory, queue depth and
  handles over repeated cycles. Make telemetry limits explicit before a
  long session can silently exhaust them.

#### J · Frame pacing and graphics quality

- Capture game thread, render thread, GPU and presented-frame timing for
  each aircraft. Hold camera, route and weather constant. Compare embedded,
  1920 × 1080 and 2560 × 1440 **rendered** resolutions. Track p50, p95,
  p99, worst hitch, VRAM and frames over 33.34 ms. Include a continuously
  moving camera and a mesh swap.
- Use the trace to choose the first optimization. For CPU stalls, inspect
  mesh creation, packet processing, repeated mailbox reads and metrics
  flushes. For GPU pressure, compare shadows, materials, terrain detail
  and vegetation density one at a time. Preserve the timing evidence.
- Define a 60 Hz preset only after measuring presentation. Proposed 1080p
  reference goal is p95 presented interval ≤18 ms and p99 ≤33.34 ms,
  with zero missing terminal poses. Publish measured limits for higher
  resolutions. Keep existing actor-tick and pose-age requirements.

#### K · Flight visuals and world coverage

- **Aircraft and camera.** Give each airframe checked FPV and chase anchors,
  clipping clearance and an adjustable field of view. Sample mapped controls,
  rotor angles and body attitude on one rendered timeline. Compare fixed
  camera shots and part transforms at matched timestamps in flight and
  replay. Keep the HARDHOME preview local and visual only.
- **Terrain and atmosphere.** Test a full ten-minute straight-out flight
  and a return across tile boundaries. Compare streamed local tiles and
  distance-based detail with a low-cost fallback. Look for seams, horizon
  gaps, stutter and camera clipping. Test clear, rain, snow, cloud and
  missing-tile cases. Measure the separate Cesium path before considering
  feature parity. Visual terrain requires independent contact validation
  before it can affect physics.

#### L · Combined release evidence

Repeat F–K on an integrated, clean checkout and installed wheel. Keep
independent verdicts for the following checks.

- Run the [stock EDF campaign](WINDOWS_VALIDATION.md#run-the-stock-edf-simulation-campaign)
  with scheduled Stop, two fresh automatic SITL flights and replay.
  Preserve mission, lifecycle and timing verdicts. Exercise lost links
  and restart. Verify ArduPlane, optional ArduHeli and Mission Planner
  independently with the required runtime installed.
- Open new and existing projects through the [registered VALINOR tool](../integration/valinor/README.md).
  Test save retry, edits during upload, freeze and resume, Stop and reopen.
  Check a [linked HELIX aircraft](LINKED_AIRFRAME.md) for matching geometry,
  units, CG, mass, overrides and revision through replay. Keep controller
  bindings and runtime paths local.
- Compare supported envelopes with independent measurements and predefined
  tolerances. Keep provisional inputs labelled `estimated-unvalidated`.
  Treat bridge tests, visual quality, controller operation and physical
  model accuracy as separate results.

**Scheduling.** Start F1 first. The desktop work in I and the profiling
in H can proceed alongside G once timing is observable. Run local simulator
checks serially. Use J measurements to budget K. Keep binaries, raw logs,
host paths and project files outside Git. Retain the vendor snapshot,
viewer switches, legacy readers and VALINOR v1 contracts.

## Earlier build plans and decision history

The entries below preserve prior acceptance gates and project history.
For current priorities and runtime versions, use the plan above.

### Standalone build plan · 29 December 2026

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

### Historical Windows release checks - 2026-12-20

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

### Development history through 2026-11-14

### November direction — one simulator for HELIX design testing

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

### November 7 priority: mission-profile ownership

The user requested transfer of HELIX's mission-profile tab and data authority to
SKYFALL. [First increment](MISSION_PROFILE.md): eight inherited flight/mission
controls in Engineering, configuration-aware persistence in the SKYFALL working
project, and retirement of HELIX authoring controls. Frozen source projects and
legacy readers remain compatible. Profile inputs, prescribed mission schedules,
native scenarios and flight-assessment limits have explicit separate scopes until
reviewed mappings are implemented. Follow with geometry-revision rebinding, then
schedule/assessment and native-route mappings. Windows desktop acceptance is pending.

### Previous delivery: Cesium increments 1–3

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

### Established baseline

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

### Ordered delivery plan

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

### Reuse decisions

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

### Earlier local gate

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

### Earlier priority — local SITL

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

### 2026-11-07 fidelity implementation increments

Aircraft definitions, bounded native tables, timestep comparisons, native weather/sensor effects, local terrain clearance and reference CSV correlation now have owned implementations. See [the six-area completion boundary](ENVIRONMENT_CORRELATION.md#completion-boundary-for-the-six-part-effort). This does not close R2 waypoint diagnosis, qualify aircraft data, or establish Windows/Unreal/sloped-contact acceptance. The next terrain step needs a native ground-normal callback; measured aircraft data is required before R7 correlation can establish accuracy.

### Historical surface-weather increment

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
