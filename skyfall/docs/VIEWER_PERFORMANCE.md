# Windows flight viewer verification

Run from the standalone application directory with the current wheel, a
freshly generated UE 5.9 overlay, local Vulcan and DF-01 samples, and the
same viewer profile. Keep a single checker open at a time. The editor is
the default viewer. VALINOR standby still waits for a flight request.

## Candidate evidence from 30 December 2026

These measurements were taken on the Windows RTX 4070 Laptop GPU system
with the UE 5.9 editor in game mode and D3D11. The GPU driver reported
546.01 and 8,188 MiB of memory. One 1440p sample showed 1,204 MiB in use
across the board. Treat that as a point-in-time system sample. Match the
engine, GPU, power state and desktop workloads for release comparisons.
Frame times below describe actor ticks. We measured no display intervals.

| Check | Result |
| --- | --- |
| Five early lifecycle cycles, one editor PID each | Five single-request clean exits with complete counts and released ports. Median 12.27 s and slowest 28.27 s from stop to exit. Python changes were in progress between cycles. |
| Twenty early flight and replay windows | Fourteen cleared both raw timing and the hitch gate. One Vulcan flight retained seven stale final frames. These trials cannot qualify the final native build. |
| Neutral synthetic pilot, accelerated 10 / 60 / 600 s | 500 / 3,000 / 30,000 poses. Last callback to finish entry took 0.46 / 0.41 / 0.45 ms. All saved summaries matched fresh validation. No UDP acknowledgement time is included here. |
| Rolling 5,000-point history, 50 updates | Setup skipped every hidden chart. Visible redraw median 2.08 ms and p95 3.91 ms. This is a draw benchmark, separate from sustained input polling. |
| Two sets of 20 warm swaps | 1.145 and 1.125 s p95. Slowest 1.163 s. The first run exposed a Fly-button wait bug. Only the repeat completed both aircraft. |
| Rebuilt viewer at 1920 × 1080 with tracing, camera orbit and switches | All four ordinary intervals passed. One tick exceeded 33.34 ms. The five-window session closed gracefully with 7,489 frames in 24.16 s. |
| Accelerated visual route on that viewer | Both legs completed. All 3,682 frame rows were retained. Eight ticks exceeded 100 ms. The timing gate failed. |

| Actual viewport | Interval | p50 ms | p95 ms | p99 ms | Worst ms | Ticks over 33.34 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1920 × 1080 | DF-01 | 16.78 | 17.39 | 17.80 | 18.79 | 0 |
| 1920 × 1080 | DF-01 replay | 16.80 | 17.57 | 18.50 | 23.34 | 0 |
| 1920 × 1080 | Vulcan | 16.83 | 17.54 | 18.00 | 34.47 | 1 |
| 1920 × 1080 | Vulcan replay | 16.80 | 17.56 | 17.91 | 20.09 | 0 |
| 1920 × 1080 | 60 km synthetic route at 12× | 23.47 | 51.95 | 76.05 | 257.64 | 766 |
| 2560 × 1440 | DF-01 | 30.50 | 58.12 | 80.19 | 254.45 | 309 |
| 2560 × 1440 | DF-01 replay | 29.13 | 54.35 | 78.58 | 94.42 | 98 |
| 2560 × 1440 | Vulcan | 27.64 | 52.92 | 78.05 | 315.43 | 121 |
| 2560 × 1440 | Vulcan replay | 27.38 | 50.19 | 57.81 | 65.93 | 90 |

All four 1440p intervals failed. The DF-01 flight also reached 514 ms
pose age. The supervisor saw the EndPlay receipt and a free UDP port
219 ms after the stop request. After 30.03 s it issued a termination
request. The final exit code was zero. This counts as forced cleanup.
The larger run came later under different host load. The data cannot
isolate resolution as the cause of the slower ticks or delayed exit.

### Trace evidence

Unreal Insights exported these inclusive timer statistics across the
entire sessions, including loading and idle time. The two runs had
different workloads. Only the first included 20 measured swaps and the
accelerated route.

| Timer | 1080p mean / max ms | 1440p mean / max ms |
| --- | ---: | ---: |
| Receive pose packets | 0.17 / 7.61 | 0.06 / 6.76 |
| Local terrain | 0.32 / 28.65 | 0.06 / 14.62 |
| Write metrics | 2.64 / 9.21 | 3.65 / 8.89 |
| Aircraft load | 119.97 / 442.00 | 394.06 / 727.10 |
| D3D11 Present call | 1.74 / 95.05 | 7.83 / 162.52 |

The last row measures time in a graphics API call. A display capture
is still required for actual presentation intervals. The trace reader
logged memory-tag and duplicate metadata warnings, so these results
are limited to the named timer exports. When reproducing the slow exit,
separate the actor, application log and final process shutdown. For
the long-route stalls, compare the same camera at 1× and 12× with
streaming and flat ground before changing detail or shadows. Inspect
the render queue and Present calls alongside process memory. The
measured receive cost alone cannot account for the longest hitches.

