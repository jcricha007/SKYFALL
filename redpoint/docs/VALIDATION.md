# Validation evidence — REDPOINT 0.1.0

## Original baseline validation (`2cceaa6`)

Environment: Linux x86-64, Python 3.12.14, JSBSim 1.3.3, pymavlink 2.4.50,
NumPy 2.3.5, PyYAML 6.0.3, pytest 9.2.0.

| Check | Result |
|---|---|
| `python -m pytest -q` | 33 passed |
| `python -m build --no-isolation` | Wheel and source distribution built |
| Install built wheel to a clean target directory with `--no-deps` | Passed |
| Run engine smoke from that installed package | Passed; source modules not used |
| Native JSBSim HOLD → RAMP → FLIGHT | Passed |
| Worker UDP servo/reply integration, duplicate frame, uint32 rollover | Passed |
| Source snapshot blob hashes against original repository manifest | All 12 match |
| Invalid scenario/physical input and corrupt wire packet rejection | Passed |
| Mission request/ACK/count logic with protocol fixtures | Passed |
| Missing/early-exiting SITL, busy ports, child cleanup | Passed |
| Recorded state replay and timestamp rejection | Passed |

The installed-wheel smoke recorded 251 poses over 5.004 simulated seconds, reached
phases 0/1/2 and wrote truth, logs, provenance and report. This intentionally uses
full throttle with neutral controls for a short engine check; the resulting speed
and altitude are **not** aircraft-performance validation. No real autopilot was
involved in that smoke run.

The UDP integration test starts the actual REDPOINT worker with JSBSim, sends
binary servo packets over localhost and checks returned state timestamps. The
mission protocol fixtures exercise request/ACK/error paths; they do not emulate
ArduPlane flight dynamics or certify an autopilot mission.

## Windows verification report and fixes

The user's first Windows run at commit `2cceaa6`, using Python 3.12.10, reported
**29 passed, 3 failed, 1 skipped**. The failed test block stopped before the
separate CLI smoke and desktop checks ran. The failures were:

- Git's CRLF checkout conversion changed snapshot byte hashes. Converting the
  original generator to CRLF reproduces the exact reported SHA. New checkouts
  now preserve snapshot bytes through REDPOINT-local attributes; older CRLF
  checkouts are verified against the original LF blob without changing files.
- Telemetry forwarding used the receiving socket to send to an absent Unreal
  viewer. Winsock reported WinError 10054. Recording now receives on its own
  socket; optional visualization outputs have separate senders and tolerate
  only connection-reset/refused errors. Other socket failures remain visible.
- A port was still occupied immediately after worker termination (WinError
  10048). Shutdown now requests normal worker cleanup before forced termination.
  Port preflight also allows a bounded release interval and identifies the
  endpoint if it remains unavailable. The Windows rerun must confirm this fix.

After these changes, the local Linux suite reports **43 passed** (Python 3.12.14,
pytest 8.4.2). Regressions cover CRLF provenance and tamper rejection, actual Git
checkout with `core.autocrlf=true`, an absent viewer, injected Winsock reset/refused
errors, unrelated socket-error propagation, receiver/sender closure, graceful
worker stop, transient port release and occupied-endpoint diagnostics.

The updated wheel/source build and installed-package smoke also passed locally;
the smoke again recorded 251 poses and phases 0/1/2 from the installed wheel.
No GitHub Actions workflows are added or dispatched. Existing automatic workflow
path filters exclude REDPOINT; fix commits and the PR title also use `[skip ci]`.
This PR remains a draft until the user reports successful Windows tests and
desktop verification on the updated head. **Windows success is not yet claimed.**

