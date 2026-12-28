# Archived suite integration

This document records the previous launcher's saved-run integration. Its
original names, module paths and commands refer to that older environment.
For current instructions see [the flight manual](../README.md) and
[VALINOR integration](../integration/valinor/README.md). Never add both
applications to the same interpreter search path.

# REDPOINT / SKYFALL readiness

## Usable end goal

A human or authorized agent can select an independently installed REDPOINT,
prepare an explicit scenario, run only the processes SKYFALL owns, cancel and
recover safely, and inspect attributable results without breaking other tools
when REDPOINT changes. Physics qualification is a separate gate, not a software
launch criterion. A successful smoke run is not a successful mission.

## First paired slice: saved-run evidence

`redpoint.scoped_inspection.RUN_INSPECTION_PROTOCOL == 1` is an independent,
read-capability-only boundary. `inspect_run(resources, checkpoint=...)` requests
fixed saved files through `resources.read_bytes(relative, scope='project')`.
The host must refuse links, devices, escapes and enforce cumulative budgets.
No simulation/runtime imports, process, network, viewer, replay or write is used.

SKYFALL's **REDPOINT run evidence** workspace view explicitly invokes this API.
Add an existing `run.json` as a native reference owned by `REDPOINT`, save the
SKYFALL manifest, select it, choose the view, and click **Inspect saved REDPOINT
run**. Install REDPOINT in the Python environment used to launch SKYFALL. SKYFALL
currently runs from source, not an independently packaged production release. Without the
matching protocol, unrelated SKYFALL applications remain usable and this action
reports unavailable. Importing SKYFALL does not import REDPOINT.

Only `prepared`, `stopped`, `failed`, `mission-ended`, `checks-completed`,
`engine-smoke-completed` and `duration-reached` saved states are admitted. The
original state is preserved. A prepared run may have no trajectory/report;
that is not flight evidence. A failed run can be internally consistent without
being successful. Only the existing `estimated-unvalidated` model status is
supported. Consistency cannot promote physical, numerical or mission status.

The run manifest is pinned to the host's accepted SHA-256. Model/scenario/XML
recorded hashes and optional canonical aircraft-definition hash are compared.
Trajectory samples are strictly parsed using REDPOINT's float32 pose protocol,
then compared to the two saved summaries. Missing historical optional pins are
not independently verified. Every selected input and absence is checked again;
this detects ordinary changes, not adversarial coordinated rewrites or all
concurrent filesystem replacement races. These are recorded files, not signed
provenance or independently reproduced results.

Limits: metadata 1 MiB, trajectory 16 MiB, 50,000 rows, 4096 bytes per row,
JSON depth 32, 65,536 nodes, host evidence budget 64 MiB including rereads,
4096 resource operations, result 1 MiB. Separate saved-host/source binding
checks use bounded 4/1 MiB reads. The 120-second deadline and cancellation are
cooperative, not a hard process sandbox. Changing selection cancels authority;
new actions/navigation remain blocked until the reader acknowledges. Late
results and errors from an obsolete scope are discarded.

## Remaining gates (not claimed complete by this slice)

1. Native scenario/project inspection and explicit preparation contract with
   version/capability negotiation; no implicit writes on reference selection.
2. Owned-process execution through the shared host runner: explicit runtime
   discovery, bounded outputs, cancellation, descendant cleanup, crash recovery,
   no adoption or termination of unrelated user processes.
3. Native runtime Windows acceptance for the supported installation and paths;
   honest prerequisite/error reporting for SITL, JSBSim, Unreal and optional
   providers. Saved inspection alone does not test these runtimes.
4. Saved-run journal/result discovery and human/agent parity through the same
   authority boundary, no arbitrary command escape hatch.
5. Scenario regressions and flight mission acceptance; resolve outstanding
   waypoint/fidelity limitations with measured evidence. Aircraft coefficients
   and environment correlation require independent engineering qualification.
6. Package/upgrade compatibility tests showing one missing or incompatible
   subapplication cannot break SKYFALL or unrelated applications.

## Validation

Native strict parsing/bounds/states/digest/race tests:
`python -m pytest redpoint/tests/test_scoped_inspection.py`.
Paired host/protocol/lifecycle tests:
`python -m pytest software/skyfall/tests/test_redpoint_inspection.py software/skyfall/tests/test_redpoint_ui.py`.
Run with both source roots on `PYTHONPATH` or REDPOINT installed alongside the source-run host. Actual Tk
tests skip without a display; Windows exact-candidate GUI validation remains a
separate acceptance requirement. No GitHub Actions run is required or requested.
