"""Single-engine inputs and derived totals for identical-engine installations."""

from __future__ import annotations

import math
from typing import Any, Mapping


def engine_count(project: Mapping[str, Any]) -> int:
    value = project["propulsion"].get("engine_count", 1)
    if isinstance(value, bool) or value not in (1, 2):
        raise ValueError("propulsion.engine_count must be 1 or 2.")
    return int(value)


def effective_duct_diameter_m(project: Mapping[str, Any]) -> float:
    """Resolve the passage diameter without overwriting the saved manual value."""
    settings = project["propulsion"]
    use_motor = settings.get("use_motor_inlet_diameter", False)
    if not isinstance(use_motor, bool):
        raise ValueError("Use motor inlet diameter must be true or false.")
    key = "inlet_diameter_mm" if use_motor else "duct_diameter_m"
    try:
        value = float(settings[key])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Enter a motor inlet diameter in mm or uncheck Use motor inlet diameter and enter a manual diameter.") from exc
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"propulsion.{key} must be finite and greater than zero.")
    return value / 1000.0 if use_motor else value


def validate_propulsion(project: Mapping[str, Any]) -> None:
    settings = project["propulsion"]
    engine_count(project)
    effective_duct_diameter_m(project)
    inlet = settings.get("inlet_diameter_mm")
    if inlet is not None:
        inlet = float(inlet)
        if not math.isfinite(inlet) or inlet <= 0:
            raise ValueError("Motor inlet diameter must be finite and greater than zero.")
        if inlet > float(settings["diameter_mm"]):
            raise ValueError("Motor inlet diameter cannot exceed engine overall diameter.")
    if settings.get("engine_mode", "catalog") not in {"catalog", "custom"}:
        raise ValueError("propulsion.engine_mode must be catalog or custom.")
    if not str(settings.get("name", "")).strip():
        raise ValueError("propulsion.name cannot be blank.")
    for key in ("diameter_mm", "length_mm", "weight_g", "max_rpm",
                "static_thrust_n", "fuel_consumption_g_min", "duct_diameter_m",
                "installed_thrust_factor"):
        try:
            value = float(settings[key])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"propulsion.{key} must be numeric.") from exc
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"propulsion.{key} must be finite and greater than zero.")
    uncertainty = float(settings.get("thrust_uncertainty_fraction", 0.10))
    if not math.isfinite(uncertainty) or not 0 <= uncertainty < 1:
        raise ValueError("propulsion.thrust_uncertainty_fraction must be from 0 up to 1.")
    if float(settings["installed_thrust_factor"]) > 1:
        raise ValueError("propulsion.installed_thrust_factor cannot exceed 1.")
    if settings.get("egt_c") is not None:
        if not math.isfinite(float(settings["egt_c"])) or float(settings["egt_c"]) <= -273.15:
            raise ValueError("propulsion.egt_c must be finite and above absolute zero.")


def installation_totals(project: Mapping[str, Any]) -> dict[str, float | int]:
    """Keep saved engine specs per engine; never write scaled totals back."""
    validate_propulsion(project)
    count = engine_count(project)
    settings = project["propulsion"]
    return {
        "engine_count": count,
        "static_thrust_n": count * float(settings["static_thrust_n"]),
        "installed_static_thrust_n": count * float(settings["static_thrust_n"])
        * float(settings["installed_thrust_factor"]),
        "fuel_consumption_g_min": count * float(settings["fuel_consumption_g_min"]),
        "engine_mass_kg": count * float(settings["weight_g"]) / 1000.0,
    }

