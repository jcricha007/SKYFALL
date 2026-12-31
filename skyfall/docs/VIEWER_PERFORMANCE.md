# Windows flight viewer verification

Run from the standalone application directory with the current wheel, a
freshly generated UE 5.9 overlay, local Vulcan and DF-01 samples, and the
same viewer profile. Keep a single checker open at a time. The editor is
the default viewer. VALINOR standby still waits for a flight request.

## Windows qualification on 31 December 2026

This is an open PR stack on the same RTX 4070 Laptop GPU system. These
are individual observations under variable desktop load. Use the 30
December results below as history. No timing here measures the display
or qualifies the flight model.

### First flight and aircraft changes

The first 2560 × 1440 DF-01 session produced 94 ticks over 33.34 ms.
Of those, 92 occurred before frame 150. Disabling shadows left the first
flight over budget. A control run with three measured warm switches and
normal shadows cleared all four timing windows. Its switch p95 was 1.190 s.
The updated viewer now waits for the initial grid and 24 stable ticks
before enabling flight. It keeps every active tick and the existing
receipt and shutdown deadlines. Failed mesh confirmations retry until
accepted or superseded. A temporary Windows sharing violation on the
window handle file can retry for up to one second inside the existing
attachment deadline.

| Editor in game mode, 2560 × 1440 | DF-01 p95 ms | Replay p95 ms | Vulcan p95 ms | Replay p95 ms |
| --- | ---: | ---: | ---: | ---: |
| Before the readiness fix | 64.69 | 30.00 | 29.55 | 28.78 |
| Same build, shadows off | 54.75 | 25.13 | 26.00 | 26.00 |
| Same build, warm switches | 27.70 | 27.48 | 28.65 | 27.65 |
| Readiness fix, normal shadows, no warm switches | 27.48 | 25.89 | 29.44 | 28.23 |

The last run used a moving camera, tracing and D3D11. The grid settled
at frame 126 and the first interval began at frame 162. Ready took
49.55 s from the engine mark. The worst tick was 48.70 ms and the
largest active pose age was 66 ms. The viewer exited after a single
stop in 3.66 s with 2,210 verified frames and released its port. No
reply retries occurred. The original load timeout has not recurred in
this sample. Its cause remains open. A separate first launch took
250.19 s to reach ready. Collect isolated cold and warm pairs before
drawing conclusions about startup.

Unreal Insights exported the following inclusive timings for the last
session. Startup and idle time are included. A long Present call can occur
outside the active intervals. These numbers do not identify a GPU bottleneck.

| Scope | Calls | Mean ms | Max ms |
| --- | ---: | ---: | ---: |
| Pose reception | 2,210 | 0.071 | 1.234 |
| Local terrain | 2,210 | 0.061 | 2.438 |
| Tile submission | 81 | 0.886 | 2.172 |
| Metrics flush | 24 | 2.759 | 3.808 |
| Aircraft load | 3 | 346.30 | 698.26 |
| D3D11 Present | 2,212 | 7.947 | 168.432 |

### Terrain comparisons

One clean installed revision ran these 1920 × 1080 checks with an orbiting
camera. The two 1× legs each lasted 40 simulated seconds. The two 12×
legs each lasted 600 simulated seconds. Both traveled at 50 m/s in
simulation time. These are visual tracks at a constant 750 m above the
local origin. Each process flew DF-01 and Vulcan before starting its route.

| Round trip | Ground | DF-01 p95 ms | Vulcan p95 ms | Route p95 ms | Worst route tick ms | Tiles published / reused |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 4 km at 1× | Streamed | 25.83 | 20.70 | 21.64 | 59.64 | 141 / 36 |
| 4 km at 1× | Flat | 44.88 | 21.18 | 20.80 | 47.52 | 0 / 0 |
| 60 km at 12× | Flat | 48.74 | 21.13 | 21.80 | 56.20 | 0 / 0 |
| 60 km at 12× | Streamed | 24.03 | 22.96 | 22.43 | 86.31 | 771 / 414 |

