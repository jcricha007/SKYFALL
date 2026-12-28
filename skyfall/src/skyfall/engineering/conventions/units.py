"""Explicit SI conversions. Unit labels are required at integration boundaries."""

from __future__ import annotations

import math
import numpy as np

# dimension, multiplier to SI; angles are radians at new API boundaries.
UNITS = {
    "m": ("length", 1.0), "mm": ("length", 0.001),
    "cm": ("length", 0.01), "in": ("length", 0.0254),
    "ft": ("length", 0.3048),
    "kg": ("mass", 1.0), "g": ("mass", 0.001), "lb": ("mass", 0.45359237),
    "s": ("time", 1.0), "ms": ("time", 0.001), "min": ("time", 60.0),
    "Hz": ("frequency", 1.0), "kHz": ("frequency", 1000.0),
    "rad": ("angle", 1.0), "deg": ("angle", math.pi / 180),
    "m2": ("area", 1.0), "mm2": ("area", 1e-6), "ft2": ("area", 0.3048**2),
    "m3": ("volume", 1.0), "mm3": ("volume", 1e-9),
    "kg/s": ("mass_flow", 1.0),
    "Pa": ("pressure", 1.0), "W": ("power", 1.0),
    "J": ("energy", 1.0), "rad/s": ("angular_velocity", 1.0), "deg/s": ("angular_velocity", math.pi / 180),
    "m/s2": ("acceleration", 1.0), "m/s": ("velocity", 1.0),
    "N": ("force", 1.0), "lbf": ("force", 4.4482216152605),
    "N*m": ("torque", 1.0), "N*mm": ("torque", .001),
    "kg*m2": ("inertia", 1.0), "g*mm2": ("inertia", 1e-9),
    "kg/m3": ("density", 1.0), "g/cm3": ("density", 1000.0),
}
SI_UNITS = {"length": "m", "mass": "kg", "time": "s", "angle": "rad",
            "area": "m2", "volume": "m3", "force": "N", "inertia": "kg*m2", "density": "kg/m3"}
# Derived analysis quantities do not change the persisted schema-1 project convention.
ANALYSIS_SI_UNITS = {"velocity": "m/s", "energy": "J", "angular_velocity": "rad/s", "torque": "N*m", "mass_flow": "kg/s", "pressure": "Pa", "power": "W", "acceleration": "m/s2", "frequency": "Hz"}


def unit_definition(unit: str) -> tuple[str, float]:
    try:
        return UNITS[unit]
    except (KeyError, TypeError) as exc:
        raise ValueError(f"Unsupported unit: {unit!r}") from exc


def convert(value, source_unit: str, target_unit: str):
    """Convert a finite scalar or numeric array between compatible units."""
    dimension, factor = unit_definition(source_unit)
    target_dimension, target_factor = unit_definition(target_unit)
    if dimension != target_dimension:
        raise ValueError(f"Incompatible units: {source_unit} and {target_unit}")
    array = np.asarray(value, dtype=float)
    if not np.all(np.isfinite(array)):
        raise ValueError("Quantity must contain finite numbers.")
    result = array * (factor / target_factor)
    if not np.all(np.isfinite(result)):
        raise ValueError("Converted quantity is out of range.")
    return float(result) if result.ndim == 0 else result


def to_si(value, unit: str, *, dimension: str):
    actual, _ = unit_definition(unit)
    if actual != dimension:
        raise ValueError(f"Expected {dimension}, got {actual} ({unit}).")
    return convert(value, unit, (SI_UNITS | ANALYSIS_SI_UNITS)[dimension])

