"""Ordered execution and lineage tracking for the integrated workflow."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
import time
from typing import Any, Mapping

from .adapters import ADAPTERS
from .geometry import geometry_with_defaults
from .model import deep_merge, to_builtin, validate_project
from ..lineage import refresh, DEPENDENCIES, UPSTREAM, input_fingerprints, digest, record_stage


@dataclass(frozen=True)
class StageDefinition:
    id: str
    title: str
    consumes: tuple[str, ...]
    produces: tuple[str, ...]


PIPELINE: tuple[StageDefinition, ...] = (
    StageDefinition(
        "constraint_mission",
        "1. Constraint & Mission Sizing",
        ("aircraft", "wing", "mission", "aerodynamics", "propulsion"),
        ("aircraft.design_mass_kg", "wing.area_m2", "propulsion.required_net_thrust_n"),
    ),
    StageDefinition(
        "lift_area",
        "2. Lift & Wing Area",
        ("aircraft.design_mass_kg", "flight_condition", "aerodynamics.maximum_lift_coefficient"),
        ("wing.minimum_required_area_m2", "wing.area_m2"),
    ),
    StageDefinition(
        "wing_sizing",
        "3. Wing Sizing & Geometry",
        ("aircraft.design_mass_kg", "wing.area_m2", "wing.aspect_ratio"),
        ("wing.span_m", "wing.mean_aerodynamic_chord_m", "wing.quarter_chord_sweep_deg"),
    ),
    StageDefinition(
        "drag_budget",
        "4. Altitude & Drag Budget",
        ("aircraft.dry_mass_kg", "mission", "aerodynamics.cfd_cda_m2", "propulsion.name"),
        ("flight_condition.altitude_m", "mission.calculated_fuel_kg", "aerodynamics.permissible_cfd_cda_m2"),
    ),
    StageDefinition(
        "transonic_sizing",
        "5. Transonic Sizing",
        ("aircraft.design_mass_kg", "wing", "flight_condition", "aerodynamics"),
        ("aerodynamics.low_order_cda_m2", "propulsion.peak_required_net_thrust_n"),
    ),
    StageDefinition(
        "transonic_feasibility",
        "6. Transonic Feasibility & Fuel",
        ("aircraft.dry_mass_kg", "flight_condition", "aerodynamics.cfd_cda_m2", "propulsion"),
        ("aircraft.operating_mass_kg", "mission.calculated_fuel_kg", "propulsion.feasibility_verdict"),
    ),
    StageDefinition(
        "mass_properties",
        "7. CoM & Mass Properties",
        ("aircraft.operating_mass_kg", "aircraft body envelope", "mass_properties.layout_file"),
        ("mass_properties.center_of_mass_m", "mass_properties.inertia_tensor_kg_m2"),
    ),
    StageDefinition(
        "tvc_sizing",
        "8. TVC Vane Sizing",
        ("aircraft.operating_mass_kg", "mass_properties", "propulsion"),
        ("controls.tvc_vane_area_each_m2", "controls.tvc_net_thrust_n"),
    ),
    StageDefinition(
        "vtol_transition",
        "9. VTOL Transition",
        ("aircraft.operating_mass_kg", "wing.area_m2", "propulsion", "aerodynamics"),
        ("controls.vtol_transition_time_s", "controls.vtol_transition_distance_m"),
    ),
    StageDefinition(
        "nozzle",
        "10. CD Nozzle Design",
        ("flight_condition", "nozzle stagnation state"),
        ("nozzle.solved_throat_area_m2", "nozzle.gross_thrust_n"),
    ),
)


@dataclass(frozen=True)
class StageRun:
    stage_id: str
    title: str
    status: str
    summary: str
    elapsed_s: float
    warning: str | None = None
    error: str | None = None
    updates: dict[str, Any] = field(default_factory=dict)
    outputs: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PipelineRun:
    project: dict[str, Any]
    stages: tuple[StageRun, ...]

    @property
    def succeeded(self) -> bool:
        return all(stage.status in {"complete", "warning"} for stage in self.stages)


def definition(stage_id: str) -> StageDefinition:
    for item in PIPELINE:
        if item.id == stage_id:
            return item
    raise KeyError(f"Unknown integrated workflow stage: {stage_id}")


def _record(project: dict[str, Any], run: StageRun) -> None:
    stage = definition(run.stage_id)
    project.setdefault("results", {})[run.stage_id] = {
        "title": run.title,
        "status": run.status,
        "summary": run.summary,
        "warning": run.warning,
        "error": run.error,
        "elapsed_s": run.elapsed_s,
        "completed_at_utc": datetime.now(timezone.utc).isoformat(),
        "consumes": list(stage.consumes),
        "produces": list(stage.produces),
        "updates": to_builtin(run.updates),
        "outputs": to_builtin(run.outputs),
    }


def run_stage(project: Mapping[str, Any], stage_id: str) -> tuple[dict[str, Any], StageRun]:
    """Run one stage against a copy of the project and apply named outputs."""

    validate_project(project)
    stage = definition(stage_id)
    working = refresh(geometry_with_defaults(project))
    captured_inputs = digest(input_fingerprints(working, DEPENDENCIES[stage_id], stage_id=stage_id))
    captured_revision = working["lineage"]["revision"]
    started = time.perf_counter()
    try:
        for upstream in UPSTREAM.get(stage_id, ()):
            previous = working.get("results", {}).get(upstream)
            if previous and (previous.get("freshness") != "current" or previous.get("status") not in {"complete", "warning"}):
                raise ValueError(f"Run {upstream} again before {stage_id}: its stored result is not current.")
        adapter_result = ADAPTERS[stage_id](working)
        # Keep derived exposed area, physical span and analysis references in
        # sync after every stage, including stages which change area or mass.
        working = geometry_with_defaults(deep_merge(working, adapter_result.updates))
        status = "warning" if adapter_result.warning else "complete"
        run = StageRun(
            stage_id=stage.id,
            title=stage.title,
            status=status,
            summary=adapter_result.summary,
            elapsed_s=time.perf_counter() - started,
            warning=adapter_result.warning,
            updates=to_builtin(adapter_result.updates),
            outputs=to_builtin(adapter_result.outputs),
        )
    except Exception as exc:
        run = StageRun(
            stage_id=stage.id,
            title=stage.title,
            status="failed",
            summary=f"{stage.title} failed.",
            elapsed_s=time.perf_counter() - started,
            error=f"{type(exc).__name__}: {exc}",
        )
    _record(working, run)
    working = record_stage(working, stage_id, input_fingerprint=captured_inputs, input_revision=captured_revision)
    return working, run


def run_all(project: Mapping[str, Any], *, through: str | None = None) -> PipelineRun:
    """Run the pipeline in order, optionally stopping after one named stage."""

    validate_project(project)
    working = geometry_with_defaults(project)
    runs: list[StageRun] = []
    for stage in PIPELINE:
        working, result = run_stage(working, stage.id)
        runs.append(result)
        if result.status == "failed" and bool(working["workflow"].get("stop_on_error", False)):
            break
        if stage.id == through:
            break
    if through is not None and not any(item.id == through for item in PIPELINE):
        raise KeyError(f"Unknown integrated workflow stage: {through}")
    return PipelineRun(project=working, stages=tuple(runs))