All four routes passed with zero active stale frames and no active ticks
over 100 ms. All four processes stopped gracefully with 25,453 verified
frames in total. The long streamed run needed 1,506 construction slices
and discarded none. The largest construction slice was 3.64 ms and the
largest submission 4.99 ms. The earlier 51.95 ms p95 stress run included
other workloads and tracing, so this comparison does not isolate the
cost of any single change.

The overall matrix **failed**. Both flat runs missed first-flight timing,
with 67 of 68 and 78 of 80 slow ticks before frame 150. The first active
frames were 37 and 40. Neither run generated terrain. This rules out tile
generation as the sole explanation for the initial stalls. Keep the raw
first-flight verdicts. Compare editor and staged game startup, then
inspect the early render and GPU timelines against the same camera and
host load. The grid wait must not be treated as a general first-frame fix.
Keep full 1× coverage, visual seam review and displayed timing open.

A previous attempt stopped before the first flight when the window receipt
was temporarily locked. The process released its port and exited with
three idle frames. None of those frames counted toward this comparison.

### Development game

UE 5.9 compiled and linked the Win64 Development target. The installed
engine tree was read-only. Workspace-local builds of the Unreal tools
placed generated headers and the stage marker in the project and resolved
the installed engine root. No installed engine files were edited. Those
private helpers are outside this repository. On an ordinary build host
use writable engine intermediates and the stock AutomationTool.

The first stage omitted the ground vertex-color material. Requesting all
four dynamically loaded engine assets explicitly produced a 734-package
cook. The corrected Windows directory was 1,110,371,647 bytes including
development files. The UAT destinations include all four assets and
StartupLevel. The launcher preflight verified the archive, restored the
prior viewer selection and left the editor profile intact.

The initial traced 1080p game opened inside SKYFALL, loaded the articulated
DF-01, Vulcan and the 206,574-triangle HARDHOME launcher. It completed
both flights and replays. The first mesh poll gap reached 12.13 s. System
CPU utilization sampled during the run reached 99.2% and the GPU sample
was 34%. Regression checks were running concurrently. The flight and replay
p95 values were 63.06, 64.73, 57.62 and 51.19 ms, respectively. The first
two windows contained six and seven over-age frames. The final receipt and
all 3,777 CSV rows matched. EndPlay and port release arrived in 0.219 s
and 0.235 s. The supervisor requested termination at 30.047 s. The exit
code was zero and a new socket could bind the same port. This remains a
failed lifecycle result. The integrated runner stopped before the next case.

At 2560 × 1440 the same game loaded its mesh but did not reach the
24-tick readiness requirement in 240 s. It stopped gracefully with 1,135
startup frames. There were no active flight frames. The median actor tick
after grid completion was 211.80 ms. The Insights trace showed a mean
D3D11 Present duration of 168.68 ms, compared with 0.285 ms for local
terrain and 0.088 ms for pose reception.

During the subsequent diagnostic with VSync off, the machine was on
battery. A live board sample showed the RTX 4070 Laptop GPU at 100%
utilization and 210 MHz. A second sample reported a 10 W power limit with
the software power cap active. The VSync-off trial timed out before Fly
and closed gracefully with 992 startup frames. AC state was not measured
throughout the earlier runs. Keep the editor as default until the staged
game has passed sustained runs and matched cold and warm comparisons.

### Repeat on AC power

The same archived game was rerun on the clean #40 candidate after the
regression suite ended. The wheel inventory and activated DLL matched
before and after testing. Windows reported AC power and the GPU reported
an 80 W enforced limit. During the normal-shadow 1440p run, samples
with more than 500 MiB occupied showed 2,085 to 2,325 MHz. The system
CPU samples for that run ranged from 62.9% to 78.2%. The load and power
changes prevent isolating either variable as the sole cause of the
difference. Do not compare these observations as a matched editor versus
game speedup.

