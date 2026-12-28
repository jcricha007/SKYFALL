# Unreal viewer reuse

The primary workflow is the existing Windows OXCART overlay inside a copied
JSBSim reference project. Follow [native Windows setup](NATIVE_WINDOWS.md).
`Configure-NativeFlight.ps1` detects the project's engine rather than assuming
UE 5.8, copies the prepared reference project/plugin, applies the pinned overlay
and REDPOINT adapter, builds the copy, then activates the scenario.

The original six C++ files under `_vendor/oxcart` remain unchanged. The adapter
in `native_viewer.py` preserves the original mesh, terrain, lighting context,
interpolation and cameras. In the generated copy it disables synthetic demo
flight, keyboard control output and legacy demo captions, binds poses on loopback,
and uses `resources/native-hud.cpp` to display received telemetry and stale state.
The rebuilt native viewer also accepts structured read-only ArduPlane context
on loopback UDP 9006, using the supervisor's existing MAVLink observer. See
[video comparison and Windows acceptance](VIEWER_PARITY.md). Refresh an existing
installation with `Configure-NativeFlight.ps1 -ReuseConfigured`; this builds a
new copy and retains the active scenario's flight settings.
It does not introduce another rendering or dynamics framework.

Unreal, the reference app's level/assets, built JSBSim plugin/DLL, Visual Studio
and aircraft STL remain external installed dependencies. Their presence is not
established by a Python test. Setup input/build hashes are recorded locally.
Other airframes need explicit mesh/CG registration; visual terrain does not
feed collision or ground height back into JSBSim.

`Prepare-Unreal.ps1` remains the older manual overlay-copy helper. Prefer the
native configuration command for a complete scenario and the REDPOINT viewer
adaptations. Do not use the original `software/Simulation` launchers for an owned
REDPOINT session; they write into their own workspace and stop processes by name.

## Standalone dummy viewer

For the optional built-in-aircraft integration fixture, use the REDPOINT-owned
`unreal/RedpointDummy` project and [dummy-flight instructions](DUMMY_FLIGHT.md).
It uses engine meshes and the same pose wire format without the external JSBSim
reference application. The legacy isolated overlay described above remains intact.

## OXCART scenery in the dummy viewer

`RedpointScenery.cpp` adapts the procedural terrain functions from
`software/Simulation/unreal/Source/OxcartPlane.cpp` at
`bae8999b35c010fd6026c8a344dc479939f25086`, already preserved in the immutable
snapshot. The original source and snapshot are unchanged. This restores the
existing demo's hills, lake basin, patchwork farmland, roads, forests and town
inside the standalone project. Engine primitive instance scaling is corrected
so metre dimensions produce metre-sized trees and buildings. The strip is
aligned north with the dummy mission; daylight uses SkyAtmosphere, a movable
sun and sky capture, with extended-range auto exposure.

Click the game window, then use **1** chase, **2** close, **3** wide or **4** fixed
ground camera. These keys move only the camera. The airplane remains driven by
received poses; a waiting viewer is not a running flight. Run the documented
WSL dummy-flight command separately and verify packet counts increase.

This is procedural scenery, not Cesium imagery, terrain-aware physics or
PetroSim collision simulation. ArduPlane still uses its built-in flat-ground
model. The video supplied during review shows Mission Planner alongside the
legacy viewer; the standalone viewer does not yet recreate that ground-station
integration. No cinematic flight, captions or keyboard aircraft commands are
copied into this acceptance path.

Validation: Python regression checks can run locally; Unreal compilation,
daylight appearance, scenery scale, camera views and live pose reception must
be checked on Windows with UE 5.7. Rebuild using `Build-DummyViewer.ps1` to make
a fresh runtime copy; previous runtime copies do not update themselves.

### Scenery visibility correction

The first standalone scenery adaptation created the terrain, trees and buildings
as components of `ARedpointDummyMode`. A game mode is an `AInfo` manager, not the
visible actor used by the original overlay. Actor-level hiding also hides owned
components. The runway was already a separate actor, consistent with the user's
report of a visible runway and missing surrounding terrain.

The scene builder now spawns a visible `AActor` and registers all generated
scenery as its instance components under a scene root. That actor owns component
lifetime and cleanup. The engine log reports the owner's hidden flag, terrain
registration/visibility and material name, and explicitly reports a missing
terrain material. The lighting, terrain-generation formulas and flight protocol
are unchanged by this correction.

Local visual gate: rebuild, select camera **3** or **4**, and confirm colored
ground and distant hills are visible around the runway. Inspect tree/building
scale during a flight or replay. The startup log should include
`hidden=0 terrain registered=1 visible=1` and a nonempty material name. These flags
alone do not prove correct pixels; exposure and material appearance still need
the actual Unreal window. Epic documents actor-level component hiding in
[SetActorHiddenInGame](https://dev.epicgames.com/documentation/en-us/unreal-engine/BlueprintAPI/Rendering/SetActorHiddenInGame).
