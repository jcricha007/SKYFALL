# HELIX → SKYFALL engineering handoff

**Mission/flight ownership closeout (2026-11-07).** [The handoff boundary](FLIGHT_OWNERSHIP.md) now places mission and flight input authoring, screening execution, wave studies and native flight in SKYFALL. HELIX retains design/CAD checks, immutable export and historical evidence. This closes application ownership; installed acceptance and physical flight qualification remain separate gates.

HELIX is the new name of PRISM. The v1 producer ID, archive format, and legacy receive command remain compatible.

SKYFALL is the destination for HELIX's **Internal Simulation** workspace.
HELIX remains the aircraft design and external engineering application hub.
The migration transfers executable engineering tools, inputs and saved evidence;
it does not reduce the handoff to a few derived flight-model numbers.

## Delivered tools

| Existing Internal Simulation function | SKYFALL destination |
| --- | --- |
| Legacy Screening / Stage Results | Ten-stage screening pipeline with recorded stage results |
| Mass & Sizing | Captured sizing and full-tensor layout assessment |
| Mass Cases | Configuration-owned loading cases, CG and mass budgets |
| Propulsion Cases | Declared engine maps, interpolation, coverage and fuel flow |
| Performance Cases | Lift/drag/thrust/power balances and bounded aero tables |
| Mission Performance | Segmented fuel, mass, distance and reserve calculations |
| Performance Comparison | Captured source comparisons and signed deltas |
| TVC Screening | Reviewed vane authority and source-mass capture |
| Attitude Response / Attitude Control | Rotational plant, full inertia and controlled response |
| 6-DOF Trajectory | Prescribed loads, force providers, polar tables, controllers, physical actuation and 3D replay |
| Actuation Studies | Captured parameter studies, cancellation, cache and retained results |

The ten screening stages retain constraint/mission sizing, lift/area, wing sizing,
drag budget, transonic sizing, transonic feasibility/fuel, mass properties, TVC,
VTOL transition and nozzle calculations. `engineering/MIGRATION.json` records
source and port hashes at OXCART commit `0db8e38`. Numerical implementations
retain their formulas. Application paths, external adapter discovery and the
workspace host change. Legacy `prism.*` adapter IDs and archive schemas remain
stable so old simulation results can be opened.

The port contains the solver dependency closure, including geometry/convention
and project-contract helpers. It imports no installed `prism` package and does
not require CadQuery, ANSYS, WHISPER, Qt or Unreal to run engineering studies.
Optional Qt mass-layout editing is not exposed; HELIX's existing layout files
are captured, and their mass/inertia calculations execute in SKYFALL.

## Desktop workflow

1. Save the aircraft in HELIX. Use the flight handoff export in the installed HELIX version.
   The current form and selected configuration are captured; all configurations
   and project-owned evidence travel together. This does not save over HELIX.
2. Open SKYFALL, choose **Engineering → Receive HELIX handoff…** and
   select the exported `handoff.json`, then a parent folder for a new workspace.
3. Run the transferred tools in SKYFALL. **Save working copy** and retained
   analyses write only within the received workspace. The original bundle bytes
   stay in `source.prismbundle`; `project/project.prism` is the working copy.
4. In HELIX, the receipt checker verifies the received handoff ID,
   configuration, project identity and exact manifest/bundle SHA-256 values.

The receipt confirms receipt of bytes and identities. It is not authentication,
physics qualification, proof of tool parity or permission to overwrite HELIX.
Changing a design requires a new export and receipt; imports never silently
replace an existing SKYFALL workspace or running flight scenario.

## Captured inputs and evidence

The handoff contains a verified HELIX project bundle plus the exact baseline
YAML/engine-profile files and linked mass layouts used by all configurations.
Ordinary external file attachments are also captured. External **packages** must
first be made project-owned in HELIX; export reports this explicitly instead of
dropping them. Missing inputs fail export. Received inputs are hash checked and
their known path fields are rebased into the new workspace; numerical fields,
units, body/NED axes, origin and configuration identities are preserved.

Existing saved runs remain historical evidence. Rebased input paths can change
freshness fingerprints; no old run is relabeled as a current successful result.
External CAD/ANSYS/nTop/WHISPER assets remain evidence files, with their source
qualification unchanged. Their executors remain in their existing applications.