| Packaged viewer | Ready s | DF-01 p95 ms | Replay p95 ms | Vulcan p95 ms | Replay p95 ms | Worst active ms | Count at close | Stop to exit s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1920 × 1080 | 7.89 | 18.76 | 19.05 | 19.30 | 19.18 | 28.12 | 2,712 | 1.19 |
| 2560 × 1440 | 8.98 | 19.03 | 19.29 | 19.39 | 19.05 | 28.30 | 2,697 | 1.89 |
| 2560 × 1440 without shadows | 9.05 | 18.84 | 19.10 | 19.02 | 18.95 | 28.26 | 2,695 | 1.99 |

All twelve traced orbiting flight and replay windows passed. No active
tick exceeded 33.34 ms, no active poses were stale and all three processes
closed with a single stop request. Keep normal shadows. These are Unreal
actor ticks. Presentation and a controlled cold and warm series are still
open.

Across the entire normal-shadow 1440p trace, Insights recorded a mean of
3.56 ms and maximum of 75.49 ms in D3D11 Present. The local terrain scope
averaged 0.031 ms and peaked at 2.06 ms. The earlier 168.68 ms mean
Present call did not recur. These exports include loading and idle time.

Five consecutive packaged restart cycles passed on the same clean
candidate. Each owned a different PID and ran DF-01, replay, Vulcan and
replay before closing on one stop request with a released port. All 20
timing windows passed. In 13,551 total frame rows there were no stale
active poses or active ticks over 33.34 ms. The worst active tick was
30.66 ms. Median ready time was 9.25 s. Median close time was 2.86 s
and the slowest close took 8.36 s.

The separate embedded link check passed its four offline windows at
626 × 442 and closed gracefully with 3,218 frames. Both installed SITL
programs failed Cygwin initialization with `0xC0000022`. The overall
graphics-plus-links invocation therefore failed. Preserve the independent
graphics passes and keep the SITL gate open.

### Integration checks

The clean installed wheel matched 278 tracked source files and the
activated editor DLL matched its configured digest. The wheel and
source archive passed distribution checks. A local no-index install,
dependency check, smoke run and installed launcher check passed.

The .NET 10 bridge was staged against the installed VALINOR Projects
assembly and the staged copy matched its hash. The installed HELIX
package supplied the native producer and its baseline configuration.
This covers project transfer and revision behavior. The installed host
feed had no registered SKYFALL tile. Host installation, focus, save and
restart still need a registered session.

The initial link run passed four offline flight and replay windows. It
closed with 3,591 frames. ArduPlane failed Cygwin initialization with
`0xC0000022`. The first run did not find ArduHeli. A separate local probe
then found its executable and also failed Cygwin initialization. The
stock EDF check reached the Unreal listener and closed with 299 frames
before the scheduled Stop. The two automatic flights, replay, GCS
telemetry and loss recovery remain unverified. No physical TX16S trial
was attempted. Keep measured aircraft correlation independent.

In the 31-file Windows regression selection, 431 checks passed, three
failed and one was skipped. The failures were a HELIX review timeout,
a missing replay load observation and a simulated Freeflight pause
timeout. All three passed on an isolated rerun after the viewer closed,
with the original assertions and time limits. The full run remains a
failure. Repeat it separately from the native performance tests. Windows
symlink creation was unavailable. The weather and geographic math probes
compiled and passed with MSVC. All 15 power, candidate and viewer
benchmark checks passed separately after adding power context.

The candidate stack remains open. Repeat on the exact integrated revision
before any release decision.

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

### Acceptance work identified on 30 December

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

### Original Development package attempt on 30 December

AutomationTool accepted the map and project. A retry with a workspace-local
Unreal Build Accelerator cache reached the game target. The installed
UE 5.9 build requires write access under
`Engine/Intermediate/Build/Win64/x64/UnrealGame/Development/RHI/Gen`
for generated module files. This workspace lacks that access. That attempt ended before cooking. See the 31 December update for the
subsequent Windows build using workspace-local tools.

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
| `benchmark.json`, `viewer-frames.csv.terrain` | Compare requested flags with native mode, first settled frame, slices, discarded work, reused geometry, mesh receipt retries and the longest poll gap. |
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

