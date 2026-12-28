# Headless flights for all nine source aircraft

Open **Cayley source flight (offline)** from REDPOINT's Flight page. Repeated
clicks focus the same controller, and closing REDPOINT cancels its pending work.

The REDPOINT-owned headless runner executes the **unchanged pinned Cayley FlightModel** under Node.js. It is an offline source-backend experiment, not nine converted JSBSim models. It supports C172S, C152, PA-28-181, DR400, C182T, SR22, J-3, Extra 300L and ASK 21. Cayley remains the single physics authority, including its lifting-line, wake, propeller/governor and fuel calculations. REDPOINT supplies fixed 240 Hz stepping, explicit bounded inputs and a reference recording suitable for the Cayley bridge importer.

```sh
python -m redpoint.cayley_headless --aircraft ask21 --duration 10 --output ask21-reference.json
python -m redpoint.cayley_headless --conversion-report --output conversion.json
python -m redpoint.cayley_headless_ui
# With the subsequent/combined reference bridge installed:
python -m redpoint.cayley_bridge ask21-reference.json --output ask21-review --replay
```

All outputs must be new paths. No native `run.json`, SITL files or engineering evidence are fabricated. No provider network connections occur. The desktop window can run, cancel, inspect the final altitude/TAS summary, and save a reference recording. Closing the window terminates its pending source process and discards late results. Node.js must be installed separately; no auto-install or cloud fallback occurs.

For exact experiments, create a JSON request using `redpoint.cayley_headless.default_request()` and pass `--request request.json`. Duration is 0.05–120 s. Defaults are 1000 m MSL, 30 m/s and 0.6 throttle (zero for the unpowered ASK 21), not aircraft-specific trim. Initial controls must include pitch, roll, yaw, trim, throttle, mixture, prop, flaps and spoiler, all normalized to the declared ranges. Up to 64 strictly ordered events `{time_s, controls}` change an explicit subset. Events apply at the first fixed step on/after their requested time. Pitch/roll/yaw commands use upstream pilot sense. They are not claimed to be measured physical surface deflections.

Origin is an explicit airport label, latitude, longitude and elevation. There is no airport database lookup. ISA atmosphere uses MSL altitude; terrain is a flat plane at the origin elevation. Start at least 100 m above it. The runner ends when ground is approached (10 m clearance), touched or a source crash is detected. These are not landing/contact acceptance tests. All source initialization timing is retained: reset executes a 0.0001 s step before the first record. The final fixed step never exceeds the requested duration; the remainder shorter than a step is not integrated. Request JSON is limited to 64 KiB and duplicate keys are rejected. Samples are 20 Hz plus a terminal record when required. Recording altitude is MSL; the bridge, not this runner, converts it to home-relative down. Heading is true radians; IAS and TAS remain separately named.

## What is not converted

The catalog/report extracts real source mass, estimated inertia, wing reference dimensions, control travel, engine/prop definitions and handbook targets for all nine types. Source geometry, mass, contact locations and limits can inform future model conversion. But they are inputs to Cayley's bespoke force solver, not ready-made whole-aircraft JSBSim coefficient maps. A defensible independent native conversion still needs aerodynamic tables/cross-couplings, native propeller/governor/engine maps, system/contact implementations and aircraft-specific validation. REDPOINT's EDF generator cannot silently substitute for those. This runner deliberately makes no change to the native aircraft selector or JSBSim authority.

Systems, random failures, weather turbulence, avionics, browser rendering/audio and autopilot are not advanced by this headless slice. Its clean fixed-step source FlightModel has no Math.random calls; this does not make all Cayley browser features deterministic. No claim of real-aircraft validity, certification or comparable native benchmark accuracy is made. Existing upstream handbook misses remain, and source model estimates remain estimates.

## Provenance and acceptance

Cayley source © 2026 Lionel Mora, MIT; source commit `2d52a5b76208c19d9dcd18ac1a3f954e859f6948`. All 51 snapshot hashes are verified before execution and again before accepting a result. The adapter never rewrites vendor files. The report and recording retain that pin, explicit physics ownership and request/limitations. Local tests execute all nine models under actual Node, validate finite sample/frame/time data, capabilities, control events, cancellation and exclusive saves. Windows Tk interactions, aircraft flight handling, native JSBSim conversion and SITL/Unreal acceptance are separate unexecuted checks, not implied by those tests.
