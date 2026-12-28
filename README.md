# SKYFALL | REDPOINT

REDPOINT is a standalone desktop flight simulation workbench. It brings HELIX designs,
mission planning, JSBSim dynamics, ArduPlane SITL, Unreal visualization, engineering
studies, recording and replay into one application. SKYFALL is the repository name
and the VALINOR application ID. The Python package, aircraft projects and flight
records keep their REDPOINT identities.

## Run on Windows

Use Python 3.11 or later with Tk. From the repository root, run

```powershell
python -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install ".\redpoint[flight]"
& $py -m redpoint desktop
```

For a local engine check, run `& $py -m redpoint smoke --output .\flight-smoke` with a
new output folder. Full native flight needs separately provisioned ArduPlane and
Unreal runtimes. A successful simulation checks software behavior. The baseline
aircraft model remains estimated and unvalidated.

## Bring in an aircraft

Open **Aircraft** and select **Import HELIX aircraft** or **Import SKYFALL setup**.
The **VALINOR** menu works with saved projects once the Windows bridge is built.
Each transfer writes a new copy. A host installation also needs the SKYFALL tool
registered and distributed through its signed catalog.

| Guide | Scope |
| --- | --- |
| [REDPOINT manual](redpoint/README.md) | Flight setup, Cayley references, native runtimes, controls and review |
| [VALINOR setup](redpoint/integration/valinor/README.md) | Build the bridge, import geometry, exchange projects and test the workbench |
| [Migration and compatibility](redpoint/docs/SKYFALL_MIGRATION.md) | Source scope, producer interfaces, preserved formats and validation |
| [Third-party notices](redpoint/THIRD_PARTY_NOTICES.md) | Vendored software and terms |

See the [license](LICENSE) for the terms governing this repository.
