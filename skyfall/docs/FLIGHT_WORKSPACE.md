# Flight workspace

Start **Start-Skyfall.cmd** in a configured Windows checkout, or run
`.\scripts\Start-Skyfall.ps1 -UseInstalled` from the `skyfall` directory.
The two aircraft presets use local files. An empty installation can still
open other models with **Load CAD**.

## Fly the two presets

1. Choose **Fixed wing** for Vulcan Rev 001 or **Rotary wing** for DF-01.
   The desktop opens Vulcan on startup when its files are present. Switching
   aircraft clears the previous selection and case. **Vulcan** and **DF-01**
   reopen the local presets. A linked HELIX design takes priority on a blank
   hosted workspace when its display mesh arrives.
2. Check **SKYFALL parameters**. Select a row to see its full value and source.
   **Add inputs** attaches data to this aircraft. Required missing items block
   the build. Fixed-wing rows marked **Fallback** need a replacement or explicit
   acceptance of the displayed EDF estimates. A **Reference** row records
   evidence only. An **Advisory** describes an optional or unmodeled item.
   Installed programs can still fail to start. Only MAVLink heartbeats indicate
   a live autopilot.
3. Choose a profile and duration. For a short check use 10 seconds of
   **JSBSim trim flight** or **Climb and hold**. Leave the helicopter observer
   off for a physics-only run. The lower pane displays simulated instruments.
4. Choose **Build case**. This captures the model, input hashes, settings,
   display mesh, CG and parameter sources in a new case directory. Fixed wing
   also generates a JSBSim model. Trim must converge before deployment.
5. Choose **Deploy in Unreal** after the viewer confirms the aircraft.
   **Stop** ends the flight and leaves Unreal open. Drag the two dividers
   to resize the viewer, controls or ground station. Click the viewer to use
   C or 1–4 for cameras and H for the pose overlay. Double-click the message
   below the deployment buttons to open the case or recording folder.

A different aircraft, linked HELIX revision, duration, profile or estimate
choice invalidates the build. Changing a file externally does not edit an
already captured local snapshot. Reload the file to select the new revision.
The workbench rechecks the frozen case, display bytes and CG on deployment.
An interrupted viewer stops the flight. Use **Restart Unreal** to reconnect.

## Install the HARDHOME frame

Use **Fixed wing** and **Flight tools > Load HARDHOME launcher** after
rebuilding the native viewer. Select the complete FW05 Rev A ZIP or its
deployed `FW05_A.step`. The local CAD extra converts the ground assembly
once per viewer installation. SKYFALL checks the STEP revision before reading
its assembly structure. It ignores the airborne shoe group, the reference
aircraft, the packing and tow layouts, and all scripts.

The preview uses the supplied dry-fit pose only for the matching Vulcan
Rev 001 exterior and center of gravity. Other fixed wings appear above
the track for inspection. Rotary cases and empty scenes hide the frame.
If the local asset is missing, the viewer leaves the site clear. Switch
back to **Fixed wing** and import the file again after rebuilding the viewer.

FW05 is a visual reference for a 5 kg prototype. The Vulcan screening
case uses 25 kg. This preview provides no structural, clearance or
performance qualification. Incoming poses, flight controls, simulation
launch parameters and saved recordings keep their original meaning.
JSBSim trim starts airborne. The optional geographic scene has separate
placement and does not render this local frame.

## What the two models represent

| Model | Data used | Scope of the simulation |
| --- | --- | --- |
| Vulcan Rev 001 | Original CFD exterior, project mass, estimated CG and inertia, exposed area, span, mean chord, installed static thrust and launch speed | 250 Hz JSBSim. Still-air trim starts at 50 m/s and 100 m above home. Dynamic engine behavior, aerodynamic tables, controls and contacts use provisional EDF assumptions. The aerodynamic datum and neutral point keep the EDF offsets from CG as fractions of mean chord. |
| DF-01 | DRAGONFLY assembly and complete mass ledger, body inertia, KATANA shaft locations and rotor identities, VORTEX main and tail maps | 200 Hz rigid body with gravity and shaft reactions. Ideal attitude and lateral support in assisted profiles. Rigid display blades, fixed-density hover data, no wake coupling, motor dynamics, drivetrain limits or ground-effect model. |

Both are estimated screening models. The samples cannot establish flight
performance, hardware compatibility, safe operating limits or control stability.
The Vulcan preset uses the project's launch speed as a convenient initial
condition. Other fixed-wing CAD starts trim at 25 m/s. The legacy
[visual-only Vulcan import](VULCAN_UNREAL.md) remains available separately.

**Assisted hover** starts 5 m above the origin. **Climb and hold** commands an
additional 3 m. Both use the highest collective line of the supplied map,
vary main rotor speed within its data and log the support forces and moments.
**Free release** uses fixed map points without those supports. It ends at
ground contact, 30 degrees roll or pitch, or a 6 rad/s angular-rate magnitude.
The helicopter model expects one upright main rotor and a right-facing
tail rotor. It does not cover multirotors or tiltrotors.

## Import and review

- Geometry uses nose or assembly coordinates in mm, X aft, Y right and Z up.
  Binary STL accepts up to one million facets. STEP uses OpenCascade through
  the `cad` extra. Provide an assembly with the correct axes and origin.
