# Cayley reference lab in REDPOINT

REDPOINT now owns a local host for the complete, unchanged Cayley source at
`2d52a5b76208c19d9dcd18ac1a3f954e859f6948`. This is a **separate reference
physics mode**, not a replacement for native JSBSim, ArduPlane or Unreal.
The native fault, performance and weather PRs are separate integrations.
See [the feature inventory](CAYLEY_FEATURE_PARITY.md) for native/lab boundaries.

## Start and stop

Install REDPOINT normally. Choose **Cayley reference lab (offline)** on the
Flight page, or run `redpoint cayley-lab`. A browser opens an ephemeral local
address. Closing REDPOINT stops its server. Repeated desktop opens reuse the
owned server; closing the browser alone leaves it available until REDPOINT
closes. The CLI stops with Ctrl+C. Windows can use
`scripts/Start-CayleyLab.ps1`, using the REDPOINT venv when present.

`redpoint cayley-lab --verify` checks every original file's size, Git blob SHA-1
and SHA-256 against the pinned manifest without starting a browser or network
server. Package builds retain all 51 source files, including the binary hero
image, documentation, licenses, tools and vendored Three.js.

## Network is opt-in

The default desktop and CLI modes send no external data requests: the host's
Content Security Policy restricts requests to its own loopback origin. Cayley
falls back from unavailable live weather; the host then selects the Fair
preset. The upstream simulator can still fly its built-in airports and nine
aircraft, show cockpit/navigation controls and fault panels, and synthesize
audio. Remote terrain/imagery, full airport/navaid data, and live weather are
unavailable offline. Missing tiles are not validated terrain or collision data.

Explicit CLI choices:

* `redpoint cayley-lab --network scenery`: allow EOX 2016 imagery, Mapzen
  elevation tiles, OpenFreeMap map tiles and OurAirports published catalogs.
* `redpoint cayley-lab --network live-weather`: also permit Open-Meteo's free
  forecast endpoint. **Only use this when your use meets its non-commercial
  terms. Commercial-entity research is not generally covered.**

These choices share the browser IP and selected location/tile requests with
the named providers. No API keys, account setup or subscriptions are supplied.
The pinned source's attribution footer remains visible. Source MIT licensing
does not license the providers' data. See [provider notes](CAYLEY_PROVIDER_NOTES.md).
Custom localStorage imagery providers are intentionally blocked by REDPOINT's
allowlist. Network configuration changes require restarting the local host.

## Scope and evidence

The unchanged source includes the lifting-line/blade-element 6DOF solver,
nine aircraft, piston/glider systems, cockpit instruments, navigation/autopilot,
terrain/scenery, procedural clouds/rain/sky, interactive failures, audio and
the source's headless tests. Full feature availability still depends on browser
WebGL/audio/input support and network services in online modes. Upstream
`validation.html` is a preserved historical source artifact, not a fresh result.

Passing source hashes or launching a server does not validate an aircraft.
The source's validation runner prints handbook misses without necessarily
returning a failing process status. REDPOINT's headless scorecard runner records
those misses explicitly. Cayley does not drive the native EDF model, native
telemetry, SITL, or hardware. Live weather/random effects are not deterministic
native campaign inputs. No flight-planning, navigation or training certification
is claimed.

## Acceptance checklist

Automated tests cover source hashes and packaging, exact asset bytes, localhost
binding, guessed URL rejection, DNS-rebinding Host rejection, path traversal,
directory listing/writes, restrictive offline/scenery policies and repeated
open/close. Native browser/Windows acceptance remains required:

1. Launch from the installed wheel on Windows; repeat opening and close/reopen.
2. Start each aircraft at a built-in airport; select presets, fly, reset and
   change aircraft repeatedly. Verify menus, keys, cockpit, faults and audio.
3. Inspect browser network requests in offline mode: no successful external
   data loads. Check missing-tile/fair-preset notices and unavailable catalogs.
4. If licensed/permitted, test explicit scenery and live-weather modes with
   provider failures, interrupted requests and retained attribution.
5. Close REDPOINT and confirm the loopback server is gone. Do not mistake a
   still-rendered browser canvas for a live REDPOINT session.
