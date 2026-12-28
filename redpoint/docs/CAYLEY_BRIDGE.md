# Reference scenario and telemetry bridge v1

This is a REDPOINT-owned, source-pinned adapter, not a replacement native FDM or a
JSBSim aircraft conversion. Vendor files remain unchanged. No writable HTTP endpoint,
filesystem proxy, native control channel, or new remote provider is introduced.

In an offline or scenery-only lab, import a small scenario JSON while the simulator is in its menu:

```json
{"schema_version":1,"aircraft":"c172s","airport":"LSGS","start":"final","weather":"fair"}
```

The adapter accepts the nine bundled aircraft, 16 built-in airport IDs, starts
`runway`, `final`, `air`, and presets `clear`, `fair`, `overcast`, `storm` only.
It rejects unknown fields and live/custom destinations. Click simulator Start yourself.
An ASK21 runway start remains upstream's airborne launch. This does not translate
native missions, engineering airframes, frozen forecasts, or native fault schedules.
The upstream weather remains random and network scenery follows the launch policy.
Preset import is disabled in live-weather sessions: an older upstream weather
request could otherwise overwrite the new preset after its completion. Relaunch
offline or scenery-only to use this adapter. Reference recording remains available
in live-weather mode and saves actual weather metadata; it is not frozen weather.

During flight choose **Record reference flight**, then **Stop and download**. Samples
are polled at 10 Hz wall time using physics timestamps; pauses do not duplicate rows.
A reset, aircraft/origin change or return to menu ends the epoch and downloads its
completed samples. The cap is 36,000 samples. Closing the page discards unsaved data;
save first. The download stays in the browser's configured download destination.

Use **Import Cayley reference…** in the desktop to choose the downloaded JSON and
name a new review folder. Cancel either dialog without creating output. The receipt
reports sample count and duration; no native viewer starts.

Alternatively, review or import explicitly:

```console
python -m redpoint.cayley_bridge cayley-reference.json
python -m redpoint.cayley_bridge cayley-reference.json --output reference-review
python -m redpoint.cayley_bridge cayley-reference.json --output another-review --replay --speed 2
```

Timed replay prints converted pose rows only, without launching native processes or
sending UDP. Ctrl+C stops it. The output directory must not exist. `reference.json`
retains source data, `reference-import.json` retains identity/hash/limits, and
`poses.jsonl` provides validated pose interchange. This is deliberately **not** a
native run: no `run.json`, model hash or engineering qualification is invented, so
native world replay and performance evidence gates remain intact. Native geographic
Unreal replay is still unimplemented.

Schema v1 fixes meters, seconds, radians, true heading, north/east origin at the
recorded airport, and altitude MSL. Import converts `down = elevation_m - altitude_msl`.
Both IAS and TAS are retained; pose airspeed is TAS. Native surface positions and
native phase are unavailable, so pose controls are neutral and phase is a declared
reference placeholder. Do not interpret them as physical actuator evidence. A sample
clock must strictly increase, every value must be finite/bounded, and one file is one
origin/aircraft/reset epoch. Source-pin labels identify the contract, not proof that
an arbitrary externally supplied recording was produced by authentic software.

Unit/Node tests cover frames, units, strict schema, clocks and bounds. Real browser
scenario/import/download lifecycle and Windows/WebGL acceptance remain pending.

Top-level metadata is intentionally extensible (for example `weather_mode`,
`weather_snapshot`, `stop_reason`). Unknown metadata is retained as inert JSON,
never interpreted as commands, paths, authority, or pose fields. Required identity
and origin fields and the exact numeric sample fields remain validated.
