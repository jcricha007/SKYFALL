# Review retained simulator fault evidence

Use an existing stopped REDPOINT simulator run that already contains a
fault schedule, poses, and all original fault files:

```console
python -m redpoint.fault_replay path/to/stopped-run
```

The reviewer checks the existing run inspector, matches the retained request to
the hash-bound scenario, and matches the result summary's event status, sample
count and time bounds against the original output CSV. It reports each event's
observed output range in the recorded units (lbf or rad) without starting a
simulator or changing the run. An unobserved event stays unobserved, not passed.
Exit 2 means the archive cannot be reviewed.

The report establishes agreement between retained records, not authenticity,
controller recovery or real aircraft behavior. It does not infer contact,
verify every simulation step, qualify a controller, or touch live hardware.

In the desktop, use **Run review → Review fault evidence…** and select the
stopped run directory. The report is shown in the review log without changing
the original recording. The existing Stop action cancels the review and suppresses
its report; it does not start a controller or live connection.
