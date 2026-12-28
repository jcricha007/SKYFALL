# Mission Profile ownership — first increment

REDPOINT owns mission-profile authoring. **Engineering → Mission Profile**
inherits HELIX's former **Flight & mission** controls. Open an existing received
workspace, or export a HELIX handoff and receive it into a new REDPOINT workspace.
The Mission Profile page opens first after receiving/opening the workspace.

| Control | Stored input | Unit |
| --- | --- | --- |
| Design altitude | `flight_condition.altitude_m` | m MSL |
| Design Mach | `flight_condition.mach` | dimensionless |
| Launch speed | `flight_condition.launch_speed_m_s` | m/s |
| Maximum stall speed | `flight_condition.maximum_stall_speed_m_s` | m/s |
| Target acceleration | `mission.target_acceleration_m_s2` | m/s² |
| Supersonic dwell | `mission.dwell_time_s` | s |
| Target hold | `mission.hold_duration_s` | s |
| Usable fuel gate | `mission.usable_fuel_kg` | kg |

Choose the aircraft configuration, edit inputs, then **Save mission profile**.
All values must be finite; altitude/dwell/hold allow zero, the other inputs must
be positive. Individual solvers retain their own applicability limits. A saved
profile is an input definition, not a successful analysis or qualified aircraft.

Baseline edits propagate to configurations without an override. Named-configuration
edits preserve existing overrides and add only changed fields; simply saving a
profile does not pin inherited values. The page rejects stale edits and blocks
saving while engineering studies are active. **Discard edits / reload** explicitly
abandons uncommitted form text. Save before closing or switching workspaces.

## Storage and compatibility

The authoritative editable values live in the REDPOINT workspace's
`project/project.prism`. The legacy extension and section names are retained for
the migrated engineering readers. There is no second mission JSON or synchronized
HELIX backing file. Project identity, all configurations, unexposed mission fields,
historical results and artifact references survive saves. Atomic project persistence
retains the previous revision as `project/project.backup.prism`.

The original `source.prismbundle`, `handoff.json` and receipt remain frozen.
HELIX still reads/writes its historical snapshot for schema compatibility and
design calculations that reference flight assumptions, but its Design State and
configuration editor no longer author mission values. Existing mission overrides
remain visible as read-only snapshot rows in the HELIX configuration editor.
Legacy APIs/readers are preserved. This is not a destructive cleanup of old files.

A new HELIX handoff always creates a new REDPOINT workspace. It cannot silently
replace an edited profile in an existing workspace. Rebinding a newer geometry
handoff to an existing mission is a subsequent increment requiring explicit
identity/revision/conflict handling.

## Which definition drives which operation

| REDPOINT page | Authority in this increment |
| --- | --- |
| Mission Profile | Inherited screening flight/mission inputs, baseline and configuration overrides |
| Screening pipeline | Existing ten-stage adapters read the baseline fields; some stages still update the working design/altitude according to the established pipeline order. Selecting a profile configuration does not switch this baseline pipeline. |
| Mission Performance | Separate prescribed segment schedule, mass case, fuel reserve, aero applicability and installed engine setting |
| Mission setup | Native ArduPlane route, launch, steady wind and JSBSim model overrides |
| Run review | Frozen flight evidence and declared assessment limits |

Changing a profile refreshes dependency receipts and retains old reports. Studies
whose captured inputs actually depend on the edited fields become stale; unrelated
reports need not. This PR does not translate profile targets into a mission schedule,
upload a native route, change flight-assessment limits, or replace the JSBSim model.
Those mappings need explicit units, frames, model coverage and review before use.

## Local Windows acceptance

Use a clean checkout at the reviewed commit and the existing REDPOINT Python
environment (installed with `.[flight,test]`). From `redpoint/`:

```powershell
& .\scripts\Test-MissionProfile.ps1 -ExpectedHead '<reviewed 40-character commit>' -Open
```

`-PythonExe` can point to another checkout's REDPOINT virtual environment; tests
and the opened application import this checkout's source. `-Workspace` opens an
existing received workspace. `-Full` runs all REDPOINT tests before the focused
HELIX compatibility checks. The focused gate requires Tk and rejects skipped checks.
Transcript, JUnit reports and `validation-summary.json` remain under
`.runs/verify-mission-profile-*`, even on failure. No Unreal rebuild is required.

Manual check: open the received workspace, edit/save a baseline and a named
configuration, reopen it, and confirm the values. Confirm HELIX has no editable
Flight & mission section and retains old mission overrides. Confirm native Mission
setup still shows its original route. Native flight and physical validation remain
separate acceptance work.

## Next increments

1. Bind a persistent REDPOINT mission to revised HELIX geometry with an explicit
   conflict review, retaining the profile and provenance. Add configuration-scoped
   screening runs before applying named profile overrides to the baseline pipeline.
2. Introduce reviewed mappings from profile targets to prescribed mission segments
   and flight-assessment limits; report unsupported mappings.
3. Generate and review native route/scenario inputs with a frozen profile revision
   captured in every flight. Keep existing waypoint-limit findings visible.
