> Historical record from before the standalone rename. See the [current manual](../../README.md) for launch instructions.

# REDPOINT: shared 3D flight workspace and replay registration

The implementation and verification history are recorded below. The remaining acceptance gates track work that still needs engineering evidence.

## Problem and intended result

The desktop instrument cockpit and native Unreal viewer are separate experiences; Cayley reference aircraft lack the same native visual path. Visual aircraft identity and engineering identity must remain aligned.

A primary 3D experience for supported sessions, with consistent aircraft geometry, cockpit/external cameras, control animation and live/replay registration.

## Implementation sequence

1. Specify a versioned visual identity and capability manifest: asset content hash, units, body/structural frames, reference origin/CG, control-surface names/pivots and camera anchors. Refuse unsupported assets rather than substituting another aircraft.

2. Introduce an explicit adapter for session state to viewer state. Preserve the 52-byte legacy pose path; any additional animation/identity/time fields use a separately versioned negotiated channel.

3. Render authoritative session poses without integrating another aircraft rigid body. Distinguish TAS/IAS and control demands versus measured surface positions; unavailable channels remain unavailable.

4. Provide a common flight-view controller with cockpit/external camera actions, viewer progress/error state and restart/replay controls. Define supported embedding behavior explicitly; auxiliary Unreal windows are not automatically considered in-host rendering.

5. Bind replay to recorded asset hashes, coordinate registration, scene/weather version and simulation epoch. Older recordings lacking hashes retain an explicit limited-provenance path.

6. Upgrade weather presentation after current v2 acceptance: review volumetric cloud/precipitation options, daylight/night exposure, cockpit rain behavior and performance on the available GPU. Keep visual weather independent of forces.

## Acceptance gates

- [ ] Known-axis and scale fixtures align geometry, CG, surfaces and cameras with recorded telemetry.
- [ ] Native and supported reference sessions render through the same declared adapter without source/aircraft substitution.
- [ ] Matched live/replay poses produce consistent geometry, cameras and frozen environmental identity.
- [ ] Measure median/p95/p99 frame time, pose age and visual lag for clear and maximum-effect scenes; retain GPU/resolution settings.
- [ ] Actual Unreal build and visual checks cover camera switching, stale telemetry, repeated launch/exit, missing assets and capability mismatches.
- [ ] Unsupported physical cockpit/system channels remain hidden or clearly unavailable.

## Dependencies and coordination

Depends on the live-session telemetry contract and project visual identity. Asset preparation and registration fixtures can proceed first. Reuse existing native_viewer, world/replay and Unreal resources; coordinate C++ edits with acceptance fixes.

Expected implementation ownership: redpoint/src/redpoint/native_viewer.py, world/replay adapters, resources/RedpointWorld.*, new visual identity/registration fixtures.

All initial workstream documents occupy separate paths and all PRs target main. Before behavioral changes, recheck main and open PRs and preserve concurrent work. Negotiate shared desktop/controller changes explicitly; do not replace whole files from an older snapshot. The five workstreams are tracked in sibling documents in this directory.

## Scope limits

No camera-dependent physics terrain, visual-only Vulcan accuracy claims, automatic UE version upgrade, or removal of legacy replay compatibility.

## Implemented behavior

Hash-pinned visual registration, per-run mesh snapshots and the same supervised viewer relay support reference live flight and replay. Registration now has a desktop STL/CG/scale dialog that rejects ASCII, truncated and nonfinite STL data before saving; the native loader requires binary STL. Explicit local-world configurations are accepted; geographic reference rendering remains unsupported. No substitute aircraft is silently selected.

The REDPOINT Unreal overlay records bounded CPU frame intervals, pose age, interpolation lag, camera and viewport size. The report retains median/p95/p99 and predeclared budgets. A missing viewport, missing interpolation data, fewer than 120 active frames or less than one second of advancing rendered time cannot pass. These are actor-tick/receive measurements, not GPU-present timestamps.

Unreal 5.7/Cesium compiled successfully with MSVC 14.44.35207. Build.bat's earlier lock message was resolved by a writable task-specific temporary directory; it did not establish that another build was active. The standard local compiler executor avoided the accelerator's denied ProgramData output. Compiled viewer SHA-256: `ac90ad5c3628520139c683fe0d37ff24d44fc5f6794cd585abca954faa9eac66`.

The broad-suite stall was a brittle viewer-exit fixture using argument count to identify its fake process. Metrics added an argument. An explicit fixture marker now preserves the simulated exit; all three exit/cleanup cases pass.

## Current validation

Combined full regression: **1,685 passed, 49 failed, 11 skipped**. The 49 failing identities exactly match the previous run: 9 HTTP binding, 5 Windows TCP inspection and 35 UDP/MAVLink/pose-dependent cases. No full-suite pass is claimed. Later focused checks cover the final correlation-review, Tk diagnostic, window-cancellation and overlay cleanups; counts overlap.

The final wheel built and passed isolated installed-package smoke with both vendor snapshots, actual C172 geometry generation, real Node live physics and JSBSim initialization/step. SHA-256: `aa6cc9d435b573eda6111a753bbe72b9c3cb7e1695be0d25da5b00515c92eaa6`. The two separate desktop patches merge exactly into the combined source. Main REDPOINT tree is unchanged through `796f01b296b72a1bf5cbeb6a4e66712b8a651fab`; current SKYFALL protocol changes were incorporated without replacing concurrent work.

Unreal 5.7 / Cesium 2.31.0 compile/link passed after fixing commented dependency detection and header order. Module SHA-256: `8162cf111e1942191d4582e62eacd34758ba2374f26f44130f86fd9580a17198`. The new runtime launch exited 0 after 0.719 seconds, before producing its window receipt or frame metrics. Rendering and fresh native flight acceptance remain incomplete.

## Gate closure work

The owned viewer now publishes a versioned window-handle receipt. Python verifies the launched PID, actual window ownership, DPI compatibility and parent after attachment; it restores the window on cancellation/close. No global window search or process-name termination is used. A real owned Windows child window passed embed, resize and restore checks. This is window-hosting evidence, not Unreal rendering acceptance. Standalone REDPOINT sets compatible DPI awareness before its first Tk window; an existing SKYFALL host retains its own DPI authority and a mismatch is refused.

Weather visual schema 3 advects and tilts decorative rain/snow using frozen surface wind. The hourly gust maximum bounds an explicitly synthetic eight-second cycle along mean wind; calm wind has no invented direction. Versions 0/1/2 retain their saved replay semantics. The physical atmosphere is unchanged. Clouds remain approximate fixed-height meshes; this does not introduce volumetric clouds, observed gust histories or upper-air particle transport.

Independent visual selection: **95 passed, 2 failed, 3 skipped**. The failures are Tk initialization in geometry UI tests; two skips need the live companion PR and one needs a portable C++ compiler. The owned-window integration itself passed. The same portable weather-math assertions were also compiled and executed directly with MSVC: decorative counts, gust speed/integral and bounded wrapping passed. Combined final feature selection: 89 passed, 2 Tk failures, 1 compiler skip. Intermittent failures are retained.

## Remaining acceptance gates

Actual embedded Unreal live/replay rendering, camera-anchor application, articulated control surfaces/cockpit assets, geographic reference rendering, volumetric cloud/shader parity and live-updating weather remain unfinished or unaccepted. Generated STL remains static and discards materials/transparency. The new build exits before window/metrics evidence in this environment; no visual or performance pass is claimed.

## Merge review

The viewer metrics command validates the frame log before creating its output file. After correcting a malformed log, the operator can retry with the same output path.
