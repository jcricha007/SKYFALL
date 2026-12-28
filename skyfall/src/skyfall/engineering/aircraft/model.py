"""Immutable aircraft snapshots bridged to the existing workflow inputs.

The workflow owns parametric inputs in this transition phase. Derived model
records never become a second editable parameter source.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import json
import math
from uuid import UUID, uuid5

from ..conventions.frames import RigidTransform, GEOMETRY_FRAME


@dataclass(frozen=True)
class GeometryDefinition:
    kind: str
    source_paths: tuple[str, ...]
    parameters_json: str
    curve_names: tuple[str, ...]
    bounds_m: tuple[tuple[float, float, float], tuple[float, float, float]] | None

    @property
    def parameters(self):
        return json.loads(self.parameters_json)


@dataclass(frozen=True)
class Component:
    id: str
    slot: str
    name: str
    category: str
    role: str
    parent_id: str | None
    placement: RigidTransform
    geometry: GeometryDefinition
    mass_kg: float | None = None
    material: str | None = None

    def __post_init__(self):
        UUID(self.id)
        if self.parent_id is not None:
            UUID(self.parent_id)
        if not self.name.strip():
            raise ValueError("Component name cannot be empty.")
        if self.mass_kg is not None and (not math.isfinite(self.mass_kg) or self.mass_kg < 0):
            raise ValueError("Component mass must be finite and nonnegative, or unknown.")


@dataclass(frozen=True)
class AircraftModel:
    project_id: str
    name: str
    configuration_id: str
    configuration_name: str
    components: tuple[Component, ...]
    references_json: str
    workflow_json: str

    def __post_init__(self):
        UUID(self.project_id)
        UUID(self.configuration_id)
        identifiers = {item.id for item in self.components}
        if len(identifiers) != len(self.components):
            raise ValueError("Duplicate active component IDs.")
        for component in self.components:
            if component.parent_id is not None and component.parent_id not in identifiers:
                raise ValueError(f"Missing component parent: {component.slot}")

    def to_workflow(self):
        """Return captured baseline inputs; edits cannot mutate this model."""
        return json.loads(self.workflow_json)

    def component(self, slot):
        return next(item for item in self.components if item.slot == slot)

    def with_parameter(self, path, value):
        """Edit captured inputs, validate and regenerate the shared model."""
        from .configurations import _lookup
        project = self.to_workflow()
        node, key = _lookup(project, path)
        if self.configuration_name == "baseline":
            node[key] = value
        else:
            item = next(item for item in project["design_configurations"]["items"] if item["name"] == self.configuration_name)
            item["overrides"][path] = value
        from ..lineage import refresh
        return from_workflow(refresh(project), configuration=self.configuration_name)

    def with_component_label(self, slot, name):
        project = self.to_workflow()
        component = self.component(slot)
        registry = project["engineering"]["component_slots"]
        registry.setdefault(slot, {"id": component.id, "name": component.name})["name"] = name
        return from_workflow(project, configuration=self.configuration_name)

    def to_document(self):
        records = []
        for component in self.components:
            geometry = component.geometry
            records.append({
                "id": component.id, "slot": component.slot, "name": component.name,
                "category": component.category, "role": component.role, "parent_id": component.parent_id,
                "mass_kg": component.mass_kg, "material": component.material,
                "placement": {"frame": GEOMETRY_FRAME, "translation_m": list(component.placement.translation_m),
                              "quaternion_wxyz": list(component.placement.quaternion_wxyz)},
                "geometry": {"kind": geometry.kind, "source_paths": list(geometry.source_paths),
                             "parameters": geometry.parameters, "curve_names": list(geometry.curve_names),
                             "bounds_m": geometry.bounds_m, "curve_coordinate_frame": GEOMETRY_FRAME},
            })
        return {"schema_version": 1, "application": "PRISM", "project_id": self.project_id,
                "name": self.name, "configuration": {"id": self.configuration_id, "name": self.configuration_name},
                "references": json.loads(self.references_json), "components": records}


def _slot(curve):
    name, category = curve.name, curve.category
    side = name.rsplit(".", 1)[-1]
    if category in {"wing", "cutout", "horizontal_tail", "control_surface"} and side in {"left", "right"}:
        if category == "control_surface":
            return "control.wing." + side
        return ("wing" if category == "cutout" else category) + "." + side
    if category == "vertical_tail":
        ordinal = name.split(".")[1]
        return "vertical_tail." + {"left": "1", "right": "2"}.get(ordinal, ordinal)
    if category == "engine":
        return "engine.2" if name.startswith("engine_right.") else "engine.1"
    if category == "datum":
        return "reference.datum"
    if category in {"fuselage", "inlet", "aerospike"}:
        return category
    return name.split(".", 1)[0]


def _source_paths(slot):
    if slot.startswith("control."):
        return ("geometry.control_surfaces." + slot.split(".")[1],)
    if slot.startswith("wing."):
        return ("wing", "geometry.wing")
    if slot.startswith("horizontal_tail."):
        return ("geometry.horizontal_tail",)
    if slot.startswith("vertical_tail."):
        return ("geometry.vertical_tail",)
    if slot.startswith("engine."):
        return ("propulsion", "geometry.propulsion")
    if slot == "fuselage":
        return ("aircraft", "geometry.fuselage", "geometry.nose")
    if slot in {"inlet", "aerospike"}:
        return ("geometry.inlet", "geometry.nose")
    if slot.startswith("reference."):
        return ("geometry.coordinate_system",)
    return ("geometry",)  # Full inherited definition for optional installation geometry.


def model_from_geometry(project, geometry, *, configuration_name="baseline", baseline=None):
    """Construct typed records from already-generated geometry; never regenerate it."""
    from ..integrated.model import to_builtin
    registry = project["engineering"]["component_slots"]
    project_id = project["engineering"]["project_id"]
    groups = defaultdict(list)
    for curve in geometry.curves:
        groups[_slot(curve)].append(curve)
    identifiers = {slot: registry.get(slot, {}).get("id", str(uuid5(UUID(project_id), slot))) for slot in groups}
    components = []
    for slot, curves in groups.items():
        points = [point for curve in curves for point in curve.points_m]
        low = tuple(min(point[axis] for point in points) for axis in range(3))
        high = tuple(max(point[axis] for point in points) for axis in range(3))
        center = tuple((a+b)/2 for a, b in zip(low, high))
        paths = _source_paths(slot)
        parameters = {}
        for path in paths:
            node = project
            for part in path.split("."):
                node = node.get(part, {})
            parameters[path] = to_builtin(node)
        entry = registry.get(slot, {})
        mass = entry.get("mass_kg")
        if mass is None and slot.startswith("engine."):
            mass = float(project["propulsion"]["weight_g"]) / 1000
        parent_slot = slot.removeprefix("control.") if slot.startswith("control.") else None
        components.append(Component(
            id=identifiers[slot], slot=slot, name=entry.get("name", slot), category=curves[0].category,
            role="reference" if curves[0].category in {"keepout", "datum"} else "physical",
            parent_id=identifiers.get(parent_slot), placement=RigidTransform(center),
            geometry=GeometryDefinition("parametric_wireframe", paths, json.dumps(parameters, allow_nan=False),
                                        tuple(curve.name for curve in curves), (low, high)),
            mass_kg=mass, material=entry.get("material"),
        ))
    # Tail control regions are embedded in parent panel curves, not separate wireframes.
    for prefix, settings in geometry.metadata.get("tail_controls", {}).items():
        ordinal = prefix.split(".")[1]
        parent_slot = "vertical_tail." + {"left": "1", "right": "2"}.get(ordinal, ordinal)
        if parent_slot not in identifiers:
            continue
        slot = "control." + parent_slot
        entry = registry.get(slot, {})
        parent = next(c for c in components if c.slot == parent_slot)
        components.append(Component(
            entry.get("id", str(uuid5(UUID(project_id), slot))), slot, entry.get("name", slot),
            "control_surface", "physical", parent.id, parent.placement,
            GeometryDefinition("embedded_control_region", ("geometry.control_surfaces.vertical_tail",),
                               json.dumps(to_builtin(settings), allow_nan=False), (), None),
            entry.get("mass_kg"), entry.get("material"),
        ))
    configuration = next(item for item in project["design_configurations"]["items"] if item["name"] == configuration_name)
    return AircraftModel(project_id, str(project["project"]["name"]), configuration["id"], configuration_name,
                         tuple(components), json.dumps(to_builtin(geometry.metadata["reference_quantities"]), allow_nan=False),
                         json.dumps(to_builtin(project if baseline is None else baseline), allow_nan=False))


def from_workflow(project, *, configuration="baseline"):
    from ..integrated.model import validate_project
    from ..integrated.geometry import build_aircraft_geometry
    from ..conventions.identity import with_engineering_defaults
    from .configurations import with_configuration_defaults, resolve_configuration
    normalized = with_configuration_defaults(with_engineering_defaults(project))
    effective = resolve_configuration(normalized, configuration)
    validate_project(effective)
    geometry = build_aircraft_geometry(effective)
    return model_from_geometry(effective, geometry, configuration_name=configuration, baseline=normalized)
