# SKYFALL performance audit · 30 December 2026

**Release decision — hold the combined Windows build.** The workspace
can fly DF-01 and Vulcan, change aircraft in one process and replay both
recordings. Two weaknesses matter immediately. A viewer can finish its
frame log and still require termination. The current timing check passed
all 12 intervals despite a 400 ms actor tick. Investigate both before
raising scene complexity.

[Build order and exit checks](ROADMAP.md) · [Desktop operation](FLIGHT_WORKSPACE.md)
· [Separate EDF and SITL evidence](WINDOWS_VALIDATION.md)

## Scope and evidence

The public baseline was [main through #14](https://github.com/jcricha007/SKYFALL/commit/88d7a46a3309f0be870dcf55540e7562ec39eb43).
The [candidate through #20](https://github.com/jcricha007/SKYFALL/commit/2e04109e08b47dda145127025929ac86f33b3a1b)
was six commits ahead with 48 files changed. Tests used its clean source
tree `66211d4d186d32286bdfc0789c175fe7b07b8c04`. The vendor snapshot
and legacy integration directory were unchanged. These are candidate
measurements. No main-versus-candidate speedup is claimed.

The review followed aircraft selection and case creation through
[deployment](../src/skyfall/deployment.py), the
[desktop](../src/skyfall/desktop.py), controller, JSBSim and rotary
workers, [workspace viewer](../src/skyfall/workspace_viewer.py), native
overlay, frame receipts, replay and project handoff. The native desktop
uses a configured copy of the Unreal reference project with
[SKYFALL overlays](../src/skyfall/native_viewer.py). Changes to the
standalone dummy example would miss this path.

### Native desktop results

Windows 11, Core i7-13620H, RTX 4070 Laptop GPU selected by D3D11,
Unreal Editor 5.9.0, Python 3.12.5 and JSBSim 1.3.3. The standard checker
asked for a 1250 × 790 desktop. The frame CSV reported a **626 × 442**
viewport, camera 0. The viewer requested a 60 fps cap. Each cycle ran
DF-01 Climb and hold, its replay, Vulcan Rev 001 trim and its replay.
Each flight generated 500 poses over 10 s. Each replay reused its own
recording and acknowledged a distinct frame interval.

| Cycle | Engine init | Viewer start to dock | Viewer start to ready | Valid shutdown frames | Process outcome |
| --- | ---: | ---: | ---: | ---: | --- |
| 1 | 53.18 s | 54.73 s | 59.61 s | 2,321 | Failed. Supervisor requested termination after the bounded wait. |
| 2 | 171.22 s | 199.83 s | 201.65 s | 2,144 | Graceful. Supervisor returned after 17.07 s. |
| 3 | 51.37 s | Uninstrumented | Uninstrumented | 2,195 | Graceful. Standard checker exited successfully. |

The first two cycles used a local timing observer around the checker.
It timestamped viewer start and dock return, then sampled the ready state
on Tk at 50 ms intervals. Busy UI work can delay observation. Its extra
timer emitted a Tcl callback warning during window destruction. That
warning belongs to the observer. Cycle 3 ran the unmodified checker without the observer
and passed in 115.83 s overall. The initialization column
uses the engine log. These launches used the existing cache. They do
not isolate cold-cache behavior, power state or background load.

### Active intervals

Values in milliseconds. The first column identifies the cycle and
aircraft. Frame numbers are zero-based, end excluded. The [existing
reader](../src/skyfall/viewer_metrics.py) uses an active-frame minimum
of 120 and at least one second of rendered time, p95 tick ≤33.34 ms
and worst pose age ≤250 ms. It measures actor delta and time since the
local viewer drained a packet. GPU presentation and input-to-display
latency require independent measurement.

| Flight or replay | Frame range | p95 tick | p99 tick | Max tick | Max pose age | Timing |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 1 · DF-01 | 53–556 | 29.96 | 30.57 | 37.73 | 83.92 | Pass |
| 1 · DF-01 replay | 604–1103 | 30.02 | 30.70 | 35.10 | 46.08 | Pass |
| 1 · Vulcan | 1274–1777 | 30.06 | 30.74 | 35.70 | 159.15 | Pass |
| 1 · Vulcan replay | 1817–2304 | 30.15 | 30.42 | 30.89 | 63.25 | Pass |
| 2 · DF-01 | 43–539 | 30.17 | 30.59 | 31.99 | 159.83 | Pass |
| 2 · DF-01 replay | 566–1047 | 30.33 | 30.60 | 31.92 | 33.99 | Pass |
| 2 · Vulcan | 1208–1626 | 30.33 | **152.55** | **400.00** | 79.34 | Pass |
| 2 · Vulcan replay | 1643–2134 | 30.15 | 30.48 | 30.92 | 33.35 | Pass |
| 3 · DF-01 | 39–531 | 30.21 | 30.44 | 31.13 | 79.54 | Pass |
| 3 · DF-01 replay | 551–1037 | 30.29 | 30.65 | 39.15 | 44.95 | Pass |
| 3 · Vulcan | 1177–1675 | 30.22 | 30.54 | 30.63 | 80.46 | Pass |
| 3 · Vulcan replay | 1695–2182 | 30.20 | 30.60 | 32.74 | 63.11 | Pass |

The checker exits on a shutdown failure before writing per-interval
summaries. Cycle 1 was rescored offline after verifying the closed
CSV against its PID and count. The lifecycle failure stands.

## Findings in priority order

### 1. A clean frame receipt can precede a long process wait

In cycle 1 the stop file and EndPlay receipt were about 64 ms apart.
The Unreal log closed roughly two seconds later. The supervisor still
recorded a termination request and exit code zero. Cycle 2 produced a
receipt in about 35 ms, passed the 12 s receipt check and exited within
the additional 18 s allowance. File times are approximate.

[stop_viewer](../src/skyfall/session.py) already distinguishes EndPlay
and process exit. [The checker](../scripts/check_flight_workspace.py)
should persist lifecycle, timing and replay verdicts independently.
Trace the outstanding exit work before changing any timeout. Check
viewer loss, immediate restart and port release with the same rigor.

### 2. The frame budget misses a visible freeze

In cycle 2, Vulcan frames 1505, 1506, 1508, 1509 and 1510 took between
175 and 400 ms near 6.25–7.67 s of simulation time. Every one reported
zero receive age. The viewer drains queued poses before
[recording the tick](../src/skyfall/resources/native-metrics.cpp).
A fresh read can follow a long stall. The corresponding replay peaked
at 30.92 ms. This warrants tracing the live path and system load.
A Windows CPU-counter warning occurred near the event and also appeared
during cycle 1 startup. The logs cannot assign a cause.

Preserve the existing verdict and add a separate hitch verdict. Flag
any active interval over 100 ms for investigation, report counts above
33.34, 50 and 100 ms, and retain a short trace around each stall.
Capture frame, CPU, GPU and bookmark tracks in
[Epic Timing Insights](https://dev.epicgames.com/documentation/unreal-engine/timing-insights-in-unreal-engine)
using supported [trace channels](https://dev.epicgames.com/documentation/unreal-engine/unreal-insights-reference-in-unreal-engine-5).
Pair that trace with presented-frame intervals and pose sequence times.
Measure the observer overhead with tracing off and on.

### 3. Pause, resume and end-of-flight work distort timing

[Freeflight](../src/skyfall/freeflight.py) revokes pilot authority on
input loss. [The worker](../src/skyfall/fixed_screen.py) stops advancing
simulation time while paused. The viewer continues to record the held
pose. The [overlay](../src/skyfall/resources/workspace.cpp) has generation
and finish signals, but no explicit pause or resume boundary.

Two earlier short Freeflight recordings from development used keyboard
events and a simulated USB device with a controlled focus signal. Rescoring
their saved intervals found 87 and 25 over-budget frames respectively,
all at held timestamps before the end. Raw timing correctly reports
failure under today's definition. The subsequent 50 and 38 frames
respectively had zero buffer lag. The receiver only resets its clock
on a backwards timestamp or cleared buffer and permits 0.2 ms of upward
offset change per packet. A pause can consume the 50 ms interpolation
cushion. Test explicit re-anchoring on resume and require a separate
dropped-packet test. Silence alone must never count as an intentional pause.

Both the fixed-wing and [rotary](../src/skyfall/rotary.py) workers call
[report](../src/skyfall/session.py) in cleanup. It rereads and validates
every pose before the caller in deployment can request the last frame.
This sequencing can extend a held final pose. A fresh **offline**
600 s Vulcan Freeflight at trim took 1.75 s from the last callback
until return. It had 30,000 matching pose and command samples. No
Unreal timing claim is made for that headless run.

| Saved duration | Samples | Median report rebuild, five calls |
| --- | ---: | ---: |
| 10 s | 500 | 36.5 ms |
| 60 s | 3,000 | 183.8 ms |
| 600 s | 30,000 | 1,917.6 ms |

### 4. Desktop work competes with controller sampling

[Workbench.tick](../src/skyfall/desktop.py) bounds the event queue work
but calls `draw` separately on a batch of poses. The method deletes and
rebuilds the attitude, map and history canvases and visits up to 5,000
points. It still runs with the [flight setup panel](../src/skyfall/flight_workspace.py)
in front. [Freeflight input](../src/skyfall/freeflight_ui.py) schedules
its next poll on this same Tk thread after 20 ms.

| Retained poses | Flight setup, median | Flight setup, p95 | Advanced Flight page, median |
| --- | ---: | ---: | ---: |
| 100 | 3.11 ms | 4.39 ms | 4.77 ms |
| 500 | 6.41 ms | 6.91 ms | 8.98 ms |
| 3,000 | 26.09 ms | 26.96 ms | 35.20 ms |
| 5,000 | 41.76 ms | 47.90 ms | 46.72 ms |

These are callback costs from 30 calls per cell with a standby viewer.
Actual polling gaps, controller loss and display latency need live
measurement. Skip work based on the visible workspace and page, retain
all recording samples and redraw on reveal. Separately, median Vulcan
parameter review took 98 ms and applying the draft on Tk, including
idle geometry work, took 259 ms over ten trials. Review is included
in that second measurement. Move pure review calculations off the UI
thread and reject obsolete revisions when results return.

### 5. Aircraft swaps and world coverage need distinct budgets

- The workspace loads geometry in the game tick. The local log reported
  200,652 DF-01 triangles and two articulated parts, 39,708 Vulcan
  triangles and 206,574 HARDHOME triangles. The [launcher](../src/skyfall/resources/hardhome.cpp)
  already reuses its sections. Profile STL decoding, normal smoothing,
  partitioning and upload independently. In the first two cycles the
  Vulcan sample request to flight task took about 2.8 s, including
  review and build. Isolate the mesh cost before changing that path.
- The local scene creates 160,000 terrain quads in one section and
  instances trees and buildings. The detailed field spans ±4 km per
  axis. Its flat backing extends to ±20 km. The 600 s offline track first
  crossed those bounds at 79.76 s and 398.80 s, ending 30.09 km north
  of home. This is a geometric comparison with the generated mesh.
  The final image beyond each boundary still needs visual inspection.
  Keep terrain rendering separate from the home-plane contact model.
- The [articulation code](../src/skyfall/resources/articulation.cpp)
  interpolates rotor phase at rendered time but reads mapped control
  surfaces from the latest packet. Check alignment against the delayed
  body pose using a known control pulse. The native FPV offset also
  uses a fixed local vector scaled with the mesh. Check sightlines on
  different aircraft before assigning camera presets.
- [Native metrics](../src/skyfall/resources/native-metrics.cpp) stop
  recording at two million ticks, including idle time. At 60 Hz that
  is about 9 h 16 min. The reader also caps the file at 128 MiB and
  reads the whole CSV to select an interval. Add capacity warnings and
  bounded segments with unambiguous flight ranges before accepting long
  unattended sessions.
- The optional [geographic world](../src/skyfall/resources/RedpointWorld.cpp)
  updates individual rain and snow transforms. This audit used local
  scenery. Profile that separate path before changing weather budgets
  or claiming shared results.

## Reproduce the measurements

Use a configured local checkout, pinned samples and a fresh run folder.
Keep the same viewer build, resolution, camera and desktop scale across
comparisons. Run checks individually from the package directory.
The workspace command opens the desktop, flies and replays both models,
then asks its viewer to close. It leaves SITL and Mission Planner off.

```powershell
$python = ".\.venv\Scripts\python.exe"
$env:SKYFALL_RUNS = Join-Path $env:TEMP ("skyfall-perf-" + [guid]::NewGuid())
& $python -I -B .\scripts\check_flight_workspace.py --run --replay
```

- Record each cycle separately. Pair the viewport directory with
  `workspace.json`, the two replay intervals printed by the checker,
  `viewer-frames.csv.closed`, the process outcome and the engine log.
  The last `.finished` receipt alone cannot recover every interval.
  Verify the closed log with `viewer_metrics.verify_shutdown` using
  the recorded PID. Pass each range to `viewer_metrics.summarize`
  after the writer exits. Do not pool restarted simulation clocks.
- For the isolated report test build a 600 s still-air Vulcan case,
  hold trim with a deterministic input clock and run
  `fixed_screen.fly(realtime=False)`. Time from the final callback to
  return with a monotonic clock. In scratch directories, copy the first
  500, 3,000 and 30,000 lines of the resulting pose log. Time
  `session.report` five times per copy. Preserve the original.
- For the chart test create the 1250 × 790 workbench with
  `start_viewer=False`. Populate `track` and `samples` from those poses.
  Warm the selected page once, then time 30 direct `Workbench.draw`
  calls with `perf_counter` for each history length and view. Keep Tk
  idle processing outside the timed call. The application test must
  separately measure input and paint delays with a live viewer.

### Verification boundary

The focused suite passed 237 tests on the first run. The local FW05
assembly test passed once its source archive was supplied, bringing
the total to **238 pytest passes**. The remaining pytest fixture looks
for GCC or Clang. Its exact weather C++ assertions compiled and passed
separately with MSVC in C++17 mode using `/W4 /WX`.

To repeat the selected suite, configure the local `SKYFALL_FW05_ZIP`
and the [staged VALINOR bridge](../integration/valinor/README.md).
Run this from the same package directory with pytest available.

```powershell
$areas = @(
    "viewer_metrics", "viewer_shutdown", "viewer_dock", "viewer_status",
    "workspace_timing", "workspace_scene", "articulation", "hardhome",
    "freeflight", "freeflight_ui", "controller_check", "joystick",
    "flight_workspace", "heli_balance", "heli_response", "flight_studies",
    "flight_assets", "desktop_palette", "native_toolchain",
    "native_weather_effects", "live_navigation", "session_contract",
    "valinor_workbench"
)
$tests = $areas | ForEach-Object { "tests/test_$_.py" }
& $python -B -m pytest -q -rs @tests
```

Windows exposed 16 joystick slots and zero readable controllers.
No new live SITL campaign, registered-host acceptance, physical radio
trial, geographic flight, independent aircraft validation or GPU
presentation measurement is included. The
[29 December evidence](WINDOWS_VALIDATION.md#desktop-campaign-on-29-december-2026)
remains a separate record of the EDF runs.
