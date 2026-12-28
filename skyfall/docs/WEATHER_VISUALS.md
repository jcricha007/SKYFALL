# Frozen weather and native Unreal effects

The Cesium viewer uses the selected frozen weather sample's UTC date/time for
SunSky at scenario home, with daylight saving disabled. It never refreshes weather
or advances the selected hour during a flight or offline replay. Source model,
retrieval/sample times, response hash, surface wind, upper-air coverage, units and
provider intervals are retained. Historical ERA5 surface imports do not contain
precipitation, visibility or cloud fields: these remain null/unavailable.

## Native effects, contract version 2

New geographic scenes use `weather_visuals.schema_version: 2` and require a viewer
capability `weather_visuals_version: 2`. Rebuild with Configure-Cesium.ps1. The
native adapter creates actual engine rendering components, without external
assets, Niagara dependencies, new physics forces or changes to the flight model:

- **Fog:** exponential-height fog, artistic density `min(20 / max(visibility_m,
  50), 0.2)` and maximum opacity 0.9. Visibility zero is dense, bounded fog, not a
  divide-by-zero. This is not calibrated meteorological extinction or a claim
  that the reported visibility is reproduced exactly.
- **Rain:** up to 256 collisionless instanced basic-shape streaks near the camera.
  Count is `min(ceil(rain_mm * 24), 256)` for positive hourly accumulations.
- **Snow:** up to 128 collisionless sphere instances near the camera, falling more
  slowly with decorative lateral motion. Count is `min(ceil(snowfall_cm * 32),
  128)` for positive hourly accumulations. Rain and snow can coexist.
- **Clouds:** at most 12 flattened sphere instances per available low/mid/high
  layer, up to 36 total. Cover determines count, not a calibrated sky fraction.
  Heights are **synthetic**, 1.2/3.5/6.5 km above scenario home, not measured cloud
  bases. If all layer fields are unavailable but total cover exists, one synthetic
  low bank is used. Banks cover a bounded area around home and do not follow an
  aircraft indefinitely.

Missing fields do not create effects and are labelled unavailable, not clear.
Known zero precipitation/cover creates zero meshes. All components are visual
only, have no collision/overlap/navigation influence or mesh shadows, and are
cleaned up on EndPlay. No actors/components are created per tick. Camera-local
precipitation transforms have a fixed count, deterministic seeds and a bounded
animation phase; their phase is decorative, **not synchronized to recorded pose
time**. Forecast conditions and sun time stay frozen in both live and replay.

Raw visual numbers are validated on both the Python/import and native scene
boundaries. Nonfinite, negative, wrong-type and out-of-range values fail closed.
Native precipitation requires the retained one-hour sum interval ending at the
sample, with expected units. Historical sources cannot introduce non-null visual
fields. Gust maxima and shortwave radiation remain metadata: no invented gust
trajectory, lighting calibration, icing, precipitation forces or thermals.

## Cayley relationship and limits

Inspired by Cayley's visible precipitation, cloud layers and visibility effects
at source pin `2d52a5b76208c19d9dcd18ac1a3f954e859f6948` (`js/weather.js`,
`js/clouds.js`, `js/atmo.js`). This is an independent Unreal primitive adapter,
not copied GLSL, not Cayley's procedural volumetric cloud shader, scattering,
shadowing, weather fetch loop, or full rendering parity. Opaque basic-shape cloud
banks and precipitation are deliberately inexpensive approximations. Indoor /
cockpit precipitation exclusion and terrain-aware cloud bases are not implemented.
Sunlight and engine exposure are not measured radiation. No flight or atmospheric
accuracy is established by this feature.

## Replay compatibility

Checksummed v1 scenes remain sun-only, even with a v2 viewer. Recordings without a
weather block remain unchanged. V1 viewers can replay v1 weather scenes but are
rejected for new v2 scenes. Scene data is copied from the saved recording; no
upgrade or weather refetch silently changes it. Local scenery has no geographic
world scene and does not use this adapter.

## Validation boundary

Python tests cover availability, retained source data, immutable physics input,
capability guards and replay identity. A portable C++ test compiles and executes
the same bounded count/fog helper used by Unreal. Source checks establish wiring,
not Unreal API compatibility or visible output. Unreal build, Windows rendering,
flight/replay and frame-time acceptance remain **not run** in the Linux environment.
Follow [NATIVE_WEATHER_ACCEPTANCE.md](NATIVE_WEATHER_ACCEPTANCE.md) before merge.
