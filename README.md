<img src="skyfall/src/skyfall/resources/branding/skyfall.png" alt="SKYFALL" width="144">

# SKYFALL

SKYFALL is a standalone desktop flight simulator and engineering workbench.
Choose fixed wing or rotary wing, load CAD and review the sources behind each
parameter. Build a case and deploy it into the persistent Unreal viewport.
The ArduPilot pane stays beneath the viewer. See the
[flight workspace guide](skyfall/docs/FLIGHT_WORKSPACE.md) for Vulcan Rev 001,
DF-01, simulator limits and local Windows setup.

This repository contains the flight application. The earlier Oxcart suite
launcher is a separate program. VALINOR provides the shared project workspace.

## Start on Windows

From the root of this checkout, run the launcher with Python 3.11 or newer and Tk.

```powershell
.\skyfall\scripts\Start-Skyfall.ps1
```

The script installs the flight dependencies into `skyfall\.venv`. To install
into a separate environment and run directly, use the following commands.

```powershell
python -m venv .venv
$py = ".\.venv\Scripts\python.exe"
& $py -m pip install ".\skyfall[flight,cad]"
& $py -m skyfall desktop
```

The package installs a `skyfall` command. Use a dedicated environment to avoid
importing a different application with the same Python name. For an engine
check, run `python -m skyfall smoke --output .\flight-smoke` in that environment
with a new output folder. Full native flight requires separately provisioned
ArduPlane and Unreal runtimes. The baseline aircraft remains unvalidated.

## Bring in an aircraft

Open **Aircraft** and select **Import HELIX aircraft**. Save the new aircraft
as `.skyfall.json`. Older aircraft JSON files open directly. For an old
`.skyfall` suite archive use **Import legacy setup**. Keep the original files
until you have reopened the new copy.

The **VALINOR** menu works with saved projects after the Windows bridge is built.
The installed host also needs the tool registered in its signed catalog.

| Guide | Scope |
| --- | --- |
| [Flight manual](skyfall/README.md) | Setup, controllers, native runtimes, recording and review |
| [Build plan](skyfall/docs/ROADMAP.md) | Current evidence, release criteria and the next flight and VALINOR checks |
| [Windows validation](skyfall/docs/WINDOWS_VALIDATION.md) | Check JSBSim, Unreal, ArduPlane and the VALINOR bridge separately |
| [HELIX aircraft](skyfall/docs/LINKED_AIRFRAME.md) | Import geometry and check engineering inputs |
| [VALINOR integration](skyfall/integration/valinor/README.md) | Project exchange and the live workbench |
| [Migration and compatibility](skyfall/docs/SKYFALL_MIGRATION.md) | File formats, producer interfaces and legacy data |
| [Third-party notices](skyfall/THIRD_PARTY_NOTICES.md) | Bundled software and terms |

See the [license](LICENSE) for the terms governing this repository.
