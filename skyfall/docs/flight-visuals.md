# Workspace visuals and replay

Rebuild the native viewer for workspace_parts 1 and workspace_finish 1. Older viewers still display a rigid airframe. The original DF-01 handoff automatically selects a preset only when the binary mesh digest matches. Rotor angle is integrated from the two RPM channels, independent of the attitude packet.

For other assemblies use Add inputs with a JSON file like this. Replace the digest, pivot and triangle offsets with the values from the actual CAD export. Indices are zero-based, end-exclusive and non-overlapping. Up to sixteen contiguous groups are supported. Coordinates use structural millimeters (aft, right, up). Axis is a unit vector. RGB uses linear values from 0 to 1. Travel is signed degrees per unit input, or a multiplier of 1 for shaft angles.

```json
{
  "schema": "skyfall-visual-parts/1",
  "stl_sha256": "<digest of the binary STL>",
  "parts": [
    {"first": 0, "end": 42, "channel": "elevator", "axis": [0,1,0],
     "pivot_mm": [1200,0,0], "travel_deg": 22, "rgb": [0.3,0.4,0.6]}
  ]
}
```

Available channels are static, main, tail, aileron, elevator, rudder and gear. The control channels require corresponding live pose data. G moves the visual gear only. F toggles free camera, WASD and Q/E translate, arrow keys rotate. These do not affect dynamics.

Choose Flight tools → Replay last flight with the original case selected. Replay checks both case files, geometry and recorded channel hashes. It starts no autopilot. Rebuild and record again for sessions that predate these hashes.

## Weather and scenery

Use Advanced tools → Mission setup to set environment, site and weather. Choose Flight tools → Apply Mission setup weather and site to transfer those settings to the selected fixed-wing CAD, then review inputs and rebuild. A geographic mission also produces scene.json with its origin, vertical datum, weather, ground treatment and waypoints. Terrain imagery alone does not provide ground contact.

Geographic deployment preflights the locally configured Cesium viewer, version and session token. It releases the local viewer and docks a dedicated geographic viewer for that mission. Use Restart viewer afterwards to return to the local workspace. Use Advanced tools for geographic replay. Geographic mode does not currently animate the workspace parts. Local trim and rotary releases do not use geographic weather.
