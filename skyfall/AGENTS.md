# SKYFALL flight application

- Work in `jcricha007/SKYFALL`. The application is in `skyfall/` and its Python package is `skyfall/src/skyfall/`. The legacy Oxcart suite launcher is a different application. Leave its repository untouched.
- Use `python -m skyfall` and `scripts/Start-Skyfall.ps1`. Use a clean environment without the legacy suite on the Python search path.
- Preserve the existing HELIX handoff and receipt formats, producer mappings, aircraft documents, VALINOR v1 payloads, native viewer switches and saved-run readers. Retain the original machine identifiers where required for compatibility.
- `integration/legacy/` contains interoperability references. Keep them out of the running application's module path and distributions.
- Preserve `src/skyfall/_vendor/` byte for byte. Put any adaptations in application-owned modules.
- Keep generated models, EEPROM, logs, binaries and Unreal build products in ignored runtime or run workspaces.
- Run `python -m pytest` from `skyfall/` for behavioral changes. Build and smoke-test the installed package for packaging changes. Simulator tests share loopback ports and should run serially.
- Distinguish integration results from model accuracy. Report live SITL and Unreal acceptance separately.
- Run checks locally. Do not add or dispatch Actions workflows. Include `[skip ci]` in commits and PR titles until the user changes this instruction.
