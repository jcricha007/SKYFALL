# One REDPOINT app and the original EDF demonstrator

Source inspected: [ecc861ce6053969216fb986700fe6a49988a96b7](https://github.com/Project-Oxcart/Project-Oxcart/commit/ecc861ce6053969216fb986700fe6a49988a96b7),
**Add EDF demonstrator flight simulator (software/Simulation)**. All 40 files in
that commit's `software/Simulation` tree still have the same Git blob IDs at
the inspected main, `8e8cfbe` (PR290 merged). This is the repository implementation,
not a reconstruction of a video. Original files and REDPOINT's immutable
`_vendor/oxcart` snapshot are unchanged.

## Features and reuse

| Source feature | REDPOINT implementation | Boundary / remaining acceptance |
| --- | --- | --- |
| `sim/bridge.py`, generator, ramp, EDF/battery and belly contacts | Existing owned JSBSim worker, native ArduPlane JSON adapter, recording/replay | Estimated physics; flat contact plane, not Unreal terrain |
| `test_mission` automatic box flight | **Autopilot mission**, editable route/launch/landing controls | Existing ordered-waypoint failure remains; limits unchanged |
| YAML `show_mission`: circles, speed changes, fast pass and landing | **Autopilot airshow** transfers the original commands, including loiter/speed parameters | Windows SITL route verification pending |
| `sim/manual.py`: assisted/raw keyboard flight | **Manual · ArduPlane FBWA** / **MANUAL**, after AUTO launch to a holding orbit | Uses ArduPlane, not the prototype's direct-JSBSim manual plant; desktop input, not UDP 9004 |
| `sim/acro_show.py`: sign calibration, rolls, loop, barrel, Immelmann, Split-S, high-bank pass | **Aerobatic sequence**, bounded recipes, queue/repeat, measured rotation, entry/recovery checks and autoland fallback | No force arm; native maneuver acceptance pending. Incomplete sequence remains failed after disarm |
| `sim/demo.py`: narrated acro/show/finale | **Narrated team demo**, Flight captions and events; **Finale** selects fast pass, return, circle and autoland | No global process restart/kill or old caption socket; existing Unreal HUD still shows observed telemetry |
| `tools/connectivity_test.py` | **Ground-station checks**: eight measured heartbeat/disarmed/GCS reconnect/rate/GPS-EKF/display/readback checks | No arming, upload or parameter writes; not the old script's full fourteen-check coverage |
| 0.8 / 1.1 kg presets | Explicit estimated mass/airspeed presets | Does not infer inertia or qualify a new aircraft |
| 50 lb / 600 N scaled demonstration | Deferred | Dynamic scaling still rejected |
| Unreal STL, scenery, pose interpolation and cameras | Existing native viewer/HUD reused | No viewer source/build change in this increment; flight input is in REDPOINT |
| VLM estimator, STL/CAD mass tools, envelope/spin/yaw utilities | Existing source retained for R3/R4; PR290 calculation/study tools embedded in Engineering | Not every developer utility is a desktop action; native model mapping still needs explicit review |

## One desktop

`python -m redpoint`, `python -m redpoint desktop` and `redpoint-desktop` open
the same app. `python -m redpoint engineering --workspace PATH` remains an alias
that opens its **Engineering** page. `desktop --scenario SCENARIO --workspace PATH`
loads both contexts together.

- **Flight:** metrics, attitude/track/history, observed mode/heartbeat age, flight
  director, manual input and maneuver queue.
- **Mission setup:** aircraft/launch, waypoint route/landing, steady wind, local
  runtime path and advanced JSON. Conflicting form/JSON edits are explicit.
- **Engineering:** PRISM handoffs, ten-stage pipeline, eleven study panels,
  retained results, jobs and replay.
- **Run review:** replay, read-only consistency inspection, flight-limit
  assessment and events.

Navigation preserves flight and engineering state. Closing requests flight
cancellation and waits for engineering jobs to close. Engineering formulas and
aircraft-model qualification do not change. Receiving a handoff does not silently
replace the native flight model.

## Pilot operation

1. Use **Open native setup** to load the configured Windows scenario, choose a
   mode, **Check setup**, then **Start flight**.
2. In a manual mode, wait for AUTO launch/climb to the 110 m holding orbit.
   Select **Take keyboard control**, keeping focus on the pilot pad: arrows for
   pitch/roll, Q/E rudder, Page Up/Down throttle. The slider sets the throttle
   used when the pad next takes control.
3. Escape, focus loss or leaving Flight releases input. The director releases
   RC overrides and requests AUTO hold. Input expires after 0.75 host seconds
   without UI refresh. Mode changes need a fresh heartbeat confirmation.
   **Return to AUTO / land** requests approach and landing; **Stop session**
   cancels and cleans up the owned stack.
4. Acro/demo runs the selected sequence. Queue a maneuver, repeat the sequence
   or choose Land. **Finale** applies to demo mode; Land can interrupt it.
   Rotation uses SITL attitude time. Stale telemetry, clock gaps and altitude/
   entry failures are recorded instead of becoming successful maneuver results.

Pilot modes require `speedup: 1`. Selecting acro/demo on Flight raises duration
to at least 900 s. Advanced JSON can select `"maneuvers": ["roll_right"]` before
trying the full sequence. The editable box route applies only to Autopilot
mission; other modes use their declared show/holding plans.

The virtual pilot uses GCS ID 255 on the supervisor-owned loopback SITL connection.
Mission Planner often uses the same ID: use it for observation, without competing
joystick/RC/mode commands during pilot modes. Ordinary mission mode retains ID
254. Ground-station checks temporarily use TCP 5762; keep Mission Planner
disconnected for those checks. Normal flights still announce completed upload.

Transferred parameters are recorded in `mission.plan`. `pilot.*` and
`connectivity.check` events share the hashed journal and receipt-time/pose context.
`run.json` retains mode and pilot summary. Ground checks end `checks-completed`;
an incomplete maneuver sequence ends `failed`, even after autoland disarms.
These modes cannot satisfy the ordinary box-flight assessor's automatic-mission
requirement by accident.

## Short Windows check

After updating/installing in the existing environment:

```powershell
& .\scripts\Test-UnifiedWorkbench.ps1 -Open
```

Default checks cover the unified desktop, pilot/controller contracts, supervisor/
event recording, real engine smoke and PRISM export/receive/receipt. `-Full` runs
the complete REDPOINT suite. Tests use `-s` for the previously observed Windows
Tcl/pytest capture interaction. No Actions or Unreal builds start. `-Open`
launches one REDPOINT window.

On the native stack, verify eight ground-check passes, the existing automatic
mission, assisted/raw input and release, one selected maneuver, finale/Land,
Stop/restart and saved-run inspection. Native Windows mode acceptance remains
pending until those runs are recorded. Package/unit/desktop checks do not
establish controllability, landing acceptance or aircraft fidelity.
