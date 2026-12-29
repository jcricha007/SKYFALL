# Connect a local ArduPlane simulation

In Flight, select **Connect SITL**. SKYFALL starts JSBSim and a fresh ArduPlane
SITL instance on this computer. It waits for a fixed-wing ArduPilot heartbeat
from the controller endpoint and a decoded pose from the bridge. The flight
director then reports **Local SITL connected**. This action issues no upload,
arm, RC override or mode-change command. Stop ends the session and releases its
processes and ports.

The configured Mission Planner launches with a run-specific XML profile.
Its single AutoConnect entry targets TCP `127.0.0.1:5762`. The Flight page
reports **TCP connected** when the operating system shows a matching established
socket pair owned by the Mission Planner and ArduPlane launch trees. A launcher
may start a child that holds the socket, as Windows Python virtual environments
do in the loopback test. The transport event records both launcher PIDs and
actual socket-owner PIDs.
Mission Planner's own telemetry display confirms MAVLink reception in its UI.
If socket inspection is unavailable, SKYFALL reports that explicitly and
continues the simulation. If automatic connection stays unconfirmed, use TCP,
host `127.0.0.1`, port `5762` in the launched Mission Planner window. An already
connected GCS occupying SKYFALL's ports must be disconnected before starting.

**Start flight** runs the selected mission with its usual upload and arming
sequence. It opens Mission Planner after upload acknowledgement and count
readback. Stop a connection-only session before choosing Start flight.
**Ground-station checks** uses port 5762 for its own connect/reconnect trial.

## How paths and settings are selected

