# REDPOINT in VALINOR

The standalone editor can open a flight from a saved VALINOR project, make a new
project, add an aircraft or revise it in a copy. The live editor also accepts
host requests to synchronize a document and receive a HELIX revision. Installing
a tile in the production launcher requires a host release and a signed package.

## Set up a development build

Use a Windows x64 machine with Git, .NET 10 SDK and Python 3.11+ with Tk. Use a
trusted, separately built VALINOR checkout. Its Release build must provide
`src/Valinor.Projects/bin/Release/net10.0-windows/Valinor.Projects.dll`.
The bridge uses that library to read and write projects. The library and signing
material stay outside this repository.

Set `REDPOINT_VALINOR_ROOT` to that checkout. From the SKYFALL repository root,
run these commands in PowerShell. Choose a fresh staging directory outside both
repositories.

```powershell
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $py -m pip install ".\redpoint[flight,test]"
$stage = Join-Path $env:TEMP ("Skyfall-" + [guid]::NewGuid().ToString("N"))
& .\redpoint\integration\valinor\Stage-Skyfall.ps1 -ValinorRoot $env:REDPOINT_VALINOR_ROOT -Python $py -Output $stage
$env:REDPOINT_VALINOR_BRIDGE = Join-Path $stage "SkyfallBridge.exe"
& $env:REDPOINT_VALINOR_BRIDGE --probe
& $py -m redpoint desktop
```

Create `.venv` first with `python -m venv .venv` if needed. The staging script
copies tracked runtime files and verifies the bound interpreter, flight imports,
pinned snapshots and baseline model. It records an absolute path and hash in
`python.json`. Keep this machine-specific development stage local. Stage again after
changing Python. The installer must supply the appropriate runtime if the build
uses `-BundledRuntime`. This switch selects an app-relative .NET runtime and does
not download one. Use `--standalone` to run the staged editor.

## Exchange saved projects

From **Aircraft**, open **VALINOR**. Save the native aircraft before creating,
adding or revising. Selecting a HELIX document creates a new linked aircraft.
Selecting a REDPOINT document restores its existing aircraft and declared assets.
Review imported properties on the Airframe page before compiling flight inputs.

For a reproducible command-line round trip with a saved native aircraft, use
new output names on each run.

```powershell
$native = ".\Flight\aircraft.redpoint.json"
& $py -m redpoint.valinor preview $native
& $py -m redpoint.valinor create $native .\Study.valinor
$list = & $py -m redpoint.valinor list .\Study.valinor | ConvertFrom-Json
$flight = $list.documents | Where-Object supported | Select-Object -First 1
& $py -m redpoint.valinor extract .\Study.valinor .\Recovered --expected $list.snapshot --document $flight.id
& $py -m redpoint.valinor revise .\Study.valinor .\Recovered\aircraft.redpoint.json .\Next.valinor --expected $list.snapshot --document $flight.id
```

- `add Study.valinor Other.redpoint.json Combined.valinor --expected SHA` adds a separate flight. `revise` requires the same native aircraft ID and increments the VALINOR document sequence.
- `list` returns a file digest, document IDs, formats and available history. Use `--revision GUID` with `list`, `extract` or `helix` to read an earlier revision. Writes always target the current state in a new file and retain the previous state in project history.
- `pack Flight.redpoint.json Flight.redpoint` and `unpack Flight.redpoint Restored` are standalone operations. The payload contains the original native JSON and only the declared, hash-checked assets. A saved project cannot supply local simulator or viewer commands. Clear machine-specific commands in all scenarios before transfer.
- `legacy Mission.skyfall Recovered` imports a portable setup from a single workspace or an embedded suite host. Use `--document ID` when there are several. External references, compiled state and setups with separate assets require the original native aircraft folder.

## Bring a HELIX design into flight

Use `design design.json NewFlight` for a shared revision. Native `.helix` and
`.prism` files require the HELIX producer. Install its dependencies and set
`REDPOINT_HELIX_ROOT` to a trusted, absolute HELIX checkout containing
`software/prism/src`. The bridge uses the producer's reference quantities.
`helix Study.valinor NewFlight --document GUID --expected SHA` reads the selected
HELIX document directly from a project. These commands never change the design.

For the display mesh, pass `--geometry path\to\aircraft.step`. The directory must
contain `aircraft.stl` and `aircraft.visual.json` exported from the same revision.
To generate that set, run the `flight` command with a Python environment that
has the HELIX CAD dependencies, including CadQuery. For example, set `$cadPy` to
that interpreter and run from the repository root.

```powershell
$env:PYTHONPATH = (Resolve-Path .\redpoint\src).Path
& $cadPy -m redpoint.valinor flight .\Plane.helix .\Visual
& $py -m redpoint.valinor design .\Visual\design.json .\Linked --geometry .\Visual\aircraft.step
& $py -m redpoint.valinor create .\Linked\aircraft.redpoint.json .\Linked.valinor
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
| Format and extension | `redpoint-aircraft/1`, `.redpoint` |
| Maximum transfer | 512 MiB total, 8 MiB native JSON, 256 MiB per attachment |
| Entry and view | `SkyfallBridge.exe`, `view/index.html` |
| Development launcher | `linked.py` with the host's verified local interpreter |
| Commands | `--probe`, `--workbench`, `--standalone` and `--exchange` |

The host must register the ID in the engineering catalog, allowed packages,
launcher, document routing and workbench definition. Supply the publisher and
compatible host versions through the normal signed feed. The preview restores
a read-only summary with `restore`, `snapshot` and `freeze`. REDPOINT owns the Tk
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
$env:REDPOINT_VALINOR_STAGE = $stage
Push-Location .\redpoint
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