The underlying platform behavior is documented in the primary references:
[Winsock recvfrom](https://learn.microsoft.com/en-us/windows/win32/api/winsock/nf-winsock-recvfrom),
[Winsock closesocket](https://learn.microsoft.com/en-us/windows/win32/api/winsock2/nf-winsock2-closesocket),
and [Git attributes](https://git-scm.com/docs/gitattributes).

## Windows rerun and desktop review (`ed76d68`)

The user reran the Windows checks with Python 3.12.10 and reported **42 passed,
1 skipped**. CLI engine smoke completed with 251 poses, 5.004 simulated seconds,
and phases 0/1/2. Screenshots also show the Windows desktop rendering its tabs,
successful model preparation, and successful desktop Engine smoke with the same
251-pose report. Setup reported available ports and a missing ArduPlane path.
Start mission therefore did not run an autopilot mission; this is a setup
dependency, not evidence of an end-to-end flight.

Desktop review revealed two additional application bugs before merge: a fast
smoke run retained only the latest pose between UI ticks, leaving the history
chart blank; the Stop button captured the initial event instead of the active
task's event. The desktop now retains the full bounded history, redraws after
resizing, resets stale data/report context, and stops the current task.

Five real-Tk regression tests cover burst history and resizing, task-failure
reset, native desktop engine smoke with recorded/visible sample counts, replay
completion, the actual Stop button, and close during replay. The complete local
Linux suite passes **48 tests** using a local Xvfb display. No GitHub Actions are
used. The updated desktop needs a focused Windows rerun of these new checks and
manual review of the plots and Replay/Stop before this PR leaves draft.

The rebuilt package was also installed to a separate local target and launched
with the real Tk desktop. Its engine smoke completed with **251 recorded samples,
251 plotted samples and two history curves**; the rendered flight deck was
visually inspected. This is Linux desktop evidence, not a Windows rerun.

## Remaining validation

- Real ArduPlane SITL launch, mission upload/arm/AUTO, takeoff-to-landing flight.
- Mission Planner interoperability or disconnect/failsafe scenarios.
- Windows PowerShell Unreal setup/copy/build scripts.
- The latest desktop fixes on Windows, including charts, Replay/Stop and reopening.
- Unreal compilation, rendering, terrain registration or packaged distribution.
- Flight-data correlation, aero coefficient validation, terrain/contact accuracy,
  turbulence, sensor-error models or supersonic behavior.

These require the external runtimes and measured evidence listed in the roadmap.
The branch is an initial standalone source application, not a validated high-fidelity
release or a tested Windows executable distribution.

## Saved-run inspection increment

`redpoint inspect RUN` is a read-only consistency inspection, also available from
Events / results in the desktop. Regression cases include exact byte/mtime
preservation, stale standalone and embedded reports, changed model bytes, prepared
and failed runs, missing/malformed evidence, active/unknown lifecycle, nonfinite
and invalid pose fields, backwards clocks, empty recordings, cancellation and CLI
exit codes. Desktop coverage adds cancelled selection, repeat inspection and
malformed evidence recovery. Existing desktop/engine checks remain in the suite.

The cloud Linux run has no display/Xvfb: all six real-Tk cases are explicitly
skipped, not passed. Windows and native ArduPlane/Unreal acceptance are not run by
this increment. The attached pinned Windows script runs the full suite with a
normal Tk display and records its own JUnit counts and native JSBSim smoke output.
No Actions workflows are added or run. Inspection does not promote model fidelity,
authenticate the manifest, qualify packet gaps or establish a successful landing.

### Follow-up review, 2026-10-28

Corrected two inspection edge cases: a prepared run with a saved report but no
recording is inconclusive, and cancelling an active inspection displays STOPPED
instead of FAILED. Added regression coverage for both standalone/embedded orphan
reports and the actual desktop Stop control.

The corrected source passes **87 tests, zero skips**, including all seven real-Tk
cases with a temporary local Xvfb display. Wheel and source distribution builds
and compileall pass. The separately installed wheel completes a native JSBSim
smoke with 251 poses; inspection reports a matching model hash, consistent saved
evidence and no issues. These are Linux results. Windows acceptance of this
increment remains pending; expected full-suite result is **86 passed, 1 skipped**
(the named POSIX-only process fixture). No GitHub Actions were run.

## ArduPlane built-in dummy-flight increment — 2026-10-28

This uses the official ArduPlane 4.7.2 Linux x86_64 binary, pinned by SHA-256 in
`resources/dummy-runtime.json`, with built-in `plane-elevrev` dynamics. It does not
validate the custom JSBSim aircraft or Unreal rendering.

- Full suite: **94 passed, zero skips**, including all seven real-Tk tests under a
  temporary local Xvfb display. Windows expectation: 92 passed, two named POSIX
  executable skips; use `pytest -q -rs -s` because of the recorded capture issue.
- Wheel + sdist builds, compileall and shell syntax check passed.
- Real-time native SITL mission: **3,340 poses**, 166.94 s recorded trajectory,
  max AGL 71.523 m, all seven mission items observed, touchdown sink 0.474701 m/s,
  final groundspeed 0.211 m/s, final distance to landing point 16.536 m,
  normal auto-disarm; all demo mission acceptance checks passed.
- Accelerated 10x native SITL mission also passed. A separately installed wheel
  completed the flight and a real UDP listener decoded **3,340 packets**, matching
  all 3,340 recorded samples. This verifies the sender/wire, not Unreal rendering.
- Saved-run inspection of the real-time flight is consistent, model hash matches,
  and reports no issues. Poses are MAVLink estimated state, not JSBSim truth.

Unreal headers/runtime and Windows are unavailable here. The new UE project and
PowerShell entry points are source-reviewed but compilation, rendering, visual
axis/scale registration, Windows/WSL networking and user stop/restart acceptance
must be completed locally. `viewer_verified` remains false in backend evidence.
No Actions workflows were added or run; all application changes stay in redpoint/.

### Windows dummy flight confirmation and scenery correction — 2026-10-29

The user built and launched the viewer after the `8ddce43` header correction,
then ran the WSL launcher successfully after `1f69427`. In response to the
explicit visual-verification prompt, the user confirmed takeoff, route, landing
and a nonzero Unreal packet count. This is user-reported Windows/WSL/Unreal
integration evidence; no new run archive or detailed timing report accompanied
the confirmation. It does not qualify the custom JSBSim aircraft, terrain contact
or all replay/camera cases, and does not automatically change saved manifests'
`viewer_verified` fields.

The terrain was still absent around the visible runway in the supplied screenshot.
Source review found that generated scenery was owned by the hidden game-mode
actor. This correction moves it to a separate explicitly visible actor, with
registered instance components and startup visibility/material diagnostics.
The local Python suite passed again: **94 passed**, including real Tk under Xvfb.
It cannot validate this C++ rendering change. UE 5.7 compilation and a new terrain
screenshot remain local gates.

## 2026-10-29 — PR #251 alignment with the existing native Windows stack

Primary workflow is now `Configure-NativeFlight.ps1` / `Start-NativeFlight.ps1`:
reuse the installed Windows ArduPlane, pinned OXCART JSBSim generator/bridge/model,
copied JSBSim reference viewer and Mission Planner. The dummy/WSL workflow is an
optional integration fixture. Reviewed source blobs on current `main` still match
the immutable generator, model, bridge and six-file overlay snapshot.

Executed locally after these changes:

- **109 tests passed, zero skips**, including eight real-Tk desktop tests under
  Xvfb, native discovery/copy/activation guards, unchanged source/snapshot checks,
  GCS launch timing and owned-process cleanup. This is Linux execution, not a
  Windows PowerShell or Unreal compilation result.
- Wheel and sdist builds succeeded. A separately installed wheel applied the
  native overlay from packaged resources and completed the real JSBSim engine
  smoke. Its output reported `engine-smoke-completed`. The sdist includes both
  native PowerShell entry points and the native setup guide.
- Real **ArduPlane 4.7.2 → JSON bridge → JSBSim 1.3.3** mission at configured 1x:
  normal arm, armed AUTO, takeoff, progression through the four waypoints,
  landing/flare messages and automatic disarm. This used Linux ArduPlane with
  the custom EDF JSBSim model, not ArduPilot's built-in dummy dynamics. No Unreal
  or Mission Planner process was available in the container for this run.
- Output `.runs/native-jsbsim-mission`: **8,170 poses**, last simulated time
  **136.150833 s**, max AGL **40.150257 m**, max airspeed **44.116505 m/s**;
  final state `mission-ended`, mission status `disarmed`. ArduPlane reported
  distance from LAND point **7.35 m**. This establishes an executed integration
  example, not quantitative route/landing or model acceptance: one waypoint was
  reported passed at 110 m, and no trajectory-error tolerance was enforced.
- Read-only inspection: `consistent: true`, `model_hash_matches: true`, no issues.
  Subsequent socket preflight/tests passed after process cleanup.
- Runtime SHA-256: `6867c162941c6f5ed3e06db667561aa093413e186cbd5511ea444fc6854168f1`.
  Resolved model SHA-256: `b1e68b702857038d5083b9c623c568d31ddd950b5abbe317dd43964c3906aaa6`.

The real check exposed two compatibility defects in the existing REDPOINT mission
adapter. Uploading immediately after TCP startup returned mission ACK 4; waiting
for EKF readiness allowed accepted upload/count read-back. Normal arming then
reported `DO_LAND_START set and RTL_AUTOLAND disabled`. The adapter now includes
that optional RTL marker only when RTL autoland is enabled, preserving the AUTO
route's takeoff/waypoint/landing coordinates. It also gives normal arming a bounded
30-second readiness window and retains rejection diagnostics; a transient
`Gyros inconsistent` cleared on the successful run. No force-arm value, model
coefficient change or additional arming-check bypass was introduced.

Still to execute on Windows: runtime discovery, copy/build of the user's existing
reference project with the REDPOINT overlay adaptations, native Cygwin SITL flight,
Mission Planner connection after upload, visual live/replay registration and
stop/restart. The user previously verified the separate dummy/WSL viewer; that
is not verification of these new native adapters. The native build can depend on
local plugin/DLL/reference-project compatibility. PR #251 remains draft pending
that local check. No GitHub Actions were added, dispatched or rerun.

## 2026-10-29 — Windows dependency build and native path-length correction

User-reported Windows evidence:

- Native ArduPlane `--help` completed with exit code 0 when its complete output
  was captured. SHA-256:
  `8efc03f8c72433ef19db028f0c59a62ff3b48a67b680d94bed084b5e19fb798c`.
- JSBSim reference source `911b2d48ce934da183556983ec60b2069faa46fb` built its
  Release x64 dependency locally: `JSBSim.dll` (2,191,360 bytes) and `JSBSim.lib`
  (687,940 bytes). This does not verify the Unreal viewer itself.
- Native viewer setup reached UnrealHeaderTool successfully, then UnrealBuildTool
  5.7 rejected eight generated plugin action paths of 261–268 characters.

The workspace now uses `.runtime/n-<8-character-id>/viewer`, shortening the
longest reported path at the user's desktop checkout from 268 to 247 characters.
Windows preparation checks that known plugin action before copying. Existing
active configurations and failed copies are retained, and every new preparation
uses a fresh workspace. No engine relocation or Windows setting change is needed
to address the reported paths at this checkout location.

Local regression run: **103 passed, 8 skipped** (`python -m pytest -q -rs -s`);
the eight real-Tk desktop tests were skipped because this container has no display.
New tests exercise all eight reported action paths, the old path's rejection,
fresh workspace creation, and rejection before copy while retaining an active
configuration. Native Windows rebuild and the full flight/viewer/Mission Planner
check remain pending. No GitHub Actions were added, dispatched or rerun.

## 2026-10-29 — Isolate native discovery tests from installed Windows programs

The user's next native test run reported **14 passed, 1 skipped, 1 failed**.
The missing-prerequisites test passed an empty environment, which still allowed
discovery's default Program Files locations. Finding the user's installed Unreal
and Mission Planner correctly removed those programs from the missing list,
violating the test's assumption. The build did not run after that assertion.

The test now uses absent temporary Program Files locations and an explicit absent
reference-project path. The shared installation fixture also isolates Program
Files (x86) and verifies that the selected Mission Planner belongs to the fixture.
Production discovery and launcher behavior are unchanged.

Reproduced the original assertion locally with simulated host-default Unreal and
Mission Planner files. After the correction, ran the full suite with those
simulated installations still available: **103 passed, 8 skipped** (the desktop
tests require a display). This is Linux execution with redirected default-path
lookups, not Windows acceptance. Windows native tests/build remain the next gate;
no GitHub Actions were added, dispatched or rerun.

## 2026-10-29 — Native Windows baseline completed and PR #251 merged

Subsequent user evidence supersedes the pending native-build status above:

- Native setup tests: **15 passed, 1 skipped** (symlink permission).
- UE 5.7 reference viewer built all 27 actions successfully in 50.82 seconds
  with MSVC 14.38.33133 and Windows SDK 10.0.22621.0. The preference warning was
  nonfatal. Setup activated `.runtime/n-1c80d3d3/scenario.json`.
- Native automatic mission `.runs/20261030T013950.754476Z` uploaded/verified,
  normally armed AUTO, took off, progressed through waypoints, landed and
  automatically disarmed: **8,176 poses / 136.250839 simulated seconds**,
  peak AGL 40.150257 m and peak airspeed 44.116505 m/s. The autopilot reported
  7.35 m from LAND. The user subsequently confirmed Mission Planner connection.
- An earlier attempt ended when the required viewer exited at 124.200836 s;
  intentional closure versus crash is unresolved. A waypoint passage reported
  at 110 m is retained as an observed limitation, not route-accuracy acceptance.
- PR #251 merged at `c1b923b7bc739a174794c178d4261c8ce18baad0` as a working
  integration baseline. Replay/Stop/restart, quantitative assessment and model
  validation were not established by that merge.

## 2026-10-29 — R1 research and recorded-flight assessment

Reviewed all 66 public starred-repository entries, 17 selected READMEs, and
additional primary ArduPilot/NASA/MCAP/Cesium/NVIDIA documentation. Inventoried
the complete OXCART tree and read 74 selected original files, including PRISM
simulation/test code, without modifying those applications. All 12 immutable
vendor blobs still match the corresponding original sources. See the source
manifests under `docs/research/` for review coverage and hashes.

Added a read-only profile-based assessor over the existing recordings and
resolved mission, with CLI, desktop and PowerShell entry points. Tests exercise
ordered/altitude/phase gates, a synthetic 110 m miss, final-position geometry,
gaps/duplicate clocks/crash flags/airspeed, incomplete missions, malformed or
changing evidence, cancellation and non-overwriting export. These fixtures
verify assessment logic, not aircraft dynamics.

- **143 passed, zero skips** on Python 3.12/Linux, including ten real-Tk tests
  under a temporary Xvfb display. This includes the desktop pass/fail controls.
- Wheel and sdist built successfully. Verified packaged profile JSON, research
  inventories, guide and PowerShell wrapper. An isolated installed wheel wrote
  an example profile, completed real JSBSim engine smoke (251 poses), and
  correctly rejected it as evidence of a completed automatic SITL mission.
- No new native mission or Unreal rendering run was performed for this
  Python-only increment. The Windows PowerShell wrapper and the user's saved
  native recording still require local execution. No Unreal rebuild is needed.
- No aircraft-model fidelity promotion, runtime dependency, vendor modification,
  PRISM change or GitHub Actions run is part of this increment.

## 2026-10-30 — R1 merged; R2A mission/process observations

The user merged all REDPOINT PRs. PR #262 merged at
`95dce4143d56d82b1ca31d56b20d2c703b9ca298`; the user's Windows suite at
`f83a3f9` passed **140 tests, 3 skipped**. The saved native flight passed 10/11
example checks, with only one of four ordered gates passed. That failure remains
open; the model and limits are unchanged.

R2A adds a separate structured event journal, source-filtered mission observations,
process exit/stop evidence, cleanup diagnostics and timestamped waypoint analysis.
The existing OXCART bridge/model and native Unreal overlay remain authoritative.

- **168 passed, zero skips**, Python 3.12.14/Linux, including the ten real-Tk
  desktop tests under Xvfb. Regressions include real loopback MAVLink messages,
  heartbeat silence/cancellation, mocked viewer exits and cleanup failures,
  corrupt/missing event evidence, and real JSBSim engine Stop/restart.
- Two local full missions used the repository's pinned ArduPlane 4.7.2 Linux
  binary and JSBSim 1.3.3 with the default resolved mission. Both reached normal
  AUTO disarm and generated consistent 140-event journals. No Unreal viewer or
  Mission Planner was available in this Linux execution.
- The first post-flight restart probe exposed a server-side TCP shutdown issue.
  Closing/joining the owned keeper client before stopping SITL corrected it.
  The final complete mission followed immediately by two startup Stop runs
  produced consistent journals, reaped both children with exit code 0, and
  passed exclusive UDP/TCP port probes after each run. No reuse option or
  unrelated process termination was used.
- The full flight still fails only `ordered_waypoint_gates`. Its new event/pose
  evidence reproduces the item-3 advance at about 111 m horizontal error and
  1.65 m altitude; see [flight observations](FLIGHT_EVENTS.md). This is integration
  and diagnostic evidence, not controller or aircraft qualification.
- Wheel/sdist builds and isolated installed-wheel event inspection passed.
  The sdist contains the guide, PowerShell wrapper and regression tests.
  Installed-wheel JSBSim smoke produced 251 poses and a consistent event journal.
- Windows suite, PowerShell wrapper execution, native viewer-close/Stop/restart
  and new Windows event logs remain pending. No Unreal rebuild is required.
  All changes are inside REDPOINT; no vendor, PRISM, model/profile, workflow or
  runtime-dependency changes. No GitHub Actions were run.

Pinned SITL source commit: `fb773567896014da007bca58358704d4a0d8516f`.
Linux executable SHA-256:
`6867c162941c6f5ed3e06db667561aa093413e186cbd5511ea444fc6854168f1`.

## 2026-10-30 — R2A Windows acceptance and PR #265 merged

The user passed **165 tests, 3 expected skips** at `c684d03`. Native Windows
flight `20261031T000116.880469Z` completed normal landing/disarm and produced a
consistent 148-event journal with all four owned child exits recorded. Further
runs demonstrated an early Stop (`20261031T001645.749168Z`) followed by a complete
restart (`20261031T001708.895015Z`); both inspections reported no issues. Windows
exit code 1 after an explicit termination was recorded as cleanup, not an
unexplained process failure.

The first proposed viewer-close run was another cancellation. The user then
confirmed that the corrected viewer-close test passed and merged PR #265 at
`f137af3f0287fac5e5aa8cc5806ae41ca6db4707`. Detailed output from that final trial
was not supplied; its acceptance is user-reported. This does not resolve the
earlier unexplained viewer closure or qualify the aircraft/waypoint performance.

## 2026-10-30 — R2B repeated native flight campaigns

Added one-command scheduled Stop followed by repeated fresh automatic missions,
using the existing supervisor and unchanged model, bridge, mission and limits.
The campaign saves input identities and per-trial reports, checks process/port
cleanup, and separates integration status from flight-profile status.

- Final local suite: **195 passed, zero skips in 13.81 seconds**, Python
  3.12.14/Linux, including ten real-Tk tests under Xvfb. The 27 new campaign
  cases cover input/evidence corruption, executable drift, port failures,
  cancellation during startup, interrupted execution, non-overwriting output,
  retained waypoint failures and Windows CRLF model-hash consistency. Analytical
  archives test orchestration and assessment; they are not simulated-flight
  acceptance.
- A real campaign at `.runs/r2b-native-campaign` completed all three trials with
  ArduPlane 4.7.2 (the pinned binary/hash above), JSBSim 1.3.3 and the inherited
  default scenario. No Unreal viewer or Mission Planner was available in this
  Linux execution.

| Trial | Terminal state | Poses | Last simulation time | Events | Integration |
| --- | --- | ---: | ---: | ---: | --- |
| `000-stop` | `stopped` | 305 | 5.067500 s | 27 | passed |
| `001-flight` | `mission-ended` | 8,169 | 136.134171 s | 140 | passed |
| `002-flight` | `mission-ended` | 8,169 | 136.134171 s | 140 | passed |

The Stop request occurred at 5.000834 simulated seconds; the final recording
includes poses received during cleanup. Both full flights reached normal AUTO
disarm. Their peak altitude (40.150257 m), peak airspeed (44.116505 m/s), elapsed
recording time (136.133337 s), and final LAND distance (6.995969 m) matched in
these two runs. This is a measured range, not a general determinism claim.
All three journals and saved-file inspections were consistent; owned children
exited and exclusive post-trial port probes passed. Archived report hashes were
also rechecked.

Both full flights still failed only `ordered_waypoint_gates`: one of four gates
passed under the original limits. The campaign correctly reports `completed`,
`integration_status: passed`, `flight_profile_status: failed`, `accepted: false`
and exit code 1. No limits were relaxed and no model/controller tuning was made.

Wheel and sdist builds passed, with the campaign module, guide, PowerShell wrapper
and tests included in the appropriate artifacts. From an isolated installed
wheel outside the checkout, a real startup cancellation stopped the active trial,
released resources, retained evidence and returned campaign code 130 without
starting another trial. A subsequent installed JSBSim engine smoke produced 251
poses with consistent saved files/events and available ports.

The new PowerShell wrapper and the complete Windows/Unreal campaign still need
local execution; PowerShell and Unreal were unavailable here. No Unreal rebuild
is required. Controlled viewer-fault campaigns and live/replay registration
remain future R2 work. All changes are within REDPOINT; vendor sources, PRISM,
other applications, model/profile files, workflows and runtime dependencies are
unchanged. No GitHub Actions were added, dispatched or rerun.

## 2026-10-31 — R2B Windows campaign accepted and PR #275 merged

The supplied Windows campaign `campaign-20261031-132454-555-1d9cbb43` completed
one scheduled Stop and two full flights. All three integration results passed,
with no reported issues. Both full flights retained only
`ordered_waypoint_gates`; the campaign correctly remained `accepted: false`.
Elapsed recording time ranged from 136.150000 to 136.216665 seconds; both flights
reported peak altitude 40.150257 m, peak airspeed 44.116505 m/s and final LAND
horizontal distance 6.995969 m. These are two measured runs, not a general
repeatability or aircraft-accuracy qualification. The excerpt did not include a
Windows suite count or commit hash. PR #275 was subsequently merged at
`7f8274d0888eaf7647731547c61bb837afcaa2b8`.

## 2026-10-31 — Native viewer context and video comparison

Reviewed the supplied 15-second video and matched its scene, mesh, terrain,
cameras and instruments to the existing OXCART native overlay. See
[viewer comparison](VIEWER_PARITY.md) for clip identity, feature mapping and the
Windows visual checklist. This increment restores read-only ArduPlane context,
adds direct camera/HUD keys and corrects scenery instance scales in the generated
copy. Existing simulation/model/control paths and limits are retained.

- Final local suite: **199 passed, 10 skipped in 11.69 seconds**, Python
  3.12.14/Linux. All ten skips are real-Tk desktop cases because this execution
  environment has no display/Xvfb. The new tests include real loopback MAVLink
  source filtering, duplicate-heartbeat freshness, MAVLink 1 versus 2 text fields,
  bounded JSON UDP output, both native listener ports, and refresh preservation
  of source assets and customized scenario settings. Generated C++ source checks
  are not Unreal compilation tests.
- A real ArduPlane 4.7.2/JSBSim 1.3.3 mission at
  `.runs/viewer-context-real-sitl` completed normal AUTO landing/disarm with
  **8,171 poses and 1,358 received context packets**, zero display send errors,
  consistent saved files/events and released ports. A separate UDP receiver
  process stood in for the viewer; neither Unreal rendering nor Mission Planner
  ran here. Observed modes included MANUAL, INITIALISING and AUTO, with mission
  items through LAND and takeoff/waypoint/landing text. Sequence numbers increased
  and the launch identifier matched. The flight still failed only the unchanged
  ordered-waypoint check. The subsequent text-field correction was covered by
  the final real MAVLink 1/2 loopback regression, not another full flight.
- Wheel and sdist builds passed. An isolated installed wheel, executed outside
  the checkout, supplied all three native resources and generated the adapted
  reference overlay. Its actual UDP publisher delivered an AUTO/armed packet.
  A deliberate process-launch failure closed the display socket, recorded a
  failed session and released ports. Installed JSBSim smoke produced **251
  poses**, consistent saved files/events and available ports.
- **Windows PowerShell execution, UE 5.7 C++ compilation and visual acceptance
  remain pending.** This change requires a fresh viewer build with
  `Configure-NativeFlight.ps1 -ReuseConfigured`; reinstalling Python alone does
  not update the Unreal DLL. The saved configuration remains active if the new
  build fails. Compare observed mode/arming/mission text with Mission Planner
  after verified upload, exercise camera/HUD keys, complete a flight and inspect
  its saved results before accepting the visual increment.

The real mission used the same pinned SITL commit and Linux executable hash
recorded above. All changes are inside `redpoint/`; the OXCART vendor snapshot,
original Simulation and PRISM applications, aircraft model, assessment limits,
workflows and runtime dependencies remain unchanged. No GitHub Actions were
added, dispatched or rerun. Deliberate failsafe scenarios, synchronized replay
context, terrain contact and model qualification remain future work.

## PRISM engineering handoff — 2026-10-31

Based on main `0db8e38` (PRISM a84 / PR285 and REDPOINT PR284). PR289 was
still an open draft during this implementation and is not a dependency.

- Full REDPOINT suite under Linux/Python 3.12/Tk 8.6/Xvfb: **824 passed**,
  no skips, 267.64 s. Includes 599 adopted numerical/contract regression cases.
- Final handoff/desktop retest after external-attachment and receiver-version
  corrections: **27 passed**, no skips, 39.83 s. This includes the new external
  attachment capture case (the earlier full run had 16 handoff cases).
- Existing PRISM application-shell tests: **5 passed** under the same display.
  These cover actual workspace startup and preservation of existing panels.
- Producer-to-consumer tests use the actual PRISM exporter and source project,
  transfer a linked layout and retained mass run, verify the returned receipt,
  reopen the archive and run a new REDPOINT assessment without touching source.
- Ten-stage source/port pipeline comparison preserves numerical outputs, update
  values, statuses, errors and warnings. Passing a parity check does not change
  an existing screening finding into a validated aircraft result.
- Wheel and sdist built. An isolated installed-wheel interpreter received a
  handoff, ran mass/sizing and wing calculations, and used packaged configs with
  no `prism` package imported. Installed native-engine smoke produced **251**
  poses over 5.004 s; saved-run consistency inspection passed.
- Actual engineering UI captures reviewed for pipeline, mass and 6-DOF panels.
  All eleven study panels opened in the desktop test.
- 101 source/port hashes verified; 93 modules remain byte-identical to their
  PRISM source. The eight adjusted files change application/runtime boundaries
  and extract needed archive/JSON helpers or update layout-handoff guidance, not numerical formulas. The original
  `_vendor/oxcart` snapshot is unchanged.

Windows handoff/UI/replay acceptance with a real user project is **pending**.
The full PRISM solver/CAD/native-runtime suites were not rerun; PRISM changes are
limited to export/receipt and navigation integration. No Actions were dispatched.
This was the initial migration baseline. The following retirement update supersedes
the temporary coexistence scope; Windows acceptance remains pending.

## PR290 — PRISM Internal Simulation retirement, 2026-10-31

The combined draft now removes PRISM's simulation navigation, eleven study-panel
modules, numerical manual-launcher cards and application run/qualification entry
points. The former screening pages show saved results only. ANSYS uses an
extracted shared captured-analysis control base. Design, CAD/external engineering,
project loading and historical evidence services remain available. Lower-level
math/request/archive compatibility libraries are retained; this is not a purge
of shared project schemas or calculation functions.

Local Python 3.12/Tk 8.6/Xvfb evidence:

- REDPOINT full suite: **853 passed, 2 failed**, no skips, 379.44 s. Both failures
  were migrated UI tests still selecting PRISM's removed navigation control.
  After adapting them to the actual REDPOINT notebook, both passed in a focused
  **2 passed** retest (9.90 s). All 855 collected cases are covered; this is not
  reported as a second clean full-suite run.
- PRISM affected regression selection: **534 passed, 10 failed**, no skips,
  359.69 s. The failures were new historical-reader assertions expecting a
  `verified` history status instead of the existing `succeeded` job status.
  Inspection, retention and project loading themselves had succeeded.
- After fixing those assertions, final retirement/compatibility selection:
  **65 passed**, no skips, 72.01 s. Covers 22 retired CLI modes, 20 standalone
  launchers, two actuator-run entry points, archive inspection/retention for ten
  families and existing actuator study/library checks. Obsolete positive PRISM
  run-command acceptance tests are replaced by refusal-before-I/O assertions;
  mathematical/history regressions and migrated UI execution remain covered.
- Final actual producer/receiver/receipt, independent study, numerical parity
  and desktop handoff retest: **17 passed**, no skips, 36.46 s.
- Updated synthetic workflow-reference portability/cancellation checks:
  **2 passed**, no skips, 22.99 s. Its generated checklist now names REDPOINT.
- REDPOINT wheel/sdist and PRISM wheel built. The installed PRISM wheel includes
  its 14 packaged configurations, excludes retired panel modules, opens the
  seven-workspace desktop and preserves the ANSYS panel. Actual desktop captures
  were reviewed for the handoff and read-only saved-screening pages.
- An isolated installed REDPOINT wheel received the handoff and ran mass/sizing
  and wing calculations using packaged configs without importing `prism`.
  Installed engine smoke produced **251 poses** over 5.004 s; saved-run inspection
  returned consistent with no issues.

The full unrelated PRISM CAD/native solver suites were not run. Windows real-user
project handoff, study editing/replay and retained design-tool acceptance remain
**pending**. Run `scripts/Test-PrismHandoff.ps1 -Open` after reinstalling both
packages from the branch, then complete the desktop steps in
[PRISM_HANDOFF.md](PRISM_HANDOFF.md#windows-acceptance-before-merge). No Actions
were added or dispatched. Native flight models, acceptance limits and the
immutable OXCART vendor snapshot are unchanged.

## Unified REDPOINT desktop / EDF feature reuse — 2026-11-02

PR290 is merged. This increment changes only REDPOINT and inspects the original
EDF commit `ecc861ce6053969216fb986700fe6a49988a96b7`. Its 40 simulation-tree
blobs match inspected main `8e8cfbe`. The subsequent main merge `bff171e`
changes WHISPER only and is retained as the new branch parent.

Local Linux / Python 3.12 / Tk 9 with an Xvfb display:

- Full REDPOINT suite: **898 passed, no skips**, 604.09 s. Includes the migrated
  engineering math/contract/UI suite and actual PRISM producer/receipt tests.
- Final focused desktop, flight-mode/controller, supervisor/event and handoff
  selection: **70 passed, no skips**, 64.43 s. A new input test initially
  accepted an earlier neutral sample before the 100 ms keyboard refresh; it
  now waits for the requested input value. Final minimum-width editor/panning
  checks: **5 passed**, 4.47 s, after the last layout adjustment.
- Wheel and sdist built. A separate installed-wheel environment received a real
  PRISM exporter fixture, executed constraint/mission sizing, and opened all
  eleven Engineering panels in the one REDPOINT root without importing PRISM.
  The calculation retained its existing `warning` status.
- Installed-package native JSBSim smoke: **251 samples**, terminal
  `engine-smoke-completed`, saved-file inspection **consistent**.
- Actual Tk renderings reviewed at 1540×940 and 1120×760. Flight controls scroll
  on smaller windows; wide Engineering inputs remain reachable horizontally.
- Pinned OXCART snapshot verification passes; no snapshot, migrated numerical
  implementation, PRISM source, original simulation file or workflow is edited.

The 70-test selection is the short `scripts/Test-UnifiedWorkbench.ps1` path;
`-Full` retains the full regression gate. The PowerShell wrapper itself was not
executed here (no Windows/PowerShell runtime). No Actions were added or dispatched.

The new airshow/manual/acro/demo/check modes were **not flown against a native
ArduPlane/Unreal installation here**. Their controller tests use deterministic
MAVLink/process stand-ins; existing loopback protocol tests and real JSBSim smoke
are separate evidence. Windows flight/control-release/finale/Stop acceptance
remains pending. No Unreal rebuild is required by these source changes.

See [the original-feature mapping and Windows checklist](EDF_DEMO_PARITY.md).
The existing waypoint-limit failure is not repaired or waived by this work.
Terrain is still visual and the aircraft model remains estimated/unvalidated.

## Local SITL auto-connect and steady-wind check · November 4, 2026

On Linux/Python 3.12 with a Tk display, the complete suite collected during the
connection implementation passed **904 tests in 490.75 s**. After adding the
three wind cases, the final short selection passed **11 tests in 5.13 s**.
The short selection includes the new cases and final desktop status behavior.
A wheel and sdist built successfully.

The connection integration test launches two native-process stand-ins and the
actual REDPOINT supervisor and JSBSim worker. It exchanges real UDP servo/state
frames, decodes MAVLink heartbeats over TCP, and uses a separate ground-station
client to consume the generated XML profile and receive a heartbeat on 5762.
The passive controller sends no commands. A wrong-vehicle heartbeat fails the
session before GCS launch. Stop reaps the owned processes and releases their
ports. Native mission upload order, explicit/custom command preservation, UI
connection status and cancellation also have regression coverage.

This host restricts per-process socket inspection. The real fixture therefore
reported transport observation unavailable while the client independently
received telemetry. Matching and mismatched peer tuples and disconnect after
establishment were exercised separately with process-table fixtures. Actual
Windows Mission Planner and ArduPlane binaries were not available on this host.

The wheel-installed engine smoke produced 251 poses and consistent saved files.
Separate calm, [3, -2, 1] and [-3, 2, -1] m/s N/E/D JSBSim runs each retained
70 FLIGHT truth samples. Maximum steady-wind speed residual was below 3e-14 m/s
in each. Perturbed, invalid and ground-only traces exercise mismatch and
inconclusive results. This checks recording/velocity conventions.

For Windows use `scripts/Test-UnifiedWorkbench.ps1 -Sitl -Open` and the
[local SITL workflow](SITL_CONNECTION.md). Native auto-connect, observed TCP
ownership, displayed telemetry and Stop/restart remain workstation checks.
