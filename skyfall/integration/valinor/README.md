# SKYFALL in VALINOR

The standalone editor can open a flight from a saved VALINOR project, make a new
project, add an aircraft or revise it in a copy. The live editor also accepts
host requests to synchronize a document and receive a HELIX revision. Installing
a tile in the production launcher requires a host release and a signed package.

## Review and save a workspace case

The hosted editor opens on standby. It waits for **Flight tools → Start or restart Unreal**. Opening a project leaves local simulator processes stopped.

1. Open a VALINOR flight or save a native aircraft project. Load the chosen aircraft and its solver inputs in Flight setup.
2. Review missing and estimated inputs. Build a case. Choose **Flight tools → Pin built case to project** and save. Pinning replaces only that aircraft type. A project can contain one fixed-wing and one rotary snapshot together.
3. Reopen the project, select the desired type, then choose **Flight tools → Restore selected type from project**. Review the input rows and build again. Local paths, executable commands and prior acceptance of fallback inputs do not authorize a launch.
4. For a new HELIX revision, refresh the linked design and pin a new case. Older snapshots remain attached but cannot silently override a changed project design.

The document still uses the v1 aircraft contract. Each snapshot adds two content-addressed assets, an input review and its binary display mesh. A snapshot preserves the model, source pins, visual part map, CG registration, profile, duration and available HELIX revision. It excludes generated JSBSim files, credentials, local runtime commands and run logs. Host synchronization waits for outstanding build, study and pin operations.

The local runtime still supplies the simulator, optional HELIX checkout, and any Cesium configuration. See [flight visuals](../../docs/flight-visuals.md) and [response studies](../../docs/response-studies.md). Run the staged launcher and exchange tests with SKYFALL_VALINOR_STAGE pointing at the staged directory and SKYFALL_VALINOR_BRIDGE pointing at its SkyfallBridge.exe.

## Set up a development build

Use a Windows x64 machine with Git, .NET 10 SDK and Python 3.11+ with Tk. Use a
trusted installed copy of `Valinor.Projects.dll` or a separately built VALINOR
checkout. For the source option its Release build must provide
`src/Valinor.Projects/bin/Release/net10.0-windows/Valinor.Projects.dll`.
The bridge uses that library to read and write projects. The library and signing
material stay outside this repository.

For an installed host, use `-ProjectsAssembly $library` in place of
`-ValinorRoot $env:SKYFALL_VALINOR_ROOT` below. Set `$library` to the full local
path to the installed DLL. For a source build set `SKYFALL_VALINOR_ROOT` to the
host checkout. From the SKYFALL repository root,
run these commands in PowerShell. Choose a fresh staging directory outside both
repositories.

```powershell
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $py -m pip install ".\skyfall[flight,test]"
$stage = Join-Path $env:TEMP ("Skyfall-" + [guid]::NewGuid().ToString("N"))
& .\skyfall\integration\valinor\Stage-Skyfall.ps1 -ValinorRoot $env:SKYFALL_VALINOR_ROOT -Python $py -Output $stage
$env:SKYFALL_VALINOR_BRIDGE = Join-Path $stage "SkyfallBridge.exe"
& $env:SKYFALL_VALINOR_BRIDGE --probe
& $py -m skyfall desktop
```

Create `.venv` first with `python -m venv .venv` if needed. The staging script
copies tracked runtime files and verifies the bound interpreter, flight imports,
pinned snapshots and baseline model. It records an absolute path and hash in
`python.json`. Keep this machine-specific development stage local. Stage again after
changing Python. The installer must supply the appropriate runtime if the build
uses `-BundledRuntime`. This switch selects an app-relative .NET runtime and does
not download one. Use `--standalone` to run the staged editor.

## Configure the local flight runtime

Before launching the host, set `SKYFALL_RUNTIME_ROOT` to the absolute local
SKYFALL directory **containing** the configured `.runtime` folder. By default
the launcher uses its own staged `skyfall` folder. It ignores simulator files
beside the host exchange directory. An absolute `SKYFALL_SITL` can select a
separate local ArduPlane executable. See [Windows validation](../../docs/WINDOWS_VALIDATION.md).

Runtime settings apply to the launch copy only. The project keeps its own
mission, aircraft, weather and HELIX revision. Connect SITL omits the viewer.
In **Mission setup**, Browse and Locate select ArduPlane for the current
session. The path survives form edits without entering the aircraft JSON.
Clear the field to return to the local profile. Unreal replay reads the same
local viewer settings as a flight and can run without an installed ArduPlane.
Open a separate standalone window to load an unrelated scenario.

During a flight or study a poll reports pending work and defers save and close.
Explicit synchronization and freeze require the job to finish. The next idle
poll handles outstanding requests using the latest document. An unchanged
idle poll checks both the form and raw JSON against the acknowledged aircraft
before skipping model generation. Edits and explicit saves still require the
full model checks.

## Exchange saved projects

From **Aircraft**, open **VALINOR**. Save the native aircraft before creating,
adding or revising. Selecting a HELIX document creates a new linked aircraft.
Selecting a SKYFALL document restores its existing aircraft and declared assets.
Review imported properties on the Airframe page before compiling flight inputs.

For a reproducible command-line round trip with a saved native aircraft, use
new output names on each run.

