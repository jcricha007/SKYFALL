"""Repository-backed engine choices for the integrated workflow."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any, Mapping

from ..drag_budget import EngineProfile, load_engine_profiles, parse_engine_profiles
from .propulsion import engine_count, validate_propulsion
from .model import PACKAGE_ROOT, WorkflowProjectError, validate_project


def _catalog_path(project: Mapping[str, Any]) -> Path:
    try:
        reference = Path(
            str(project["workflow"]["baseline_configs"]["engine_profiles"])
        ).expanduser()
    except (KeyError, TypeError) as exc:
        raise WorkflowProjectError(
            "workflow.baseline_configs.engine_profiles is required."
        ) from exc
    return reference.resolve() if reference.is_absolute() else (PACKAGE_ROOT / reference).resolve()


def load_engine_catalog(project: Mapping[str, Any]) -> tuple[EngineProfile, ...]:
    """Load every selectable engine from the project's repository catalog."""

    return load_engine_profiles(_catalog_path(project))


def engine_names(project: Mapping[str, Any]) -> tuple[str, ...]:
    """Return catalog engine names in their repository order."""

    return tuple(profile.name for profile in load_engine_catalog(project))


def _reference_deck_value(
    profile: EngineProfile,
) -> tuple[float, float]:
    """Return the deck point closest to sea-level static conditions."""

    altitude_index = min(
        range(len(profile.deck_altitudes_m)),
        key=lambda index: abs(profile.deck_altitudes_m[index]),
    )
    mach_index = min(
        range(len(profile.deck_mach)),
        key=lambda index: abs(profile.deck_mach[index]),
    )
    return (
        profile.deck_thrust_n[altitude_index][mach_index],
        profile.deck_fuel_flow_kg_s[altitude_index][mach_index],
    )


def propulsion_values(profile: EngineProfile) -> dict[str, Any]:
    """Translate an engine profile into canonical workflow propulsion values."""

    if profile.static_thrust_n is None or profile.fuel_flow_kg_s is None:
        thrust_n, fuel_flow_kg_s = _reference_deck_value(profile)
        reference_condition = "nearest catalog point to sea-level static"
    else:
        thrust_n = profile.static_thrust_n
        fuel_flow_kg_s = profile.fuel_flow_kg_s
        reference_condition = "published static reference"

    # Installed-basis profiles already include the installation loss. Applying
    # installation_efficiency again would double-derate their thrust.
    installed_factor = (
        1.0
        if profile.thrust_basis == "installed"
        else profile.installation_efficiency
    )
    return {
        "name": profile.name,
        "selected_model": profile.model,
        "source_note": profile.source_note,
        "thrust_basis": profile.thrust_basis,
        "reference_condition": reference_condition,
        "weight_g": profile.mass_kg * 1000.0,
        "diameter_mm": profile.diameter_m * 1000.0,
        "length_mm": profile.length_m * 1000.0,
        "inlet_diameter_mm": None if profile.inlet_diameter_m is None else profile.inlet_diameter_m * 1000.0,
        "max_rpm": profile.max_rpm,
        "static_thrust_n": thrust_n,
        "fuel_consumption_g_min": fuel_flow_kg_s * 60_000.0,
        "egt_c": profile.egt_c,
        "installed_thrust_factor": installed_factor,
        "thrust_uncertainty_fraction": profile.thrust_uncertainty_fraction,
    }


def select_engine(project: Mapping[str, Any], name: str) -> dict[str, Any]:
    """Return a project with one catalog engine fully applied."""

    selected = str(name).strip()
    profiles = load_engine_catalog(project)
    profile = next((item for item in profiles if item.name == selected), None)
    if profile is None:
        choices = ", ".join(item.name for item in profiles)
        raise WorkflowProjectError(
            f"Engine {selected!r} is not in the repository catalog. Choose one of: {choices}."
        )
    updated = deepcopy(dict(project))
    updated["propulsion"].update(propulsion_values(profile))
    updated["propulsion"]["engine_mode"] = "catalog"
    from ..lineage import refresh
    updated = refresh(updated)
    validate_project(updated)
    return updated



def select_custom_engine(project: Mapping[str, Any], name: str | None = None) -> dict[str, Any]:
    """Seed an editable custom engine from current single-engine specs."""
    updated = deepcopy(dict(project))
    updated["propulsion"].update(
        engine_mode="custom", selected_model="calibrated_cycle",
        name=name if name is not None else "Custom engine",
        source_note="User-defined static-spec cycle estimate",
    )
    from ..lineage import refresh
    updated = refresh(updated)
    validate_project(updated)
    return updated


def workflow_engine_profile(project: Mapping[str, Any]) -> EngineProfile:
    """Resolve the selected engine only; return an aggregate performance profile."""
    validate_propulsion(project)
    p = project["propulsion"]
    profile = None
    if p.get("engine_mode", "catalog") == "catalog":
        profile = next((item for item in load_engine_catalog(project) if item.name == p["name"]), None)
        if profile is None:
            raise WorkflowProjectError("Selected catalog engine is unavailable; choose Custom engine mode for your own specifications.")
    if profile is None or profile.model == "calibrated_cycle":
        # Canonical editable values drive both catalog and custom static-spec engines.
        profile = parse_engine_profiles({"engines": [{
            "name": p["name"], "model": "calibrated_cycle",
            "mass_kg": float(p["weight_g"]) / 1000.0,
            "diameter_mm": p["diameter_mm"], "length_mm": p["length_mm"],
            "inlet_diameter_mm": p.get("inlet_diameter_mm"),
            "installation_efficiency": p["installed_thrust_factor"],
            "thrust_uncertainty_fraction": p["thrust_uncertainty_fraction"],
            "source_note": p.get("source_note", "User-defined static-spec cycle estimate"),
            "thrust_basis": "uninstalled", "static_thrust_n": p["static_thrust_n"],
            "fuel_consumption_g_min": p["fuel_consumption_g_min"],
            "max_rpm": p["max_rpm"], "egt_c": p.get("egt_c"),
        }]})[0]
    count = engine_count(project)
    return replace(
        profile, mass_kg=count * profile.mass_kg,
        static_thrust_n=None if profile.static_thrust_n is None else count * profile.static_thrust_n,
        fuel_flow_kg_s=None if profile.fuel_flow_kg_s is None else count * profile.fuel_flow_kg_s,
        deck_thrust_n=tuple(tuple(count * value for value in row) for row in profile.deck_thrust_n),
        deck_fuel_flow_kg_s=tuple(tuple(count * value for value in row) for row in profile.deck_fuel_flow_kg_s),
    )

