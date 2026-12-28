"""Persisted project identities and reserved component slots.

Slots reserve IDs even when geometry is disabled; they are not an active
component inventory. Phase 1.3 will attach actual components to these IDs.
"""

from __future__ import annotations

from copy import deepcopy
from collections.abc import Mapping
from uuid import UUID, uuid4, uuid5

import numpy as np

from .frames import GEOMETRY_FRAME, BODY_FRAME
from .units import SI_UNITS, unit_definition

NAMESPACE = UUID("1d56ea8f-14a7-4d4a-9fda-5ae9619d41b9")
COMPONENT_SLOTS = (
    "fuselage", "wing.left", "wing.right", "horizontal_tail.left", "horizontal_tail.right",
    "vertical_tail.1", "vertical_tail.2", "engine.1", "engine.2", "inlet", "duct", "keepout",
    "control.wing.left", "control.wing.right", "control.horizontal_tail.left",
    "control.horizontal_tail.right", "control.vertical_tail.1", "control.vertical_tail.2",
)
CONVENTIONS = {
    "units": dict(SI_UNITS),
    "geometry_frame": GEOMETRY_FRAME,
    "body_frame": BODY_FRAME,
    "origin": "nose_centerline",
    "rotation": "active_local_to_parent_quaternion_wxyz",
}


def with_engineering_defaults(project: Mapping, *, legacy_key: str | None = None,
                              fresh: bool = False) -> dict:
    """Copy and normalize metadata, preserving existing identities.

    Legacy files get deterministic IDs from their source path until saved.
    New projects always receive a fresh project ID. Reopening saved metadata
    preserves IDs even after moving a file or renaming a component.
    """
    normalized = deepcopy(dict(project))
    existing = normalized.get("engineering", {})
    if not isinstance(existing, Mapping):
        raise ValueError("engineering must be a mapping.")
    engineering = {} if fresh else deepcopy(dict(existing))
    engineering.setdefault("schema_version", 1)
    engineering.setdefault("project_id", str(uuid5(NAMESPACE, legacy_key)) if legacy_key else str(uuid4()))
    engineering.setdefault("conventions", deepcopy(CONVENTIONS))
    engineering.setdefault("display_units", {"length": "m", "mass": "kg", "angle": "deg"})
    engineering.setdefault("moment_reference", {"frame": GEOMETRY_FRAME, "point_m": [0.0, 0.0, 0.0]})
    slots = engineering.setdefault("component_slots", {})
    if not isinstance(slots, dict):
        raise ValueError("engineering.component_slots must be a mapping.")
    project_uuid = _uuid(engineering["project_id"])
    for slot in COMPONENT_SLOTS:
        slots.setdefault(slot, {"id": str(uuid5(project_uuid, slot)), "name": slot})
    normalized["engineering"] = engineering
    validate_engineering(normalized)
    return normalized


def _uuid(value) -> UUID:
    if not isinstance(value, str):
        raise ValueError("Identity must be a UUID string.")
    try:
        return UUID(value)
    except ValueError as exc:
        raise ValueError(f"Invalid UUID: {value!r}") from exc


def validate_engineering(project: Mapping) -> None:
    """Validate metadata when present; accept unmodified legacy project state."""
    if "engineering" not in project:
        return
    engineering = project["engineering"]
    if not isinstance(engineering, Mapping):
        raise ValueError("engineering must be a mapping.")
    if engineering.get("schema_version") != 1:
        raise ValueError("Unsupported engineering schema version.")
    project_id = _uuid(engineering.get("project_id"))
    if engineering.get("conventions") != CONVENTIONS:
        raise ValueError("Unsupported engineering units, frames, origin, or rotation convention.")
    geometry = project.get("geometry", {})
    if not isinstance(geometry, Mapping):
        raise ValueError("geometry must be a mapping.")
    coordinate = geometry.get("coordinate_system", {})
    expected = {"origin": "nose_centerline", "x_axis": "aft", "y_axis": "right", "z_axis": "up", "units": "m"}
    if coordinate and coordinate != expected:
        raise ValueError("The inherited geometry requires nose origin and X aft/Y right/Z up.")
    display = engineering.get("display_units")
    if not isinstance(display, Mapping):
        raise ValueError("display_units must be a mapping.")
    for dimension, unit in display.items():
        if dimension not in SI_UNITS or unit_definition(unit)[0] != dimension:
            raise ValueError(f"Invalid display unit for {dimension}: {unit!r}")
    reference = engineering.get("moment_reference")
    if not isinstance(reference, Mapping) or reference.get("frame") not in (GEOMETRY_FRAME, BODY_FRAME):
        raise ValueError("Moment reference must have an explicit supported frame.")
    point = np.asarray(reference.get("point_m"), dtype=float)
    if point.shape != (3,) or not np.all(np.isfinite(point)):
        raise ValueError("Moment reference requires three finite coordinates in meters.")
    slots = engineering.get("component_slots")
    if not isinstance(slots, Mapping) or not set(COMPONENT_SLOTS).issubset(slots):
        raise ValueError("Missing reserved component identities.")
    seen = {project_id}
    for slot, entry in slots.items():
        if not isinstance(entry, Mapping) or not isinstance(entry.get("name"), str) or not entry["name"].strip():
            raise ValueError(f"Invalid component label for {slot}.")
        identifier = _uuid(entry.get("id"))
        if identifier in seen:
            raise ValueError("Project/component identities must be unique.")
        seen.add(identifier)