For a hands-off connection check with a local JSON result, see
[Windows validation](WINDOWS_VALIDATION.md#record-a-bounded-disarmed-connection-check).
In the VALINOR workbench, the ArduPlane field is a session setting. Browse
or Locate selects a local runtime without editing the shared project.
With a configured runtime root, Locate checks that profile, explicit
absolute simulator paths and installed Mission Planner folders. It skips
the current project exchange directory and relative search paths.

- An explicit scenario's ArduPlane path takes priority. Otherwise SKYFALL uses
  `SKYFALL_SITL`, the active native setup or `.runtime/native-windows/sitl/ArduPlane.exe`
  in that order. With `SKYFALL_RUNTIME_ROOT` set, SKYFALL uses that local directory
  for runtime lookup and skips the legacy sibling installation. Select a different local
  binary with **Mission setup → Browse…**, or use **Locate ArduPlane** to find
  the newest compatible installed build automatically.
- With no explicit ground-station selection, SKYFALL uses the saved native
  command when reading that installation, or a standard Windows Mission Planner
  install if present. An explicit empty command disables the GCS.
- A bare `MissionPlanner.exe` is launched with `-config` and an absolute path
  to `mission-planner-sitl.xml` in the run directory. It uses Mission Planner's
  built-in outbound TCP autoconnect support. The normal Mission Planner profile
  remains available when launched independently. Launchers with custom arguments
  keep their exact argument list and connection policy.
- Connect SITL uses a flight scenario copy and runs without the Unreal viewer.
  Aircraft, wind and JSBSim inputs come from the current scenario. Normal mission
  starts retain its viewer settings. Hardware/serial discovery and HITL setup
  are outside this increment.

### Automatic ArduPlane location

**Locate ArduPlane** searches in the background, fills the executable field,
and marks the flight configuration as edited. It checks the current path,
`PATH`, `ARDUPILOT_HOME`, `ARDUPILOT_ROOT`, `SITL_EXECUTABLE`, known OXCART /
SKYFALL runtime folders, common ArduPilot checkout locations, and Mission
Planner's SITL directory. Use **Browse…** for a custom location. The search
does not download, update, build, or start ArduPilot.

Candidates must contain an ArduPlane identity and a compatible native binary
header. Windows excludes Linux/WSL binaries and Cygwin builds missing their
adjacent `cygwin1.dll` or known support libraries referenced by the executable
or by its other adjacent Cygwin DLLs. See [Windows validation](WINDOWS_VALIDATION.md)
for verified package staging and the disarmed connection and viewer checks.
Linux checks the host architecture and execute permission.
This locator currently supports Windows and Linux; other platforms retain Browse.
These file checks do not replace an actual SITL launch/heartbeat check.

Selection uses the highest embedded ArduPlane version, then newest executable
modification time for equal versions. For the same version, release ranks above
RC, beta and development builds. If every candidate lacks a readable version,
the newest file is selected and labeled as version unavailable. A newer source
checkout without a newer compiled executable does not outrank a newer binary.

Search is limited to known locations, directory depth, entry count, elapsed time
and binary inspection size; it does not recursively search every drive. If a
budget is reached, the label explicitly says the selection is newest among
builds found. No match or a failed search preserves the existing path. Loading a
different scenario, editing the path, or starting an operation while searching
also prevents a stale result from replacing the selection. Closing the editor
cancels the background scan. Existing manually configured launch paths remain
unchanged until Locate or Browse is used.

The interface reuses the existing loopback ports. JSBSim exchanges servo/state
data on UDP 9002, SKYFALL records poses on UDP 19003, the SITL serial keeper
uses TCP 5760, the controller/observation client uses TCP 5763 and Mission
Planner uses TCP 5762. The passive observation client does not send MAVLink
commands. The controller remains the existing mission implementation during
automatic flights.

## Windows check

Close earlier simulation sessions, install the updated package with its test
dependencies, then run from `skyfall`:

```powershell
& .\scripts\Test-UnifiedWorkbench.ps1 -Sitl -Open
```

Click **Connect SITL**. Confirm the director's connection message, a fresh
ArduPlane heartbeat and a disarmed vehicle. In Mission Planner check that
telemetry appears without entering a host or port. Select **Stop session** and
repeat once. Inspect a stopped run in Run review to see the observed system/
component ID, heartbeat count, pose receipt and last sampled Mission Planner TCP
state. The event journal records transport transitions with host receipt times.

For the console workflow use `Start-NativeFlight.ps1 -Connect` or
`python -m skyfall connect --scenario scenario.json`. Ctrl+C stops a
connection-only console session. A new native viewer build is unnecessary.

## Check wind in a recorded flight

Run `python -m skyfall wind-check RUN` on a stopped JSBSim run. For each FLIGHT
truth row the check compares true airspeed to `norm(ground_velocity_NED - wind_NED)`
using the resolved steady wind. It reports maximum and RMS residuals in m/s, sample
count and the SHA-256 of the model and truth CSV. The fixed 0.01 m/s tolerance
detects velocity/unit inconsistencies within a recording. It does not score
waypoint passage or aircraft accuracy. Exit codes are 0 for matched, 1 for
mismatch and 2 for inconclusive (including a connection-only run with no FLIGHT
samples). The check only reads the run.

## Upstream behavior checked

Mission Planner reads `-config`, loads its settings and starts AutoConnect. The
TCP entry sets the host and port, looks for a MAVLink heartbeat and passes the
connection to its normal UI. The port/baud CLI path alone does not supply this
TCP configuration. Sources at revision
[2fe1861](https://github.com/ArduPilot/MissionPlanner/tree/2fe186144802d2bb65ffa3226a5c4af12b11b07a):
[application startup](https://github.com/ArduPilot/MissionPlanner/blob/2fe186144802d2bb65ffa3226a5c4af12b11b07a/MainV2.cs),
[AutoConnect](https://github.com/ArduPilot/MissionPlanner/blob/2fe186144802d2bb65ffa3226a5c4af12b11b07a/ExtLibs/Utilities/AutoConnect.cs),
[settings XML](https://github.com/ArduPilot/MissionPlanner/blob/2fe186144802d2bb65ffa3226a5c4af12b11b07a/ExtLibs/Utilities/Settings.cs)
and [TCP client](https://github.com/ArduPilot/MissionPlanner/blob/2fe186144802d2bb65ffa3226a5c4af12b11b07a/ExtLibs/Comms/CommsTCPSerial.cs).
The connection diagnostic uses [psutil](https://psutil.io/) to inspect the two
owned processes. Actual behavior with the installed Windows Mission Planner
version remains a workstation acceptance check.
