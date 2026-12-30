# Vulcan Rev 001 in Unreal

For the new desktop **Vulcan** preset with the Rev 001 design parameters, see
[Flight workspace](FLIGHT_WORKSPACE.md). The legacy command on this page
performs a **visual aircraft substitution**. The native
HUD labels Vulcan visual-only. Mass, inertia, aero, propulsion, autopilot,
mission and collision physics remain unchanged. An EDF flight with this mesh
is not a Vulcan performance test.

Rebuild the native viewer from this checkout with Configure-NativeFlight.ps1
(or -ReuseConfigured). Use the existing WHISPER Python environment with Gmsh,
and put this checkout's skyfall/src on PYTHONPATH. From the repository root:

```powershell
$env:PYTHONPATH = "$PWD\skyfall\src"
& '<WHISPER environment>\Scripts\python.exe' -m skyfall.vulcan `
  --step 'aero\Dumb_Bodies_CFD\Vulcan\Rev_001\aircraft_cfd.step' `
  --scenario '<rebuilt native scenario.json>' `
  --output 'skyfall\.runtime\vulcan-import-001'
```

Open the resulting scenario in SKYFALL. The output must be a new directory;
source CAD and the active scenario are never overwritten. The manifest retains
source/output SHA-256, triangle count, bounds, Gmsh version and pivot assumptions.
An LFS pointer or different STEP fails the pinned source-hash check before meshing.
No automatic download or dependency installation occurs.

## Geometry and registration

The canonical CFD exterior STEP is pinned to SHA-256
1219d169b0fa1e384f1a231692b60c99073a0d55bf17ae4d5cba7ee5c0c347cf.
Gmsh/OpenCASCADE reads metres and exports linear surface triangles in mm, keeping
X aft/Y right/Z up. Existing Unreal conversion mirrors X, converts mm to cm,
and renders at scale 1. Bounds are checked to reject unit errors.

The source Rev_001 aircraft_export_project.json declares an estimated CG of
(0.9, 0, 0) m from nose centreline. The Vulcan visual flag uses this pivot only
for rendering, overriding dynamic CG renderer arguments without changing the
flight model's CG. It is not measured registration. No new interior is invented.

Existing UDP NED pose conversion, interpolation, roll/pitch/yaw, cameras,
waiting/stale behavior and motion remain in use. No independent flight animation,
synthetic telemetry or collision actor is added. The pinned vendor files stay
unchanged; all overlay changes apply to a separate prepared viewer.

## Validation

Unit/axis/unchanged-dynamics tests and CAD surface tessellation do not certify
watertightness, aerodynamic fidelity, measured CG or flight performance. Actual
Unreal compilation, visible nose-forward/bank/yaw and live/replay acceptance are
separate gates. Keep generated meshes, builds, logs and images in ignored runtime
folders. Importing requires a rebuilt viewer with vulcan_visual_version 1.
