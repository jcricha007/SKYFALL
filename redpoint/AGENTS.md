# REDPOINT development scope

- Create and modify application code only inside `redpoint/` for REDPOINT work.
- Do not alter existing OXCART applications, simulation scripts, repository-root configuration or workflows.
- User-authorized exception (2026-11-17): implement REDPOINT project load/save synchronization with SKYFALL. Limit host changes to the native reference protocol, publication, UI and associated tests; preserve concurrent host changes and other applications.
- User-authorized exception: migrate PRISM Internal Simulation into REDPOINT, add PRISM handoff/receipt controls and include PRISM Internal Simulation retirement in PR290. Windows acceptance of the combined migration/removal is still required before merge. Preserve design/shared functions and historical project/result readers; do not change unrelated PRISM or external-tool behavior.
- User-authorized exception (2026-11-07): move HELIX mission-profile authoring into REDPOINT. Retire the HELIX mission editor while preserving legacy project fields, configuration overrides and frozen handoff readers. Changes outside `redpoint/` are limited to this ownership transfer.
- Preserve `_vendor/oxcart` snapshot files verbatim. Add adapters in REDPOINT-owned modules; update a snapshot only as an explicit, reviewed source-version change with updated provenance.
- Keep generated models, EEPROM, logs, binaries and Unreal build files in ignored runtime/run workspaces.
- Keep model accuracy claims separate from engine/protocol integration test results.
- Run `python -m pytest` from `redpoint/` for behavioral changes; run package build and installed-package smoke for packaging changes.
- Real SITL/Unreal acceptance needs those runtimes. Record unexecuted validation plainly.
- GitHub Actions minutes are exhausted for the month. Run checks locally, do not add or dispatch Actions workflows, and include `[skip ci]` in REDPOINT commits and PR titles until the user changes this instruction.
