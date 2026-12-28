# Flying a shared HELIX design in SKYFALL

## Inspect the aircraft

1. Save the design in HELIX. In SKYFALL, select **Aircraft** and **Import HELIX aircraft**. For a shared VALINOR project, choose **Open aircraft from project** in the **VALINOR** menu.
2. Choose the matched STEP, STL and visual manifest if available. In **Airframe & Geometry**, wait for the triangle count. Drag to orbit, scroll to zoom, double-click to reset, or choose a view. The standalone application still opens on Flight.
3. Check the design name, revision, span, chord and area. SKYFALL reads the named-body STEP and its display STL from the same HELIX export. For a missing mesh, [export the visual files](../integration/valinor/README.md#bring-a-helix-design-into-flight) and import the design again. Geometry review starts no solver.

## Review the native model

1. Choose **Review HELIX properties**. Inspect the proposed mass, CG, inertia, wing dimensions and retained baseline values under **Mission setup → Engineering inputs**. Select **Apply reviewed inputs** to bind a native project to that revision. Save the aircraft project on the Aircraft page.
2. **Input status** distinguishes linked or manual fields, estimates, calculated or measured sources, evidence and outdated inputs. Check this page again after a design edit. Generated dimensions do not establish aerodynamic derivatives. Mass from an equivalent body remains an estimate. Layouts without a declared coordinate frame and inertia reference retain the scenario mass model.
3. For a new design revision, open a separate baseline scenario and review the new properties. Previous solver results belong to the prior revision. A running flight retains its original model.

## Apply reviewed solver results

On **Aircraft**, choose **Review inputs** to find the project configuration ID. Supply that ID in both the producer manifest's `design_revision` and the engineering bundle's `configuration_id`. Use the existing `redpoint-producer-mapping` format with SHA-256 pins for source artifacts and an explicit [engineering mapping](ENGINEERING_INPUTS.md).

Under **Mission setup → Engineering inputs**, choose **Review WHISPER / ANVIL**. Select either mapping or both. Separate folders can be handled in successive reviews. Select **Use ANVIL mass in place of HELIX mass** to replace the whole mass group when both are available. Check the proposed source, dimensions, coefficients, coverage and fallbacks, then apply and save.

WHISPER requires reviewed aerodynamic tables or coefficient maps with a validity envelope. ANVIL requires total mass, center of gravity and inertia about that center. A single CFD point or a modal participation report can be kept as evidence. Neither supplies a complete flight model.

## Check the visual and replay

For a configured native Unreal viewer, **Use HELIX mesh in Unreal** selects the checked visual at launch. The existing viewer command supplies the executable, project and runtime settings. Only the visual flags change. The mesh is retained by hash in the runs directory for replay. Leave these files in place with the run records. The checkbox can be cleared to use the scenario's original visual. A mismatched project or snapshot blocks attaching the linked mesh until resolved. Reference aircraft keep their separate viewer.

A matching mesh and a successfully compiled model establish data consistency. Physical accuracy still requires independent aircraft data and correlation.