```powershell
$native = ".\Flight\aircraft.skyfall.json"
& $py -m skyfall.valinor preview $native
& $py -m skyfall.valinor create $native .\Study.valinor
$list = & $py -m skyfall.valinor list .\Study.valinor | ConvertFrom-Json
$flight = $list.documents | Where-Object supported | Select-Object -First 1
& $py -m skyfall.valinor extract .\Study.valinor .\Recovered --expected $list.snapshot --document $flight.id
& $py -m skyfall.valinor revise .\Study.valinor .\Recovered\aircraft.skyfall.json .\Next.valinor --expected $list.snapshot --document $flight.id
```

- `add Study.valinor Other.skyfall.json Combined.valinor --expected SHA` adds a separate flight. `revise` requires the same native aircraft ID and increments the VALINOR document sequence.
- `list` returns a file digest, document IDs, formats and available history. Use `--revision GUID` with `list`, `extract` or `helix` to read an earlier revision. Writes always target the current state in a new file and retain the previous state in project history.
- `pack Flight.skyfall.json Flight.skyflight` and `unpack Flight.skyflight Restored` are standalone operations. The payload contains the original native JSON and only the declared, hash-checked assets. A saved project cannot supply local simulator or viewer commands. Clear machine-specific commands in all scenarios before transfer.
- `legacy Mission.skyfall Recovered` imports a portable setup from a single legacy workspace or an embedded suite host. Use `--document ID` when there are several. External references, compiled state and setups with separate assets require the original native aircraft folder.

## Bring a HELIX design into flight

Use `design design.json NewFlight` for a shared revision. Native `.helix` and
`.prism` files require the HELIX producer. Install its dependencies and set
`SKYFALL_HELIX_ROOT` to a trusted, absolute HELIX checkout containing
`software/prism/src`. The bridge uses the producer's reference quantities.
`helix Study.valinor NewFlight --document GUID --expected SHA` reads the selected
HELIX document directly from a project. These commands never change the design.

For the display mesh, pass `--geometry path\to\aircraft.step`. The directory must
contain `aircraft.stl` and `aircraft.visual.json` exported from the same revision.
To generate that set, run the `flight` command with a Python environment that
has the HELIX CAD dependencies, including CadQuery. For example, set `$cadPy` to
that interpreter and run from the repository root.

```powershell
$env:PYTHONPATH = (Resolve-Path .\skyfall\src).Path
& $cadPy -m skyfall.valinor flight .\Plane.helix .\Visual
& $py -m skyfall.valinor design .\Visual\design.json .\Linked --geometry .\Visual\aircraft.step
& $py -m skyfall.valinor create .\Linked\aircraft.skyfall.json .\Linked.valinor
```

Mass, installed thrust and launch speed can follow a design until the operator
changes them. Reviewed model inputs remain tied to the original configuration.
Start another flight to evaluate a different design once inputs have been
reviewed. A matching shape does not qualify the flight model.

## Host registration

| Setting | Value |
| --- | --- |
| Owner, label and role | `skyfall`, SKYFALL, Flight engineering |
| Release and platform | `0.1.0`, `win-x64` |
| Protocol and access | `1`, read and write |
| V1 format and host transport suffix | `redpoint-aircraft/1`, `.redpoint` |
| Maximum transfer | 512 MiB total, 8 MiB native JSON, 256 MiB per attachment |
| Entry and view | `SkyfallBridge.exe`, `view/index.html` |
| Development launcher | `linked.py` with the host's verified local interpreter |
| Commands | `--probe`, `--workbench`, `--standalone` and `--exchange` |

The host must register the ID in the engineering catalog, allowed packages,
launcher, document routing and workbench definition. Supply the publisher and
compatible host versions through the normal signed feed. The preview restores
a read-only summary with `restore`, `snapshot` and `freeze`. SKYFALL owns the Tk
editor. The host owns project writes.

The live protocol uses ordered one-line JSON requests and responses. The host
places `input.redpoint` in a fresh session folder for `open`. A new flight starts
without an input. A dirty `poll`, `sync` or `freeze` may return a summary and
`update-<id>.redpoint`. The host records the file, then sends `ack` with its
lowercase SHA-256. New edits remain pending. Use `focus`, `resume`, or `quit`
after a successful freeze. A disconnected editor offers native export.

For a `design` request, create `transfer-<id>/design.json` and send its digest.
The current HELIX `--conditions` export supplies the shared design without
geometry. A `--flight` packet from the command above includes pins for all three
visual files in the same folder. The host must route the request to SKYFALL and
synchronize the resulting flight. These calls are available to the host once
registered.

## Verify

Run the checks serially. Native engine fixtures share fixed loopback ports.

```powershell
$env:SKYFALL_VALINOR_STAGE = $stage
Push-Location .\skyfall
try {
    & $py -m pytest -q -rs tests/test_valinor_exchange.py tests/test_valinor_workbench.py tests/test_skyfall_copy.py
    & $py -m pytest -q -rs
} finally {
    Pop-Location
}
```

The staged checks open real Tk windows. The native HELIX producer tests need the
checkout above. Live ArduPlane, Unreal, controller hardware, terrain credentials
and signed installation are separate acceptance steps.
