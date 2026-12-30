# Engineering inputs and honest flight fidelity

SKYFALL accepts a versioned JSON bundle of CAD, aerodynamic and structural data,
individually or together. This first increment accepts explicit native-model
mappings and review evidence, not raw STEP, CFD directories or FEA result files.
It compiles once before flight. No CAD/CFD/FEA solver is added to the live loop.

## Workflow

1. Capture a native definition with `python -m skyfall aircraft-capture aircraft.json`.
   Use its SI field shapes to prepare the supported mappings below. A captured
   demonstration value is still an assumption, not a measurement.
2. Write a bundle with `schema_version: 1`, `kind: "redpoint-engineering-inputs"`,
   `configuration_id` identifying the aircraft revision, and an `inputs` object.
3. Run `python -m skyfall engineering-compile bundle.json scenario.json`.
   Add `--scenario existing.json` to retain mission and runtime settings. The
   command refuses to overwrite a scenario. Review its fidelity report.
4. Run `python -m skyfall engineering-fidelity --scenario scenario.json` to
   inspect the report again. Use the ordinary `prepare`, `smoke`, `physics-cases`,
   `desktop --scenario scenario.json` or authorized flight workflow thereafter.

Minimal structural-evidence-only bundle:

```json
{
  "schema_version": 1,
  "kind": "redpoint-engineering-inputs",
  "configuration_id": "aircraft-A-revision-4",
  "inputs": {
    "structures": {
      "source": {"status": "calculated", "reference": "ANVIL study 17"},
      "evidence": "Modal study available for review; no flexible dynamics mapping"
    }
  }
}
```

Each input has a `source` object with `status` (assumed, calculated, measured)
and a nonempty `reference`. It must have at least one supported mapping or a
nonempty `evidence` string. An optional per-input `configuration_id` must match
that of the bundle. This is a declared association, not automatic geometric
registration or verification of the source study. All sources must describe the
same aircraft and coordinate conventions; the importer cannot infer that fact.

## Supported mappings

- `cad`: complete `mass` and/or `reference` groups from the native definition.
- `structures`: complete `mass` group, or evidence only. Imported mass/CG/inertia
  affect rigid-body dynamics. Stress, modal and stiffness evidence does not.
- `aero`: complete `aerodynamics` group and/or `coefficient_maps`, plus an explicit
  `envelope`. Mach coefficient maps replace the set of maps, not individual
  entries. Supplying complete baseline aerodynamics without maps removes old
  maps so they cannot silently override new tables.

Native definitions use SI. CG positions use aft/right/up structural axes;
inertia is about CG in forward/right/down body axes. No frame conversion or
parallel-axis shift is inferred. Mass tensors must satisfy existing physical
checks. Aerodynamic tables must cover their declared envelope. An imported
envelope cannot exceed the captured baseline envelope, because retained damping
and control derivatives are not qualified beyond it. Wider envelope qualification
requires a separately reviewed full aircraft definition, not this partial importer.

If CAD and structures both supply mass, compilation fails. Select one explicitly;
there is no last-writer-wins behavior. Invalid mappings fail before a run directory
is created. Missing capabilities retain the captured effective baseline. This may
be a previous imported native aircraft, not necessarily the demonstration model.
An empty inputs object is supported as an explicit baseline-only compilation.

## Evidence and limitations

The frozen scenario embeds the bundle, baseline and canonical SHA-256 bindings.
Every prepared run saves `engineering-fidelity.json`, its frozen scenario and
native definition. Revalidation detects changed bundle/baseline/aircraft values;
recompile after editing. Hashes establish consistency, not source authenticity.
Reports distinguish mapped groups and coefficient maps from baseline groups,
retain evidence-only domains and list the operating envelope. A mapped coefficient
map does not upgrade retained control/damping derivatives to imported data.

Fidelity is a capability breakdown, not a single quality score. Source labels are
assertions, not proof. Geometry does not generate aero; FEA does not enable
flexible-body or failure physics. All models remain unvalidated pending physical
correlation. This increment does not run external solvers, validate real aircraft,
or establish real SITL/Unreal acceptance.

## Checks

Run `python -m pytest` from `skyfall/`. Focused tests cover all eight domain
combinations, missing data, conflicting ownership, configuration mismatch,
provenance changes, saved run reports, no-overwrite CLI, and native JSBSim mass
and coefficient-map effects. Synthetic fixtures do not demonstrate accuracy.

Sequential imports into a compiled scenario must use the same configuration ID.
They retain prior domains and source evidence; a supplied domain replaces that
whole domain. The bundle hash binds this cumulative effective bundle. For a new
aircraft configuration, start from a separate baseline scenario. Inputs cannot be
silently relabeled as a different aircraft.

## Fixed-wing installation in the flight workspace

Build the selected design once with its provisional inputs. Export an editable
copy from the case folder with the following command from the SKYFALL directory.

```powershell
python scripts/export_flight_inputs.py path/to/case.json reviewed-inputs.json
```

Retain the configuration ID. Remove groups you are not supplying. Review each
group against the current installation, replace the source reference and
declare assumed, calculated or measured data. Assumptions stay flagged.
Use **Add inputs**, select the edited JSON and rebuild. A single WHISPER
point or ANVIL modal participation file remains review evidence only.

- **actuation** supplies the three control travel limits in degrees, rates
  in degrees per second and PWM calibration.
- **contacts** supplies named CAD contact positions in metres aft, right and
  up plus ground stiffness, damping and friction.
- **stability** supplies both coordinates in structural metres. The aerodynamic
  reference drives the JSBSim force application point. The neutral point
  enters the static margin calculation. CAD still supplies span, chord and area.
- **engine** requires propulsion geometry and spool response plus a rectangular
  table of installed thrust in newtons. Rows are increasing true airspeed in
  m/s, columns are throttle from 0 to 1. The engine table already includes
  installation losses. An absent table exports as empty axes and is deliberately
  unusable. A measured static thrust alone cannot describe the dynamic engine.
- **aero** supplies aerodynamic tables, derivatives and an explicit validity
  envelope. Add Mach maps only where supported. Retain measured mass evidence
  separately and use a framed full tensor for a structural mass replacement.

Always inspect reported fallback values and use separate bench and flight
measurements to assess accuracy before making performance claims.
