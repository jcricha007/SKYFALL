# Architecture and isolation contract

REDPOINT is a Python package with a native Tk desktop and a headless CLI.
It has no dependency on another OXCART application or a running web server.

| Component | Authority / responsibility |
|---|---|
| `scenario.py`, `model.py` | Schema/version checks, numerical guards, baseline resolution, isolated generation |
| `worker.py` | Own bridge event loop, validated servo frames, inherited JSBSim physics, finite state handling |
| `session.py` | Port preflight, fresh run workspace, process startup/readiness, serial keeper, cleanup, evidence |
| `campaign.py` | Sequential Stop/repeated-flight trials, frozen inputs, post-run inspection, independent lifecycle/profile status |
| `sitl_link.py` | Local runtime discovery, passive SITL heartbeat monitor, per-run Mission Planner XML profile and owned TCP transport observation |
| `wind_check.py` | Read-only free-flight velocity comparison using the resolved steady wind and recorded N/E/D ground velocity |
| `mission.py` | EKF readiness, bounded upload, accepted ACK, count read-back, normal arm, AUTO confirmation |
| `native.py`, `native_viewer.py` | Discover installed Windows stack; copy/build configuration, adapt existing overlay, activate only after build |
| `viewer_status.py` | Read-only mode/arming/mission/status context from the existing source-filtered mission observer |
| `telemetry.py`, `protocol.py` | Validated binary poses, recording, UDP forwarding, timestamp-preserving replay |
| `network.py`, `snapshot.py` | Separate optional UDP outputs; verify pinned source including older CRLF checkouts |
| `desktop.py`, `theme.py`, `scenario_ui.py` | One themed desktop: Flight, guided Mission setup, embedded Engineering and Run review |
| `flight_modes.py`, `pilot.py` | EDF show plans, bounded local pilot, mode confirmations, maneuver results and read-only ground checks |
| `_vendor/oxcart` | Immutable snapshot; the manifest records the exact original Git blob IDs |

The pinned generator is imported as a library. Its CLI's writes and flight-software
parameter imports never run. The numerical helper's root is redirected to the
current run before bridge construction. The existing bridge's physics methods are
reused, while REDPOINT owns the integration loop, packet validation and termination.
A subprocess contains its legacy module imports and `sys.path` behavior.

Each optional UDP output owns a sender socket separate from the required receiver.
A missing or restarting Unreal viewer may generate ICMP Port Unreachable; the
sender tolerates the corresponding connection-reset/refused errors without
interrupting recording. Other socket failures still propagate.

On Stop, the supervisor first writes `stop.request` in its own run directory.
The worker checks that file at most every 0.1 seconds (plus its receive timeout),
then closes its sockets and flushes files through normal cleanup. Forced
termination is a bounded fallback. Port preflight permits up to one second for
pending socket cleanup and reports the specific endpoint if it stays occupied;
it does not enable address reuse or kill an unrelated process.

Snapshot Git blobs are preserved byte-for-byte in the repository. A REDPOINT-local
`.gitattributes` prevents line-ending conversion in new snapshot checkouts. For
older Windows checkouts already converted by Git, provenance verification accepts
CRLF-to-LF normalization only when the result matches the original Git blob SHA.
Source changes beyond that conversion still fail before model generation or
worker startup; the verifier does not rewrite any snapshot files.

The desktop queues up to 5,000 pending poses and retains a 5,000-sample visible
history. Every retained pose contributes to the plots even if an entire engine
smoke completes between display refreshes. Only canvas redraws are coalesced.
Canvas resize/tab events redraw the retained pose and history without adding
samples. Each new task clears old metrics, plots and report context. Stop resolves
the current task's event at click time; completed, stopped and failed tasks keep
their terminal status even when their last telemetry batch is drawn.

| Endpoint | Purpose |
|---|---|
| UDP 127.0.0.1:9002 | SITL JSON servo/state lockstep |
| UDP 127.0.0.1:19003 | Worker poses → REDPOINT recorder |
| UDP 127.0.0.1:9003 | Worker/replay → Unreal viewer, independent of pose file writes and UI callbacks |
| UDP 127.0.0.1:9006 | Supervisor → rebuilt native HUD; versioned read-only context, not legacy demo captions |
| TCP 127.0.0.1:5760 | SITL primary serial held open by supervisor |
| TCP 127.0.0.1:5762 | Mission Planner connection |
| TCP 127.0.0.1:5763 | REDPOINT MAVLink mission control |

