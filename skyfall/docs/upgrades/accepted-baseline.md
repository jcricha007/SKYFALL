> Historical record from before the standalone rename. See the [current manual](../../README.md) for launch instructions.

# REDPOINT: current-build acceptance and waypoint diagnosis

The implementation and verification history are recorded below. The remaining acceptance gates track work that still needs engineering evidence.

## Problem and intended result

The recorded native integration works, but the roadmap still retains an ordered-waypoint failure and Windows TCP ownership observations. Old per-feature test counts do not establish acceptance of the combined current build.

One reproducible current-build acceptance record, with a diagnosed route failure and separate software-integration, mission-profile and physical-qualification results.

## Implementation sequence

1. Add a local acceptance entry point that captures exact Git SHA/dirty state, installed package origins and versions, runtime paths/hashes, Unreal/Cesium capability versions, scenario/model/profile hashes and GPU/display configuration. Refuse to describe dirty or mixed-source execution as exact-commit acceptance.

2. Reuse native campaign, saved-run inspection and assessment APIs. Run one deliberate Stop followed by two fresh missions and a saved replay; retain each run without overwriting. Observe startup, mission upload, arming, viewer failure, stop, restart and owned-process/port cleanup.

3. Add bounded local DataFlash discovery and an explicit clock-alignment review. Overlay active mission item, estimator state and recorded truth; quantify gate 2 closest eligible approach, horizontal miss and altitude error. Preserve unmatched samples and original limits.

4. Reproduce the Windows TCP-state discrepancy against the current OS/runtime. Compare transport heartbeat/traffic, process identity and socket observations; retain disagreements as inconclusive. Do not relabel an unreliable OS state or weaken ownership assertions.

5. Reconcile ROADMAP and acceptance documentation after evidence is collected, distinguishing merged implementation, verified behavior and remaining qualifications.

## Acceptance gates

- [ ] Full display-enabled REDPOINT pytest completes on the exact candidate; every failure/skip is retained and classified.
- [ ] Two fresh identical-input native campaigns retain consistent journals and verified owned cleanup; mission checks are independently reported.
- [ ] Waypoint diagnosis explains gate 2 with saved numerical evidence; a correction passes the existing limits in fresh runs without changing those limits.
- [ ] Controlled viewer exit and connection loss preserve evidence and permit clean restart.
- [ ] Combined Unreal live/replay registration, weather rendering and frame-time measurements are retained; unexecuted checks remain pending.

## Dependencies and coordination

Independent first workstream. Establish the acceptance harness before using it to qualify the later projects. Reuse existing campaign scripts; coordinate ROADMAP edits with the other four workstreams.

Expected implementation ownership: redpoint/scripts/, redpoint/src/redpoint/campaign.py, redpoint/src/redpoint/flight_events.py, redpoint/tests/, redpoint/docs/validation/

All initial workstream documents occupy separate paths and all PRs target main. Before behavioral changes, recheck main and open PRs and preserve concurrent work. Negotiate shared desktop/controller changes explicitly; do not replace whole files from an older snapshot. The five workstreams are tracked in sibling documents in this directory.

## Scope limits

No aircraft accuracy promotion, weakened flight thresholds, process-name termination, external app changes or automatic GitHub Actions.

## Implemented behavior

Current-build audit captures source/package identity and refuses dirty or mixed-source exact acceptance. The native runner retains a deliberate Stop, two fresh flights and saved replay, with separate integration, mission and visual outcomes. Runtime fingerprints now include the compiled UEReferenceApp DLL, its module manifest and JSBSim plugin DLLs; hashing the engine executable alone cannot identify the adapter.

Bounded DataFlash export and explicit-clock waypoint diagnostics retain unmatched samples and original flight limits. The historical gate-2 miss remains undiagnosed: its closest horizontal approach did not meet the altitude gate. No acceptance limits or flight tuning were changed.

## Current validation

Combined full regression: **1,685 passed, 49 failed, 11 skipped**. The 49 failing identities exactly match the previous run: 9 HTTP binding, 5 Windows TCP inspection and 35 UDP/MAVLink/pose-dependent cases. No full-suite pass is claimed. Later focused checks cover the final correlation-review, Tk diagnostic, window-cancellation and overlay cleanups; counts overlap.

The final wheel built and passed isolated installed-package smoke with both vendor snapshots, actual C172 geometry generation, real Node live physics and JSBSim initialization/step. SHA-256: `aa6cc9d435b573eda6111a753bbe72b9c3cb7e1695be0d25da5b00515c92eaa6`. The two separate desktop patches merge exactly into the combined source. Main REDPOINT tree is unchanged through `796f01b296b72a1bf5cbeb6a4e66712b8a651fab`; current SKYFALL protocol changes were incorporated without replacing concurrent work.

Unreal 5.7 / Cesium 2.31.0 compile/link passed after fixing commented dependency detection and header order. Module SHA-256: `8162cf111e1942191d4582e62eacd34758ba2374f26f44130f86fd9580a17198`. The new runtime launch exited 0 after 0.719 seconds, before producing its window receipt or frame metrics. Rendering and fresh native flight acceptance remain incomplete.

## Gate closure work

Plain Tk diagnostics now retain every initialization failure and hashes of installed Tcl/Tk scripts, without retrying application startup or repairing the runtime. Test teardown collects retired UI cycles on the main thread. An 80-initialization plain-Tk probe passed with unchanged library bytes; focused/independent application tests still intermittently fail while Tcl initializes. This is not a proven fix. Run `python -m redpoint.tk_check --attempts 80 --output NEW_JSON` from the candidate environment.

Independent acceptance/diagnostic selection: **4 passed**. Earlier broader acceptance selection passed 12 tests.

## Remaining acceptance gates

Fresh native missions, gate-2 controller diagnosis/correction, Windows TCP ownership, reliable Tk initialization and real rendering acceptance remain open. Historical gate 2 was 37.584 m away horizontally but 26.207 m off target altitude at closest approach; controller cause remains undetermined. No flight thresholds or tuning were changed.

## Merge review

The event audit rejects nonfinite pose times before attempting clock alignment. On Windows, a plain Tk test using pytest file-descriptor capture failed 2 of 80 initializations. The same probe with Python-level capture passed 80 of 80, as did 80 direct starts. REDPOINT now uses Python-level capture by default. These checks cover interpreter startup in the test environment.
