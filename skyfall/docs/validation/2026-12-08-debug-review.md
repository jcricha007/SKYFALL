# REDPOINT review and first debugging pass

Reviewed GitHub main `8cb38d4678a31e85cfafda595b514988cb3ed923`.
Its REDPOINT subtree is `d2a24dff946aeff4dea3a23f96d479780d130beb`, identical
to the REDPOINT subtree in the local base commit `1d31beb8809a3876cf1f8cbfa5da09d42fd0ed5a`.
The isolated branch is `codex/redpoint-debug-20261209`. No other application
files are changed. The seven open PRs at review start contained no REDPOINT PR.

## Current implementation

| Area | Present in source | Remaining acceptance or capability gap |
| --- | --- | --- |
| Desktop | Flight, Aircraft, Cockpit, Mission setup, Engineering and Run review in one Tk application | Error recovery and repeatable combined desktop acceptance |
| Native flight | JSBSim worker, ArduPlane supervision, mission protocol, telemetry recording, Stop and cleanup | Fresh repeated native missions, owned-process/port cleanup and unresolved historical waypoint miss |
| Reference flight | Cayley computed playback and continuous sessions, keyboard/controller interfaces, pause and speed controls | Physical controller acceptance and measured input-to-render timing |
| Aircraft projects | Versioned projects, named scenarios, portable assets, revision bindings and stale-save checks | Combined host/native workflow acceptance with actual project data |
| SKYFALL | Project adapter and hosted load/save publication protocol | Full current-build handoff, revision changes and restart/recovery acceptance |
| Rendering | Unreal launch/replay adapters, owned-window embedding and weather visual adapters | Actual embedded Unreal live/replay rendering, camera/geometry registration and frame pacing; articulated assets remain incomplete |
| Engineering evidence | Bounded input contracts, provenance, numerical checks and correlation tooling | Qualified geometry-revision-bound inputs and measured-data correlation; integration success is not aircraft accuracy |

The older acceptance documents preserve a combined run of 1,685 passed,
49 failed and 11 skipped. Those are historical results, not this review's test
counts. Their recorded Unreal launch exited before producing window/frame evidence.
The roadmap and unified-simulator documents mix early delivery descriptions with
later additions; the upgrade documents provide more explicit remaining gates.

## Reproduced and fixed

1. `Workbench.tick` read `report.json` without handling read/decode errors.
   A permission failure raised before scheduling the next tick, disabling
   subsequent completion/telemetry processing. Report display now catches file
   and Unicode errors, logs the path/error, and lets the UI continue. It uses
   explicit UTF-8 instead of the Windows locale encoding.
2. `review_last` treated an inspection cancellation as inconsistent evidence and
   emitted an error. It now recognizes the inspector's cancellation issue and
   completes as STOPPED. Genuine consistency failures remain FAILED.
3. Windows TCP-table inspection can raise `RuntimeError: GetExtendedTcpTable failed`.
   The connection monitor now classifies that specific failure as unavailable
   observation and clears socket-owner evidence. It recovers when matching sockets
   become observable again; unrelated RuntimeErrors still propagate.
4. Existing tests expected obsolete cancellation wording, mocked the retired
   project-loading entry point, or expected the handoff page in its former HELIX
   location. They now test the captured-byte loader and CAD Export location.
   The viewer-metrics retry test now checks the CLI's exit code 2 and diagnostic,
   then actually retries with corrected input and verifies the resulting report.
   In total, five stale test cases were corrected.

## Validation

- Before the fix: the new three-case reproduction failed for unreadable report,
  invalid UTF-8 handling, and last-run cancellation. Existing desktop tests had
  9 passes and one stale-wording assertion failure.
- After the fix: **80 passed** across desktop completion, desktop, unified desktop,
  log retention, saved inspection, cancellation/dispatch and project UI/contracts.
  This includes real Windows Tk controls and the existing JSBSim desktop smoke.
- Added coverage also checks correct UTF-8 display, another task after a report
  read failure, and preservation of a genuine inspection failure.
- The initial default Python environment could not collect tests because flight
  dependencies and PRISM were absent. Checks then used the existing REDPOINT
  Python environment and an explicit PRISM source path.
- The broad initial suite was interrupted after its first 504 passing progress
  marks to focus this pass on desktop/runtime tests; no full-suite pass is claimed.
- The broader core run (excluding `tests/engineering`) reached **981 passed,
  8 failed and 6 skipped**, then stopped at its configured failure limit. Three
  failures were the stale project/handoff tests; five failed at the real Windows
  TCP-observation prerequisite. All eight are addressed in this patch.
- The follow-up selection passed **36 tests**, including all previously failing
  core cases, project snapshot handling, injected TCP observation loss/recovery,
  unrelated-error propagation and real loopback/JSBSim connection tests. These
  tests preserve heartbeat, cleanup and ownership assertions; unavailable socket
  observation is not presented as a confirmed TCP connection.
- The remaining core files after `test_sitl_connect.py` completed with **189 passed,
  1 failed and 1 skipped**. The failure was the outdated viewer-metrics CLI error
  expectation. After its correction, all **6 viewer-metrics tests passed**.
  Counts between selections overlap and must not be added into a single full-suite
  count. A single uninterrupted green full suite is not claimed.
- Core skips include Windows-inapplicable POSIX fixtures, unavailable symlink
  privileges and a portable native-compiler check. The source diff check passed.

No fresh ArduPlane/Unreal mission, physical-controller trial, packaging change,
or aircraft qualification was performed in this pass.

## Next debugging order

1. Resolve remaining core-test failures with individual reproductions.
2. Exercise native startup, Stop, restart and deliberate viewer exit, retaining
   process/port ownership and run evidence.
3. Verify embedded Unreal live and replay in the same build and record window
   receipts, coordinate registration and frame timing.
4. Exercise SKYFALL project opening, edits, save publication, stale references and
   reopen against the same REDPOINT candidate.
5. Reconcile the roadmap with observed acceptance, keeping software integration,
   visual quality and physical model validation separate.
