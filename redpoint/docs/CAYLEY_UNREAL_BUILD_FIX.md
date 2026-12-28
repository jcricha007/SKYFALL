# Unreal JSON forward declaration correction

An actual Windows Unreal 5.7 build of the Cayley extension stack failed while
compiling `RedpointWorld.cpp`: MSVC reported C4099 because `RedpointWorld.h`
forward-declared `FJsonObject` as `struct`, while Unreal's `JsonObject.h` defines
it as `class`.

The declaration now uses `class FJsonObject;`. This is a compiler compatibility
correction, not a change to weather mappings, dynamics, model validity or visual
acceptance. Existing published draft heads are not rewritten.

A regression test checks the exact declaration and, when GCC/Clang is available,
compiles it against a class definition with mismatched tags treated as errors.
That portable regression is not a substitute for rebuilding the owned Windows
Unreal viewer. Actual rebuild and visual acceptance results must be reported
separately; the initial failed build is not counted as a pass.
