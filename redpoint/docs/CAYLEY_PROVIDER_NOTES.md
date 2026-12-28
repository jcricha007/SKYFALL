# Cayley licenses, services and dependencies

Source pin: `lauramionel/cayley-flight-simulator@2d52a5b76208c19d9dcd18ac1a3f954e859f6948`.
This inventory was checked on 2026-11-12. Provider terms may change; retaining code does not authorize a paid account, new credential, subscription or commercial use of a restricted endpoint.

## Redistributed code and files

- **Cayley:** MIT, copyright 2026 Lionel Mora. Retain the complete upstream `LICENSE` in `src/redpoint/_vendor/cayley/LICENSE`. The notice must accompany copies/substantial portions. REDPOINT's proprietary top-level license does not replace it.
- **three.js r184:** MIT, copyright 2010-2026 three.js authors. Both `vendor/three.module.js` and `vendor/three.core.js` are shipped by Cayley. Retain `vendor/LICENSE-three.txt` and the source headers. Do not replace only one of the two bundles.
- The complete upstream source includes its README, validation page, tests, recording helpers and hero image. Record their original blob identities along with executable sources.
- Aircraft names identify the modeled types. Do not claim manufacturer affiliation, endorsement or certification.

The MIT source notices are inspected directly at the pinned commit:
[Cayley LICENSE](https://github.com/lauramionel/cayley-flight-simulator/blob/2d52a5b76208c19d9dcd18ac1a3f954e859f6948/LICENSE) and
[three.js notice](https://github.com/lauramionel/cayley-flight-simulator/blob/2d52a5b76208c19d9dcd18ac1a3f954e859f6948/vendor/LICENSE-three.txt).

## External services

The source fetches these data at runtime. The data are not part of the 51-file source snapshot.

| Data | Source module / endpoint | Terms and implementation requirement |
| --- | --- | --- |
| Satellite imagery | `js/config.js`, `js/terrain.js`; `https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless_3857/default/g/{z}/{y}/{x}.jpg` | EOX **2016** mosaic, CC BY 4.0 with attribution and fair use, no SLA. The newer 2018+ public mosaics have different commercial restrictions. Keep the exact provider/year pin rather than silently upgrading imagery. |
| Terrain elevation | `js/terrain.js`; `https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png` | Mapzen/Tilezen aggregation with source-specific attribution. Retain the linked attribution list; do not call all elevation public domain. |
| Vector scenery | `js/scenery.js`; tile catalog `https://tiles.openfreemap.org/planet`, then its returned tile template | OpenFreeMap/OpenMapTiles service plus OpenStreetMap ODbL data. Preserve displayed credit and applicable data terms. Service offers no SLA. |
| Weather | `js/weather.js`; `https://api.open-meteo.com/v1/forecast`, selected latitude/longitude and hourly variables | Weather data CC BY 4.0. The **free hosted API is non-commercial only**; commercial products and undisclosed commercial research need an appropriate service arrangement. Data license and API access terms are separate. |
| Airports/runways | `js/airports.js`; `https://davidmegginson.github.io/ourairports-data/runways.csv` | OurAirports data are described by upstream as public domain. Retain credit and the unverified/non-navigation disclaimer. Airport resolution derives from curated airports and runway records. |
| Navaids | `js/nav.js`; `https://davidmegginson.github.io/ourairports-data/navaids.csv` | OurAirports data; real navaid records do not make the generated ILS frequencies/idents real. |
| User-selected imagery | `js/config.js`; `localStorage['cayley.imagery']` | Caller must have rights to the provider and attribution. Browser-visible keys are public to that browser context; use provider-side origin restriction. No credential is bundled by REDPOINT. |

Verified provider references:

- [EOX FAQ](https://cloudless.eox.at/documentation/faq): 2016 commercial access/attribution/fair-use distinction from newer layers.
- [Tilezen elevation attribution](https://github.com/tilezen/joerd/blob/master/docs/attribution.md): underlying elevation-source credits.
- [OpenFreeMap](https://openfreemap.org/): commercial use and attribution; offline download limit is 3,000 tiles or 50 MB per area, maximum four parallel requests and an identifying User-Agent. Larger downloads need permission. Do not add an unrestricted prefetch/cache crawler.
- [OpenStreetMap copyright](https://www.openstreetmap.org/copyright): ODbL and attribution.
- [Open-Meteo terms](https://open-meteo.com/en/terms): free endpoint restrictions, commercial definitions and service limits.

The upstream source already credits these providers in `index.html`. Preserve those visible credits. If imagery appears in exported screenshots/video, retain required attribution there too. Source-license compliance does not alone establish compliance for cached or redistributed map/weather data.

## Network disclosure before launch

The standalone Cayley entry page begins setup with live weather and airport/scenery loading. A wrapper that only puts a notice beside an already-loaded iframe is too late for an opt-in disclosure.

A REDPOINT launch surface should say, before loading the remote-data mode:

> Cayley browser mode loads map tiles, airport/navigation data and weather from EOX, Mapzen/AWS, OpenFreeMap/OpenStreetMap, OurAirports and Open-Meteo. These requests include the selected simulated location. The free Open-Meteo service is for non-commercial use. This mode is separate from the native JSBSim/ArduPlane flight model and is not for real navigation.

Selecting a preset avoids a live-weather fetch only if selected **before** source startup and every subsequent weather request. It does not disable terrain, scenery or airport requests. Do not label the full browser mode offline merely because a weather preset is selected. An explicit offline mode needs its own defined local assets/fallback behavior and test coverage.

Cayley silently substitutes a labeled fair-weather preset when live weather fails. REDPOINT's frozen native weather imports deliberately fail rather than invent missing conditions. Preserve this difference in UI/reporting. Browser weather is not automatically frozen into REDPOINT run evidence.

## Local runtime dependencies

- Browser: ES modules, WebGL 2, fetch, optional Gamepad API, and Web Audio/AudioWorklet. Supported browsers are upstream's claim until exercised on the target system.
- HTTP serving is needed; opening `index.html` directly as a file is not the supported workflow. A loopback server can use Python's standard library without a new framework dependency.
- Physics/systems/navigation tests: Node 20+; no npm packages are declared.
- `tools/validation-page.mjs` **writes the vendored validation page if run in place**. Execute against a disposable copy when generating new evidence.
- `tools/record.mjs`: hard-coded macOS Chrome executable, loopback site on port 8906, DevTools protocol, local screenshot output, and optional FFmpeg temporal averaging. Retaining this helper does not make it portable to Windows.
- `tools/cut.sh`: POSIX shell utilities, symbolic links, `bc` and FFmpeg with H.264 encoder. It overwrites its selected output and removes its internal staging directory. Do not run it automatically during installation or validation.
- Native REDPOINT keeps its existing Python, JSBSim, pymavlink, ArduPlane and optional Unreal/Cesium requirements. None of those binaries are supplied by Cayley.

## Security and service boundaries

Keep the server loopback-only and resource-root-limited. Reject traversal, disallowed symlink resolution and unexpected Host headers. Any browser-to-Python telemetry/control endpoints need bounded payload sizes, strict numeric/schema validation, no wildcard CORS, and per-session request authorization. Never offer arbitrary filesystem read/write or proxy endpoints.

Remote service content is untrusted data. The source can insert operator-supplied imagery credit HTML and some toast strings into its DOM; REDPOINT-owned metadata UI should use text rendering and validated links. Do not insert confidential engineering data or unrelated run contents into that browser context.

The audit did not test production service uptime, all licensing combinations, browser sandbox behavior, GPU performance or commercial eligibility. Preserve these boundaries in release notes.