- Fixed wing accepts HELIX flight exports, native `.helix` and `.prism`,
  linked SKYFALL aircraft projects and STEP/STL. **Linked** loads the current
  HELIX handoff. **Advanced tools** retains the original engineering pages,
  mission setup, geographic flights, run review and legacy workflows.
  **Use current setup** copies the current fixed-wing scenario into the editor.
- For `airframe.stl` or `airframe.step`, SKYFALL reads an adjacent
  `airframe.inputs.json` or `airframe.rotary.json` according to the selection.
  Use **Add inputs** for a native aircraft definition, a reviewed engineering
  bundle or a WHISPER/ANVIL producer mapping. Mappings must agree with an
  active design's configuration and artifact hashes. Choosing structural mass
  over HELIX replaces the whole mass, CG and inertia group after confirmation.
  An ANVIL participation CSV and a WHISPER single-point static report are
  retained as evidence. They cannot supply a rigid-body tensor or a complete
  coefficient table.
- Rotary wing accepts the DF-01 handoff ZIP, its extracted `model/df01.json`,
  adjacent `DF-01.stl`, and the matching source `.dfly`. Only data members of
  the archive are read. A standalone DRAGONFLY project exports a temporary
  STEP and mass ledger through a trusted local installation. Partial mass
  totals remain missing.
- An independent `skyfall-rotary/1` JSON sidecar needs `schema`,
  `stl_sha256` of the exact binary display mesh, `mass_kg`, `cg_mm`,
  `inertia_frd_kg_m2` about the CG, `map_density_kg_m3`, and `rotors`.
  Both `main` and `tail` require `shaft_mm`, `axis_structural` and `cells`.
  Use axes `[0,0,1]` and `[0,1,0]` respectively. Each cell supplies `rpm`,
  `collective_deg`, `thrust_N` and `torque_Nm` on a complete rectangular grid
  of at least two speeds and two pitches. Partial documents show remaining
  gaps. Duplicate, nonphysical, out-of-range and incompatible inputs fail.
  See `tests/test_flight_workspace.py` for a small synthetic example.

## Windows setup

Run `.\scripts\Start-Skyfall.ps1 -Check` to install this checkout's dependencies
and check prerequisites. Follow [Native Windows](NATIVE_WINDOWS.md) for the
local Unreal and SITL profile. Rebuild an existing local viewer with
`.\scripts\Configure-NativeFlight.ps1 -ReuseConfigured`. The persistent viewport
requires a viewer built with `workspace_version` 1. Each desktop owns its own
loopback pose port. The classic viewer and replay switches remain available.

Keep aircraft and executables outside version control. For these two presets
place the following in `.runtime/samples`.

- `DF-01-SKYFALL.zip` with the matching DRAGONFLY project, model, mass ledger,
  datums, drive selections and VORTEX tables.
- `Vulcan-Rev-001.step` from the original `Rev_001/aircraft_cfd.step`,
  `aircraft_export_project.json`, `aircraft_geometry.json` and
  `Vulcan-Rev-001.stl`. The preset verifies the pinned Rev 001 source and the
  Gmsh 4.15.2 STL produced by `skyfall.vulcan.tessellate`. Updated revisions
  should be opened independently with **Load CAD**.

Native project conversion can use `SKYFALL_CAD_PYTHON` for a trusted local
Python with DRAGONFLY and CAD dependencies and `SKYFALL_HELIX_ROOT` for the
HELIX checkout. These can also be specified in `.runtime/cad.json` as
`cad_python` and `helix_root` using absolute local paths. Environment variables
take precedence. Shared aircraft documents cannot select executables.

**ArduPlane mission** runs the fixed-wing mission controller. **SITL connection**
checks the local ArduPlane and JSBSim link. **ArduHeli observer** feeds simulated
state to local helicopter SITL and checks helicopter heartbeats. It never arms,
uploads a mission or applies servo outputs to DF-01. Set `SKYFALL_ARDUHELI`
to the local executable or place it with its matching runtime DLLs at
`.runtime/native-windows/heli/ArduHeli.exe`. With a verified session, **Mission
Planner** requests TCP 127.0.0.1 port 5762 and docks the owned window under
Unreal. Use the pane button to switch back to instruments. A failed link is
reported separately from aircraft motion.

## Verification and recordings

From the configured `skyfall` directory, run these checks one at a time.

```powershell
.\.venv\Scripts\python.exe -I -B .\scripts\check_flight_workspace.py
.\.venv\Scripts\python.exe -I -B .\scripts\check_flight_workspace.py --run
.\.venv\Scripts\python.exe -I -B .\scripts\check_flight_workspace.py --run --sitl
```

The first command checks sample availability. The second opens the actual
desktop, accepts provisional Vulcan data for this test, flies both profiles,
checks the common Unreal process, recorded poses and rendered times, and
closes the viewer. The third adds two passive SITL checks. Mission Planner
stays disabled during these checks. A Cygwin startup denial such as
`0xC0000022` happens before a heartbeat and is a failed SITL check.

The default output directory is `%USERPROFILE%\SKYFALL\runs` unless
`SKYFALL_RUNS` is set. Each flight has a separate folder with
`flight-case.json`, `workspace.json`, `poses.jsonl`, `run.json` and
`report.json` after a successful run. Rotary runs include
`rotor-loads.jsonl`. The viewport directory contains the native log and
frame timing over the entire desktop session.
