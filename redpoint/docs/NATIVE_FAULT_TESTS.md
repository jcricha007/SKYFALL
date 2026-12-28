# Native fault tests

Cayley's instructor failures (`js/systems.js`, upstream pin
`2d52a5b76208c19d9dcd18ac1a3f954e859f6948`) inspire this REDPOINT-owned
schedule adapter. No Cayley dynamics or reliability rates are used. ArduPlane
still commands the aircraft; JSBSim remains the dynamics authority. Piston
magnetos, carburetor icing, vacuum pumps, hydraulic failures and structural
breakage are **not** implemented for the native EDF model.

Open **Configuration → Fault tests**, stage the EDF-loss example, review/edit
its JSON and Apply. Save the scenario, then start a fresh run. This is
interactive **preflight schedule authoring**, not an immediate in-flight fault
button. Disable faults removes the schedule from the next scenario only.
Reload discards the draft; stale drafts cannot overwrite a changed scenario.
Existing **Flight environment** controls own sensor noise, sample freeze and
delay. These effects can coexist with a fault schedule without duplication.

Optional scenario field:

```json
"fault_schedule": {
  "schema_version": 1,
  "events": [
    {"id":"power-loss","kind":"edf-power","target":"edf",
     "start_s":20,"duration_s":5,"fraction":0},
    {"id":"jam","kind":"control-jam","target":"elevator",
     "start_s":30,"duration_s":5},
    {"id":"runaway","kind":"control-runaway","target":"rudder",
     "start_s":40,"duration_s":5,"position_norm":1,"rate_norm_s":0.2}
  ]
}
```

- Times are simulation seconds since **run start**, not launch or wall time.
  Windows are start-inclusive/end-exclusive. Application is quantized to the
  first eligible JSBSim integration step. Faults only apply during FLIGHT;
  missed windows during HOLD/RAMP remain not-applied. Stop/crash can truncate
  a window. Repeating requires a fresh run directory and unchanged inputs.
- `edf-power` fraction is 0–1 available **thrust**, multiplied after the EDF
  spool/thrust table. 0 is loss, 0.4 is 40% nominal instantaneous thrust. It
  is not an electrical power fraction. Battery current remains nominal.
- `control-jam` freezes the measured output at the first eligible step.
  `control-runaway` moves from that output toward `position_norm` (−1 to 1)
  at `rate_norm_s` (0.001–100 full normalized units/second). Targets are
  aileron, elevator or rudder. Both override surface position downstream of
  the normal actuator. Nominal actuators continue tracking commands beneath
  the override. Expiry restores nominal output immediately, which may jump;
  it does not model a physical repair or mechanical release transient.
- At most 100 events, unique IDs, finite numbers and no overlapping windows
  on one target. Windows must fit the scenario duration. Unknown fields,
  kinds and unsupported generated-model components fail before run creation.
  The adapter specifically requires the existing EDF and three native control
  channels; adding other engine/actuator models needs a new reviewed adapter.

## Evidence

`fault-requested.json` freezes the request (also in hashed `scenario.json`).
`fault-output.csv` records each applied integration step: start time, event,
controller command, requested effective setting, and actual JSBSim output
(force in lbf or surface angle in rad). `fault-result.json` reports each
request as applied/not-applied, first/last applied times and sample count.
“Applied” means at least one step, not the entire requested duration or safe
recovery. Fault evidence is retained on stop/crash after adapter startup.
If startup fails before adapter creation, only the request exists, and no
application must be inferred. Use truth.csv, bridge/session results and
sensor-output.csv together. Fault CSV is not independently tamper-sealed.

## Windows acceptance (not executed in cloud)

1. Run the existing native Windows setup and start REDPOINT with a known
   native scenario. Confirm the Fault tests tab fits and can scroll/edit JSON.
2. Stage example, Reload, and verify it disappears. Stage again, apply/save,
   reopen, and verify the same schedule. Change scenario before applying a
   stale draft; confirm refusal. Invalid/overlapping events must not save.
3. Schedule after actual launch. Run nominal and EDF fraction 0 / 0.4 cases.
   Confirm requested timing vs fault-output, actual zero/reduced force, and
   retained ArduPlane command and nominal battery-model limitation.
4. Test each surface jam and runaway. Confirm frozen/rate-bounded actual
   output, visualization, expiry return, and final status. Stop before a window
   and during a window; do not interpret partial application as completion.
5. Repeat with the same frozen scenario and sensor seed. Compare application
   evidence and native truth; record runtime versions and any differences.
6. Disable faults; rerun nominal. Confirm no fault files, no latent fault
   state, and normal Stop/cleanup. Exercise all existing flight assessment
   limits without relaxing known failures.

These are engine/protocol integration tests, not aircraft accuracy, reliability,
airworthiness or flight-training qualification claims.

## Implementation checks

Cloud checks with Python 3.12 and JSBSim 1.3.3:

- Focused native regression selection: 220 passed before the final two
  adversarial tests were added.
- Final fault/environment selection: 36 passed, including actual JSBSim
  partial-thrust scaling, jam capture/restoration, repeated output equality,
  substep boundaries and failed-step reporting.
- Full suite attempt: 1195 passed, 59 skipped, 18 failed in 345.34 seconds.
  All 18 failures occurred at Tk initialization because the environment had
  no display, including the new fault editor test. That run collected before
  the last two adversarial tests were added; they are covered by the final
  focused run. This is not an all-green full-suite or UI acceptance result.
- No Windows, native ArduPlane or Unreal acceptance was performed for faults.
