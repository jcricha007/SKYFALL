# Native weather Windows acceptance (not yet executed)

Record commit, UE version, Cesium 2.31.0, GPU/driver, resolution, scenario, frozen
snapshot hash, screenshots and frame-time measurements. Keep credentials out of
logs. This checklist does not authorize a merge or substitute for physical-model
validation. The Linux portable math tests do not compile Unreal.

1. Rebuild the viewer with Configure-Cesium.ps1; confirm generated capability
   `weather_visuals_version: 2` and installation of RedpointWeatherMath.h. Build
   the target in Unreal and record compile warnings/errors before claiming success.
2. Open a forecast scene with all effect values present. Confirm the HUD says
   approximate native weather, date/time is frozen, Cesium credits remain visible,
   and fog, rain, snow and cloud bank components are visible in the world.
3. Exercise individually: zero and positive rain; zero and positive snowfall;
   mixed rain/snow; visibility 0, 50, 1000 and 1000000 m; cloud cover 0/50/100 in
   each layer and total-cover-only fallback. Inspect component instance counts:
   rain <=256, snow <=128, clouds <=36. Confirm cloud bases are labelled synthetic.
4. Test null fields and historical ERA5 imports. Confirm unavailable effects
   create no components, remain null in the saved scene and do not claim clear
   weather. Confirm empty-weather and local scenery retain previous behavior.
5. Corrupt a disposable scene's visual types, negative/nonfinite values, source
   kind and precipitation interval/unit/end time. Confirm initialization rejects
   it rather than rendering corrupt values. Do not overwrite a real recording.
6. Capture live and replay views at the same pose and frozen hour. Confirm identical
   source weather and sun direction; decorative particle phase may differ. Change
   OS clock and repeat offline: no network weather refresh or sun-time drift.
7. Replay preserved v1 and no-weather recordings in the rebuilt viewer. Confirm
   they acquire no fog, clouds or precipitation. Confirm old v1 viewer is rejected
   for a v2 scene, while a saved v1 scene still works with its v1 viewer.
8. Move and rotate the camera rapidly, switch cockpit/external view, change altitude,
   and fly away from home. Verify local-up precipitation, stable fog and bounded
   home-centred cloud banks. Record visible shortcomings, including cockpit rain,
   opaque cloud geometry, exposures at night and clouds intersecting high terrain.
9. Run clear and maximum-effect scenes at identical resolution/GPU settings for
   60 seconds each. Record median/p95/p99 frame times, instance counts and memory.
   Inspect instance transforms for origin flashes and camera jumps. No frame-time
   acceptance is claimed until these results are reviewed against the viewer budget.
10. Repeat launch/exit/replay at least five times. Confirm components disappear on
    EndPlay, no accumulating instances, stale fog, crashes or token-bearing logs.
11. Run the same frozen flight inputs with/without visual fields. Compare telemetry
    and model parameters; there must be no weather-visual forces, collisions or
    navigation changes. Existing environment wind/atmosphere remains authoritative.

Status: pending Windows Unreal compile and visual/runtime acceptance.
