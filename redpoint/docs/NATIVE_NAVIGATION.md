# Native recording cockpit and radio navigation

The **Run review → Recording cockpit…** control opens a read-only instrument view of a stopped REDPOINT `poses.jsonl` recording. Choose a declared local navigation profile, tune NAV/ADF frequencies (kHz), set a magnetic OBS course, choose a GPS direct-to fix, and play or scrub the recording. Native physics remains JSBSim and native flight control remains ArduPlane; this receiver sends no packets or commands. It does not run or embed the Cayley simulator.

```
python -m redpoint.radio_navigation path/to/poses.jsonl src/redpoint/resources/navigation-profile-example.json --cockpit
python -m redpoint.radio_navigation path/to/poses.jsonl src/redpoint/resources/navigation-profile-example.json --nav-khz 113000 --adf-khz 350 --obs 0 --gps DEMO-FIX > navigation.jsonl
```

The example is also bundled in installed packages under `redpoint/resources/navigation-profile-example.json`.

The CLI emits a provenance header followed by sample instrument objects. It writes only stdout. The example's stations, home altitude and magnetic variation are **invented**. Do not apply that geometry to a real run without updating it. Profiles must explicitly declare their source, frame and MSL home altitude; station and fix N/E metres share the recording's home-relative NED origin. Their local radius is limited to 300 km. The receiver cannot verify the operator's frame or source declarations.

## Implemented

* Readout of recorded roll, pitch, true heading, explicitly declared-variation magnetic heading, MSL altitude and height above home. Groundspeed and vertical speed are finite differences of consecutive poses.
* VOR magnetic radial, OBS deviation, TO/FROM ambiguity, ±5 CDI dots and cone-of-confusion invalidity. DME slant range, closing rate and time-to-station when closing sufficiently fast. Distance-only stations do not pretend to provide a VOR bearing.
* NDB bearing and aircraft-relative ADF pointer. Nearest receivable station on the tuned frequency wins. Declared service radii plus Cayley's simplified smooth-earth radio horizon gate VHF; NDB uses its declared range.
* GPS direct-to from the position when selected, desired track, cross-track, remaining distance and estimated time. Changing target, restarting or scrubbing begins a new receiver epoch.
* Explicitly **synthetic**, front-course-only ILS localizer and glideslope. Beam gates, deviations, flags and range limits are checked independently. The profile uses one shared LOC/GS/DME reference point, not the separately surveyed real antennas. Back-course indications and approach coupling are deliberately unavailable.
* Playback and scrubbing with no outbound control path. Retuning/scrubbing clears rates; gaps >1 second or implausible jumps discard finite differences rather than producing false speeds. Inputs are bounded to 32 MiB / 100,000 poses and profiles to 1 MiB / 256 stations and fixes. Close drops pending loader results and playback timers.

The numerical receiver geometry is adapted from Cayley `js/nav.js` pinned at `2d52a5b76208c19d9dcd18ac1a3f954e859f6948`, MIT © 2026 Lionel Mora. The original source and full license remain unchanged in `_vendor/cayley`. This Python implementation deliberately does not copy Cayley's autopilot or load external navigation services.

## Not supplied or validated

The pose wire channel does not declare IAS versus TAS: it is labelled **airspeed channel, unspecified**, not silently presented as a pitot instrument. QNH altimetry, turn coordinator and slip ball are unavailable, not fabricated. The generic pose stream alone cannot establish its producer's physics authority or validate its aircraft. Lab-imported pose recordings, if provided by a separate adapter, remain lab evidence; this cockpit cannot promote them to native flights.

No certified navigation database, magnetic-variation model, terrain obstruction, multipath, station identification audio, radio failures, instrument lag, live cockpit, autopilot coupling or operational guidance is implied. A synthetic ILS is not an airport's real ILS. Reception models and navigation tests are software checks, not flight or radio validation. Windows/Tk interaction and actual SITL/Unreal acceptance must be recorded separately.

## Live read-only observer

**Flight → Live navigation observer…** now opens a separate instrument panel during a native session. Choose a local navigation profile matching that session's home, altitude and variation declarations. Digital readouts show roll/pitch, true/magnetic heading, MSL/home-relative altitude, the **unspecified-kind airspeed channel**, derived ground/vertical speed and observed ArduPlane mode. NAV, glideslope and GPS CDI needles have explicit validity flags; DME and ADF values are independent. JSON diagnostics remain available beneath the panel.

The panel observes the desktop's existing `receive()` callback. It does not create a UDP listener, send controls, subscribe to external providers, alter JSBSim or ArduPlane, or change recordings. The desktop Tk tick drains a thread-safe queue; producer threads never call Tk. The queue and receiver history each retain at most 256 samples. Overflow resets derived rates and reports dropped samples. Tuning begins a new receiver epoch without making an old sample fresh.

Source/status labels are explicit:

* `native-session-requested` identifies the requested native session, not proof that its stack is healthy. Fresh poses plus a recent observed ArduPlane heartbeat yield `native-session-observed`; otherwise the panel says `unconfirmed-native-session`.
* `engine-smoke` remains a smoke run, never labelled a native live flight.
* `recording-replay` remains replay, regardless of its pose cadence. An unidentified task's poses do not get native identity or visible instruments.
* `missing`, `invalid`, `stale` (>1 second since actual callback arrival), and `session-ended` blank the current instrument channels. Diagnostics retain the last sample time, not old needles presented as current. The heartbeat age and live-confirmation status are reported separately.

Changing desktop tasks clears telemetry and receiver history even when the new clock happens to increase. Backwards simulation time increments an explicit reset counter and clears rates/GPS origin. Close, **Stop observing**, and parent destruction detach the window and clear its receiver state. There is no observer-owned timer or worker to survive the desktop. Reopening waits for a fresh callback rather than replaying a cached pose.

This remains an approximate simulated receiver and display, not a functional certified cockpit. QNH, slip and turn instruments remain unavailable. Live instrument software tests do not validate the physical aircraft, receiver accuracy or autopilot. Windows/Tk interaction and live SITL/Unreal acceptance require those runtimes separately.