### Freeflight timing

The 10 s synthetic USB probe sent 500 samples and matched 438 distinct
lower interpolation endpoints. The viewer held 3.0 s for 80 ticks through
a two-second pause. The raw check counted 72 over-age frames. With the
verified hold separated, maximum age was 25.78 ms and zero active frames
were stale. The pause-aware result **failed** because p95 tick was
37.96 ms. Median accepted input to selection was 57.94 ms and p95 was
80.99 ms. That calculation excludes unmatched endpoints, physical USB
and display time. No physical controller was detected.

### Launch observations

Times below are seconds from the supervisor's engine-start mark. The
first pose in the 1080p run follows the entire swap test. The pilot probe
used a smaller standalone dock. No row is a matched cold/warm pair.

| Run | Window attached | Listener confirmed | Mesh accepted | Ready generation | First pose |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1080p plus swaps | 36.98 | 37.20 | 41.88 | 49.78 | 73.53 |
| Pilot probe | 51.89 | 51.95 | 54.11 | 59.33 | 59.66 |
| 1440p | 106.91 | 107.34 | 108.52 | 114.89 | 115.66 |
| 1440p repeat | 103.20 | 103.33 | 108.75 | 121.03 | 124.30 |

The 1440p repeat used the editor command with Python disabled. DF-01 and
its replay failed at 96.98 and 114.13 ms p95 with 71 and 14 ticks over
100 ms respectively. Peak DF-01 pose age reached 673 ms.
A subsequent Vulcan load request remained in the
mailbox when the 45 s receipt deadline elapsed. Neither fixed-wing
window is eligible for a timing verdict. After the stop request, the
supervisor observed a receipt at 0.80 s and released port at 0.88 s.
It requested termination at 30.14 s and kill at 35.16 s. All 3,994
frames matched the receipt. Exit code 1 and forced cleanup fail the
lifecycle gate. The engine log recorded cache maintenance and plugin
shutdown. These observations do not identify the cause.

Reproduce the outstanding load at both sizes and log time between
native mailbox checks, the last received generation and game-thread
stalls. Repeat with matched host load before attributing a change to the
editor flags. Keep both receipt and shutdown timeouts unchanged.

### Remaining acceptance work

1. Repeat the five clean cycles on one exact integrated wheel. Keep the
   raw and pause-aware results, compare default and flat terrain under
   matched load and isolate the long-route stalls before changing quality.
2. Use the cold and warm series and staged Development game for launch
   comparisons. Keep the editor as default while package size, asset
   completeness and matched startup performance are open.
3. Run the 600 s wall-clock live desktop check, replay, tab and resize
   sequence. Repeat on the physical TX16S. Record system load, driver,
   process resources and display timing. Verify camera clearance and
   visual seams in both directions. Check clear, rain, snow, cloud and
   missing data in the geographic viewer separately.
4. Keep the registered VALINOR checks, SITL missions and aircraft
   correlation in their own release gates. No release is qualified by
   this benchmark.

### Development package comparison

AutomationTool accepted the map and project. A retry with a workspace-local
Unreal Build Accelerator cache reached the game target. The installed
UE 5.9 build requires write access under
`Engine/Intermediate/Build/Win64/x64/UnrealGame/Development/RHI/Gen`
for generated module files. This workspace lacks that access. No cooked
binary, startup advantage or packaged asset coverage was verified. Retry
the staging command on a build machine with writable engine intermediates.

### Verification scope

A Windows regression selection spanning 34 test files returned 316 passes
and two skips. The portable weather test normally picks GCC or Clang.
The same assertions compiled under MSVC in C++17 mode with warnings as
errors and passed separately. The symlink test requires a Windows
permission unavailable here. A follow-up selection of 14 checks passed
after changing the workspace command. The VALINOR tests used a staged
bridge. The registered host is an independent gate.

The wheel and source archive passed the distribution checks. The local
environment passed a no-index wheel install, dependency check,
`python -m skyfall smoke` and `Start-Skyfall.ps1 -UseInstalled -Check`.
No binaries, command logs, private CAD or traces are included in Git.

## Local checks

```powershell
$python = ".\.venv\Scripts\python.exe"
& $python -I -B scripts/check_flight_workspace.py --run --replay
& $python -I -B scripts/check_flight_workspace.py --run --replay --swaps 20 --trace --orbit --size 1080p --route-rate 12
& $python -I -B scripts/check_flight_workspace.py --run --replay --trace --orbit --size 1440p
& $python -I -B scripts/check_freeflight_timing.py --run
```

The checker requires a ready generation and an enabled Fly button.
It records the actual child viewport, which may extend outside the visible
panel at the two benchmark sizes. Screen percentage is requested at 100%
and dynamic resolution is disabled for these comparisons. Check the trace
for the internal shading resolution. Only compare like-for-like runs.

