# Source and dependency notices

REDPOINT is part of Project OXCART and inherits the repository's proprietary
copyright/license. OXCART-owned sources were copied into REDPOINT with the owner's
instruction in this task. `_vendor/oxcart/SNAPSHOT.json` records source commit,
paths and Git blob IDs; the copied source files are retained verbatim.

External dependencies are installed separately; this branch does not redistribute
their binaries. The following is an inventory, not a license grant:

| Component | Role | Upstream license / terms |
|---|---|---|
| JSBSim | Flight dynamics engine | LGPL 2.1; see installed distribution/upstream license |
| JSBSim Unreal reference application | Optional rendering host | MIT reference application; verify upstream notices |
| ArduPilot / ArduPlane SITL | External autopilot executable | GPL; external executable, not bundled |
| pymavlink | MAVLink protocol library | LGPL; see installed distribution |
| psutil | Observe the owned ground-station/SITL TCP socket pair | BSD-3-Clause; see installed distribution |
| NumPy | Numerical arrays in inherited bridge | BSD; see installed distribution |
| PyYAML | Baseline YAML loading | MIT; see installed distribution |
| Python / Tk | CLI and desktop runtime | Python/Tcl/Tk distribution terms |
| Cesium for Unreal 2.31.0 | Optional geographic rendering plugin, installed separately | Apache-2.0; retain the downloaded plugin notices |
| Cesium ion / Google Photorealistic 3D Tiles | Account-authorized streamed visualization | Provider service and data terms; native attribution remains enabled |
| Unreal Engine | Optional rendering runtime | Epic Unreal Engine EULA |

When packaging or redistributing the application, collect the exact installed
license files and source/distribution obligations for the chosen runtime versions.

The REDPOINT-owned `engineering/` package migrates OXCART-owned PRISM numerical
code and its contract dependencies at `0db8e38`. `engineering/MIGRATION.json`
records source and port hashes. This package is separate from the unchanged
`_vendor/oxcart` snapshot. Matplotlib supplies engineering replay/plotting and is
installed separately under its upstream Matplotlib license.

## Cayley flight simulator reference mode

The complete unchanged source of [Cayley](https://github.com/lauramionel/cayley-flight-simulator),
commit `2d52a5b76208c19d9dcd18ac1a3f954e859f6948`, is included in
`src/redpoint/_vendor/cayley`. Copyright (c) 2026 Lionel Mora, MIT.
The complete license is retained as `_vendor/cayley/LICENSE`. Its vendored
Three.js license is retained as `_vendor/cayley/vendor/LICENSE-three.txt`.
`SNAPSHOT.json` records every original file's Git blob identity and SHA-256.

These source licenses do not license external weather, terrain, imagery or map
data. The default REDPOINT host is offline. Explicit online modes retain
Cayley's on-screen provider attribution; see `docs/CAYLEY_LAB.md` and provider
terms before enabling network access. Open-Meteo's free API is non-commercial,
including restrictions on commercial-entity research. No provider subscription,
license, API key, or guarantee is supplied by REDPOINT.

The REDPOINT-owned `radio_navigation.py` adapts receiver geometry from Cayley's
`js/nav.js` at that same pin (MIT, Copyright (c) 2026 Lionel Mora). It is a
read-only Python implementation, not a change to the vendored source. Its
synthetic station examples are invented, not a licensed or certified radio
navigation database. The complete MIT permission notice remains included in
`_vendor/cayley/LICENSE` alongside this distribution.
