# Flight environment and reference comparison

This increment builds on native aircraft definitions and physics cases. All
definitions, weather, terrain and comparisons live in REDPOINT. HELIX stays a
source of design handoffs. The vendor snapshot remains unchanged.

## Native weather and sensors

Mission setup → Flight environment edits `flight_environment` schema 1. Apply
enables the owned integration path; save the scenario to retain it. Disable returns
to the scenario's steady wind, with owned aircraft timing retained when applicable.

- Temperature offset (C) and sea-level pressure (Pa) configure JSBSim's atmosphere.
- Steady wind remains in Mission setup. Linear shear (N/E/D m/s per metre AGL),
  finite one-minus-cosine gusts and a seeded spectral disturbance add to that wind.
  Combined components above 100 m/s stop the run. The spectral model is a synthetic
  disturbance with declared RMS amplitudes/time scale; it is **not qualified Dryden
  or von Karman turbulence**. It is continuous in time and independent of call order.
- Sensor sample hold, delay, Gaussian noise and bias operate on the outgoing JSON
  IMU and airspeed fields. Sample freeze probability holds the last valid sample;
  it does not emulate device/UDP disconnection. Position, velocity, attitude and
  current simulation timestamp remain truth. ArduPilot's JSON backend also uses the
  supplied airspeed as its airspeed state: this is not an independent pitot-only
  interface. GPS/barometer/magnetometer faults and installed-firmware EKF acceptance
  remain future work. Existing ArduPilot sensor effects can compound with ours.
- The declared sensor rate is sampled at available backend frames (bounded scheduling
  jitter); startup uses the first sample while delay history fills. `sensor-output.csv`
  records packet time, acquisition time and delivered values. `truth.csv` retains
  uncorrupted physics, wind, body rates, specific force and ground elevation.

Wind checks compare true airspeed against velocity minus the **recorded** wind at
each sample. Input hashes bind scenario, definition, resolved model and XML; inspection
checks these when present while remaining compatible with older manifests.

## Terrain and Unreal

Import a JSON grid with `north_m`, `east_m`, row-major `values`, and `source`.
Heights are metres **above simulation home**, not absolute ellipsoid or MSL heights.
Axes increase strictly, cover home, and the interpolated home height must be zero.
Grids have at most 4096 vertices; outside coverage stops the run, with no extrapolation.

Native free-flight steps sample the grid independently of Unreal camera tiles and
set JSBSim ground elevation. Locally level contacts use the inherited contact model.
The Python interface lacks a custom normal callback, so an uneven footprint within
2 m of contact stops explicitly. This is terrain clearance plus level-contact
support, **not qualified sloped landing, building collision, gear dynamics or terrain
avoidance**. Launch motion remains the prescribed ramp model. A native ground callback
is the next step for arbitrary slopes/obstacles.

The rebuilt Cesium viewer draws the supplied physical grid in green over imagery,
and displays the physical atmosphere settings. Cesium tile collisions remain disabled.
The grid's source/resolution may differ from imagery; the overlay makes that difference
visible. The visual ellipsoid/home offset remains explicit. Weather does not yet drive
clouds, fog, rainfall or vegetation animation. Local demonstration scenery has no grid
overlay; use Cesium or recorded clearance for terrain review.

The owned native path sends actual actuator positions in existing pose channels.
Viewer mesh pivot now uses the resolved CG, and `viewer_playback_delay_s` is explicit
(0–0.25 s, default 0.05). Poses remain authoritative; Unreal does not integrate a
second aircraft rigid body. Native geographic positions are mapped consistently into
the local mission/viewer convention. HUD altitude labels now say **height/home**;
legacy report field `max_altitude_agl_m` retains its home-relative schema meaning.
Actual local clearance is `-D - terrain_relative_m` in truth CSV.

New fidelity scenarios require a rebuilt viewer capability marker. Use the existing
Configure-NativeFlight/Configure-Cesium workflow on the reviewed checkout, retaining
the installed UE 5.7/Cesium 2.31.0 setup. The Python validation runner does not rebuild
or launch Unreal. Native compilation, visual pivot/ground alignment, weather response
with ArduPlane and stop/restart must be accepted on Windows before claiming them tested.

## Reference comparison

Run review → Save comparison profile writes an editable mapping/budget file.
Set the reference kind/source, measurement time column, conversion scale/offset for
each channel, declared clock offset, maximum interpolation gap, minimum sample count,
and peak/RMS limits. `measured_time = simulation_time + measurement_time_offset_s`.
Coordinates must already be NED relative to simulation home; body axes are forward,
right, down. Time is seconds and attitude radians after conversion.

Run review → Compare reference CSV selects a stopped run, reference file and profile.
The CLI equivalents are `correlation-init` and `correlate`. Results contain input hashes
and copies, plots, per-channel errors, and residual CSV rows for both matched and
unmatched reference samples. Comparison never fits alignment/limits or extrapolates;
too few matches/excess unmatched data are inconclusive. A 1 ns endpoint tolerance
handles floating-point subtraction only. Angle residuals wrap at pi. Selected-channel
NaNs, unordered clocks, missing columns and input mutation fail visibly.

Source kind is user-declared; comparison cannot establish authenticity. A passing
comparison covers only the supplied trace/budgets. It never changes aircraft accuracy
status. The Windows runner uses a **synthetic self-comparison only to test plumbing**;
it is not measured correlation. Physical mass/CG/inertia, propulsion data and measured
flight traces have not been supplied in this upgrade.

## Completion boundary for the six-part effort

| Area | Implemented increment | Still requires evidence or development |
|---|---|---|
| 1 Aircraft | Versioned native mass/CG/tensor/actuator/propulsion inputs | As-built values, changing fuel/load distribution |
| 2 Aero | Bounded angle/Mach grids and installed thrust maps | Qualified coefficients; multi-Re/unsteady stall/supersonic coverage |
| 3 Environment | Actual native atmosphere/wind, deterministic disturbances, JSON IMU/airspeed effects | Qualified turbulence, other sensors, installed ArduPilot acceptance |
| 4 Terrain | Bounded independent height service, level contact, explicit slope stop, Cesium grid overlay | Native arbitrary-surface callback, obstacles and slope landings |
| 5 Timing/visual | Filter step correction, actuator outputs, CG pivot and playback-delay binding | Unreal build/live/replay/registration acceptance, camera sensor calibration |
| 6 Correlation | Native numerical cases and retained reference comparisons | Measured correlation and uncertainty campaigns across a declared envelope |
