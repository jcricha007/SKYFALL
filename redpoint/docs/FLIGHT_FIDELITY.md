# Native aircraft fidelity

Mission setup → Aircraft definition captures the effective demonstration aircraft,
imports a REDPOINT aircraft JSON, and applies an edited definition. Save the scenario
to retain it. Applied aircraft data is embedded in the scenario and frozen in each
run; no HELIX file is changed. Mass/thrust controls become read-only while a definition
owns those inputs. Existing scenarios without a definition keep their existing path.

## Inputs and authority

`redpoint-aircraft` schema 1 records an identity, revision, source reference and
assumed/calculated/measured status for mass, geometry, controls, propulsion,
aerodynamics and contact data. Capture assigns provisional sources, including when
the original scenario contains numeric overrides. A source label never promotes
the model's `estimated-unvalidated` accuracy status.

CG and reference/contact/thrust positions use structural axes: x aft, y right, z up.
The symmetric inertia matrix is in body axes (forward/right/down), **about the
declared CG**. Supply the tensor at that origin; no hidden parallel-axis translation
is performed. Positive definiteness and the principal-moment triangle inequality
are enforced. All six independent entries reach JSBSim. The adapter converts SI
inertia explicitly and follows JSBSim 1.3.3's structural cross-product convention.
Captured inertia reproduces the effective old generator, including its zero Ixy/Iyz;
it does not repair the old uniform-density/centroid assumptions.

Optional `coefficient_maps` replace CL/CD/Cm versus alpha/Mach and CY/Cl/Cn versus
beta/Mach. Each rectangular grid contains its angle axis, `mach`, row-major `values`,
and `source`. Existing control/rate derivatives are retained. An optional `thrust_map`
contains `airspeed_mps`, `throttle`, `values` (installed N), and `source`; it replaces
the inherited static-thrust/installation/speed-falloff law while retaining spool lag.
These are bounded table import contracts, not automatic CFD tools or a general
five-dimensional aero model. Reynolds effects are not interpolated in this version.

Declared alpha/beta/Mach/Reynolds bounds are operating limits, not validated coverage.
The runtime stops on a violation before accepting another state; it also checks the
new engine state after each substep. Maps must cover the declared angle/Mach domain.
An out-of-domain failed step remains failed evidence, never a qualified flight.
Reynolds uses the model chord, native density/temperature and Sutherland viscosity.
Synthetic demonstration coefficients do not become supersonic-qualified by editing
the declared Mach bound.

## Numerical verification

`Physics checks` in Mission setup, or `redpoint physics-cases`, runs longitudinal
level/glide trim and trim/glide/pitch/roll/yaw/thrust trajectories at 125/250/500 Hz.
It retains initial inputs, XML, hashes, equilibrium residuals, 18 CSV traces, a PNG
and JSON comparison. Cases use still standard atmosphere at 25 m/s and 1000 m MSL
by default; CLI speed/altitude are selectable. Weather is deliberately isolated.
Trim settles actual native actuator/filter states at fixed initial conditions;
lateral equilibrium is not solved. Failed trim is inconclusive, not a pass.

Comparisons use equal timestamps and wrapped attitude differences. The 250/500 Hz
limits are 0.1 m/s airspeed, 0.1 m altitude, 0.005 rad attitude, 0.02 rad/s body rate.
Coarse comparisons are retained. These are numerical regression budgets, not measured
aircraft error bars or formal asymptotic convergence claims.

The new native adapter sets the time step **before model loading**, when JSBSim FCS
filter coefficients are calculated. It negotiates an exact divisor of the incoming
servo period, no larger than 4 ms, before time advances. Frame gaps take integer
substeps; resets and changed servo rates remain errors. The pinned snapshot is
unchanged. Existing legacy scenarios continue to use the legacy timing path.

## Local acceptance

Run `scripts/Test-FlightFidelity.ps1 -ExpectedHead <40-character SHA> -PythonExe <existing Python> -Full -Open`.
The runner retains JUnit, transcript, captured aircraft/scenario, native engine
cases and recorded smoke under LocalAppData/REDPOINT/checks. It performs no package
installs, merge, Actions dispatch or native viewer rebuild. UI acceptance: edit a
mass/source, Apply, save/reopen the scenario, rerun Physics checks, and compare hashes.
Unreal/ArduPlane acceptance and aircraft correlation remain separate requirements.

## Follow-on capability work

1. Aircraft definition: implemented; measured inputs still required.
2. Aerodynamics: bounded native alpha/Mach and beta/Mach import implemented; multi-Re,
   unsteady stall and qualified transonic/supersonic data remain work.
3. Environment/sensors: next owned runtime increment, deterministic disturbances and
   explicit JSON-backend sensor semantics.
4. Terrain: next bounded terrain service; sloped contact needs a suitable ground callback.
5. Timing: native filter/integration initialization corrected for owned definitions;
   Unreal playback latency and scene synchronization need native acceptance.
6. Correlation: numerical cases implemented; measured trace comparison and uncertainty
   campaigns follow. No measured flight data has been supplied for correlation.

References: [JSBSim 1.3.3 inertia implementation](https://github.com/JSBSim-Team/jsbsim/blob/v1.3.3/src/models/FGMassBalance.cpp),
[NASA NESC check cases](https://www.nasa.gov/centers-and-facilities/nesc/6dof-check-cases/).
