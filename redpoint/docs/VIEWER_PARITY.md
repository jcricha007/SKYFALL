# Native viewer: OXCART video comparison

The user supplied a 15-second, 320-by-192, silent video on 2026-10-31. Inspection
across the clip shows Mission Planner beside the Unreal aircraft view, patchwork
fields and distant hills, a clouded sky, changing camera views, actuator/attitude
readouts and radio-loss/failsafe/return-home captions. Some sections are labelled
2x and 26x playback. The clip does not identify its source commit or establish
controller, timing or aircraft-model accuracy.

Source clip: `ZyLXiQz0LwxdMzzlCmXmPQ(2).MOV`, SHA-256
`0abd5327f9408209e53811f6b2dcf0992f53cd8057544b33c7b5b8cf691281b2`.
No video/imagery assets are copied into the application.

## Reuse rather than another viewer

The matching implementation is already in `software/Simulation/unreal/Source`.
Its six C++ files are pinned verbatim in REDPOINT's vendor snapshot. The native
adapter copies those files into the installed JSBSim reference project; the
original applications and snapshot remain unchanged.

| Visible feature | Existing source | This increment |
| --- | --- | --- |
| STL aircraft, launch ramp and smooth camera motion | `OxcartPlane.cpp`: mesh conversion, pose interpolation and `ApplyCamera` | Retained; use the configured native viewer, not `RedpointDummy` |
| Hills, lake, farmland, forest and town | `OxcartPlane.cpp`: `BuildTerrain` | Retained; correct four instance scales in the generated copy so metre dimensions are not multiplied by 0.01 on one-metre engine primitives |
| Sky and clouds | Installed reference level/assets | Preserved; no replacement sky system or new asset download |
| Flight instruments and actuator output | Original `OxcartHUD.cpp` and 52-byte pose stream | Responsive panels using received values, plus clear stale/waiting states |
| Flight-mode and event context | Existing REDPOINT MAVLink observation connection | Read-only mode/arming/mission-item state and bounded STATUSTEXT captions from the selected autopilot |
| Camera selection | Existing chase, close, cockpit and far cameras | Direct keys 1–4, C to cycle, H to hide/show the HUD; no aircraft control commands |
| Mission Planner beside Unreal | Existing owned GCS launcher, TCP 5762 | Retained; upload-ready connection guidance shown in the HUD |

The legacy demo director emits captions and changes control/failsafe parameters.
It is not launched by this increment. A received STATUSTEXT is shown as an
observation with its original severity; words such as "failsafe" do not create a
new inferred flight state. Missing messages do not mean a failsafe cleared.

## Build the updated native viewer on Windows

Close any active REDPOINT flight/viewer first. From `OXCART\redpoint`:

```powershell
& .\scripts\Configure-NativeFlight.ps1 -ReuseConfigured
if ($LASTEXITCODE) { throw 'Native viewer configuration failed.' }
& .\scripts\Start-NativeFlight.ps1 -Fly
```

Configuration reuses the saved original project, STL, engine, SITL and Mission
Planner paths. It builds a fresh `.runtime/n-*/viewer` copy and activates it only
after success. The current scenario's model overrides, duration, name and launch
arguments are retained. Previous runtime copies and run evidence are retained.
If an original input has moved or the active configuration is inconsistent,
setup stops instead of selecting a replacement silently.

This change **requires a native viewer rebuild**; updating Python alone does not
update an already-built Unreal DLL. UE 5.7 remains the Windows baseline.

## Windows visual acceptance

1. Confirm the actual STL aircraft, fields and hills appear. Inspect trees and
   buildings with the far camera; they should have plausible metre-scale sizes.
2. During the automatic mission, confirm the HUD reports observed mode and arm
   state, current mission item/count, and messages such as takeoff/waypoint/land.
   Compare these with Mission Planner after connecting to TCP 127.0.0.1:5762
   **when upload is verified**. The HUD does not claim to monitor GCS connection.
3. Click Unreal and try 1/2/3/4, C and H. Camera keys must not change flight mode,
   throttle or the aircraft trajectory. The far camera is a distant follow
   camera, not a fixed ground camera.
4. Let the flight finish, then check saved-file/event consistency and normal
   process/port cleanup. Keep the existing waypoint profile and its known failure.
5. Send a screenshot or recording of the resulting native view for comparison.
   Passing Python tests or seeing bound ports is not a rendering acceptance.

## Read-only context contract

The mission observer already owns the connection on TCP 5763. It forwards selected
source-filtered messages to display state; no additional MAVLink client, control
socket or flight command is introduced. Unchanged heartbeats refresh display
receipt time without duplicating the structured state-transition journal.

The supervisor publishes schema-1 JSON to loopback UDP 9006. The viewer binds
exclusively, matches a per-launch session identifier, rejects non-increasing
sequence numbers and malformed/range-invalid packets, and limits each packet to
4096 bytes and receive work to 32 packets per frame. The identifier correlates
one launch; it is not cryptographic authentication. Original free-form demo
captions are not accepted. UDP 9003's pose format remains unchanged.

Context packets are sent at the supervisor's normal polling rate (approximately
10 Hz), independently of the physics clock. A context stream older than 1.5 host
seconds or an autopilot heartbeat older than 3 seconds hides mode/arming/mission
state as stale. STATUSTEXT captions expire after 8 seconds; long-message chunks
are labelled instead of being represented as a complete assembled message.
The receiver includes time since UDP receipt in displayed age. Display send
errors are counted in `run.json`; they do not send commands or alter the mission.

`viewer_status: true` is enabled by the rebuilt native configuration. Startup and
cleanup then check UDP 9006 in addition to the existing pose/flight ports. Older
configurations keep their previous behavior. Autopilot context currently comes
from automatic missions (`-Fly`); stack-only/manual sessions and pose-only replay
must show unavailable context rather than reuse old live state.

This restores viewer context, not full video/flight equivalence. Deliberate
RC-loss/failsafe scenarios, synchronized live/replay observations, terrain-aware
contact and aircraft-model qualification remain separate work. Visual terrain
still does not feed ground height or collision into JSBSim.

API references: [MAVLink heartbeat semantics](https://mavlink.io/en/services/heartbeat.html),
[Epic JSON parser](https://dev.epicgames.com/documentation/en-us/unreal-engine/API/Runtime/Json/FJsonSerializer/Deserialize),
and [loopback socket binding](https://dev.epicgames.com/documentation/en-us/unreal-engine/API/Runtime/Networking/FUdpSocketBuilder/BoundToAddress).
