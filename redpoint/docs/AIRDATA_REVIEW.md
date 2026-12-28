# Civilian simulator airdata review

REDPOINT pose captures do not contain angle of attack. Do not use pitch as a
substitute. This review consumes an explicit airdata sidecar exported by a
civilian simulator or supplied as a synthetic review fixture. It does not yet
produce the sidecar or bind it to a native run.

```json
{
  "schema_version": 1,
  "source": "Civil reference simulator export",
  "samples": [
    {"time_s": 0.0, "alpha_deg": 8.0},
    {"time_s": 0.1, "alpha_deg": 16.0},
    {"time_s": 0.2, "alpha_deg": 17.0}
  ]
}
```

```console
python -m redpoint.airdata_review airdata.json --alpha-threshold-deg 15 --max-sample-gap-s 0.25
```

Select the threshold for **review**, not as a stall criterion. The maximum is
an observed sample, not a continuous peak. The bracketed span sums only
consecutive above-threshold samples with an interval no longer than the
reviewer's gap limit; it does not estimate a crossing time or fill missing
samples. The report includes the exact input hash. This is a solver-free
read-only review, not a control input, aerodynamic model, validation result,
or source of airworthiness guidance.
