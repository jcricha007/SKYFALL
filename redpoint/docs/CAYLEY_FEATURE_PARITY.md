# Cayley feature coverage in REDPOINT

## Scope and evidence

The reviewed source is [lauramionel/cayley-flight-simulator](https://github.com/lauramionel/cayley-flight-simulator/tree/2d52a5b76208c19d9dcd18ac1a3f954e859f6948), pinned at `2d52a5b76208c19d9dcd18ac1a3f954e859f6948`. Its complete Git tree contains **51 files, 2,959,659 bytes**. The reference REDPOINT baseline is `6a8e0c14a8f5c52a59a2695de568041e17cdfdae`.

This is a source-backed coverage inventory. A retained module establishes source availability, not a passed runtime test. The accompanying [machine-readable inventory](research/cayley-feature-inventory.json) records every upstream file and distinguishes:

- **Native:** already implemented in REDPOINT's JSBSim/ArduPlane/Unreal path, with the limits in its existing documentation.
- **Cayley lab only:** implemented by the pinned Cayley browser runtime. It is not automatically present in native flights, native recordings or engineering handoffs.
- **Unimplemented:** a required REDPOINT adapter or a feature absent from both inspected paths.
- **Runtime-unvalidated:** source is present, but the relevant browser, Windows, GPU, service or native acceptance has not been demonstrated by this audit.

The complete source belongs under `src/redpoint/_vendor/cayley/`. Keep it byte-for-byte intact, including documentation, tests, helper tools, the hero image, dotfiles and both three.js bundles. REDPOINT adapters, runtime output and new tests belong outside that snapshot. Preserve MIT notices separately from REDPOINT's proprietary application license.

## Delivered draft stack and remaining boundary

The stack now includes these review units, in order:

1. Complete pinned source, offline-first loopback browser lab, packaging and notices.
2. Native JSBSim EDF loss/derating and three-axis actuator jam/runaway schedules with evidence.
3. Approximate native frozen-weather fog/cloud/rain/snow visuals, preserving old replay appearance.
4. Native evidence performance scorecards and authenticated Cayley diagnostic reports.
5. Byte-preserving Windows checkout attributes, fixing an actual `core.autocrlf` launch failure.
6. Preset scenario and single-epoch reference telemetry bridge with desktop import and explicit frame/unit provenance.
7. Native Python radio-navigation receivers and read-only stopped-recording cockpit.
8. All-nine-aircraft offline source-FDM runner with explicit control schedules, desktop run/cancel/save and conversion-readiness report.
9. Read-only live native telemetry observer with instrument cards, CDI indicators, tuning, bounded queues and source/stale/reset flags.

See [Windows checkout](CAYLEY_WINDOWS_CHECKOUT.md), [bridge](CAYLEY_BRIDGE.md),
[native navigation](NATIVE_NAVIGATION.md), [headless aircraft](CAYLEY_HEADLESS.md),
[scorecards](PERFORMANCE_SCORECARDS.md), [native faults](NATIVE_FAULT_TESTS.md) and
[native weather](NATIVE_WEATHER_ACCEPTANCE.md) for implemented contracts and limits.
The table below deliberately preserves the audited baseline. The machine inventory's
`delivery` fields record each group's new scope separately.

**This is not full native feature parity.** Nine source aircraft can run headlessly,
but they are not converted JSBSim models. Their standalone whole-airframe coefficient,
propeller/governor and native system maps are unavailable from the source definitions;
REDPOINT does not invent those or put piston models through its EDF schema. Cayley
remains the sole authority for source flights. JSBSim/ArduPlane authority stays unchanged
for native flights. Native radio navigation is available for recordings and as a read-only live observer, not live AP coupling. A recent observed heartbeat and fresh poses are required before the observer labels a native session observed; replay and engine-smoke sources stay distinct.
Reference imports are not native runs or engineering evidence, and geographic Unreal
reference replay remains unimplemented. Native physical cockpits, piston systems,
wet glass, sound, procedural world assets and source-method aerodynamic parity remain
separate work, not claims implied by the preserved browser source.

The complete upstream diagnostic rerun returned **213/223 handbook checks (10 misses),
26/26 systems and 99/99 navigation**; trim completed. All nine source aircraft also
completed bounded headless software smoke flights with finite, bridge-valid telemetry.
Untrimmed default starts are not level-flight or performance acceptance. Exact combined
suite counts, packaging evidence and outstanding Windows/browser/SITL/Unreal checks
are recorded in `docs/validation/`. No test result here certifies aircraft behavior.

## Feature map

Paths in the source column are relative to the Cayley snapshot. Existing native features are not counted as missing merely because their implementation differs.

| Area | Cayley implementation and coverage | REDPOINT baseline / remaining boundary |
| --- | --- | --- |
| Rigid-body dynamics | `js/fdm.js`: 6-DOF NED/body-axis integration at 240 Hz; aircraft geometry and mass definitions drive the plant | **Native:** JSBSim 1.3.3, owned substep/timing checks, versioned mass/CG/full inertia. Cayley's separate plant is **lab only**; no interchangeable backend is established. |
| Wing and tail aerodynamics | 40 horseshoe-vortex wing strips; 12 tail strips in the delayed wing wake; ground-image vortices, stall, induced drag and damping | **Native:** bounded angle/Mach coefficient tables and inherited derivatives. Direct lifting-line, unsteady-wake and strip-model parity are **unimplemented**. These source methods are not evidence of EDF accuracy. |
| Propulsion and fuel | Blade-element/momentum propeller, tip loss/compressibility, windmilling, P-factor, swirl, governor, mixture, power lapse and fuel burn | **Native:** installed EDF thrust map or baseline law and spool lag. Piston/propeller controls and their system semantics are **lab only**, not an EDF capability. |
| Contact and airframe | Fuselage stations, gear/strut drag; sprung/damped tires, braking, steering, tailwheel behavior | **Native:** inherited contact model, bounded physical terrain, level contact and an explicit uneven-footprint stop. Arbitrary-surface contact parity is **unimplemented**. |
| Nine aircraft | `js/aircraft/index.js` plus C172S, C152, C182T, SR22, PA-28-181, DR400-180, J-3, Extra 300L, ASK 21 definitions | **Lab only.** Native aircraft definitions exist but these nine source definitions have not been converted to JSBSim or qualified there. |
| Aircraft geometry | `js/aircraft.js`: procedural meshes, animations, ground shadow and aircraft-specific cockpit placement | **Native:** STL/CAD registration, actual actuator channels and CG pivot. Cayley procedural geometry is **lab only**; no native asset importer is implied. |
| Instrument cockpit | `js/cockpit.js`: steam gauges, engine/fuel/oil/EGT, Kollsman altimeter, slip ball, moving map, VOR/ILS/ADF and radio stack | **Native:** HUD/telemetry and mission context. Functional Cayley cockpit is **lab only**. The panel is shared across types, not nine independently modeled cockpit layouts. |
| Electrical / fuel / engine systems | `js/systems.js`: battery, alternator, loads, tanks/selector, magnetos, carburetor ice, oil depletion/seizure | **Lab only.** EDF-specific native applicability requires explicit mapping; piston-only controls must not be presented as supported on EDF. |
| Icing and instrument errors | Cloud-water-driven airframe/pitot ice, vacuum gyros, drift, compass dip/turn/acceleration errors, pitot/static blockage | **Native:** deterministic JSON IMU/airspeed noise, bias, delay and hold. Physical instrument/icing models are **lab only**. Native JSON airspeed is not an independent pitot-only interface. |
| Ten injected faults | Engine, partial power, oil, magneto, vacuum, alternator, pitot, static, flaps, trim; repair and random failure rate | **Lab only** at the audited baseline. A native fault adapter needs capability gates plus requested/applied/observed evidence; importing fault names alone is not parity. |
| Radio navigation | `js/nav.js`: VOR, DME, NDB, OBS, ADF, magnetic variation, GPS direct-to, service-volume/line-of-sight and cone-of-confusion behavior | **Lab only.** Native missions use ArduPlane/MAVLink, not this radio/navigation receiver. Terrain masking, Morse identification and real radio-error models are absent upstream. |
| ILS and autopilot | Synthesized ILS geometry on every runway end; localizer/glideslope flags; two-axis hold and NAV/APR coupling | **Native:** ArduPlane mission/assisted/manual modes. Cayley AP is **lab only**, not an ArduPlane controller. ILS frequencies/idents are invented and there is no auto-flare. |
| Terrain and imagery | `js/terrain.js`, `js/geo.js`, `js/config.js`: streamed elevation/imagery quadtree, shared rendered height sampling, curvature shader, provider override/fallback | **Native:** optional Cesium imagery plus independent bounded physical grid. Cayley streamed terrain is **lab only** and must not silently become a native physics surface dependent on camera streaming. |
| Runway rendering | `js/runway-paint.js`: pavement, thresholds, runway numbers, touchdown/aiming zones, centerline and rubber; surveyed elevations | **Native:** baseline scenery/Cesium and custom site settings. Cayley procedural markings and leveling are **lab only**. |
| World scenery | `js/scenery.js`, `js/mvt.js`: MVT decoding, water masks/reflections/ripples, bridge exclusions, extruded buildings/roofs/windows, woodland trees | **Native:** local procedural scenery and optional streamed Cesium tiles. These source-derived rendering rules are **lab only**; no physical building/tree collision is implied. |
| Airports | `js/airports.js`: 16 curated airports plus ICAO lookup, runway data, into-wind departure selection, edge lights and PAPI | **Native:** mission home/sites/waypoints. Global airport lookup, procedural PAPI and runway selection are **lab only**. |
| Weather atmosphere and wind | `js/weather.js`: current hourly Open-Meteo, multi-height wind, QNH/temperature, cloud bases, turbulence and orographic lift; four presets | **Native:** frozen ERA5/GFS, GFS wind-height interpolation, atmosphere, synthetic shear/gusts and seeded disturbances. Cayley live network weather and orographic/convection behavior are **lab only**; its randomness is unseeded. |
| Atmosphere, clouds and night | `js/atmo.js`, `js/clouds.js`, `js/sky.js`, `js/render.js`: astronomical sun, scattering/haze, raymarched cloud layers/cirrus, cloud shadows, stars and night lights | **Native:** frozen UTC drives Cesium SunSky. Forecast clouds/fog/radiation are metadata only at the audited baseline. Full visual effects are **lab only** until separately implemented and accepted in Unreal. |
| Precipitation and wet glass | `js/sky.js`, `js/glass-rain.js`: rain/snow outside cabin, windscreen beads/flow/drying | **Lab only** at baseline. Native precipitation fields retain interval units and cannot be treated as instant particle rates without a documented conversion. |
| Sound | `js/audio.js`, `js/engine-worklet.js`: synthetic engine/propeller/airflow/tires/stall/flap/starter/rain sound, cabin attenuation and fly-by Doppler | **Lab only.** Web Audio/AudioWorklet needs browser support and user activation. Native EDF sound mapping is a separate task. |
| Controls and lifecycle | `js/input.js`, `js/main.js`, `index.html`, `style.css`: physical-position keys, mouse view/zoom, gamepad, assists, cameras, pause/restart/menu, weather/time/start selections | **Native:** Tk lifecycle, mission/manual controls, Unreal cameras and recorded replay. Browser interactions remain **runtime-unvalidated** until tested, especially repeated start/stop and interrupted loads. |
| Validation and tools | `test/*.mjs`, `tools/validation-page.mjs`, `validation.html`, `tools/record.mjs`, `tools/cut.sh` | **Native:** pytest, numerical cases, reference correlation, installed-package checks. Cayley scorecards are a separate reference suite; screenshots/video helpers have additional platform dependencies. |

## Validation requirements and inherited misses

Upstream publishes 213/223 handbook/handling checks within tolerance at this pin. These are its published results, not a new test result from this audit. Retain the declared misses rather than broadening tolerances:

- PA-28-181 and DR400-180 landing rolls are short.
- J-3 glide ratio is 7.8 against 10.
- Extra 300L misses roll rate, ground-roll checks and full-power brake hold.
- ASK 21 misses two generic wing checks whose assumptions do not match its taper.

The authoritative per-check tolerances are in aircraft definitions and `test/validate.mjs`; use the structured `all --json` output to identify exact checks.

**Exit-code trap:** `test/validate.mjs` reports failed checks without setting a failure exit code. `test/systems.mjs` does likewise. `test/nav.mjs` sets a nonzero exit code on failed checks. A successful `npm test` process is therefore not proof that every check passed. A REDPOINT runner must save rows/totals and classify known misses, new regressions, execution errors and unexecuted stages separately.

The runtime uses `Math.random()` for weather disturbances and system choices/failures. Source preservation does not establish seeded repeatability. Test tolerances, fixed-clock stepping and model uncertainty are different concepts.

Required delivery evidence:

1. Enumerate and verify all 51 upstream Git blobs, including binary `docs/hero.jpg`, in source and installed wheel/sdist. Verify license files and ES module/AudioWorklet relative paths.
2. Run native REDPOINT pytest and packaging/installed-package smoke. Keep any native ArduPlane/Unreal/Windows checks explicitly pending when their runtimes are absent.
3. Run upstream headless validation, systems and nav checks with retained stdout/structured results. Do not rewrite the vendored validation page as an incidental test side effect.
4. Exercise the complete browser page in a supported WebGL 2 browser: all nine aircraft selection, runway/final/airborne starts, camera/HUD controls, pause/restart/menu, controls, audio, faults/repair, presets/live failure, ICAO failure and navigation.
5. Exercise repeated launch/Stop/Close, browser refusal, missing Node, provider failure, delayed weather/airport responses, late results after newer selection, and path traversal/host protection.
6. Test native visual/fault increments against the actual rebuilt Unreal/ArduPlane stack and retain screenshots/traces separately from browser evidence.

## Integration slices

These are separable review units, not claims that they are already complete.

1. **Pinned source and packaging.** Complete snapshot, immutable manifest, licenses/notices, byte checks and installed-resource tests. No runtime or native parity claim.
2. **REDPOINT browser lab.** Explicit local mode, desktop/CLI launch and owned loopback server lifecycle. Expose every upstream browser feature without removing native workflows. Display network/provider disclosures before loading.
3. **Scorecards and fault diagnostics.** Structured benchmark reports retain all misses, source pin, execution state and platform information. Native fault schedules should support only defensible EDF mappings, with precise source/provenance and observed outcomes.
4. **Scenario and telemetry bridge.** Versioned adapter for explicit supported settings and browser recordings, with unit/frame/time provenance and cancellation/close behavior. Do not apply HELIX/REDPOINT airframe geometry, native fault schemas or replay semantics unless actually translated and tested.
5. **Native visual improvements.** Consume frozen forecast fields in Unreal with bounded fog/cloud/precipitation mappings, preserve unavailable fields, render and record acceptance. A native approximation is not the identical Cayley renderer.

## Bridge contracts and security

Cayley uses NED world/body conventions, but its `fm.pos[2]` is **negative altitude MSL**. REDPOINT poses are down relative to home. At the airport origin, convert `down = fm.pos[2] + S.airport.elev`; never forward the raw vertical coordinate as home-relative. Heading is true radians in `fm.out.heading`. Identify whether a speed is IAS or TAS and whether channels contain control demands or physical surface positions. Reset/restart can reset the physics clock; start a fresh recording epoch instead of accepting backwards timestamps.

`window.sim` exposes source objects and setup helpers, making an external REDPOINT adapter possible without changing vendor files. That is an upstream convenience API, not a stable versioned contract; pin it and test it. AudioWorklet loads `js/engine-worklet.js` relative to the document URL, so a host wrapper must preserve or deliberately adapt that base path.

Serve only packaged assets from an owned loopback listener, reject traversal/symlinks outside the resource root and unwanted Host values, and do not expose arbitrary filesystem paths or a general HTTP proxy. If state-changing local endpoints are added, bind them to a per-session secret and enforce same-origin requests. Do not grant access through wildcard CORS.

Provider requests leave the browser directly and disclose the selected simulated location. Native design/run files should not be exposed to that page unless explicitly needed by the bridge. Custom imagery URLs/credits are operator-controlled source features; keep credentials out of logs/manifests and avoid copying arbitrary HTML into REDPOINT's UI.

See [provider and dependency notes](CAYLEY_PROVIDER_NOTES.md) for exact endpoints and the distinction between code licenses and hosted data terms.

## Limits that full source reuse cannot remove

Cayley does not supply ATC, multiplayer, live traffic, general flight planning, twins, turbines, jets, helicopters, certified navigation data or long-range globe dynamics. Its local frame is intended for a few hundred kilometres. Its imagery/scenery detail depends on remote data coverage. Upstream says its models have not been flown by a pilot for handling judgment. Neither browser integration nor native engine execution establishes aircraft fidelity, a certified training device or suitability for real navigation.


## Reference bridge increment

The owned lab now provides preset-only scenario import and bounded single-epoch
telemetry downloads. The Python bridge validates and converts MSL to home-relative
NED for pose interchange, review and console replay. This is reference-mode
integration, not native geographic viewer replay or an aircraft conversion. See
[CAYLEY_BRIDGE.md](CAYLEY_BRIDGE.md). Browser acceptance is still pending.
