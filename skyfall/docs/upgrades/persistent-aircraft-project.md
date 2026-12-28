> Historical record from before the standalone rename. See the [current manual](../../README.md) for launch instructions.

# REDPOINT: persistent revision-bound aircraft project

The implementation and verification history are recorded below. The remaining acceptance gates track work that still needs engineering evidence.

## Problem and intended result

HELIX geometry, aircraft definitions, engineering bundles, scenarios and recordings have separate identities and save paths. Selecting a visual aircraft does not establish a persistent engineering model.

One saved aircraft project that keeps its design revision and supported flight inputs consistent through Aircraft, Mission setup, Flight and Run review.

## Implementation sequence

1. Define a versioned REDPOINT-owned project schema containing project identity, source design revision/hash, geometry references, coordinate frames/units, mass/CG/full inertia, controls, propulsion, aerodynamic envelope, scenarios and evidence references.

2. Separate absent inputs, declared assumptions and imported/calculated/measured inputs. Build a readiness report that identifies supported capabilities and the retained baseline groups. Never silently turn a geometry-only import into a qualified aircraft.

3. Add atomic save/open/save-as and explicit overwrite handling. Validate bounded JSON, duplicate keys, unsupported versions, referenced hashes and path traversal. Stage complete validation before replacing the active project; preserve the prior project after failed load/save.

4. Implement design-revision rebinding with an explicit change review. Invalidate stale compiled models and mark historical runs with their original revision; never rewrite frozen handoffs or existing run evidence.

5. Connect the native Aircraft and scenario workflows to the project through a small controller. Persist selection across pages and reopen. Expose a versioned native load/save contract for a separately coordinated SKYFALL adapter.

## Acceptance gates

- [x] Round-trip complete and partial projects without changing identities, units or input values.
- [x] Corrupt/unsupported project, missing asset, changed hash and failed atomic save preserve the previous working state.
- [x] Changing geometry or input revision revokes compiled-run readiness while historical runs remain readable and attributable.
- [ ] Actual Windows UI: new/open/save-as/reopen, dirty-close refusal, canceled file dialog, small-window layout and repeated switching.
- [ ] An existing standalone scenario remains usable; migration is explicit and original files remain unchanged.

## Dependencies and coordination

Build on existing aircraft_definition, engineering_inputs, scenario and HELIX handoff contracts. The live-session workstream consumes the project identity once stable. SKYFALL host mutations require separate coordinated changes outside this REDPOINT-only PR.

Expected implementation ownership: New redpoint/src/redpoint/aircraft_project.py and project controller; redpoint/src/redpoint/desktop.py and aircraft UI integration; dedicated project tests.

All initial workstream documents occupy separate paths and all PRs target main. Before behavioral changes, recheck main and open PRs and preserve concurrent work. Negotiate shared desktop/controller changes explicitly; do not replace whole files from an older snapshot. The five workstreams are tracked in sibling documents in this directory.

## Scope limits

No CAD-generated aerodynamic claims, implicit frame/parallel-axis conversions, automatic mutation of HELIX files or changes to the SKYFALL file format.

## Implemented behavior

Versioned aircraft projects retain exact design hashes/revisions, named scenarios, portable hashed attachments, bounded history and compiled readiness. Atomic saves, stale-save detection, Save As rollback, dirty-close guards and failed-load rollback preserve existing work. Rebinding geometry invalidates old flight inputs across all scenarios.

The desktop provides New/Open/Save/Save As/Rebind/Review/Attach and scenario switching. The versioned ProjectAdapter now supports update, rebind and compile as well as load/save/select. Failed host edits leave the active document unchanged. Design-revision enforcement lives in the shared compiler, so host callers cannot bypass the desktop launch check.

## Current validation

Combined full regression: **1,685 passed, 49 failed, 11 skipped**. The 49 failing identities exactly match the previous run: 9 HTTP binding, 5 Windows TCP inspection and 35 UDP/MAVLink/pose-dependent cases. No full-suite pass is claimed. Later focused checks cover the final correlation-review, Tk diagnostic, window-cancellation and overlay cleanups; counts overlap.

The final wheel built and passed isolated installed-package smoke with both vendor snapshots, actual C172 geometry generation, real Node live physics and JSBSim initialization/step. SHA-256: `aa6cc9d435b573eda6111a753bbe72b9c3cb7e1695be0d25da5b00515c92eaa6`. The two separate desktop patches merge exactly into the combined source. Main REDPOINT tree is unchanged through `796f01b296b72a1bf5cbeb6a4e66712b8a651fab`; current SKYFALL protocol changes were incorporated without replacing concurrent work.

Unreal 5.7 / Cesium 2.31.0 compile/link passed after fixing commented dependency detection and header order. Module SHA-256: `8162cf111e1942191d4582e62eacd34758ba2374f26f44130f86fd9580a17198`. The new runtime launch exited 0 after 0.719 seconds, before producing its window receipt or frame metrics. Rendering and fresh native flight acceptance remain incomplete.

## Gate closure work

SKYFALL now loads accepted `.redpoint.json` references into its owned REDPOINT child, receives explicit native Save events, and publishes the saved hash into the host manifest. Dirty/stale projects, changed assets, changed host scope and changed project identity are rejected. Save As detaches the old reference. Dependent result artifacts become stale when the accepted native revision changes.

Publication is one atomic host metadata write after an independent native Save, not a two-file transaction. Crash before publication leaves the old host pin for explicit review/reload. Native bytes are never rewritten by the publisher. Final host/native fingerprints are rechecked.

Current-main host tests: **97 passed, 6 skipped**, including a real owned Tk child process that loads, saves, publishes, marks a result stale and closes with exit 0. Five skips need optional HELIX; one additional Tk availability skip is retained. Earlier host run: 97 passed, 5 skipped. Independent REDPOINT project checks: **20 passed, 1 failed** at Tk initialization.

## Remaining acceptance gates

The implemented save/publication synchronization passed real child-process acceptance. Reliable repeated Tk startup, broader manual SKYFALL workflows and automatic geometry-to-dynamics conversion remain open. Geometry-only imports do not qualify dynamics.

## Merge review

REDPOINT checks the size of the exact serialized bytes before publishing a project. Save, Save As and asset attachment coordinate through a directory write lock. Its `.redpoint.lock` file stays beside the project so overlapping writers use the same lock. The operating system releases ownership on process exit.
