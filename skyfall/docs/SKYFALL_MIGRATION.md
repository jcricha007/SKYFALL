# SKYFALL migration and compatibility

SKYFALL is the standalone flight simulator previously distributed as REDPOINT.
Only this application was renamed. The older Oxcart program called SKYFALL
was a multi-application launcher. Its projects are separate suite archives.

| Use | Current identity | Compatibility |
| --- | --- | --- |
| Installation | `skyfall-flight` | Install into a fresh virtual environment |
| Execution | `skyfall` or `python -m skyfall` | Replace the old launcher command in local shortcuts |
| Native aircraft | `.skyfall.json` | Open existing `.redpoint.json` files, then use **Save as** for a new copy |
| Portable aircraft | `.skyflight` | The v1 header, `.redpoint` input support and VALINOR transport remain compatible |
| Legacy suite | **Import legacy setup** | Reads embedded setups from `.skyfall` archives without rewriting them |
| VALINOR | `skyfall` | Existing document IDs, v1 format, aircraft identities, pins and history remain valid |
| Configuration | `SKYFALL_RUNS`, `SKYFALL_HELIX_ROOT`, `SKYFALL_VALINOR_BRIDGE` | Prior equivalents are fallbacks when the new variable is absent |

Existing project files and run directories stay where they are. Select an
older recording directly in Run review. Retain the original HELIX handoff
identifiers, viewer arguments, solver mapping IDs and serialized keys when
using older producers. These are compatibility contracts, separate from the
application's display name. No suite installation is needed.

The original public import contained all 590 tracked flight application paths
from tree `a2a15cfe1dba9af8f0ef77aab3d7c1abba54cf31`. The current application
lives under `skyfall/`. Its pinned simulation and Cayley sources remain unchanged.

## Interactions

| Producer or consumer | How the connection works here |
| --- | --- |
| HELIX and PRISM | Open a native design through the HELIX producer or import a shared revision. Validate SI references and the matching STEP, binary STL and visual manifest. Use [PRISM handoffs](PRISM_HANDOFF.md) for engineering workspaces and receipts. |
| WHISPER | Read reviewed aerodynamic mappings and static report evidence against the selected design. Keep the original CFD session as a separate VALINOR document. |
| ANVIL | Read structural mappings and modal participation CSV evidence. Modal mass remains separate from rigid-body inertia. Keep the structural model as a separate document. |
| WILLOW | Read the installed EDF thrust map with source pins. The producer boundary is in the legacy integration directory. |
| Legacy suite host | Recover embedded aircraft setups, including those in a nested suite host. Retain the dedicated reference, preparation, inspection, publication and interface code for compatibility. |
| VALINOR | Store one portable aircraft per document, with named scenarios, design binding, history and pinned attachments. Other documents retain their own owners, payloads and revisions. |
| Cayley, JSBSim, ArduPlane, Mission Planner and Unreal | Retain the reference aircraft, engine, SITL, telemetry, ground station and viewer connections. Install native runtimes and configure local services separately. |

The standalone app runs from `src/skyfall`. The [legacy integration tree](../integration/legacy)
preserves flight-specific producer and host code plus contract tests in
their original relative layouts. Those modules require their parent applications
to run. They are outside the installed Python package and the staged VALINOR tool.
Generic host services, unrelated applications, workstation caches, credentials,
user projects, run histories and unused launcher design artwork are excluded.

The new [VALINOR bridge](../integration/valinor/README.md) uses the host's project
library for saved files and the native workbench protocol for live sessions.
The project library is a separate build prerequisite. A new host release must
enable the SKYFALL workbench and publish a trusted package before it appears in
the installed launcher.

## Rechecking compatibility

1. Run the standalone suite from this directory's parent with `python -m pytest -q -rs`.
   Set `SKYFALL_HELIX_ROOT` and the two bridge variables in the VALINOR guide to
   include producer, container and staged Windows tests. Run simulator suites
   serially because local engine fixtures share ports.
2. For an engineering handoff, export a HELIX revision, check the snapshot and
   reference dimensions, then review the data in SKYFALL. See [engineering
   inputs](ENGINEERING_INPUTS.md) for the distinction between source evidence,
   approved mappings and a compiled model.
3. Use a copy of a mixed project to add and revise an aircraft. Compare all
   original document IDs and digests. Extract both flight revisions into new
   folders. Check the source project hash again after each operation.
4. Check a fresh installation with `python -m skyfall smoke --output flight-smoke`
   and `python -m skyfall report flight-smoke`. Perform [native campaigns](NATIVE_CAMPAIGNS.md)
   with local runtimes and suitable hardware before accepting live operation.

A successful round trip verifies transport and identity. It cannot establish
physical accuracy of the aerodynamics, structural inputs or simulated flight.
