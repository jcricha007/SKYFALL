# Owned scenario preparation (protocol 1)

This capability prepares a captured scenario in a fresh directory under the
reviewed Windows Python Job owner. It does not start SITL, a viewer, Mission
Planner, replay, the REDPOINT session/bridge, sockets, or a flight mission.

`redpoint.owned_scenario.OWNED_SCENARIO_PROTOCOL == 1` exposes:

- `require_owned_scenario()`: optional owner/platform capability check; no stage
  or native dependency import.
- `execute_scenario(source, destination, operation='prepare',
  expected_source_sha256=..., cancel=..., pre_launch_guard=..., on_progress=...)`:
  read the accepted source, admit bounded JSON, create a new capsule, capture a
  reviewed runtime, establish Job containment, verify guards before resume and
  before native imports, then wait for confirmed process cleanup.
- `verify_scenario_result(root, expected_source_sha256=..., operation=...,
  expected_receipt_sha256=...)`: bounded read-only replay of completion evidence.
  Retain the original receipt hash. Internal agreement without that pin is not
  authority for registering an output.

The returned dictionary has `protocol`, `operation`, `state`,
`cleanup_confirmed`, `source_sha256`, `receipt_sha256` and
`prepared_run_sha256`. The latter exists only for successful preparation. The
fixed receipt is `completion.json`; the fixed run manifest is
`outputs/run/run.json`. Hosts must not accept arbitrary output paths from native
reports. Successful model preparation leaves the run in `prepared` state,
with model status `estimated-unvalidated`.

`operation='engine-check'` additionally loads the generated model into JSBSim,
initializes a fixed 25 m/s condition 1000 m above the supplied home elevation,
and advances ten 4-ms steps. It writes `outputs/engine-check.json`, not flight
telemetry. This is only a bounded load/advance/finite-output test. It does not
trim the aircraft, check its envelope, implement the optional environment or
fault adapters, demonstrate a mission, or establish numerical/physical validity.
Scenarios containing those optional aircraft/environment/fault adapters are
therefore refused for engine-check rather than silently approximated; they can
still be prepared. Neither operation promotes qualification status.

## Authority and boundaries

Only schema-1 JSON within 1 MiB, depth 32 and 65,536 nodes is admitted. Duplicate
keys, nonfinite values, viewer/GCS/SITL commands, viewer execution flags and
streamed-world settings are refused. All override strings and keys must be bounded ASCII identifiers. Contact
positions require three finite numeric values. This conservative admission
prevents inherited-generator XML interpolation from introducing new structure.
The child also checks generated XML before engine loading, rejecting external
input/output, script/include declarations, namespaces and file/URL attributes.
Only internal FCS property input elements are admitted.
The source and destination must be ordinary local paths without links/reparse
points; destination must be fresh. No outputs or prior evidence are overwritten.

Runtime policy is Windows x64 CPython 3.12 console `python.exe`, NumPy 2.3.5,
PyYAML 6.0.3 and JSBSim 1.3.3, plus the reviewed REDPOINT package. Nothing is
installed by this API. The current interpreter/stdlib and OS loader remain
trusted platform components. The captured private site contains only admitted
packages. For reviewed NumPy 2.3.5, directories named exactly `tests` are
physically omitted from the private copy; `numpy.testing`, runtime modules, data
and DLLs remain captured. The original installation is unchanged. Full
platform pinning and file/byte bounds remain unchanged; unexpected files in
the private payload are rejected. The fixed `-I -S -B` bootstrap uses a READY/GO barrier, original source
and host guards, full inventory checks, and hash-pinned read handles. It uses
the shared `oxcart-owned-process 0.2.0` pinned-Python owner currently named
`OwnedMeshProcess`; REDPOINT has no dependency on WHISPER.

Runtime capture is bounded to 4093 extra files, 256 MiB per file, 2 GiB aggregate
pins and 1 GiB staged root. Process policy is 120 seconds wall/CPU, 1 GiB memory,
1 thread, bounded monitored disk/logs. Monitoring is not a hard filesystem quota.
The process owner is not a hostile-code filesystem sandbox. Installation and
output roots require trusted single-writer operation; optimistic path/hash
checks do not exclude all adversarial concurrent filesystem changes.

Cancellation before launch is cooperative. After launch, cancellation uses the
owned Job, not process-name searches. Cleanup unknown keeps the caller blocked
and records `ownership-pending.json`; no completion is returned or success
registered until cleanup is confirmed. Unexpected polling, terminal, cancel or
close exceptions likewise retain the owner and retry cancellation/cleanup. An
operation with a supervision error cannot become successful even if its child
exited with code zero. Native logs are not forwarded: progress contains only
bounded phase, status and cleanup-pending fields. The host should use a non-daemon worker
without Tk objects and prevent navigation/reentry until that worker finishes.
Runtime setup failures retain incomplete capsules without `completion.json`.
Completed receipts bind admission/runtime/terminal files and the bounded full
output inventory. Successful prepared outputs additionally pass the independent
saved-run consistency reader and match the captured scenario.

## Validation status

Pure admission, owner-double lifecycle, receipt replay/tamper and runtime-inventory
tests are provided in `test_owned_scenario.py` and `test_scenario_runtime.py`.
They do not run a native process. Real exact-candidate Windows Job, installed
runtime, cancellation/cleanup, and model/engine-check acceptance are required
before this capability is called ready. Broader flight/runtime and engineering
qualification remain separate gates. No GitHub Actions are requested.
