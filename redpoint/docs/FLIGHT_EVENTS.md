# Native flight event diagnostics — R2A

Native sessions now write `flight-events.jsonl` alongside the existing pose,
truth and text logs. This records observations needed to investigate route
misses and process exits. It does not change the aircraft, mission, assessment
limits, Unreal overlay or immutable OXCART snapshot.

## Read a new stopped run

```powershell
& .\scripts\Inspect-FlightEvents.ps1 -Run '.runs\YOUR-NEW-RUN'
```

The wrapper uses the checkout's Python source. Installed CLI equivalent:

```text
python -m redpoint flight-events RUN
```

Exit 0 means the event journal and its finalized manifest agree. A failed flight
can have consistent diagnostics. Exit 2 means missing, malformed, active,
incomplete or inconsistent evidence; other invocation errors return 1. This
command is read-only and does not launch any runtime. The existing `assess`
command remains the spatial/profile check.

## What is captured

| Observation | Meaning |
| --- | --- |
| Session start/finish and messages | Final state, error and cleanup results |
| Mission plan | Uploaded integer-coordinate items, command IDs and sequence numbers; sequence 0 is home, 1 is takeoff, then route items (an optional land-start marker can shift later indices) |
| Upload confirmation | Existing all-requests, accepted ACK and count verification; not a complete download/byte comparison |
| HEARTBEAT changes | Received arm flag, custom mode and status from the selected autopilot |
| MISSION_CURRENT changes | Autopilot's current target item, with optional fields if supported by the pinned dialect |
| MISSION_ITEM_REACHED | Autopilot-reported progression, kept separate from REDPOINT's spatial gates |
| COMMAND_ACK / mission transfer / STATUSTEXT | Result codes, requested item indices and status text, including available text chunk identifiers |
| Process start/exit | Owned PID, arguments, log path, observed exit code and observation context |
| Stop requests | Stop-file, terminate or kill attempts, in order; an exit after a request is not proof that the request caused it |

The mission reader drains messages through one connection. Waiting for an ACK
or heartbeat no longer discards intervening mission-item messages. Identical
HEARTBEAT and MISSION_CURRENT payloads are coalesced, but their arrival still
refreshes heartbeat liveness. This is a selected event stream, not a complete
MAVLink packet capture. Absent events must not be invented from text messages.

Only the autopilot selected by a component-1 vehicle heartbeat is used. Routed
GCS heartbeats and other system/component messages cannot satisfy readiness,
arming or disarming waits. After selection, 15 host seconds without its heartbeat
fails the mission reader. Stop interrupts receive waits in at most the current
0.5-second polling interval; connection retries also check Stop.

## Clock and frame contract

Each row has schema version 1, a contiguous sequence number, UTC observation
time, and monotonic **host elapsed wall seconds**. If a valid pose has arrived,
the row also includes that pose's simulation timestamp, north/east/altitude in
metres, phase, and its **age in host wall seconds**. Before the first pose the
context is null; stale context keeps its age rather than becoming "current".

This is host receipt alignment, not time synchronization. MAVLink transport and
processing latency are not measured. The pose timestamp is not the MAVLink
message generation timestamp. Geometry uses the existing home-relative N/E and
`-down` altitude convention. The 52-byte Unreal pose protocol is unchanged.

The journal is serialized across supervisor and mission threads and flushed per
event. `run.json.flight_events` stores the final byte hash, count and completion
flag. The inspector checks those, row order/clocks, terminal state and process
inventory/exit codes/stop requests. An incomplete cleanup cannot report a
complete event journal. Hash consistency is not authenticity or model validation.

Cleanup closes REDPOINT's TCP keeper client before stopping SITL and joins its
reader thread. This avoids leaving the owned server port in `TIME_WAIT` during
the tested Linux restart. Port probes remain exclusive: no socket address reuse,
global process termination or host network setting changes are introduced.

## Interpreting the known waypoint miss

Assessment version 2 keeps exactly the same pass/fail limits and adds the time,
altitude and phase of each closest sample. It also reports the nearest horizontal
sample that satisfies the altitude tolerance and FLIGHT-phase requirement while
that gate is active. A late low-altitude pass near a missed waypoint is therefore
distinguishable from the intended approach. Later gates remain blocked after a
miss; neither measurement is an independent check of those blocked gates.

These extra spatial diagnostics work on old pose recordings. Structured mission
events require a **new flight**; the earlier Windows run cannot acquire missing
timestamps or exit codes retrospectively. A new native run's mission events can
be compared with these pose times, retaining the receipt-age limitation above.

The local Linux ArduPlane 4.7.2 / JSBSim 1.3.3 trial reproduced the known miss:
the item-3 reached event arrived with pose time 59.234 s, N/E 149.305/361.188 m,
altitude 1.654 m and receipt age about 0.016 host seconds. The target was
150/250/35 m. Its later closest horizontal sample was 37.605 m away at 64.134 s,
altitude 8.774 m; the closest altitude-eligible sample was 122.846 m away.
The autopilot advanced despite missing the example spatial/altitude gate. This
is evidence for the next controller/model investigation, not a root-cause or
aircraft-validity claim. The 10/11 profile result remains unchanged.

## Windows acceptance for this increment

1. Run the local suite: `.\.venv\Scripts\python.exe -m pytest -q -rs -s`.
2. Reassess the saved Windows flight with `Assess-Flight.ps1`; retain the existing
   example limits and inspect the new closest-sample diagnostics.
3. Start the already configured stack with `Start-NativeFlight.ps1`. No Unreal
   rebuild or reconfiguration is required. Complete a native mission and inspect
   its new run with `Inspect-FlightEvents.ps1`.
4. In a separate run, Stop during startup/flight and then start another run. Check
   `stopped`, recorded stop requests and reaped process codes. In a deliberate
   viewer-close trial, retain `failed` and its exit evidence; do not call that a
   successful flight. Keep Mission Planner disconnected until upload completes.

Exit code alone cannot distinguish intentional window closure from every crash.
Keep `viewer.log` and the copied Unreal project's `Saved/Logs` for that analysis.
Automated repeated campaigns and replay/viewer registration remain R2B work.

Protocol references: [MAVLink mission progress](https://mavlink.io/en/services/mission.html#monitor-mission-progress),
[MISSION_CURRENT](https://mavlink.io/en/messages/common.html#MISSION_CURRENT),
[MISSION_ITEM_REACHED](https://mavlink.io/en/messages/common.html#MISSION_ITEM_REACHED).
