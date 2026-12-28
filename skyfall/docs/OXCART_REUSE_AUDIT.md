> Historical record from before the standalone rename. See the [current manual](../README.md) for launch instructions.

# OXCART simulation reuse audit — 2026-10-29

Reviewed main `c1b923b7bc739a174794c178d4261c8ce18baad0` after PR #251 merged.
The recursive tree contained 2,355 entries and was not truncated. Read 74 original
files selected from that inventory, including the text-based
`software/Simulation` tree, PRISM simulation/tests, flight parameters and related
application entry points. The [source manifest](research/oxcart-source-audit-2026-10-29.json)
lists exact paths and blob hashes. REDPOINT's 71 existing tracked files were
checked against main. GitHub content search returned incomplete results; this
is a tree-directed audit, not a claim to have read every repository line.

**No original OXCART or PRISM file was edited.** The new code extends REDPOINT's
existing recorder/inspector and keeps the working physics stack.

## Existing simulation/SITL foundation

Paths below are relative to `software/Simulation/`.

| Existing code | Actual role | REDPOINT action |
| --- | --- | --- |
| `tools/gen_jsbsim.py`, `sim/jsb_model.py`, `sim/bridge.py`, EDF/estimate YAMLs | Aircraft XML, JSBSim, ramp/contact logic and JSON/pose coupling | Continue pinned adapters; preserve estimated aero/mass labels |
| `sim/run_sitl.py`, `sim/fly_mission.py` | Native Windows/Cygwin startup, JSON model and GCS ports | Existing supervisor already adapts this with owned processes, fresh EEPROM, readiness and normal arming |
| `unreal/Source/OxcartPlane.*`, `OxcartHUD.*`, `OxcartGameMode.*` | STL, frames/pivots, interpolation, cameras, ramp/scenery and HUD in the reference level | Keep the native viewer overlay adapter; preserve original source and disable synthetic fallback flight |
| `unreal/apply_overlay.ps1`, `tools/fetch_sitl.ps1` | Reference project/plugin build and native runtime acquisition | Configure/build owned copies and record source/runtime hashes |
| `sim/run_test.py`, `tools/connectivity_test.py` | Mission transfer/landing summaries and GCS scenarios | Reuse intent; R1 adds explicit sampled-flight limits, R2 repeatable connection/lifecycle checks |
| `tools/flight_envelope.py`, `spin_test.py`, `yaw_test.py` | Static thrust, trim/glide and rate-response probes | Adapt to owned workspaces/declared tolerances in R4; printed numbers alone are not qualified tests |
| `tools/estimate_aero_vlm.py` | **Already uses AeroSandbox** for EDF coefficients/derivatives | Extend offline in R3; preserve source/domain tags and replace assumed nonlinear/post-stall laws only with evidence |
| `tools/stl_to_geometry.py`, `solidworks_massprops.py` | Geometry reduction and CAD mass extraction | Candidate adapters with units/density/axis/origin checks; CAD estimates are not weighed measurements |
| `sim/manual.py`, `demo.py`, `acro_show.py`, `tools/demo_keytest.py` | Manual/scripted inputs, demonstrations and keyboard probes | Optional later modes, separate from automatic acceptance and real hardware |

The 12 pinned vendor files match their original blob IDs at the reviewed commit.
No vendor refresh is needed. Do not copy legacy process-name termination,
force-arm values, fixed sleeps as readiness or failure-hiding restarts.

## PRISM: read-only simulation/test review

Paths are relative to `software/prism/`. These offer contracts and verification
patterns, not a reason to run two dynamics solvers simultaneously.

| Code reviewed | Useful pattern | Boundary |
| --- | --- | --- |
| `src/prism/six_dof.py`, `six_dof_check.py`, `tests/test_six_dof.py` | Full inertia, active scalar-first quaternions, NED, segment boundaries, half-step refinement; ballistic/rotating-force/conservation tests | Fixed-mass prescribed-load plant differs from JSBSim aircraft; numerical resolution differs from engineering validity |
| `controlled_trajectory.py`, `physical_actuation.py`, `force_actuation.py`, `physical_trajectory.py` and controlled-trajectory tests | Sampled timing, force/torque/rate limits, allocation and residuals | Ideal/exact-state attitude experiments do not establish ArduPilot sensors, estimation or control |
| `dynamic_forces.py`, `aircraft_forces.py`, `aero_tables.py`, `point_polar.py`, `point_polar_csv.py` and aero-table tests | Bounded supplied tables, source labels, reference area/chord/span, free couples versus CG arms, no extrapolation, finite values | Isotropic drag/synthetic polars are not calibrated whole-aircraft data |
| `conventions/frames.py`, `tests/test_conventions.py` | Geometry aft/right/up versus body forward/right/down; active rotations/tensors | Both use the nose origin there: axis conversion does not translate to CG |
| `analysis_contracts.py`, `study_runs.py` and tests | Frozen requests, fingerprints, historical evidence, status/quantity separation, semantic corruption tests | Hash consistency is not authenticity or physical validation; avoid live CAD reads for saved assessments |
| `mass_cases.py`, `mission_performance.py` | Captured mass cases and bounded performance | Data-export candidates; sizing is not the real-time autopilot plant |

R1 uses new REDPOINT code for an explicit profile, input hashes, deterministic
checks and analytical negative fixtures. It imports no PRISM module and copies
no PRISM solver. Future interchange should use documented data exports.

## Rest of the repository

| Area | Relationship | Decision |
| --- | --- | --- |
| `software/FlightSoftware/*.param` | Aircraft/bench snapshots, including a no-arming configuration | Reference only; do not apply hardware/bench parameters wholesale or alter normal arming implicitly |
| `software/python-tools`, `software/prism`, `aero/Airfoils`, CAD exports | Geometry, sections and analysis inputs | Use versioned exports; geometry alone supplies no aerodynamic calibration |
| `aero/whisper` | CFD and solver evidence | Offline qualified coefficients, not real-time CFD |
| `propulsion/Prometheus`, `structures/anvil` | Propulsion/structural engineering | Later qualified engine-map/mass/inertia/load interchange; not replacement SITL launchers |
| `software/Analysis/Python/TVC_reqs.py`, `v_against_t.py` | Earlier control-authority/sizing and low-order trajectory work | Historical reference; prefer newer PRISM data conventions |
| `software/skyfall/skyfall/contracts.py`, `lifecycle.py` | Neutral project references and tool hosting | Future host integration; preserve native simulator ownership |
| `controls/`, `systems/Avionics/`, `systems/Telemetry/`, `testing/Flight/` | Placeholder directories | No implemented flight runtime found there in this tree |

The native reference project, level assets, plugin build products and
ArduPlane/Cygwin binaries are external dependencies. The tracked
`redpoint/unreal/RedpointDummy` is a separate optional fixture. The user's
successful native UE 5.7 build and flight supersede older black-terrain/
zero-packet screenshots; they do not establish physical terrain/contact fidelity.

## Remaining acceptance

Native flight and Mission Planner connection were user-confirmed before merge.
Quantitative saved-flight assessment, native replay registration, Stop/restart
and the earlier viewer-exit investigation remain follow-ups. The model is still
estimated-unvalidated and rendered terrain does not feed JSBSim ground contact.
