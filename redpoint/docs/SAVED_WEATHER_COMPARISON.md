# Compare two retained weather runs

Run `python -m redpoint.weather_comparison CALM_RUN WEATHER_RUN` with directories
from two completed REDPOINT automated simulator runs. Optional `--profile`
uses the same saved assessment profile for both. Output is JSON on stdout;
neither run is changed and no simulator, controller, renderer or network service
is started. Invalid or unmatched inputs exit 2 without emitting a partial report.

Use the same civilian reference setup for both. Keep the model, mission, saved simulator defaults, simulator
binary, and non-weather settings fixed. Use the reference atmosphere and zero
wind, shear, gusts and turbulence for the calm recording. Save a historical or
forecast snapshot with the other scenario. This initial comparison does not
support manual wind overrides, fault scenarios, or legacy runs without pinned
scenario, XML and simulator identities. It checks that the retained weather
sidecar and the scenario agree, and that the weather snapshot produces the
recorded resolved home wind. Other resolved model fields must agree exactly.

The report compares elapsed time, peak recorded altitude and airspeed, and
position and altitude errors relative to the LAND target at the last recorded
sample. Signed deltas are weather minus calm. This is **not** touchdown,
rendering, meteorological or flight-model validation; failed assessment checks
remain visible. Consistent recorded hashes do not authenticate simulator inputs.
Simulator runtime settings outside retained evidence are not compared, and one
matched pair does not establish causation.
