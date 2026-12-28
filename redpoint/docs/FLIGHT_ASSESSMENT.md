# Assess a recorded native flight

`inspect` checks consistency between saved files. `assess` also compares a
recorded native flight with explicit limits. A consistent run can still fail its
mission, miss a waypoint, have a recording gap, or stop far from the LAND target.
No runtime starts and no source-run file changes.

## Windows: assess the existing completed run

After checking out this branch, use the existing environment. No Unreal rebuild
is needed for this Python-only feature.

```powershell
& {
    $ErrorActionPreference = 'Stop'
    Set-Location '.\redpoint'
    $run = '.runs\20261030T013950.754476Z'
    if (-not (Test-Path -LiteralPath (Join-Path $run 'run.json'))) {
        throw 'Saved run not found; use the completed native run directory.'
    }
    $output = Join-Path $PWD.Path ('.runs\assessment-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff') + '.json')
    & .\scripts\Assess-Flight.ps1 -Run $run -Output $output
    if ($LASTEXITCODE -gt 2) { throw 'Assessment command failed.' }
    if (Test-Path -LiteralPath $output) { Write-Host "Assessment report: $output" }
}
```

The default profile is an **example**, not requirements derived from flight
data. A 50 m gate failure is plausible given the earlier autopilot message
reporting a waypoint passed at 110 m; only the saved trajectory establishes the
actual result. Do not change limits merely to pass this run.

## Declare limits before a new campaign

Copy the packaged profile to an editable local file without overwriting one:

```powershell
& {
    $ErrorActionPreference = 'Stop'
    $destination = Join-Path $PWD.Path 'box-flight-limits.json'
    if (Test-Path -LiteralPath $destination) { throw 'Limits file already exists.' }
    Copy-Item -LiteralPath '.\src\redpoint\resources\flight-profile.json' -Destination $destination
}
```

Edit the JSON to declare the intended experiment and tolerances, then select it
in **Events / results → Assess saved flight (choose limits)**, or use:

```powershell
& .\scripts\Assess-Flight.ps1 -Run '.runs\YOUR-COMPLETED-RUN' -Profile '.\box-flight-limits.json'
```

Installed CLI equivalents:

```text
python -m redpoint profile-init LIMITS.json
python -m redpoint assess RUN --profile LIMITS.json --output NEW.json
```

The PowerShell wrapper uses the checkout's source and preserves the previous
`PYTHONPATH`. CLI examples require an updated installed package or source path.
Report exports must be outside the source run, with an existing parent directory,
and never overwrite files.

## What is checked

| Check | Evidence |
| --- | --- |
| File consistency | Existing inspector, model SHA and agreement between both summaries and decoded poses |
| Automatic completion | Saved `sitl-mission`, `mission-ended`, `disarmed`, no session error; a supervisor claim, not independent authenticated MAVLink proof |
| Timing | Strictly increasing pose timestamps, maximum gap and total recorded elapsed simulation time |
| Envelope | Maximum altitude/airspeed, no negative airspeed and no recorded crash phase |
| Ordered waypoint gates | Resolved-model targets; separate FLIGHT-phase samples must enter each horizontal-radius/altitude-tolerance gate in order |
| Final LAND position | Horizontal and altitude distance from the last recorded pose to the resolved LAND target |

Positions use local north/east metres from home; altitude is `-down` relative to
the baseline flat ground/home altitude. Diagnostics report first gate entry and
closest horizontal distance while that gate is active. After a missed gate,
subsequent gates stay blocked. No interpolation bridges missing samples. These
are spatial passage checks, not MAVLink waypoint acknowledgements or cross-track
accuracy. Overlapping gates still consume separate samples.

Assessment version 2 additionally records `closest_time_s`,
`altitude_at_closest_m` and `phase_at_closest`, plus
`closest_eligible_horizontal_m` / `closest_eligible_time_s` for samples satisfying
the altitude tolerance and FLIGHT phase. The pass/fail criteria and profile are
unchanged. These diagnostics distinguish a later low pass from the nearest
altitude-eligible approach; they do not assign the autopilot's mission phase.
New sessions provide separate [mission/process observations](FLIGHT_EVENTS.md).

Final LAND distance is **not touchdown location**, sink rate, ground roll,
stopping speed or terrain-contact assessment. Do not label it landing accuracy
validation. Disarm alone does not prove a successful aircraft landing. Rendering,
cameras, GCS telemetry and controller stability remain separate local checks.

## Results and reproducibility

- `passed` / exit **0**: every implemented check meets the selected profile.
- `failed` / exit **1**: readable evidence violates at least one check.
- `inconclusive` / exit **2**: missing, inconsistent, malformed, active, cancelled
  or detected-changing input. Invocation/profile/export errors also return a
  nonzero exit (1) with diagnostics rather than an assessment report.

Reports embed the profile and its canonical SHA-256, four input-file hashes,
measurements/requirements, and the unvalidated model status. Hashes establish
consistency, not authenticity. Files are not locked; assess stopped runs. Before/
after hashes detect changes but cannot prevent concurrent writes or authenticate
a rewritten archive.

This reuses REDPOINT's pose decoder, consistency inspector and recorded OXCART
mission. PRISM's explicit frames, frozen evidence and analytical negative tests
informed the design; no PRISM module or dynamics solver is imported.
