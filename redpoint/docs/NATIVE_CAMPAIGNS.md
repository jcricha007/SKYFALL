# Repeated native flight campaigns — R2B

A campaign runs the existing native supervisor sequentially: one scheduled Stop
trial, then two or more fresh automatic flights. Every trial gets its own EEPROM,
generated model, logs and child processes. The generator, flight controller,
JSON bridge, physics, route, Unreal overlay and limits are unchanged.

## Run on the configured Windows desktop

Close any active simulation first. The existing native configuration and Python
environment are reused; **no Unreal rebuild or runtime download is required**.

```powershell
& .\scripts\Run-NativeCampaign.ps1 -Repeats 2
```

The first trial requests Stop when recorded simulation time reaches five seconds;
its viewer closes during cleanup. The next two viewers run full flights through
normal disarm and close during cleanup. Keep each viewer open. Keep Mission Planner disconnected
until each mission upload finishes. This starts the configured owned GCS process;
it does not prove that Mission Planner connected or displayed correct telemetry.

The command prints a fresh archive path under `redpoint/.runs/campaign-*` and a
compact final JSON summary. Expect several minutes for two complete native
flights plus Unreal startup. A lifecycle failure stops the batch before another
flight starts. A spatial/profile failure is retained and allows the remaining
flights to run, so the same behavior can be measured repeatedly.

For previously declared project limits:

```powershell
& .\scripts\Run-NativeCampaign.ps1 -Repeats 3 -Profile '.\box-flight-limits.json'
```

`-StopAfter` changes only the scheduled Stop trial's simulation-time trigger.
It must be positive and less than scenario duration. `-Repeats` accepts 2–10
complete flights. `-Output` selects a **new** archive directory; existing
directories are never reused, resumed, deleted or overwritten.

Generic installed CLI, including headless local SITL:

```text
python -m redpoint campaign --scenario SCENARIO.json --output NEW-CAMPAIGN --repeats 2 --stop-after 5 --profile LIMITS.json
```

The generic command does not silently add a viewer. `coverage` records whether a
viewer was required/configured and whether Mission Planner was configured. A
headless Linux campaign is not native Windows/Unreal acceptance.

## Interpret the summary

| Field | Meaning |
| --- | --- |
| `state` | `completed`: the full planned sequence finished; `failed`: a lifecycle/evidence/input problem stopped it; `cancelled`: the user stopped the batch |
| `integration_status` | Whether expected terminal states, saved files/events, required child exits, input identity and exclusive port-release probes passed |
| `flight_profile_status` | Combined assessment of full flights only; stopped probes are not assessed as completed flights |
| `accepted` | True only when integration passed and every planned full flight passed the declared profile; still not aircraft-model validation |
| `flights_completed` | Number of full flights with the expected mission-ended state and passed integration checks |
| `metric_ranges` | Min/max/spread across those completed flights; descriptive measurements with no new tolerance or determinism claim |

With the inherited example model and box route, the expected baseline is
`integration_status: passed`, `flight_profile_status: failed`, `accepted: false`.
The known ordered-waypoint failure must remain visible. Do not loosen the limits
to obtain acceptance. Each flight's assessment retains the closest sample time,
altitude and altitude-eligible miss distance added in R2A.

Exit codes: **0** all integration/profile checks passed; **1** integration or
flight-profile failure; **2** incomplete/inconclusive evidence; **130** user
cancellation. The summary separates the reasons for code 1. An incomplete cleanup
is an integration failure even if cancellation was requested.

## Archive contents

| Path | Contents |
| --- | --- |
| `campaign.json` | Plan, current/final state, per-trial checks, summary, coverage, package versions, hashes and limitations |
| `scenario.json`, `profile.json`, `model_resolved.json` | Effective frozen scenario, declared limits and expected resolved model |
| `trials/000-stop/` | Normal REDPOINT run directory for the scheduled cancellation |
| `trials/001-flight/`, `002-flight/`, etc. | Normal run directories for each automatic flight |
| `diagnostics/<trial>/inspection.json` | Saved-run consistency result |
| `diagnostics/<trial>/events.json` | Event-journal consistency, mission observations and process lifecycle |
| `diagnostics/<flight>/assessment.json` | Complete unchanged-profile assessment, including waypoint diagnostics |

The index is checkpointed through a temporary file and replacement in the new
campaign directory. A crash can leave a `running` index, which is not acceptance.
Completed run files are inspected read-only. Diagnostic reports are written
outside their source trial; the index records their SHA-256 values. The profile,
scenario and model archive hashes are checked during the batch. SITL executable
identity is checked before each new session and against each recorded run.
Model identity uses the same saved-byte writer as individual sessions, including
Windows newline handling. External DLLs, Unreal content and host configuration
are not frozen by this executable hash.

Each trial also probes the normal exclusive UDP/TCP endpoints after cleanup.
The campaign never enables port reuse or kills processes by name. These probes
describe availability at that moment, not a reservation against another program.
Child exit code 1 after a requested Windows termination is valid recorded
cleanup; do not mistake it for an unexplained viewer crash.

Hashes and internally consistent reports are not authenticated flight data.
Reports describe saved evidence at collection time; editing an archived run can
make them stale. Use the existing `inspect`, `flight-events` and `assess` commands
on a specific trial when revisiting its evidence.

## Cancel the whole batch

Press **Ctrl+C** in the campaign terminal, or create a request in the exact
printed campaign directory from another PowerShell window:

```powershell
Set-Content -LiteralPath '.runs\YOUR-CAMPAIGN\stop.request' -Value 'stop'
```

The request is relayed during startup and flight. REDPOINT cleans up its active
session and starts no further trials. Evidence already collected is retained;
missing repeats cannot result in a pass. The campaign request is separate from
each dynamics worker's internal `stop.request`.

## Remaining R2 work

This increment automates the verified Stop/restart sequence and repeated
measurements. It does not inject viewer faults, validate native rendering or
register live and replay views. Those checks remain the next R2 increment;
manual viewer-close handling was verified by the user before merging #265.
The known waypoint miss remains a controller/model investigation, not a reason
to replace the existing OXCART dynamics path.
