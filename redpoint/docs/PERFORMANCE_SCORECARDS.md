# Source-labelled performance scorecards

The native scorecard extends saved-run assessment, rather than adding a physics
engine. `redpoint.performance_scorecard.score_native_run` consumes the existing
`assess_run` metrics and evidence hashes. Unsupported or absent metrics, missing
recordings, invalid evidence, nonfinite values and unit mismatches are
**inconclusive**, never passes. Each row retains expected and measured values,
absolute tolerance, signed error, source and condition. Failed assessment checks
remain visible separately even when a selected metric meets its target.

`performance_scorecard_ui.open_scorecard(workbench)` is the Run review callback.
It uses the workbench's existing task/cancellation queue and exports new JSON
outside the original recording. The example target file under resources is a
clearly labelled editable example, not validated aircraft data.

Command line (also works with Windows Python):

```
python -m redpoint.performance_scorecard STOPPED_RUN targets.json NEW_REPORT.json
python -m redpoint.performance_scorecard PERFORMANCE_RUN targets.json NEW_REPORT.json --performance-case CASE_ID
```

Targets are a nonempty JSON list. Every target requires `metric`, `unit`,
`expected`, `tolerance`, `source`, and `condition`. Units must match exactly.
The native supported metrics are `elapsed_s`, `max_sample_gap_s`,
`duplicate_timestamps`, `max_altitude_m`, `max_airspeed_mps`,
`final_land_distance_m`, and `final_land_altitude_error_m`.
A peak airspeed does not establish cruise speed and final position is not a
measured touchdown. Conditions and reference authenticity are user-declared,
not automatically verified. The model remains unvalidated.

For engineering captures, the scorecard reuses existing performance-comparison
capture and verification readers. Select a specific case or mission segment.
The scorecard embeds its verified source capture, model/configuration, conditions,
source file hashes and quantities. It does not duplicate design-to-design delta
comparison, fit tolerances or introduce a second performance solver.

## Cayley headless report

```
python -m redpoint.cayley_scorecard NEW_REPORT.json
```

Node must be installed. Default source is the packaged unchanged Cayley snapshot.
An explicit `--source PATH` accepts only an exact copy of the reviewed snapshot.
Before and after execution, the runner authenticates the pinned manifest digest,
commit, every source file hash/size and complete file list. Altered manifests,
changed scripts and unexpected files make the result inconclusive without
trusting a source directory name. `--node PATH` and `--timeout SECONDS` are supported. No shell is used.
The report is create-only and must be outside the source tree.

The runner invokes `validate.mjs all --json`, `systems.mjs`, `nav.mjs`, and
`trim.mjs`. It preserves stdout/stderr, exit codes, validation rows and their
individual handbook misses, and systems/navigation rows and totals. A zero
upstream exit code **does not** imply all checks passed. Malformed/missing totals
or timeout yield inconclusive, not passed. Trim is a diagnostic and receives no
invented acceptance thresholds. Process failure is retained independently.

CLI exit codes: 0 passed selected checks, 1 failed, 2 inconclusive. Output is
retained in all three cases. Upstream contains unseeded random effects, so no
repeatability claim is made. These tests do not qualify REDPOINT JSBSim, SITL,
Unreal rendering or real Windows operation, and are not physical validation.

### Observed source run, 12 November 2026

At the pinned source revision `2d52a5b76208c19d9dcd18ac1a3f954e859f6948`,
Linux Node headless execution returned **213/223** validation checks, **26/26**
systems and **99/99** navigation checks. Trim completed as a diagnostic. All four
processes exited zero; the scorecard correctly returned failed. This is one
observed run, not a guarantee of repeated results.

Individual validation misses (measured versus expected ± tolerance):

- PA28 landing roll: 684.2664 versus 925 ± 205 ft.
- DR400 landing roll: 574.3111 versus 820 ± 190 ft.
- J3 engine-out glide ratio: 7.8255 versus 10 ± 1.5.
- Extra300 parking brake ground speed: 27.3948 versus 0 ± 0.4 m/s.
- Extra300 takeoff roll: 556.8873 versus 377 ± 85 ft.
- Extra300 distance to clear 50 ft: 1094.9835 versus 813 ± 180 ft.
- Extra300 roll rate: 236.8483 versus 370 ± 30 deg/s.
- Extra300 landing roll: 1221.6976 versus 512 ± 115 ft.
- ASK21 near-runway lift-induced drag ratio: 0.63307 versus 0.47346 ± 0.15.
- ASK21 70%-span circulation ratio: 0.56461 versus 0.71 ± 0.14.

No tolerance or upstream source was changed to hide these misses. Windows,
Unreal and real SITL acceptance were not executed as part of this source run.
