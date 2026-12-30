# Conventional helicopter experiments

The DF-01 baseline still offers **Assisted hover**, **Climb and hold** and
**Free release**. Assisted cases record the exact artificial support loads.
The additional **Governed free flight** and **ArduHeli servo feedback**
profiles integrate unconstrained rotation and translation. They can tip over.
Neither profile compensates for a poor mass distribution by adding a moment.

Build a baseline case. Use `python scripts/export_heli_plant.py path/to/case.json plant.json`.
Fill the empty fields from the selected installation, identify the source,
then choose **Add inputs**. The digest covers the exact mass, CG, shaft
locations, installed parts and maps. Update the file if any of these change.

- Each shaft needs operating RPM, collective in degrees, radius, axial spin
  inertia, drive efficiency, torque limit, current limit and governor response
  time. Spin is a signed unit value about the body down or right axis.
  Both profiles start airborne at the supplied operating points. The governor
  tracks the requested speed subject to torque limits and shaft inertia.
- Use six signed one-based PWM channels for the three swash servos, tail pitch,
  main governor and tail governor. Negative reverses a channel. Full travel
  is 1000 to 2000 microseconds. The three swash positions are 120 degrees apart
  starting at the supplied azimuth measured from forward toward right.
  Their mean sets collective across the available pitch range. The two first
  harmonic components tilt the disc up to the supplied cyclic limit.
- Specify servo, disc tilt and thrust response times in seconds. Drag area
  includes drag coefficient. A dimensionless ground gain multiplies main thrust
  by 1 plus gain times exp(-hub height / radius). A fractional wake loss
  reduces tail thrust. Zero disables each correction. These are adjustable
  approximations, with no resolved wake or blade element dynamics.
- Optional `axial` arrays on either rotor add objects with `mps` and
  `cells`. Each nonzero speed along the thrust vector must have the same
  RPM and pitch axes as the zero-speed VORTEX cells. Interpolation is linear
  along each axis. Exceeding the supplied data stops the experiment. Without
  these slices the hover map is held constant at every velocity.
- The two motors share a fixed open-circuit voltage and internal resistance.
  The model solves for loaded voltage and records current, charge and energy.
  Drive, ESC, voltage or capacity faults terminate the experiment. No thermal,
  drivetrain compliance, charging or detailed cell chemistry is modeled.

**Governed free flight** keeps the starting commands. **ArduHeli servo
feedback** consumes local SITL output packets and sends the resulting IMU,
pose and velocity back to the simulator. Verify the channel order in the
SITL configuration. A heartbeat cannot grant actuator authority in the other
profiles. No automatic arm, serial device or hardware control is provided.
Disarmed or unmapped zero PWM outputs fail the experiment. A simulator
heartbeat and continuous valid outputs are required. Inspect the servo
journal and `rotor-loads.jsonl` alongside the pose log.

All results are screening estimates. The signed shaft directions, measured
pack and motor limits, swash geometry, rotor maps and independent flight
evidence must be checked for the selected revision.

## Check balance before testing a controller

Build a rotary case and use **Flight tools > Check helicopter balance**.
Double-click the status message for the output folder. From the source tree,
run `python scripts/hover_study.py path/to/case.json new-folder` or supply
the original DRAGONFLY ZIP. The command takes optional `--main-rpm` and
`--tail-rpm` values inside the supplied maps. The default uses each
highest map row to test available authority. Those speeds carry no
hardware qualification.

Read `summary.md` and `balance.json` together. Free release uses the
middle RPM rows at highest pitch. The second calculation holds level,
balances weight and cancels tail thrust with lateral tilt. Tail thrust
equals main shaft torque divided by the fore-aft hub spacing. The solver
checks map coverage and keeps the remaining roll and pitch moments.
A blocked solution returns CLI status 2 and retains the release results.
A completed calculation can still have large residuals. A virtual CG
indicates the zero-moment reference at this load only. No geometry, mass
or simulator settings are changed.

### Replace a full mass set

1. Keep the unmodified aircraft. Copy `mass-worksheet.json` from the
   balance report to a new file. Preserve the model hash. Supply a short
   source reference and set `basis` to `estimated` or `measured`.
2. Supply total installed mass in kg, CG in structural mm (aft, right, up)
   and the full signed inertia tensor about that CG in body axes (forward,
   right, down) in kg m^2. Use the same configuration for all three.
3. Use **Add inputs** on the original aircraft or pass `--mass file.json`
   with the source handoff. Check the mass rows and build a fresh case.
   The prior properties are retained for audit. Reopen the original
   aircraft to replace or remove this calibration.
4. Export fresh drive settings after a mass change. The worksheet uses
   the map radius if supplied. Verify it against the installation. Limits
   and response times still need a separate source.

The declared basis does not establish accuracy. SKYFALL keeps the
estimated-unvalidated label and the original DRAGONFLY export stays intact.

## Compare unassisted hover trials

Choose **Flight tools > Compare hover recovery** on a built rotary case or
append `--trials` to the balance command. The CLI also accepts
`--limit-deg` for the assumed maximum disc tilt in this comparison. Use a new
output folder for every run. The study is separate from Deploy and always
uses the free rigid body, even when the selected profile is assisted.

| Trial | Purpose |
| --- | --- |
| release | Original free release. The initial lift shortfall and all shaft moments remain. |
| force-balance | Hold the level force and yaw solution at the input CG and observe residual rotation. |
| input-hold | Test bounded ideal feedback from level at the input CG. |
| input-disturbed | Apply the same feedback from 2 degrees roll, -2 pitch and 1 yaw. |
| virtual-fixed | Hold fixed forces after the same disturbance at a virtual CG. Check for drift. |
| virtual-hold | Test feedback with the same disturbance and virtual CG. |
| virtual-reverse | Reverse all three initial angle offsets at the virtual CG. |

The virtual calculation translates the entire distribution relative to the
hubs at unchanged mass and central inertia. It does not establish packaging
feasibility or provide a replacement mass worksheet. The feedback uses
exact state, assumed instantaneous thrust and an 8 degree tilt bound by
default. It asks for moments, allocates rotor forces and then integrates
only actual bounded forces and shaft reactions. There is no servo link,
governor, blade lag, wake coupling or flight controller in this study.

Read `summary.md` and `trials.json` together. CSV rows log the state after
each 5 ms step and the loads used for that step. The usual ground, attitude
and body rate stops stay active. The numerical recovery test requires all
samples in the last second of a 10 second trial to remain within 0.25 m of
the start, 0.1 m/s speed, 1 degree on each axis and 1 degree/s total body
rate. These tolerances and controller assumptions are for comparisons only.
Completion of the CLI reports that the comparison ran. Read each verdict
before drawing conclusions. Use **Cancel study** to keep partial results.
