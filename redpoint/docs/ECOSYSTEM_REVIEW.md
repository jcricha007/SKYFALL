# REDPOINT resource review — 2026-10-29

Scanned all **66 public starred repositories** for GitHub user `jcricha007`.
The REST response advertised no further page. Read READMEs of 17 selected
candidates and researched additional primary sources. The
[inventory](research/starred-repositories-2026-10-29.json) records all names/URLs
and selected README blob IDs. This does not claim access to private stars, a
source audit of all 66 projects or numerical qualification.

These are engineering recommendations. **No new runtime dependency or
third-party source is introduced.** Review the specific revision's license,
data rights, units/frames, domain and reproducibility before adoption.

## Highest-value starred resources

| Resource | Proposed use | Decision and boundary |
| --- | --- | --- |
| [JSBSim](https://github.com/JSBSim-Team/jsbsim) | Dynamics, headless check cases and existing Unreal reference | Retain the authority; qualify aircraft inputs separately |
| [AeroSandbox](https://github.com/peterdsharpe/AeroSandbox) | Offline coefficients/control derivatives | Already used by OXCART's VLM estimator; extend that path and retain assumptions/domain |
| [NeuralFoil](https://github.com/peterdsharpe/NeuralFoil) | Airfoil estimates and confidence screening | Candidate section-data adapter. Distinguish base model from AeroSandbox compressibility/post-stall extensions; neither establishes validated full-aircraft transonic/supersonic behavior |
| [OpenVSP](https://github.com/OpenVSP/OpenVSP) | Geometry/aero exports | Reuse existing OXCART/PRISM exports with explicit area, frames and provenance |
| [MACH-Aero](https://github.com/mdolab/MACH-Aero) | Offline aerodynamic analysis/optimization | Compare cost/scope with WHISPER before adopting a coefficient-generation toolchain |
| [Aviary](https://github.com/OpenMDAO/Aviary), [FAST-OAD](https://github.com/fast-aircraft-design/FAST-OAD), [SUAVE](https://github.com/suavecode/SUAVE) | Sizing/mission cross-checks | Offline candidates; Aviary's documented 2DOF/energy-state analyses are not six-DOF autopilot simulation |
| [LADAC](https://github.com/iff-gsc/LADAC), [c4dynamics](https://github.com/c4dynamics/c4dynamics) | Dynamics/control examples and benchmark ideas | References; account for MATLAB/Simulink or alternate Python-model assumptions |
| [T-MATS](https://github.com/nasa/T-MATS) | Thermodynamic/transient engine reference | Potential offline data through PROMETHEUS; no MATLAB dependency in the flight loop |
| [vision_to_mavros](https://github.com/thien94/vision_to_mavros) and starred AprilTag projects | External-vision handoff | Later timestamp/frame/covariance and estimator tests |
| [preCICE](https://github.com/precice/precice) and starred adapters | Fluid/structure coupling | Later offline aeroelastic work. The SU2 adapter advertises a maintainer need; verify maintenance and solver compatibility |
| [usd-brep](https://github.com/NVIDIA-Omniverse/usd-brep) | NURBS/BRep and OpenUSD interchange | Later CAD-to-scene adapter with units/origins/tessellation; not aerodynamics or flight control |

Other stars span FEA, CAD, rocket simulation, manufacturing, general software
and robotics. They remain in the inventory but are not additions to the native
flight path. `rosplane` is an alternative autopilot; `Aircraft-Physics` targets
Unity; `mavlink-bridge` demonstrates agent-driven MAVLink. Keep ArduPilot and
human-defined deterministic cases; no AI agent or second autopilot enters the
control loop.

## Additional primary resources

| Resource | REDPOINT use | Priority |
| --- | --- | --- |
| [ArduPilot AutoTest](https://ardupilot.org/dev/docs/the-ardupilot-autotest-framework.html) and [test guide](https://ardupilot.org/dev/docs/autotest-tests.html) | Mission/failsafe regressions, bounded waits, repeatable SITL cases around the existing supervisor | R2 |
| [ArduPilot JSON](https://ardupilot.org/dev/docs/sitl-with-JSON.html) and [protocol examples](https://github.com/ArduPilot/ardupilot/tree/master/libraries/SITL/examples/JSON) | Servo/state protocol and optional sensors checked against pinned firmware | R2/R5 |
| [NASA NESC atmospheric check cases](https://nescacademy.nasa.gov/flightsim/2015) | Independent frame/gravity/rigid-body numerical references | R4; implemented domain only, not EDF aircraft qualification |
| [ArduPilot SIM parameters](https://ardupilot.org/dev/docs/SITL_simulation_parameters.html) | Fault/sensor scenarios | R5; verify each parameter affects this external JSON backend |
| [MCAP specification](https://mcap.dev/spec) and [guide](https://mcap.dev/guides) | Indexed pose/MAVLink/sensor capture with explicit clocks | Later multi-stream logs; preserve JSONL/replay compatibility first |
| [Cesium for Unreal](https://cesium.com/learn/unreal/) and [georeferencing/culling](https://cesium.com/learn/unreal/unreal-placing-objects/) | Real-world scenes and registration | R6; camera-culled tiles may lack collision geometry, so physics height needs an explicit independent source |

NASA's 2023/2024 expansion covers lunar cases; the earlier atmospheric set is
the aircraft starting point. Solver comparisons are numerical verification,
not a substitute for measurements and aircraft correlation.

## Omniverse and OpenUSD

Omniverse can help with shared assets and later synthetic sensors. Keep it
optional: another renderer does not supply aerodynamic data or improve the
already-working autopilot loop by itself.

NVIDIA's [Unreal connector page](https://docs.omniverse.nvidia.com/connect/latest/ue4.html)
lists Windows UE 5.2/5.3. Its [installation guidance](https://docs.omniverse.nvidia.com/connect/latest/ue4/installation.html)
recommends Epic's native OpenUSD integration for UE 5.4 and newer. Do not assume
the legacy connector supports UE 5.7. Evaluate native USD on an isolated copy
before a 5.8 migration, keeping the verified 5.7 build available.

usd-brep writes BRep geometry into USD; that does not automatically produce a
renderable Unreal mesh or aerodynamic surface model. Specify tessellation,
origin, axes, units, component identity and materials at the CAD boundary.

## Next build decision

Extend existing OXCART/REDPOINT code with PRISM's explicit-contract and
analytical-test patterns. R1 adds saved-flight assessment without dependencies.
Then build bounded model-data interfaces and repeatable native tests, followed
by qualified physics and scenes. See the [roadmap](ROADMAP.md) and
[read-only source audit](OXCART_REUSE_AUDIT.md).

## SITL resources reviewed on November 4, 2026

This review extends the October inventory with upstream code and measurements
selected for the local ArduPlane/JSBSim workflow. Each candidate has a bounded
use and a test to run before adopting more code.

| Source | Use in REDPOINT | Acceptance evidence |
| --- | --- | --- |
| [Mission Planner AutoConnect](https://github.com/ArduPilot/MissionPlanner/blob/2fe186144802d2bb65ffa3226a5c4af12b11b07a/ExtLibs/Utilities/AutoConnect.cs) and [configuration loader](https://github.com/ArduPilot/MissionPlanner/blob/2fe186144802d2bb65ffa3226a5c4af12b11b07a/MainV2.cs) | Implemented a run-local profile that requests one outbound TCP link to the existing SITL endpoint. | Confirm heartbeat and JSBSim pose independently, observe the two owned TCP endpoints, verify Windows Mission Planner telemetry and Stop/restart. |
| [ArduPlane AutoTest cases](https://github.com/ArduPilot/ardupilot/blob/bc544bf8aa0d4ecd6050bd541de4e4acfb23cc19/Tools/autotest/arduplane.py) and [JSON backend](https://ardupilot.org/dev/docs/sitl-with-JSON.html) | Adapt the bounded waits and measured assertions from WindEstimates, GCSFailsafe and DeadreckoningNoAirSpeed. Keep REDPOINT's external JSON dynamics and pin the binary used by each run. | Repeat a baseline and one perturbation at a time. Confirm the applied fault/wind in the simulation truth and in firmware observations before scoring the response. |
| [ArduPilot WebTools](https://github.com/ArduPilot/WebTools/tree/0a37a0173189c63962b264331a06bab08ad8b679) and [UAVLogViewer](https://github.com/ArduPilot/UAVLogViewer) | Use local DataFlash review to identify available firmware log records and estimator/mode changes around the missed gate. Pair the DataFlash log in the session's SITL working directory with REDPOINT's trajectory and event journal. | Record binary/log hashes, declared clock domains and alignment uncertainty. Show autopilot waypoint progression and minimum spatial/altitude errors separately. |
| [JSBSim FGWinds at v1.3.3](https://github.com/JSBSim-Team/jsbsim/blob/v1.3.3/src/models/atmosphere/FGWinds.cpp) | The installed solver exposes steady wind and MilSpec/Tustin turbulence controls. The existing OXCART bridge sets steady N/E/D wind in feet per second. REDPOINT now checks true airspeed against ground velocity minus steady wind in SI units. | Calm and opposing three-axis winds pass the free-flight velocity check. Before exposing turbulence, demonstrate seed/restart behavior, spectra, timestep sensitivity and consistency of the wind used by dynamics and telemetry. |
| [NASA SimuPy Flight](https://github.com/nasa/simupy-flight/tree/70754e6916afc206e8c0abb386d1a9c98bf8f561) and [NESC reference cases](https://nasa.github.io/simupy-flight/nesc_test_cases/index.html) | Numerical references for R4. Begin with dropped sphere, tumbling brick and steady-wind sphere cases to isolate gravity, frames and velocity conventions. | Pin case inputs, atmosphere/Earth model and reference traces. Declare comparison residuals and repeat at two timesteps before using the aircraft model. |
| [UIUC Low-Speed Airfoil Tests](https://m-selig.ae.illinois.edu/uiuc_lsat.html) | Screen measured section lift/drag against R3's candidate aero tables. Select the matching airfoil, Reynolds range, surface condition, reference area and angle convention. | Record dataset provenance and supported angle/Reynolds ranges. Flag extrapolation and distinguish section evidence from complete-aircraft behavior. |

No external test runner or alternate flight dynamics engine is required by these
changes. Hardware interfaces, real sensor calibration and HITL timing belong to
a later acceptance plan.
