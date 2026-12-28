# Offline MAVForge review pilot

[MAVForge 0.3.0](https://github.com/arnavV456/mavforge/releases/tag/v0.3.0)
adds a telemetry-log inspector. This opt-in check evaluates its file inspector,
not its live-link mode. It does not add a REDPOINT/SKYFALL runtime dependency or
a button in Run review.

## Run from an Oxcart checkout

Use a dedicated Python 3.11+ environment, not the REDPOINT or SKYFALL interpreter.
These commands install the external test dependency only into that environment.
The check itself does not download definitions, open a link, invoke Git, start a
simulator, or read project or aircraft logs. It accepts no input path. The
generated bench capture is removed on exit and the result is printed as JSON.

Windows PowerShell (inside the repository):

```powershell
py -3.12 -m venv .venv-mavforge
.\.venv-mavforge\Scripts\python.exe -m pip install "mavforge==0.3.0"
.\.venv-mavforge\Scripts\python.exe redpoint\scripts\check_mavforge_offline.py
```

Linux/macOS:

```sh
python3 -m venv .venv-mavforge
.venv-mavforge/bin/python -m pip install "mavforge==0.3.0"
.venv-mavforge/bin/python redpoint/scripts/check_mavforge_offline.py
```

A pass means that three fabricated measurements decode with the matching
definition and that inspecting the **same bytes** with a different definition
reports three checksum mismatches. The writer uses pymavlink; the reader is
MAVForge with no configured dialect registry or history. The mismatch is an
expected positive control for the diagnostic, not an error in a saved run.
An unavailable or wrong MAVForge version is a nonzero exit, with no partial
success JSON.

This does not establish compatibility with any autopilot setup, transport,
ground station, or arbitrary archived data. Live capture, arbitrary file
input, and application changes are not part of this pilot. The generated
records contain only a fixed bench label and three dummy values.