Unreal pose v1 is little-endian `<12fi`: time, N/E/D, roll/pitch/yaw, airspeed,
aileron/elevator/rudder/throttle, phase (HOLD 0, RAMP 1, FLIGHT 2, CRASHED 3).
All floats must be finite. Unreal maps NED metres into centimetres with Z inverted.
SITL servo frames are `<HHI16H` or `<HHI32H`, identified by magic 18458/29569.
Duplicate frame IDs replay the last state without advancing physics; discontinuous
clocks/rates fail instead of integrating an arbitrarily large time step.

Reports record observed extrema and phases; they do not assign a flight pass/fail.
The five-second scripted smoke verifies execution, not the aerodynamic coefficients.
Upstream nonlinear lift, contact behavior, battery behavior and numerical limitations
remain present until replaced using validated data.

Campaigns call this same supervisor with a separate cancellation event per trial.
A short-lived monitor relays a whole-campaign cancellation during startup or
flight; the scheduled Stop is triggered by received simulation time. The monitor
is joined before inspecting the closed run. No new solver, mission controller or
process launcher is introduced. Immutable input copies and fresh run directories
prevent an earlier EEPROM or report from becoming the next flight's initial state.
Lifecycle/evidence/identity failures prevent another trial; a declared flight-limit
failure permits repeated measurement without changing the profile. Rendering and
aircraft validity remain separate from the campaign's integration checks.

The source tree outside `redpoint/` is never an output destination. All committed
changes remain under `redpoint/`; existing applications and vendor sources are unchanged.

## Native Windows startup

The native scenario starts a copied reference viewer first and waits up to 120
seconds for its loopback pose listener (plus context listener when configured)
before starting the physics clock. The
required viewer exiting fails the session. Generic scenarios can still use an
optional viewer. Pose forwarding tolerates an absent optional renderer as before.

ArduPlane's TCP listener can appear during boot, before mission storage is ready.
The controller waits for GPS/EKF readiness before uploading. After accepted upload
and count read-back it signals the supervisor to launch the configured Mission
Planner executable (an argument array, no shell). Ordinary mission control uses
system ID 254, distinct from Mission Planner's usual GCS ID 255. Virtual pilot
modes use 255 for the generated RC settings; avoid competing Mission Planner
control inputs during these modes. Manual stack startup opens
the GCS without uploading or arming. Only owned child processes are stopped.

`native_viewer.py` adapts the runtime copy, leaving `_vendor/oxcart` immutable.
It retains the original six-file overlay's geometry, terrain and interpolated
poses but disables synthetic flight and the legacy 9004/9006 demo side channels.
The rebuilt copy uses 9006 for validated session-scoped display JSON from the
existing MAVLink observer, with explicit heartbeat and transport receipt ages.
No second MAVLink client or new flight command is introduced. Camera keys remain
local. The generated copy also corrects the original four scenery instance scales.
The native HUD reports normalized servo commands, not measured surface deflection.
Setup records input and built-viewer hashes; that manifest is provenance, not
model validation or authentication. No external framework or WSL process is
required by this path.

## Engineering studies migrated from PRISM

`redpoint.engineering` owns the transferred Internal Simulation numerical tools
and the minimum project/geometry/archive dependencies needed to run them without
an installed PRISM application. `prism_handoff` receives a versioned PRISM export
and writes a receipt bound to the manifest, bundle and configuration identity.
`engineering_ui` is embedded in the main desktop and hosts the study editors,
screening pipeline, retained-result readers and captured-job diagnostics over
an isolated working project. Switching pages does not recreate that workspace.
The `engineering` CLI is an alias into the unified app. App closure waits for
the flight worker and embedded study jobs.

PRISM's design/external-tool workspace exports the snapshot and can verify the
receipt. PR290 removes its Internal Simulation workspace, study panels and
application execution entry points. Read-only historical screening, archive
readers and design/shared calculation dependencies remain in PRISM. The transferred
plants do not run in the real-time JSBSim/ArduPlane loop or automatically replace
its aircraft model. See [PRISM_HANDOFF.md](PRISM_HANDOFF.md) for the ownership and
retirement boundary.
