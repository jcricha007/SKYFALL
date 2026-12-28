# Mission and flight ownership

HELIX owns geometry, physical packaging, declared component mass/engine data,
CAD qualification and frozen export. REDPOINT owns mission profiles, flight
assumptions, engineering screening, control response, flight dynamics and native
simulation. WHISPER remains the CFD owner; ANVIL, ANSYS and nTop retain their
existing receiving-application roles. This change does not move those solvers
into HELIX or REDPOINT.

| Capability | Owner after handoff |
|---|---|
| Wing/tail/control geometry, exposed area, span, volume, CAD clearance | HELIX |
| Required lift area, flight condition, drag/lift assumptions, installed thrust assumptions | REDPOINT Engineering |
| Mission schedule, performance, stability/control and six-DOF screening | REDPOINT Engineering |
| Volume wave drag and Mach-plane area screening | REDPOINT Engineering |
| Normal-cut area distribution as a geometry inspection | HELIX |
| Native route, wind, launch, ArduPlane control, JSBSim dynamics | REDPOINT Mission setup / Flight |
| Historical simulation reports and source revision receipts | Readable in HELIX; new runs in REDPOINT |

## Working sequence

1. Save the design in HELIX and export **REDPOINT Handoff** for the intended
   configuration. Keep the complete exported folder, including its manifest and bundle.
2. In REDPOINT **Engineering**, choose **Receive HELIX handoff**. The receiver
   verifies the manifest/bundle, creates an independent working project and receipt,
   and retains the original evidence. Modern CAD review types, including sampled
   control motion, are accepted as opaque evidence, not rerun or requalified.
3. Edit **Mission Profile** and **Flight Inputs** in REDPOINT and save. Baseline
   values are inherited by configurations without overrides. A configuration edit
   affects only that configuration. Busy, invalid and stale edits cannot overwrite
   the project. HELIX's source and exported bundle remain unchanged.
4. Use the receiving engineering panels for screening. The Screening pipeline uses
   baseline inputs; the wave/Mach-area tools capture the saved configuration selected
   in Mission Profile. Save edits before opening a study. Each study keeps its snapshot.
5. Native Mission setup / Flight owns the ArduPlane route and JSBSim aircraft.
   Editing screening inputs does **not** silently rewrite the native flight model.
   A validated native-aircraft adapter remains a separate engineering gate.

HELIX's removed launchers and job/pipeline entry points fail with REDPOINT guidance
before creating outputs. Simulation fields remain loadable for old projects and
reports but are excluded from HELIX design/configuration authoring. Historical
failed screening records are informational; they cannot become a new geometry
failure. No saved result is silently declared current or recalculated.

## Optional wave models

Run `redpoint/scripts/Install-WaveWorkers.ps1` explicitly to install the existing
pinned SUAVE/AeroSandbox workers. REDPOINT uses `REDPOINT_SUAVE_PYTHON` and
`REDPOINT_AEROSANDBOX_PYTHON`, with explicit legacy `PRISM_*` overrides supported.
The HELIX installer now redirects. Numerical implementations and legacy report
schemas are preserved. Missing workers fail explicitly; no substitute curve or
flight-fidelity claim is introduced.

## Windows acceptance and retained evidence

Run `redpoint/scripts/Test-HelixFlightOwnership.ps1` in the exact reviewed checkout.
It installs both packages in a commit-specific external environment, preflights
Tk, runs the cross-application boundary suite, then runs every selected desktop
check in a fresh Python process. Any skip, failure or missing test fails acceptance.
It retains JUnit, revision, environment, temporary handoff/received projects and
logs beneath `%LOCALAPPDATA%/HELIX/flight-handoff/`. `-Launch` opens the received
sample in REDPOINT after checks pass. Keep that whole folder with review results.
The sample is a software acceptance fixture, not a flight-qualified aircraft.

Installed Windows, optional SUAVE/AeroSandbox, SITL/Unreal and aircraft physics
qualification are separate from the Linux software results recorded alongside
this document. No native flight run is claimed by this ownership change.
