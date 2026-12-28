# Historical weather scenarios

REDPOINT can freeze one hourly **ERA5 reanalysis** surface-weather sample from
[Open-Meteo Historical Weather API](https://open-meteo.com/en/docs/historical-weather-api)
into a flight scenario. This is a modeled weather reconstruction, not a station
observation, measured aircraft correlation or a flight-safety forecast.

## Fetch once, run offline

Find the flight home's latitude and longitude in Mission setup. Choose a past
UTC date and an hour (0-23). The explicit command below sends only those requested
coordinates/date and fixed variable selections to Open-Meteo, with no API key:

```
python -m redpoint weather-fetch weather.json --latitude 35.0 --longitude -78.0 --date 2025-01-15 --hour 12
python -m redpoint weather-attach weather.json scenario-weather.json --scenario scenario.json
```

Replace the example coordinates with the scenario home; attachment rejects a
location mismatch. Commands never overwrite existing outputs. Alternatively,
Mission setup > Flight environment > Import historical weather reads the saved
snapshot, shows its UTC time, requested/grid location and limits, then requires
Apply. Save the scenario afterward. Remove historical weather restores the manual
settings when applied. Fetch is an explicit CLI operation, never a UI blocking
request and never performed during simulation. Network failure produces an error,
not an invented calm sample; use a previously saved snapshot while offline.

The fixed query selects `models=era5`, GMT, m/s, hourly `temperature_2m`,
`pressure_msl`, `wind_speed_10m`, and `wind_direction_10m`. The archive response,
request, retrieval timestamp, selected hour and canonical JSON SHA-256 are retained
inside the scenario and saved flight-environment file. Scenario hashes in the run
manifest bind these inputs. A checksum detects mutation, not source authenticity.
Copied/imported JSON remains user-supplied provenance. Reanalysis revisions can
change a later download; replay the frozen snapshot for repeatability.

## Responsive offline import

Snapshot file reads and validation run in a background worker, including files on
slow or unavailable drives. The editor stays responsive and the active scenario
is never changed by import. Apply remains explicit after a successful import.
Use **Cancel import** to discard a pending result. Cancellation does not interrupt
an operating-system file read; a second import waits for that read to finish,
so repeated clicks cannot create an unbounded set of workers.

Reloading the scenario, editing the draft, changing the scenario or closing the
editor prevents the late result from overwriting the current work. A failed read
preserves the draft and scenario and shows an error. No network weather request
is introduced by these controls; this still imports an already saved snapshot.

## Review another hour offline

After import, choose **Review archived hours...** in Flight environment. The table
shows all 24 retained UTC hours, 2 m temperature, mean sea-level pressure, 10 m
wind speed and meteorological FROM direction, plus derived north/east components.
Choose **Use selected hour in draft**, review the effective N/E/D wind, ISA offset
and pressure, then **Apply environment**. Save the scenario to retain the choice.
Closing or cancelling the review does not change the draft or applied scenario.
Changing the draft while the review is open requires reopening it before selection.

The original response, hash, request and retrieval timestamp remain unchanged;
only the selected hour changes. This reads the frozen archive without network
access. It is a comparison of hourly surface samples, not a time-varying flight
replay: the chosen sample still remains constant for the entire run. An hour with
an unsupported derived ISA offset cannot be selected for simulation.

## Flight-model integration and bounds

- Historical wind **replaces**, rather than adds to, the scenario steady wind.
  Meteorological direction is where wind comes FROM, clockwise from north:
  N = -speed*cos(direction), E = -speed*sin(direction), D = 0, in m/s.
- Temperature is converted to an ISA offset using `T2m - (15 - 0.0065*grid_elevation)`.
  Mean sea-level pressure is converted from hPa to Pa. These configure JSBSim's
  existing atmosphere, affecting density-dependent forces; no independent humidity
  correction is introduced. Returned elevation may differ from home elevation.
- The selected hourly sample is held **constant for the entire run and area**.
  Surface 10 m wind is extended uniformly with height before separately configured
  synthetic shear/gusts. This is an explicit surface approximation, not a vertical
  profile, time-series replay, qualified turbulence, or measured gust history.
- Existing deterministic synthetic disturbances/sensors remain separate. There is
  no weather-driven rain, cloud, visibility or vegetation animation in Unreal.
- Import rejects wrong units, missing/nonfinite values, malformed days and UTC,
  invalid coordinates, unsupported schema and hash mismatch. Existing component
  wind, pressure and temperature bounds remain enforced. No silent extrapolation
  of an upper-air profile is claimed or performed.

API access is subject to [Open-Meteo terms](https://open-meteo.com/en/terms): the
free endpoint is for non-commercial use within its limits; commercial deployment
needs an appropriate arrangement. Weather data attribution: Open-Meteo and
Copernicus Climate Change Service/ECMWF ERA5, under their applicable attribution
requirements. See provider documentation for resolution, availability and licensing.
Tests use clearly synthetic API-shaped responses and establish conversion,
provenance, deterministic replay and JSBSim wiring only. They do not establish
weather accuracy or aircraft validity. Real ArduPlane/Unreal acceptance is separate.
