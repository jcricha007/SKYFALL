"""Content revisions and conservative dependency validity for derived results."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path

from . import __version__
from .runtime import RESOURCE_ROOT

# This contract follows adapters.py reads, not the pathway's display-only
# consumes labels. Broad sections are conservative until adapters expose exact
# requests in Phase 1.6. Identity/display labels are deliberately absent.
DEPENDENCIES = {
    "constraint_mission": ("aircraft", "wing", "flight_condition", "mission", "propulsion", "aerodynamics", "workflow.maximum_dynamic_pressure_pa"),
    "lift_area": ("aircraft", "wing", "flight_condition", "aerodynamics"),
    "wing_sizing": ("aircraft", "wing", "flight_condition", "aerodynamics", "geometry.wing"),
    "drag_budget": ("aircraft", "flight_condition", "mission", "aerodynamics", "propulsion"),
    "transonic_sizing": ("aircraft", "wing", "flight_condition", "mission", "aerodynamics"),
    "transonic_feasibility": ("aircraft", "flight_condition", "mission", "propulsion", "aerodynamics"),
    "mass_properties": ("aircraft", "mass_properties"),
    "tvc_sizing": ("aircraft", "mass_properties", "propulsion"),
    "vtol_transition": ("aircraft", "wing", "flight_condition", "aerodynamics", "propulsion", "mass_properties"),
    "nozzle": ("flight_condition", "nozzle"),
}
UPSTREAM = {"tvc_sizing": ("mass_properties",), "vtol_transition": ("mass_properties",)}
DESIGN_SECTIONS = ("project", "aircraft", "wing", "geometry", "flight_condition", "mission",
                   "aerodynamics", "propulsion", "mass_properties", "controls", "nozzle",
                   "workflow", "design_configurations", "artifact_references")


def digest(value):
    from .integrated.model import to_builtin
    text = json.dumps(to_builtin(value), sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _value(project, path):
    node = project
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return {"missing": True}
        node = node[part]
    return node


def file_fingerprint(path):
    try:
        hash_value = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                hash_value.update(chunk)
        return {"sha256": hash_value.hexdigest()}
    except OSError as exc:
        return {"unavailable": type(exc).__name__}


def input_fingerprints(project, paths, *, stage_id=None, file_inputs=()):
    fields = {path: digest(_value(project, path)) for path in paths}
    files = {}
    if stage_id and stage_id != "mass_properties":
        reference = project.get("workflow", {}).get("baseline_configs", {}).get(stage_id)
        if reference:
            path = Path(str(reference)).expanduser()
            path = path if path.is_absolute() else RESOURCE_ROOT / path
            files["baseline_config"] = {"path": str(path.resolve()), **file_fingerprint(path)}
    if stage_id in {"mass_properties", "tvc_sizing", "vtol_transition"}:
        reference = project.get("mass_properties", {}).get("layout_file")
        if reference:
            path = Path(str(reference)).expanduser()
            path = path if path.is_absolute() else RESOURCE_ROOT / path
            files["mass_layout"] = {"path": str(path.resolve()), **file_fingerprint(path)}
    for reference in file_inputs:
        path = Path(reference).expanduser()
        files[str(path)] = file_fingerprint(path)
    return {"fields": fields, "files": files}


def _receipt(project, paths, stage_id=None, file_inputs=()):
    fingerprints = input_fingerprints(project, paths, stage_id=stage_id, file_inputs=file_inputs)
    return {"contract_version": 1, "tool_version": __version__, "dependencies": list(paths),
            "project_id": project.get("engineering", {}).get("project_id"),
            "file_inputs": list(file_inputs),
            "fingerprints": fingerprints, "validity_fingerprint": digest(fingerprints),
            "source_revision": project.get("lineage", {}).get("revision", 0)}


def refresh(project):
    """Copy state, advance content revision if needed, and assess stored receipts."""
    updated = deepcopy(dict(project))
    lineage = updated.setdefault("lineage", {"schema_version": 1, "revision": 0, "artifacts": {}})
    if not isinstance(lineage, dict) or lineage.get("schema_version") != 1:
        raise ValueError("Unsupported lineage schema.")
    if type(lineage.get("revision")) is not int or lineage["revision"] < 0:
        raise ValueError("Lineage revision must be a nonnegative integer.")
    artifacts = lineage.setdefault("artifacts", {})
    if not isinstance(artifacts, dict):
        raise ValueError("Lineage artifacts must be a mapping.")
    design = {key: updated.get(key) for key in DESIGN_SECTIONS}
    for extension in ('mass_cases', 'propulsion_operating', 'design_feedback', 'performance_inputs'):
        if extension in updated:
            design[extension] = updated[extension]
    design["external_inputs"] = {stage: input_fingerprints(updated, (), stage_id=stage)["files"] for stage in DEPENDENCIES}
    design["artifact_inputs"] = {key: input_fingerprints(updated, (), file_inputs=value["lineage"].get("file_inputs", []))["files"]
                                 for key, value in artifacts.items()
                                 if isinstance(value, dict) and isinstance(value.get("lineage"), dict)}
    current = digest(design)
    prior = lineage.get("design_fingerprint")
    if prior is not None and prior != current:
        lineage["revision"] += 1
    lineage["design_fingerprint"] = current
    artifacts = lineage.setdefault("artifacts", {})
    if not isinstance(artifacts, dict):
        raise ValueError("Lineage artifacts must be a mapping.")
    results = updated.get("results", {})
    if not isinstance(results, dict):
        raise ValueError("Results must be a mapping.")
    records = [(key, result, key if key in DEPENDENCIES else None)
               for key, result in results.items()]
    records += [(key, result, None) for key, result in artifacts.items()]
    for key, result, stage_id in records:
        if not isinstance(result, dict):
            raise ValueError("Derived records must be mappings.")
        receipt = result.get("lineage")
        if receipt is None:
            result["freshness"] = "unverified"
            result["stale_reasons"] = ["No dependency receipt (legacy result)."]
            continue
        if not isinstance(receipt, dict) or receipt.get("contract_version") != 1:
            raise ValueError("Unsupported result dependency receipt.")
        paths = receipt.get("dependencies")
        if not isinstance(paths, list) or not all(isinstance(path, str) for path in paths):
            raise ValueError("Invalid result dependency paths.")
        old = receipt.get("fingerprints", {})
        if not isinstance(old, dict) or not isinstance(old.get("fields"), dict) or not isinstance(old.get("files"), dict):
            raise ValueError("Invalid stored dependency fingerprints.")
        file_inputs = receipt.get("file_inputs", [])
        if not isinstance(file_inputs, list) or not all(isinstance(path, str) for path in file_inputs):
            raise ValueError("Invalid file input dependencies.")
        current_inputs = input_fingerprints(updated, paths, stage_id=stage_id, file_inputs=file_inputs)
        reasons = [path for path in paths if old.get("fields", {}).get(path) != current_inputs["fields"][path]]
        if old.get("files", {}) != current_inputs["files"]:
            reasons.append("External input file changed or became unavailable.")
        if receipt.get("tool_version") != __version__:
            reasons.append("Tool version changed.")
        if receipt.get("project_id") != updated.get("engineering", {}).get("project_id"):
            reasons.append("Project identity changed.")
        if receipt.get("validity_fingerprint") != digest(old):
            reasons.append("Stored fingerprint is inconsistent.")
        result["freshness"] = "stale" if reasons else "current"
        result["stale_reasons"] = reasons
    for stage, upstream in UPSTREAM.items():
        result = updated.get("results", {}).get(stage)
        if not result:
            continue
        for source in upstream:
            other = updated.get("results", {}).get(source)
            if other and (other.get("freshness") != "current" or other.get("status") not in {"complete", "warning"}):
                result["freshness"] = "stale"
                result.setdefault("stale_reasons", []).append(f"Upstream result {source} is not current.")
    return updated


def record_stage(project, stage_id, *, input_fingerprint, input_revision):
    updated = refresh(project)
    result = updated["results"][stage_id]
    result["lineage"] = _receipt(updated, DEPENDENCIES[stage_id], stage_id)
    result["lineage"]["input_fingerprint"] = input_fingerprint
    result["lineage"]["settled_revision"] = result["lineage"]["source_revision"]
    result["lineage"]["source_revision"] = input_revision
    return refresh(updated)


def record_artifact(project, key, dependencies, *, file_inputs=()):
    """Register an input-validity receipt; this does not create or cache files."""
    if not isinstance(key, str) or not key.strip() or not dependencies or not all(isinstance(p, str) for p in dependencies):
        raise ValueError("Artifact key and dependency paths are required.")
    updated = refresh(project)
    if not all(Path(path).is_absolute() for path in file_inputs):
        raise ValueError("Artifact file inputs require absolute paths.")
    updated["lineage"]["artifacts"][key] = {"lineage": _receipt(updated, dependencies, file_inputs=[str(path) for path in file_inputs])}
    return refresh(updated)


def can_reuse_result(project, stage_id):
    result = refresh(project).get("results", {}).get(stage_id, {})
    return result.get("status") in {"complete", "warning"} and result.get("freshness") == "current"


def summary(project):
    state = refresh(project)
    return {"schema_version": 1, "revision": state["lineage"]["revision"],
            "design_fingerprint": state["lineage"]["design_fingerprint"],
            "results": {key: {"status": value.get("status"), "freshness": value.get("freshness"),
                               "stale_reasons": value.get("stale_reasons", [])}
                        for key, value in state.get("results", {}).items()},
            "artifacts": state["lineage"]["artifacts"]}