| Evidence in the viewport folder | How to use it |
| --- | --- |
| `lifecycle.json` | Compare timestamps in monotonic nanoseconds. Attachment and receipt times are supervisor observations. A zero exit alone is insufficient. |
| `intervals.jsonl`, `viewer-frames.csv.finished`, `viewer-frames.csv.closed` | The journal retains each successful generation and flight sequence. The two native files contain the most recent finish and the final PID and count. |
| `workspace-audit.json` | Review the lifecycle, each raw timing window, its last pose and the maximum tick independently. A tick over 100 ms requires investigation even when p95 passes. |
| `swaps.json`, `unreal.log` | The swap timer includes publishing a preloaded mesh, native processing and stable frame acknowledgement. CAD conversion is excluded. The log splits decoding, smoothing and cache work, partitioning and render submission. |
| `desktop-timing.json` | Rolling Tk draw, queue and tick statistics. Poll samples require an active Freeflight panel. Separate a 100 ms desktop status timer from the 20 ms input timer. |
| `workspace.utrace` | Open locally in Unreal Insights. Compare game, render and available GPU tracks with the SKYFALL scopes and hitch timestamps. Tracing adds overhead. |
| `viewer-frames.csv.samples`, `viewer-frames.csv.pauses` | Match the lower interpolation endpoint and every deliberate hold to a frame, generation and flight sequence. The raw CSV remains unchanged. |

The synthetic pilot check uses a simulated reader, runs a still-air flight,
pauses at three seconds for two wall-clock seconds and resumes explicitly.
Use `--duration 60` or `--duration 600` for longer checks. Read
`pilot-timing.json` for both the original and pause-aware verdicts. The
unadjusted age check should detect the hold. An incomplete edge pair is
inconclusive. Unmarked stale frames still count. For a locally recorded
Freeflight run, close the writer and use
`python -m skyfall.pilot_timing <flight-folder>`. The clocks cover input,
simulation, send, viewer reception and first lower-endpoint selection.
Samples can be skipped between rendered frames. No stage measures photons
on the screen. A physical TX16S still needs calibration, handover,
direction, drift, disconnect and wrong-device checks.

## Startup, capacity and presentation

```powershell
& $python -I -B scripts/check_viewer_series.py --run --pairs 5 --conditions "Record GPU, UE build, power mode and load here"
```

Each pair creates a fresh local DDC label under the ignored runtime and
reuses it once. Keep the engine cache and the working user cache intact.
This isolates the local DDC only. Record the engine install, driver, power
mode, current workload and exact wheel. Each process retains its own
resource samples when psutil can inspect the process. On NVIDIA systems
with the standard Windows utility, `gpu.jsonl` also records board name,
driver, used and total MiB, temperature in °C and utilization percentage
about every five seconds. These totals include other applications.
The aggregate reports
median and slowest readiness. Count failed trials even if later runs pass.

To stage an experimental Windows Development game, pass the local engine
root and configured project to `scripts/Stage-WorkspaceViewer.ps1`. Run the
same checks with `--cooked` and its returned direct executable. Verify the
startup map, engine materials, both geometries, animated parts and launcher,
the actual viewport, focus and exit before comparing timings. Keep the
editor profile until the comparison passes.

The viewer warns at 1.8 million ticks and refuses another sender. Close
and reopen before the next flight. At two million ticks the viewer exits
without acknowledging an unrecorded tick. These counts include idle time.
At 60 ticks per second they correspond to about 8 h 20 min and 9 h 16 min.
The raw log and full recordings remain in the local runs directory.

For actual display intervals, supply a single-flight PresentMon CSV with
`ProcessID`, `SwapChainAddress` and `MsBetweenDisplayChange` to
`skyfall.profile_capture.presented(path, pid, chain)`. Keep the original
capture. Compare displayed p95 and p99 with 18 ms and 33.34 ms only after
checking the swap chain, capture coverage and all terminal poses. Keep
dropped frames and memory usage in the review. Actor ticks alone cannot
qualify a 60 Hz graphics preset.

## Camera and terrain

Use C or 1–4 for cameras. The bracket keys adjust field of view in 5°
steps between 45° and 115°. F toggles free camera and H toggles the HUD.
The FPV anchor clears the unpartitioned mesh nose by 20 cm. The chase
distance accounts for the full unpartitioned bounding box. Check the
swept volume of moving parts on custom rigs. Body attitude, surface
commands and rotor phase use the selected simulation time.

The local workspace generates one tile per tick, with up to 81 reusable
components, 1.28 km per tile and 20 m or 80 m spacing. Boundary vertices
follow the same coarse height profile. The base plane covers missing
detail. Use `--flat` to compare the low-cost floor. The optional route
uses 600 simulated seconds north at 50 m/s, then 600 seconds south, at
750 m above the local origin. It reverses direction at 30 km. Set
`--route-rate 1` for wall-clock pacing or a larger multiplier for a
coverage stress check. This track tests the renderer only. Review seams,
clipping, shadows, atmosphere and live versus replay motion visually.
The HARDHOME preview and terrain cannot supply forces or contact data.
Geographic Cesium weather and terrain require independent evidence.
