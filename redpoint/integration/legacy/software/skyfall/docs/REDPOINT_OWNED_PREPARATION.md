# Explicit REDPOINT preparation and bounded engine check

This is the next software workflow after saved-run inspection, not a flight or
physics qualification workflow. No action starts when a reference is selected.

## Workflow

1. Create or open and save a SKYFALL project. Choose **REDPOINT preparation**
   in the workspace view selector.
2. For a first workflow test, explicitly **Create demo scenario**. It captures
   the installed REDPOINT demonstration template into a new project-local file,
   saves its native reference and selects it. It does not generate a model or
   start any engine. This is estimated, unvalidated demonstration data, not your
   aircraft. Alternatively, add a supported REDPOINT scenario JSON as a native
   reference owned by REDPOINT, save and select it. A `run.json` is a run, not a
   scenario. Template capture never overwrites an existing file.
3. Choose **Prepare scenario** or **Prepare + engine check**. Review the displayed
   fresh evidence destination and confirm. The original scenario is not changed.
4. Wait for runtime admission, owned work and cleanup. **Cancel operation** asks
   the owner to cancel; navigation remains blocked until cleanup is confirmed.
5. Review the completed receipt, then explicitly **Register and save run**. This
   adds a REDPOINT run reference and an unvalidated artifact bound to the accepted
   scenario revision. Changing that source revision makes the artifact stale.
6. SKYFALL selects the new run and opens **REDPOINT run evidence**. Click its
   explicit inspection action to review the saved model. Registration does not
   automatically execute inspection, simulation or replay.

The engine check runs ten fixed 4 ms JSBSim steps on generated model files. It is
not an autopilot test, flight, mission, model validation, convergence study or
numerical verification. The native run manifest remains `prepared`. Models with
additional aircraft envelope, environment or fault adapters are preparation-only
until an operation explicitly implements those semantics. No SITL, Unreal,
Mission Planner, replay, bridge socket or arbitrary saved command is launched.

## Boundary and dependencies

The initial contract refuses runtime command fields and streamed-world settings,
malformed/unbounded JSON and unsafe model identifiers. It uses the trusted selected
Windows x64 console CPython 3.12 installation, reviewed NumPy 2.3.5, PyYAML 6.0.3,
JSBSim 1.3.3, and `oxcart-owned-process` 0.2.0. Missing or mismatched support fails
closed; the application does not install or replace packages automatically.

The shared pinned Python bootstrap owner is reused, with process creation under a
Windows Job before selected code can execute. Runtime and input inventories are
checked before resume and the READY/GO import gate. This is process containment,
not an OS filesystem/network sandbox or protection against a hostile concurrent
writer in the trusted installation. Native code and the OS loader remain trusted.
Runtime capture can be substantial. Disk limits are monitored, not hard quotas.

SKYFALL captures the accepted scenario revision and host revision. A changed
selection, host, source or interrupted save invalidates authority. Delayed results
cannot update another project. A canceled or unknown-cleanup operation is never
registered as completed. The outer UI worker remains owned until the native owner
confirms cleanup; polling faults request cancellation instead of abandoning it.

## Retained evidence and failures

Fresh operations are isolated under `.skyfall-redpoint/rp_<id>/` in the host
folder. `intent.json` captures host/source lineage; the native `capsule` contains
inputs, request/admission, runtime pins, outputs and terminal/completion evidence.
The original completion hash is retained in the active session and supplied to
read-only replay verification. The separate registration action asynchronously revalidates all companion outputs
against the retained receipt pin. Its single-use proof binds the operation, host,
source and exact output inventory. The UI owner then rechecks intent, run-manifest
and receipt bytes and file/directory identities immediately before metadata/save,
without another dialog or event pumping. Cancellation or scope changes discard the
proof. This optimistic check is not a lock: adversarial same-size/timestamp-restored
writes or filesystem replacement races are outside the trusted single-writer
boundary. It does not adopt changed files as successful outputs.

Partial files survive failure for diagnosis. They are not automatically adopted,
resumed, retried, cleaned up, or marked successful. If host saving reports an
uncertain acknowledgement, reopen the saved host before repeating registration.
There is no operation replay token, unrelated-process adoption or force-close
bypass. Lost/rewritten receipt pins cannot establish original completion authority.

## Acceptance gates

Pure contracts, ownership-fault tests and host lifecycle/provenance tests precede
publication. Actual Windows Job/native runtime, installed-package pairing and Tk
acceptance are separate exact-candidate gates. Unit-test doubles are not native
process evidence. Full SITL/viewer runtime lifecycle and flight/physics acceptance
remain later work.

## Cayley recordings are a separate read-only evidence boundary

The REDPOINT run evidence panel also accepts a saved `reference.json` as an
explicit REDPOINT native-file reference. Save the host, select the reference,
and choose **Inspect saved REDPOINT evidence**. This reads at most 16 MiB of
recording data (up to 36,000 samples). Including repeated source and host checks
and UI delivery, the total read bound is 92 MiB. It checks the pinned Cayley source contract,
and binds the displayed report to the accepted file revision. It never computes
a flight, plays a recording, starts Node, creates a native run, or changes the
project. Changing selection or accepted bytes invalidates delayed results.

This works with the existing Cayley recording contract, independently of the
unmerged unified desktop interface in PR #484. Reference-only physics authority,
TAS units, and unavailable actuator state remain explicit. It is not native
JSBSim flight, continuous piloting, engineering qualification, or a measured-data
correlation. No simulated recording is promoted to native-run evidence.

The native preparation actions above still accept only supported native scenarios.
Cayley requests and recordings are not inputs to those actions. Owned Cayley
execution, actual playback inside SKYFALL, shared Unreal rendering and continuous
piloting are future operations requiring their own lifecycle/acceptance work.

The read-only boundary is covered by cloud contract, tamper, cancellation,
source-revision, report-authority and panel-routing tests. Actual Windows/Tk
selection and inspection remain required acceptance before claiming desktop readiness.
