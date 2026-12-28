# Review an approach interval from a saved simulator run

Select start and end using the recording's absolute simulation time in seconds.
Use the maximum allowed sample gap for your review; it is not an aircraft limit.

```console
python -m redpoint.landing_replay path/to/stopped-run --start-s 60 --end-s 68 --max-gap-s 0.25 --output landing-window.json
```

The report uses the existing run consistency inspection and fingerprints the
saved manifest, model, report, and pose recording before and after review. It
shows recorded pitch, airspeed, home-relative altitude, and horizontal distance
to the saved LAND target. The average down rate is positive for descent and is
computed only between consecutive FLIGHT samples inside the chosen window.
There is no interpolation. Proposed intervals are bounded to two minutes and
10,000 recorded samples; the pose file is limited to 256 MiB. JSON export
creates a new file outside the source run. Exit code 2 denotes incomplete
evidence or invalid arguments.

This is not flare detection or a touchdown metric. The recording has no
weight-on-wheels observation, explicit flare state, or runway-height profile.
The inspection does not launch a simulator, send control commands, or assess
real aircraft. A replay window marked `observations_available` is not a pass.
