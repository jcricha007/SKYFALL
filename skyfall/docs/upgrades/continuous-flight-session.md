> Historical record from before the standalone rename. See the [current manual](../../README.md) for launch instructions.

# REDPOINT: continuous live aircraft sessions and controls

The implementation and verification history are recorded below. The remaining acceptance gates track work that still needs engineering evidence.

## Problem and intended result

The main desktop runs Cayley source flights to completion, saves reference.json and then plays them back. Shared Start/Stop controls currently do not provide shared continuous piloting.

Supported native and Cayley aircraft operate through a common session lifecycle with live input, telemetry and recording, retaining a single authoritative dynamics engine per session.

## Implementation sequence

1. Define an owned session interface for identity, backend capabilities, simulation epoch/time, controls, telemetry, lifecycle events, recording and failure. Identify replay, reference and native sources explicitly.

2. Add a persistent Node adapter around the unchanged pinned Cayley source. Use a bounded framed protocol with session IDs and sequence numbers; strictly validate finite values, message sizes, timestamps and backend identity.

3. Advance Cayley at its fixed physics step while sampling control requests and publishing bounded telemetry independently of renderer speed. Record actual accepted controls and authoritative states continuously into a fresh run.

4. Route keyboard and joystick through capability-aware bindings with calibration/dead zones. Release controls on focus loss/disconnect. Add pause/resume/time scaling only where supported; do not claim equivalent ArduPlane pause behavior without backend support.

5. Supervise worker startup, cancellation, process exit and queue backpressure. Reject late messages from old epochs, prevent duplicate starts, retain partial recordings and verify owned cleanup before allowing restart.

6. Replace compute-then-playback only for the new live mode; preserve the existing reproducible headless runner and recording readers.

## Acceptance gates

- [x] Real Node session responds to changing controls before termination and records those inputs with monotonic simulation time.
- [x] Fixed-step trajectory checks and timestep/convergence evidence are independent of wall-clock pacing and rendering frequency.
- [ ] Measure input-to-accepted-control latency and telemetry delay under normal and overloaded UI conditions; publish budgets before acceptance.
- [ ] Repeated start/stop, pause, focus loss, joystick disconnect, malformed messages, stalled child, crash and queue saturation produce explicit bounded outcomes.
- [ ] Existing native mission/manual modes and old reference recording playback remain compatible; aircraft source never changes silently.

## Dependencies and coordination

Can begin with session identity independent of project UI, then bind to the persistent project contract. Coordinate desktop.py integration with that PR. The visual workstream consumes this session interface.

Expected implementation ownership: New REDPOINT-owned session protocol/controller and Node adapter outside _vendor; pilot bindings, reference flight UI and focused tests.

All initial workstream documents occupy separate paths and all PRs target main. Before behavioral changes, recheck main and open PRs and preserve concurrent work. Negotiate shared desktop/controller changes explicitly; do not replace whole files from an older snapshot. The five workstreams are tracked in sibling documents in this directory.

## Scope limits

No vendored source edits, dual dynamics integration, forced conversion of piston aircraft through the EDF model, or claims of aircraft equivalence.

## Implemented behavior

Persistent Node reference sessions use the unchanged Cayley plant, fixed 240 Hz default physics, bounded epoch/sequence IPC, live controls and retained recordings. Keyboard and calibrated WinMM joystick controls support release, trim/flaps, pause and 0.25–4x pacing. Focus loss, disconnect and stale polling revoke joystick authority; restoring focus does not rearm it.

Calibration profiles can now be saved and loaded from the desktop. Files are bounded, strict, versioned and exclusive-create; loading first releases input and never arms the device. Device IDs can change after reconnection, so loaded calibration explicitly requests travel/device verification before Enable. Small windows retain scroll access to all controls.

Native, reference and replay sessions share lifecycle/capability receipts. A real 600-second ASK21 run retained 12,001 samples. Ten-second 120/240/480 Hz refinement passed its predeclared budgets: 240-to-480 Hz peak differences were 0.0894203 m position, 0.000330520 rad attitude and 0.0100635 m/s TAS. Insufficient common trajectory coverage is inconclusive.

## Current validation

Combined full regression: **1,685 passed, 49 failed, 11 skipped**. The 49 failing identities exactly match the previous run: 9 HTTP binding, 5 Windows TCP inspection and 35 UDP/MAVLink/pose-dependent cases. No full-suite pass is claimed. Later focused checks cover the final correlation-review, Tk diagnostic, window-cancellation and overlay cleanups; counts overlap.

The final wheel built and passed isolated installed-package smoke with both vendor snapshots, actual C172 geometry generation, real Node live physics and JSBSim initialization/step. SHA-256: `aa6cc9d435b573eda6111a753bbe72b9c3cb7e1695be0d25da5b00515c92eaa6`. The two separate desktop patches merge exactly into the combined source. Main REDPOINT tree is unchanged through `796f01b296b72a1bf5cbeb6a4e66712b8a651fab`; current SKYFALL protocol changes were incorporated without replacing concurrent work.

Unreal 5.7 / Cesium 2.31.0 compile/link passed after fixing commented dependency detection and header order. Module SHA-256: `8162cf111e1942191d4582e62eacd34758ba2374f26f44130f86fd9580a17198`. The new runtime launch exited 0 after 0.719 seconds, before producing its window receipt or frame metrics. Rendering and fresh native flight acceptance remain incomplete.

## Gate closure work

WinMM diagnostics distinguish driver errors, invalid IDs and unplugged devices. Find devices releases input authority before discovery. The read-only `python -m redpoint.controller_check --output NEW_JSON` command retains capabilities/errors; `--device N --duration 10` additionally records bounded raw samples and timing. Neither discovers nor arms flight control authority. This machine reported 16 possible slots, all with WinMM 165 (invalid identifier), and zero readable devices; that does not prove a physical device is unplugged.

Optional embedded-viewer desktop and native-session hooks are staged here; the window host/renderer implementation is in #501. Without it the embedding controls are disabled. The merged application can select embedded Flight view, return to instruments, and reopen its existing dock.

Independent live/controller selection: **31 passed, 1 skipped** (companion project UI).

## Remaining acceptance gates

Physical controller travel/direction/buttons, disconnect/reconnect/focus release, hardware timing and UI-to-render latency remain unaccepted. Native pause/time scaling remains unsupported. Runtime/rendering checks require #501 and a working interactive Unreal launch.

## Merge review

The live control pad handles the mapped flight keys and Escape. Tab moves keyboard focus normally, and unrelated keys preserve joystick authority.
