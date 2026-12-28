# REDPOINT saved-run inspection

The Project workspace's **REDPOINT run evidence** view is a bounded read-only
native integration, not a simulation launcher or a physics certification.

1. Install compatible REDPOINT protocol 1 support alongside SKYFALL.
2. Add a stopped REDPOINT `run.json` as a native file with owner `REDPOINT`.
3. Save the SKYFALL project and select that reference.
4. Choose **REDPOINT run evidence** in the workspace view selector.
5. Explicitly confirm **Inspect saved REDPOINT run**. Cancellation is cooperative;
   wait for acknowledgement before navigating or starting another action.

The reader pins the actual run bytes to the accepted revision, compares bounded
saved evidence, preserves prepared/failed/stopped states, and rejects obsolete
results when the host, reference or selection changes. Missing or incompatible
REDPOINT does not prevent the host or other tools from loading. No native code
is imported until the explicit operation, and no simulation runtime is loaded.

A report's `consistent: true` means only saved internal checks match. It never
means a new flight happened, a mission passed, or aerodynamic/physical validity
was established. Historical optional hash pins may be absent. Concurrent file
replacement is not fully preventable by optimistic rechecks.

For limits, native contract and remaining product gates see
[REDPOINT / SKYFALL readiness](../../../redpoint/docs/SKYFALL_INTEGRATION.md).
