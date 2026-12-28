"""Versioned project state for the continuous aircraft-design workflow."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, is_dataclass
from enum import Enum
import json
from pathlib import Path
from typing import Any, Mapping

import numpy as np
import yaml

from ..aircraft_profile import load_aircraft_profile
from ..runtime import CONFIG_ROOT, RESOURCE_ROOT
from ..conventions.identity import with_engineering_defaults, validate_engineering
from ..aircraft.configurations import with_configuration_defaults, validate_configurations
from ..persistence import decode_document, encode_document, atomic_write, validate_artifacts
from .propulsion import validate_propulsion
from .openvsp_settings import normalized_settings
from .geometry import geometry_with_defaults, validate_geometry


PROJECT_SCHEMA_VERSION = 1
PACKAGE_ROOT = RESOURCE_ROOT
DEFAULT_PROJECT_PATH = CONFIG_ROOT / "integrated_workflow_baseline.yaml"


class WorkflowProjectError(ValueError):
    """Raised when an integrated workflow project is invalid."""


def deep_merge(base: Any, update: Any) -> Any:
    """Recursively merge mappings while replacing all other values."""

    if isinstance(base, Mapping) and isinstance(update, Mapping):
        merged = deepcopy(dict(base))
        for key, value in update.items():
            merged[key] = deep_merge(merged[key], value) if key in merged else deepcopy(value)
        return merged
    return deepcopy(update)


def to_builtin(value: Any) -> Any:
    """Convert calculation objects into YAML/JSON-safe values."""

    if is_dataclass(value):
        return to_builtin(asdict(value))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): to_builtin(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_builtin(item) for item in value]
    return value


def _decode_project(path: Path, contents: bytes) -> dict[str, Any]:
    try:
        text = contents.decode("utf-8")
        # Native envelopes are JSON. YAML 1.1 treats JSON exponents such as
        # 1e-06 as text, corrupting stored tolerances and other numeric inputs.
        try:
            document = json.loads(text)
        except json.JSONDecodeError:
            document = yaml.safe_load(text)
        data = decode_document(document, native=path.suffix.lower() == ".prism")
    except (ValueError, yaml.YAMLError) as exc:
        raise WorkflowProjectError(f"Unable to read workflow project {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise WorkflowProjectError("Workflow project root must be a mapping.")
    return data


def validate_project(project: Mapping[str, Any]) -> None:
    """Validate required state without constraining future extension fields."""

    if not isinstance(project, Mapping):
        raise WorkflowProjectError("Workflow project root must be a mapping.")
    version = project.get("schema_version")
    if version != PROJECT_SCHEMA_VERSION:
        raise WorkflowProjectError(
            f"Unsupported workflow schema_version {version!r}; expected {PROJECT_SCHEMA_VERSION}."
        )
    for section in (
        "project",
        "aircraft",
        "flight_condition",
        "mission",
        "wing",
        "aerodynamics",
        "propulsion",
        "mass_properties",
        "controls",
        "nozzle",
        "workflow",
        "results",
    ):
        if not isinstance(project.get(section), Mapping):
            raise WorkflowProjectError(f"Workflow section '{section}' must be a mapping.")

    positive_fields = (
        ("aircraft", "design_mass_kg"),
        ("aircraft", "dry_mass_kg"),
        ("aircraft", "maximum_takeoff_mass_kg"),
        ("wing", "area_m2"),
        ("wing", "aspect_ratio"),
        ("aerodynamics", "maximum_lift_coefficient"),
        ("propulsion", "static_thrust_n"),
    )
    for section, key in positive_fields:
        try:
            value = float(project[section][key])
        except (KeyError, TypeError, ValueError) as exc:
            raise WorkflowProjectError(f"{section}.{key} must be numeric.") from exc
        if not np.isfinite(value) or value <= 0.0:
            raise WorkflowProjectError(f"{section}.{key} must be finite and greater than zero.")
    if float(project["aircraft"]["dry_mass_kg"]) > float(
        project["aircraft"]["maximum_takeoff_mass_kg"]
    ):
        raise WorkflowProjectError("aircraft.dry_mass_kg cannot exceed maximum_takeoff_mass_kg.")
    if float(project["aircraft"]["dry_mass_kg"]) > float(project["aircraft"]["design_mass_kg"]):
        raise WorkflowProjectError("aircraft.dry_mass_kg cannot exceed design_mass_kg.")
    try:
        validate_artifacts(project)
        validate_engineering(project)
        validate_configurations(project)
        from ..mass_cases import validate_mass_cases
        validate_mass_cases(project)
        from ..propulsion_operating import validate_operating_maps
        from ..design_feedback import validate_feedback_history
        validate_operating_maps(project)
        from ..performance_cases import validate_performance_inputs
        validate_performance_inputs(project)
        from ..mission_performance import validate_mission_inputs
        validate_mission_inputs(project)
        validate_feedback_history(project)
        validate_propulsion(project)
        validate_geometry(geometry_with_defaults(project))
    except (TypeError, ValueError) as exc:
        raise WorkflowProjectError(f"Invalid aircraft geometry: {exc}") from exc


def with_openvsp_defaults(project: Mapping[str, Any]) -> dict[str, Any]:
    """Migrate optional local OpenVSP settings without changing caller state."""
    normalized = deepcopy(dict(project))
    workflow = normalized.get("workflow")
    if isinstance(workflow, dict):
        try:
            workflow["openvsp"] = normalized_settings(workflow.get("openvsp", {}))
        except ValueError as exc:
            raise WorkflowProjectError(str(exc)) from exc
    return normalized


def load_project(path: str | Path) -> dict[str, Any]:
    source = Path(path).expanduser().resolve()
    try:
        contents = source.read_bytes()
    except FileNotFoundError as exc:
        raise WorkflowProjectError(f"Workflow project does not exist: {source}") from exc
    except OSError as exc:
        raise WorkflowProjectError(f"Unable to read workflow project {source}: {exc}") from exc
    return _load_project_snapshot(source, contents)


def _load_project_snapshot(path: Path, contents: bytes) -> dict[str, Any]:
    project = with_openvsp_defaults(geometry_with_defaults(_decode_project(path, contents)))
    project.setdefault("results", {})
    try:
        project = with_configuration_defaults(with_engineering_defaults(project, legacy_key=str(path)))
    except (TypeError, ValueError) as exc:
        raise WorkflowProjectError(f"Invalid engineering conventions: {exc}") from exc
    validate_project(project)
    from ..lineage import refresh
    return refresh(project)


def new_project() -> dict[str, Any]:
    """Return a fresh copy of the controlled integrated baseline."""

    project = with_engineering_defaults(load_project(DEFAULT_PROJECT_PATH), fresh=True)
    project.pop("design_configurations", None)
    project.pop("lineage", None)
    from ..lineage import refresh
    return refresh(with_configuration_defaults(project))


def project_backup_path(path: str | Path) -> Path:
    """Return the rolling backup path used for an existing workflow project."""

    destination = Path(path).expanduser().resolve()
    if destination.suffix:
        return destination.with_name(
            f"{destination.stem}.backup{destination.suffix}"
        )
    return destination.with_name(f"{destination.name}.backup")


def save_project(project: Mapping[str, Any], path: str | Path) -> Path:
    """Validate and atomically save a project, preserving the prior revision."""

    normalized = with_openvsp_defaults(geometry_with_defaults(project))
    try:
        normalized = with_configuration_defaults(with_engineering_defaults(normalized, legacy_key=str(Path(path).expanduser().resolve())))
    except (TypeError, ValueError) as exc:
        raise WorkflowProjectError(f"Invalid engineering conventions: {exc}") from exc
    validate_project(normalized)
    from ..lineage import refresh
    normalized = refresh(normalized)
    destination = Path(path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        payload = encode_document(normalized) if destination.suffix.lower() == ".prism" else yaml.safe_dump(to_builtin(normalized), sort_keys=False, width=100)
        atomic_write(payload, destination, project_backup_path(destination), _load_project_snapshot)
    except (OSError, ValueError) as exc:
        raise WorkflowProjectError(f"Unable to save workflow project {destination}: {exc}") from exc
    return destination


def clear_results(project: Mapping[str, Any]) -> dict[str, Any]:
    updated = deepcopy(dict(project))
    updated["results"] = {}
    return updated


def project_from_aircraft_profile(
    profile_path: str | Path,
    *,
    base: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Seed canonical workflow fields from a shared aircraft profile.

    Aircraft profiles intentionally describe per-tool overrides, while the
    workflow needs one canonical state.  Common variable names are therefore
    mapped explicitly; unmapped profile data remains available to the manual
    tools and is never guessed here.
    """

    project = geometry_with_defaults(base) if base is not None else new_project()
    profile = load_aircraft_profile(profile_path)
    variables = profile["variables"]
    mappings = {
        "mass_kg": ("aircraft", "design_mass_kg"),
        "dry_mass_kg": ("aircraft", "dry_mass_kg"),
        "maximum_takeoff_mass_kg": ("aircraft", "maximum_takeoff_mass_kg"),
        "wing_area_m2": ("wing", "area_m2"),
        "aspect_ratio": ("wing", "aspect_ratio"),
        "quarter_chord_sweep_deg": ("wing", "quarter_chord_sweep_deg"),
        "maximum_lift_coefficient": ("aerodynamics", "maximum_lift_coefficient"),
        "design_altitude_m": ("flight_condition", "altitude_m"),
        "design_mach": ("flight_condition", "mach"),
        "installed_thrust_factor": ("propulsion", "installed_thrust_factor"),
        "fuselage_planform_area_m2": ("aircraft", "fuselage_planform_area_m2"),
    }
    for variable, (section, key) in mappings.items():
        if variable in variables:
            project[section][key] = deepcopy(variables[variable])
    if "mass_kg" in variables and "dry_mass_kg" not in variables:
        project["aircraft"]["dry_mass_kg"] = min(
            float(project["aircraft"]["dry_mass_kg"]),
            float(project["aircraft"]["design_mass_kg"]),
        )
    engine = variables.get("engine")
    if isinstance(engine, Mapping):
        engine_mappings = {
            "name": "name",
            "diameter_mm": "diameter_mm",
            "length_mm": "length_mm",
            "weight_g": "weight_g",
            "max_rpm": "max_rpm",
            "static_thrust_n": "static_thrust_n",
            "egt_c": "egt_c",
            "fuel_consumption_g_min": "fuel_consumption_g_min",
        }
        for source, destination in engine_mappings.items():
            if source in engine:
                project["propulsion"][destination] = deepcopy(engine[source])
    if "bench_thrust_kgf" in variables:
        project["propulsion"]["static_thrust_n"] = float(variables["bench_thrust_kgf"]) * 9.80665
    project["project"]["aircraft_profile"] = str(Path(profile_path).expanduser().resolve())
    project["project"]["name"] = profile["name"]
    project["aircraft"]["operating_mass_kg"] = project["aircraft"]["design_mass_kg"]
    project["results"] = {}
    validate_project(project)
    return project