Archive extraction enforces portable relative paths, no traversal/symlink archive
members, unique names, file-count/size bounds and checksums. Imports publish only
after verification; errors remove the staging directory. Destination overwrite,
future schema versions, unknown input targets, duplicate/omitted inputs, identity
mismatches and changed files are rejected.

## CLI

```powershell
# Run in the HELIX environment, from software/prism:
python -m prism.redpoint_handoff --project C:\work\aircraft.prism --output C:\work\handoff --configuration baseline

# Run in the SKYFALL environment, from skyfall:
.\.venv\Scripts\python.exe -m skyfall helix-receive C:\work\handoff\handoff.json --output C:\work\received
.\.venv\Scripts\python.exe -m skyfall engineering --workspace C:\work\received
```

No application is launched by importing a handoff. Native flight continues to use
the established **ArduPlane → OXCART JSON bridge → JSBSim → Unreal** chain. These
engineering plants are separate study modes; their mass/aero/controller outputs
are not silently substituted into the native JSBSim model. A later, explicitly
reviewed model adapter must map and qualify those parameters.

## PRISM retirement included in PR290

PR290 now includes the removal, at the user's request. PRISM no longer mounts an
Internal Simulation workspace or any of its eleven study panels. The numerical
manual-tool cards are removed too. The old standalone module launchers and the
22 simulation run/qualification CLI modes stop with SKYFALL handoff guidance
before reading inputs or writing runs. They do not launch another application.

PRISM still owns design editing, configuration/geometry capture, airfoil and
physical-layout authoring, CAD export, WHISPER/ANVIL/ANSYS/nTop integration and
project/job/history services. Its former simulation workspace provides the flight handoff, **Saved Screening** and **Screening Details**. The latter two are
read-only views of previously saved pipeline results. Shared **Saved Analyses**,
archive inspection/retention commands, project copy and bundle loading remain.
No user projects, histories, local runtimes or output directories are deleted.

The ANSYS panel now inherits a generic captured-analysis control base instead of
a mass-simulation panel. PRISM's lower-level calculation, request and archive
compatibility modules remain where shared design or saved-evidence verification
uses them; this is an application/UI retirement, not a purge of project schemas
or reusable math libraries. Active adapter discovery advertises only PRISM's
geometry demonstration and native ANSYS services. New internal simulation
features and fixes belong in SKYFALL.

The migrated UI regressions now run against SKYFALL, including reviewed inputs,
retention, cancellation, physical actuation and 3D replay. PRISM's former CLI run
acceptance tests are replaced by retirement-before-I/O tests and saved-result
inspection/retention tests across ten report families. Numerical and historical
library regressions remain; no physical tolerances or qualification findings are
relaxed.

## Windows acceptance before merge

PR290 is merged. This remains the manual checklist for a real user project;
merging alone does not supply missing test evidence. SKYFALL now embeds
Engineering in its main window. For the next focused check, use
`scripts/Test-UnifiedWorkbench.ps1 -Open`; the longer retirement script remains
available for changes that affect both applications.

1. Reinstall the branch's SKYFALL package and the PRISM package in their existing
   environments. Close both apps before updating. Do not modify other worktrees.
2. From the `skyfall` folder, set `SKYFALL_HELIX_ROOT` to the standalone HELIX checkout and run `./scripts/Test-PrismHandoff.ps1 -Open`. This runs
   SKYFALL's tests plus PRISM retirement, archive, navigation and ANSYS controls
   against this checkout, then opens SKYFALL Engineering. It uses local Python
   processes, never GitHub Actions or native solver execution.
3. Open updated PRISM and load a real project with historical simulation results.
   Confirm the simulation workspace is absent, saved results remain readable and
   design/external-tool pages still work. Export a flight handoff.
4. Receive it in SKYFALL, run representative mass/inertia, propulsion,
   force/trajectory and mission cases, retain/reopen results, and exercise replay
   and cancellation. Check the receipt back in PRISM. Keep the source project and
   files unchanged except any explicit save/retention action.
5. Review existing failed/attention/coverage findings; a handoff receipt or
   passing regression suite does not qualify the aircraft or native flight model.

GitHub Actions remain unused; all validation is local. The existing native
ArduPlane/JSBSim/Unreal chain and flight acceptance limits are unaffected.
