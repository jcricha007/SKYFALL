"""Named parameter overrides over one authoritative workflow baseline."""

from copy import deepcopy
from collections.abc import Mapping
from uuid import UUID, uuid4, uuid5
import math


NULLABLE_NUMERIC_PARAMETERS = frozenset({"propulsion.egt_c", "geometry.fuselage.shape_exponent_override"})

def with_configuration_defaults(project):
    result = deepcopy(dict(project))
    result.setdefault("design_configurations", {
        "schema_version": 1,
        "items": [{"id": str(uuid5(UUID(result["engineering"]["project_id"]), "configuration.baseline")),
                   "name": "baseline", "overrides": {}}],
    })
    validate_configurations(result)
    return result


def _lookup(project, path):
    if not isinstance(path, str) or path.split(".")[0] not in {
        "aircraft", "wing", "geometry", "propulsion", "flight_condition", "mission",
        "aerodynamics", "mass_properties", "controls", "nozzle",
    } or path.startswith("geometry.coordinate_system"):
        raise ValueError(f"Unsupported configuration parameter: {path!r}")
    node = project
    parts = path.split(".")
    for part in parts[:-1]:
        if not isinstance(node, Mapping) or part not in node:
            raise ValueError(f"Unknown configuration parameter: {path}")
        node = node[part]
    if not isinstance(node, Mapping) or parts[-1] not in node:
        raise ValueError(f"Unknown configuration parameter: {path}")
    old = node[parts[-1]]
    if isinstance(old, (dict, list, tuple)):
        raise ValueError(f"Override an individual scalar field, not a section: {path}")
    return node, parts[-1]


def validate_configurations(project):
    if "design_configurations" not in project:
        return
    data = project["design_configurations"]
    if not isinstance(data, Mapping) or data.get("schema_version") != 1:
        raise ValueError("Unsupported design configuration schema.")
    items = data.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("Design configurations require a nonempty items list.")
    names, ids = set(), set()
    for item in items:
        if not isinstance(item, Mapping):
            raise ValueError("Each configuration must be a mapping.")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip() or name in names:
            raise ValueError("Configuration names must be nonempty and unique.")
        try:
            identifier = UUID(item["id"])
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise ValueError("Configuration IDs must be UUID strings.") from exc
        if identifier in ids:
            raise ValueError("Configuration IDs must be unique.")
        overrides = item.get("overrides")
        if not isinstance(overrides, Mapping):
            raise ValueError("Configuration overrides must be a mapping.")
        for path, value in overrides.items():
            node, key = _lookup(project, path)
            old = node[key]
            if path in NULLABLE_NUMERIC_PARAMETERS:
                if value is not None and (type(value) not in (int, float) or not math.isfinite(value)):
                    raise ValueError(f"Expected a finite number or blank for {path}.")
                continue
            if isinstance(value, (dict, list, tuple)):
                raise ValueError("Configuration overrides must be scalar values.")
            if isinstance(old, bool) and not isinstance(value, bool):
                raise ValueError(f"Expected a boolean for {path}.")
            if isinstance(old, str) and not isinstance(value, str):
                raise ValueError(f"Expected text for {path}.")
            if isinstance(old, (int, float)) and not isinstance(old, bool):
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                    raise ValueError(f"Expected a finite number for {path}.")
        if name == "baseline" and overrides:
            raise ValueError("The baseline configuration must have no overrides.")
        names.add(name)
        ids.add(identifier)
    if "baseline" not in names:
        raise ValueError("The baseline configuration is required.")


def add_configuration(project, name, overrides):
    """Return a new project, leaving the baseline and caller state untouched."""
    from ..integrated.model import validate_project
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Configuration name must be nonempty text.")
    result = with_configuration_defaults(project)
    if any(item["name"] == name for item in result["design_configurations"]["items"]):
        raise ValueError(f"Configuration already exists: {name}")
    result["design_configurations"]["items"].append({
        "id": str(uuid4()),
        "name": name, "overrides": deepcopy(dict(overrides)),
    })
    validate_configurations(result)
    validate_project(resolve_configuration(result, name))
    return result


def resolve_configuration(project, name="baseline"):
    """Resolve one variant into standalone state without silently selecting it in the GUI."""
    validate_configurations(project)
    result = deepcopy(dict(project))
    items = result.get("design_configurations", {}).get("items", [])
    item = next((item for item in items if item["name"] == name), None)
    if item is None:
        raise ValueError(f"Unknown configuration: {name}")
    for path, value in item["overrides"].items():
        node, key = _lookup(result, path)
        node[key] = deepcopy(value)
    if item["overrides"]:
        result["results"] = {}
    return result


def update_configuration(project, name, overrides, *, new_name=None):
    """Replace a variant's overrides/name without changing its stable identity."""
    from ..integrated.model import validate_project
    result = with_configuration_defaults(project)
    if name == "baseline":
        raise ValueError("Edit baseline parameters in Design State.")
    item = next((item for item in result["design_configurations"]["items"] if item["name"] == name), None)
    if item is None:
        raise ValueError(f"Unknown configuration: {name}")
    item["name"] = name if new_name is None else new_name
    item["overrides"] = deepcopy(dict(overrides))
    validate_configurations(result)
    validate_project(resolve_configuration(result, item["name"]))
    return result


def remove_configuration(project, name):
    """Remove a named variant; baseline and captured job requests remain intact."""
    from ..integrated.model import validate_project
    result = with_configuration_defaults(project)
    if name == "baseline":
        raise ValueError("The baseline configuration cannot be deleted.")
    items = result["design_configurations"]["items"]
    if not any(item["name"] == name for item in items):
        raise ValueError(f"Unknown configuration: {name}")
    identifier = next(item['id'] for item in items if item['name'] == name)
    result["design_configurations"]["items"] = [item for item in items if item["name"] != name]
    for extension in ('mass_cases', 'propulsion_operating', 'performance_inputs', 'mission_inputs'):
        if extension in result:
            result[extension]['configurations'].pop(identifier, None)
    validate_project(result)
    return result


