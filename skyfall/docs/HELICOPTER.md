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
