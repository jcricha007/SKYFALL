# Offline response studies

Build a case, then select **Flight tools → Run response study**. The desktop uses seed 1 and four draws. Cancel from the same menu. Double-click the result status for report.json, summary.csv and the time histories. The desktop also logs the output directory. The raw traces use SI units and degrees. The plan, original case and mesh hashes, source pins, fallback labels, trim residuals, incomplete cases, event status and stop reasons stay with the report. A completed row only means the numerical integration reached two seconds.

## Assumptions

- For both models, scale all masses and their inertia about CG together by ±5%, or translate the mass system ±5 mm along structural X. Random draws use independent uniform distributions over those ranges. These are sensitivity studies with assumed bounds. They do not model manufacturing probability.
- For fixed wing, vary airspeed ±10% about the selected trim speed. Use still air, 100 m above home, 250 Hz JSBSim, independent two-second trials and a longitudinal trim solve. Roll, pitch and yaw trials apply a +2% then −2% control doublet starting at 0.48 seconds for 0.20 seconds each way. The throttle cut starts at 0.48 seconds. Output is sampled at 50 Hz. Peak rate and tilt refer to recorded samples.
- For helicopters, always use unassisted free release at 5 m and the supplied midpoint RPM indices and highest collective, independent of the desktop profile. Integrate at 200 Hz. The fault trials halve the named rotor's thrust and torque at 0.05 seconds. Stop on contact or the existing attitude and angular rate limits. This isolates the map response. The study does not exercise a governor or an autopilot.
- The case directory remains immutable. Temporary variants use a private copy of the captured definition and are discarded. Measured agreement, envelope qualification and stability certification require independent evidence.

## CLI

From the SKYFALL package directory with the flight environment active, supply a reviewed case directory and its full case.json SHA-256. Each destination must be new.

```powershell
python scripts/flight_study.py run $case $digest study-a --samples 12 --seed 42
python scripts/flight_study.py run $otherCase $otherDigest study-b --samples 12 --seed 42
python scripts/flight_study.py compare study-a study-b changes.json
python scripts/flight_study.py correlate study-a baseline measured.csv errors.json
```

An incomplete or cancelled batch returns exit code 2 while retaining available data. Comparison requires identical test plans and nominal speeds. It reports second minus first for completed matching windows. For correlation, supply a clock-aligned CSV beginning with time_s followed by a subset of the trace headers, with matching axes, units, relative altitude datum and maneuver. Timestamps must increase within the trace window. The tool interpolates the simulation onto the measurement clock and reports sample count, bias (simulated minus supplied), RMSE and maximum absolute error. It never shifts the origin, fits parameters or extrapolates.
