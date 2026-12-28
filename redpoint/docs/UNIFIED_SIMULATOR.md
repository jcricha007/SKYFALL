# Unified REDPOINT simulator

REDPOINT provides one design-testing experience for HELIX aircraft, reference
aircraft, piloted flight, automated campaigns and engineering review. Cayley's
aircraft, aerodynamics, systems and cockpit work contribute to this product.
The primary objective is a realistic, responsive simulator that explains how a
design behaves and how strongly the available evidence supports that prediction.

## First interface increment

The Flight page now selects the configured HELIX/native aircraft or any of the
nine Cayley reference aircraft. Start flight and Stop session use the workbench's
existing worker lifecycle. Flight displays and the embedded Cockpit page consume
the selected session's telemetry. Aircraft setup provides reference starting
altitude, speed, heading, pitch, throttle and duration. Loading a flight request
retains its declared origin, complete controls and scheduled events.

The configured aircraft follows the existing JSBSim/ArduPlane/Unreal workflow.
Cayley reference flights use the existing fixed-step Node runner, save a
reference.json recording in a fresh reference run folder, then play that recording
at its simulation clock rate in the main flight displays. The source and playback
state appear on screen. The phase card identifies reference data. The cockpit
reports TAS for these reference recordings. An explicit matching navigation
profile supplies station locations, elevation and magnetic variation.

Run review can open reference recordings in the same displays. Browser simulator
access and the existing import/export tools remain available from Run review.
The browser retains the interactive source flight experience while continuous
source piloting and rendering integration are built. The desktop source runner
currently covers airborne, still-air experiments and scheduled controls. Its
output remains reference evidence with Cayley provenance.

HELIX handoff review and supported input application are available through the
Aircraft page. The common controls do not yet produce a single persistent aircraft
project or convert the nine reference aircraft into native JSBSim definitions.
Those are explicit subsequent deliveries below.

## Delivery sequence

| Stage | Result for the user | Completion evidence |
| --- | --- | --- |
| 1. Shared flight workspace | Aircraft selection, setup, Start/Stop, telemetry, cockpit and reference review in the main window | Real Windows controls, repeated runs, cancellation, errors, close/reopen, small-window layout and source identity |
| 2. HELIX aircraft project | One persisted design revision with geometry, frames, mass, CG, inertia, controls, propulsion, aerodynamic inputs and evidence coverage | Round-trip projects, revision changes, partial input sets and explicit unsupported envelope checks |
| 3. Continuous flight session | Shared live control bindings, joystick/keyboard input, time controls, recording and runtime supervision for supported aircraft | Fixed-step convergence, input latency, focus loss, dropout, repeated start/stop and isolated backend failure |
| 4. Unified visual flight experience | A primary 3D flight workspace, cockpit/external cameras, geometry and control-surface animation, navigation and replay | Coordinate/unit registration, measured frame pacing, visual/physics time alignment and identical live/replay geometry |
| 5. Aircraft and environment fidelity | Reviewed Cayley aerodynamic/system contributions, propulsion types, gear/contact, atmosphere, weather and sensors integrated through explicit model capabilities | Force/moment comparisons, trim, energy balance, ground contact, gust response, sensor timing and system failure cases |
| 6. Engineering studies in flight | HELIX geometry and available WHISPER/ANVIL evidence drive bounded flight models and recorded engineering channels | Input provenance, coupled-response benchmarks, domain enforcement and responsive live simulation under load |
| 7. Correlation and usability | Repeatable reference-aircraft and HELIX campaigns, measured-data comparisons, uncertainty and polished installation/workflows | Published residuals and coverage, repeated Windows campaigns and complete first-use design-to-flight review |

## Model integration rules

Each aircraft has one authoritative dynamics calculation per session. The common
session interface carries identity, reference frames, units, capabilities, inputs,
outputs, timing and evidence. Cayley's lifting-line, wake, propeller and system
models can be reused behind that interface or adapted where a verified equivalent
exists. Coupling models requires force/moment and energy accounting to prevent
double-counting. Integrating the UI does not establish physical equivalence.

A HELIX design may initially have geometry alone, then gain mass properties,
aerodynamics, propulsion and structural information. The UI should expose the
fidelity supported by the actual inputs and the validity domain of each model.
It should let users see the design, fly supported conditions and trace an observed
response back to the model and data that produced it. Expensive engineering
calculations feed reviewed flight models while live integration maintains its
timing budget.

## Experience criteria

- Aircraft selection, scenario setup, flight and review retain the selected project.
- Flight actions expose progress, cancellation, recovery and saved results in place.
- Cockpit instruments, control animations and cameras follow the authoritative state.
- Frame pacing and control latency are measured independently of simulation step size.
- Advanced provenance and numerical diagnostics remain accessible from the relevant
  aircraft, environment or result, with concise status on the flight workspace.
- The native launch entry point loads the configured scenario and viewer paths.

## Validation for the first increment

Run from redpoint using its configured Python environment.

```powershell
python -m pytest -q tests/test_unified_reference.py tests/test_live_navigation.py tests/test_cayley_headless.py tests/test_cayley_bridge.py tests/test_unified_desktop.py tests/test_desktop.py
python -m pytest -q
```

Then open the native launcher and verify a configured HELIX/native flight still
opens Unreal. Select a reference aircraft, edit its initial conditions, run it,
open Cockpit with a matching profile, stop during playback and review its saved
reference.json. Repeat with ASK 21 and a loaded control schedule. Inspect at
1120×760 and at the normal desktop size. Node.js is required for source flights.

The new Windows UI tests execute a real Cayley flight and verify recording,
shared plots, source flags, cancellation, worker failure, request persistence,
embedded cockpit ownership, close and saved-recording preservation. Full native
flight, rendering and physical correlation retain their own acceptance checks.
