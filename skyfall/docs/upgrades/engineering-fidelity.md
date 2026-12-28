> Historical record from before the standalone rename. See the [current manual](../../README.md) for launch instructions.

# REDPOINT: revision-bound engineering data and fidelity campaigns

The implementation and verification history are recorded below. The remaining acceptance gates track work that still needs engineering evidence.

## Problem and intended result

Native mapping contracts exist, but direct WHISPER/ANVIL result intake and independent aircraft validation remain incomplete. Structural evidence currently cannot drive flexible-body behavior.

Reviewed solver outputs drive bounded flight-model capabilities with traceable revisions, independent numerical checks and measured-data correlation.

## Implementation sequence

1. Define REDPOINT-owned import adapters for explicit WHISPER coefficient result bundles and ANVIL mass/CG/inertia bundles. Bind producer version, design revision, artifact hashes, units, frames, reference area/length and evidence status.

2. Reject stale/mismatched design revisions, ambiguous mass ownership, missing reference quantities, invalid tensors and uncovered envelopes. Keep producer convergence/mesh-quality evidence separate from aircraft validity.

3. Compile reviewed aero tables before flight. Preserve unsupported damping/control derivatives as explicit baseline assumptions; no extrapolation beyond declared coverage. Add multi-Re or unsteady models only with separately defined inputs and independent acceptance.

4. Extend numerical campaigns with independent analytical/reference cases, force/moment and energy accounting, trim and timestep refinement. Compare implementations without claiming that shared assumptions are independent physical evidence.

5. Plan terrain ground-normal/contact support, qualified turbulence and expanded sensor/failure semantics as capability increments with standalone benchmarks and installed ArduPlane checks.

6. Add measured-data campaign profiles with predeclared alignment/residual budgets, uncertainty and envelope coverage. Retain unmatched data and failed cases; never tune acceptance limits after viewing results.

7. Keep structural stiffness/modal/stress results evidence-only until an explicit reduced-order model and coupling benchmark establish flexible response.

## Acceptance gates

- [ ] Real exported producer fixtures preserve units, signs, reference quantities and exact design identity; negative fixtures reject stale/conflicting inputs.
- [x] Imported mass/aero changes cause the expected native-engine response, independently checked against simple analytical cases.
- [x] Bounded coefficient coverage, derivative assumptions and missing capabilities are visible in setup and frozen per-run evidence.
- [x] Numerical checks and measured correlation reports have independent statuses; passing software fixtures cannot upgrade estimated-unvalidated model status.
- [ ] Actual Windows design-to-import-to-flight-to-review workflow succeeds with qualified input subsets; unavailable physical data remains an explicit open gate.

## Dependencies and coordination

Use the persistent project identity and accepted baseline runner. Coordinate producer bundle contracts with WHISPER/ANVIL work; this PR only changes REDPOINT-owned readers and tests. Live simulation consumes precompiled models rather than running external solvers per frame.

Expected implementation ownership: redpoint/src/redpoint/engineering_inputs.py, owned producer adapters, physics_cases.py, correlation.py, flight_environment.py and dedicated fixtures.

All initial workstream documents occupy separate paths and all PRs target main. Before behavioral changes, recheck main and open PRs and preserve concurrent work. Negotiate shared desktop/controller changes explicitly; do not replace whole files from an older snapshot. The five workstreams are tracked in sibling documents in this directory.

## Scope limits

No live CFD/FEA solve loop, inferred aerodynamic data from mesh appearance, structural-failure claims from stress screenshots, or unreviewed changes to producer applications.

## Implemented behavior

Reviewed producer mappings bind artifact hashes, units and configuration identity. Import and Apply reject stale design identity/revision/hash. Real JSBSim tests verify imported mass and bounded aerodynamic coefficients against analytical expectations; model status remains estimated-unvalidated.

ANVIL CSV compatibility includes a fixture produced by the actual installed exporter, with source/input/output provenance. Its values are synthetic. WHISPER single-point reports and modal evidence are not invented into full aircraft coefficient tables or rigid-body properties.

Correlation campaigns pin every input and predeclare alignment, residual budgets and optional measurement uncertainty. Optional coverage now requires `minimum_duration_s` and `reference_ranges_si` for selected channels, in SI units. Insufficient matched duration or range keeps the campaign inconclusive even with exact residuals. Coverage and uncertainty remain distinct from full-envelope physical qualification.

## Current validation

Combined full regression: **1,685 passed, 49 failed, 11 skipped**. The 49 failing identities exactly match the previous run: 9 HTTP binding, 5 Windows TCP inspection and 35 UDP/MAVLink/pose-dependent cases. No full-suite pass is claimed. Later focused checks cover the final correlation-review, Tk diagnostic, window-cancellation and overlay cleanups; counts overlap.

The final wheel built and passed isolated installed-package smoke with both vendor snapshots, actual C172 geometry generation, real Node live physics and JSBSim initialization/step. SHA-256: `aa6cc9d435b573eda6111a753bbe72b9c3cb7e1695be0d25da5b00515c92eaa6`. The two separate desktop patches merge exactly into the combined source. Main REDPOINT tree is unchanged through `796f01b296b72a1bf5cbeb6a4e66712b8a651fab`; current SKYFALL protocol changes were incorporated without replacing concurrent work.

Unreal 5.7 / Cesium 2.31.0 compile/link passed after fixing commented dependency detection and header order. Module SHA-256: `8162cf111e1942191d4582e62eacd34758ba2374f26f44130f86fd9580a17198`. The new runtime launch exited 0 after 0.719 seconds, before producing its window receipt or frame metrics. Rendering and fresh native flight acceptance remain incomplete.

## Gate closure work

Correlation profiles can now bind `aircraft_sha256`; a mismatched frozen run is refused before comparison. A separate engineering-review gate requires a passing comparison, a measured-data declaration, per-channel uncertainty and predeclared duration/range coverage for every compared channel. Even when all prerequisites pass, status is only `ready-for-engineering-review` and aircraft accuracy remains `unvalidated`.

Independent engineering/import/review selection: **37 passed**, plus a final wrong-aircraft early-refusal test; all three final qualification-review tests passed. Software and synthetic fixtures are not qualified engineering inputs.

## Remaining acceptance gates

No qualified revision-bound WHISPER multipoint envelope, ANVIL full-aircraft mass/CG/inertia dataset or measured flight traces were available. Source authenticity, measurement calibration and full-envelope qualification require actual engineering evidence. Flexible dynamics, sloped contact and expanded sensor models still require defined inputs and independent benchmarks.

## Merge review

Campaign validation reserves the `declared-profiles` directory name, including case variants, before creating any output.