### Integrated Windows runner

Use an isolated installed wheel, a clean checkout and a matching activated
viewer. Run groups serially. Each invocation prints its local evidence
directory and checkpoints `phase-l.json` after every case. Review the
recorded start and end power states. Missing readings are unknown.
A warning on battery leaves the normal verdicts in place. A timing failure
with clean shutdown can be compared with later cases. Unverified cleanup
stops the group. A successful selection alone never qualifies a release.

```powershell
$python = ".\.venv\Scripts\python.exe"
& $python -I -B scripts/check_release_candidate.py --run --checks graphics
& $python -I -B scripts/check_release_candidate.py --run --checks terrain --leg 40 --accelerated-leg 600
& $python -I -B scripts/check_release_candidate.py --run --checks terrain
& $python -I -B scripts/check_release_candidate.py --run --checks cycles endurance
& $python -I -B scripts/check_release_candidate.py --run --checks links
& $python -I -B scripts/check_release_candidate.py --run --checks campaign
```

The first terrain command is a focused comparison. The second covers the
full route at both rates. To repeat a workspace group on the staged game,
append `--cooked` and the direct executable returned by the stage. The
EDF campaign requires its own editor profile. The link and campaign checks
need a Windows session where both configured simulators can start.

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
driver, used and total MiB, temperature in °C, utilization percentage,
performance state, graphics clock in MHz, draw in W and enforced limit
in W about every five seconds. Each row has a column list. These totals
include other applications.
The aggregate reports
median and slowest readiness. Count failed trials even if later runs pass.

To stage an experimental Windows Development game, pass the local engine
root and configured project to `scripts/Stage-WorkspaceViewer.ps1`. Run the
same checks with `--cooked` and its returned direct executable. Verify the
startup map, engine materials, both geometries, animated parts and launcher,
the actual viewport, focus and exit before comparing timings. Keep the
editor profile until the comparison passes.

The default stage uses the installed engine's AutomationTool and requires
writable build intermediates. `-PrebuiltGame` accepts a separately built
UEReferenceApp Win64 Development target. It verifies the engine version,
project, executable and receipt and rejects newer source files. This
freshness check cannot prove binary provenance. Rebuild after any source
change. `-AutomationTool` can select a trusted compatible local runner.
Use `-CookOnly` for a standalone map and material diagnostic.

```powershell
# Set $engine and $project to your engine root and generated .uproject file.
$result = & .\scripts\Stage-WorkspaceViewer.ps1 -Engine $engine -Project $project
$game = ($result | Where-Object { $_.Executable } | Select-Object -Last 1).Executable
& .\scripts\Start-Skyfall.ps1 -UseInstalled -CookedViewer $game -Check
& .\scripts\Start-Skyfall.ps1 -UseInstalled -CookedViewer $game
```

Use the direct executable inside the Windows archive. Keep the entire
archive together. SKYFALL checks the executable, container files and
external launcher against their recorded hashes. The checked destinations
must include the startup map, vertex-color material, shape material,
cone and cube. These checks detect accidental changes. Use only builds
from a trusted source. Keep the editor configured for other modes.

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

The local workspace publishes at most one tile per tick, with up to 81
reusable components, 1.28 km per tile and 20 m or 80 m spacing. Fine
tiles generate up to twelve rows per tick. Equal-resolution replacements
reuse their existing mesh sections. Motion inside the settled center tile
skips the grid search. Boundary vertices
follow the same coarse height profile. The base plane covers missing
detail. Use `--flat` to compare the low-cost floor. The optional route
uses 600 simulated seconds north at 50 m/s, then 600 seconds south, at
750 m above the local origin. It reverses direction at 30 km. Set
`--route-rate 1` for wall-clock pacing or a larger multiplier for a
coverage stress check. This track tests the renderer only. Review seams,
clipping, shadows, atmosphere and live versus replay motion visually.
The HARDHOME preview and terrain cannot supply forces or contact data.
Geographic Cesium weather and terrain require independent evidence.
