"""Versioned, JSON-serializable boundaries for independently developed tools."""

from dataclasses import dataclass, asdict
import hashlib
import json
import math
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Protocol
from uuid import UUID, uuid4

from .conventions.frames import FRAME_AXES
from .conventions.units import unit_definition

SCHEMA_VERSION = 1


def _version(document):
    if not isinstance(document, dict) or type(document.get("schema_version")) is not int or document["schema_version"] != SCHEMA_VERSION:
        raise ValueError("Unsupported analysis contract schema.")
    json.dumps(document, allow_nan=False)


def _uuid(value):
    if not isinstance(value, str):
        raise ValueError("Expected a UUID string.")
    UUID(value)


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected nonempty text.")


def quantity(value, unit, frame=None):
    result = {"value": value, "unit": unit}
    if frame is not None:
        result["frame"] = frame
    validate_quantity(result)
    return result


def validate_quantity(value):
    if not isinstance(value, dict) or "value" not in value:
        raise ValueError("Quantities require value and unit.")
    if value.get("unit") != "1":
        unit_definition(value.get("unit"))
    numbers = value["value"] if isinstance(value["value"], list) else [value["value"]]
    if not numbers or not all(type(x) in (int, float) and math.isfinite(x) for x in numbers):
        raise ValueError("Quantity values must be finite numeric scalars or vectors.")
    if isinstance(value["value"], list) and (len(numbers) != 3 or value.get("frame") not in FRAME_AXES):
        raise ValueError("Vector quantities require three values and an explicit supported frame.")
    if "frame" in value and value["frame"] not in FRAME_AXES:
        raise ValueError("Unsupported quantity frame.")


def validate_request(document):
    _version(document)
    for key in ("request_id", "project_id", "configuration_id"):
        _uuid(document.get(key))
    for key in ("adapter_id", "adapter_version", "operation"):
        _text(document.get(key))
    if type(document.get("source_revision")) is not int or document["source_revision"] < 0:
        raise ValueError("Source revision must be a nonnegative integer.")
    aircraft = document.get("aircraft")
    if not isinstance(aircraft, dict) or aircraft.get("project_id") != document["project_id"] or aircraft.get("configuration", {}).get("id") != document["configuration_id"]:
        raise ValueError("Aircraft and request identities disagree.")
    components = aircraft.get("components")
    if not isinstance(components, list):
        raise ValueError("Aircraft components must be a list.")
    identifiers = set()
    owners = {}
    for component in components:
        if not isinstance(component, dict):
            raise ValueError("Component must be a mapping.")
        _uuid(component.get("id"))
        if component["id"] in identifiers:
            raise ValueError("Duplicate component identity.")
        identifiers.add(component["id"])
        definition = component.get("geometry")
        if not isinstance(definition, dict) or not isinstance(definition.get("curve_names"), list):
            raise ValueError("Component geometry must declare curve names.")
        for name in definition["curve_names"]:
            _text(name)
            if name in owners:
                raise ValueError("A curve cannot belong to multiple components.")
            owners[name] = component["id"]
    geometry = document.get("geometry")
    if not isinstance(geometry, dict) or geometry.get("representation") != "wireframe" or geometry.get("unit") != "m" or geometry.get("frame") not in FRAME_AXES:
        raise ValueError("Expected explicitly framed wireframe geometry in meters.")
    curves = geometry.get("curves")
    if not isinstance(curves, list) or not curves:
        raise ValueError("Wireframe geometry must contain curves.")
    names = set()
    for curve in curves:
        if not isinstance(curve, dict) or curve.get("component_id") not in identifiers:
            raise ValueError("Geometry curve has an unknown component identity.")
        _text(curve.get("name"))
        if curve["name"] in names:
            raise ValueError("Duplicate curve name.")
        names.add(curve["name"])
        if owners.get(curve["name"]) != curve["component_id"]:
            raise ValueError("Curve ownership disagrees with the aircraft snapshot.")
        points = curve.get("points")
        if not isinstance(points, list) or not points:
            raise ValueError("Curve points must be a nonempty list.")
        for point in points:
            validate_quantity(quantity(point, "m", geometry["frame"]))
    if names != set(owners):
        raise ValueError("Request geometry must cover every declared component curve.")
    conditions = document.get("operating_conditions")
    if not isinstance(conditions, dict):
        raise ValueError("Operating conditions must be a mapping.")
    for name, unit in {"altitude": "m", "mach": "1", "alpha": "rad", "beta": "rad"}.items():
        value = conditions.get(name)
        validate_quantity(value)
        if value["unit"] != unit or isinstance(value["value"], list):
            raise ValueError(f"{name} must be a scalar in {unit}.")
    if conditions["mach"]["value"] < 0:
        raise ValueError("Mach cannot be negative.")
    if not isinstance(document.get("settings"), dict):
        raise ValueError("Adapter settings must be a mapping.")


@dataclass(frozen=True)
class AnalysisRequest:
    payload_json: str

    def __post_init__(self):
        validate_request(self.to_document())

    @classmethod
    def from_document(cls, document):
        return cls(json.dumps(document, sort_keys=True, allow_nan=False))

    def to_document(self):
        return json.loads(self.payload_json)

    @property
    def input_fingerprint(self):
        document = self.to_document()
        document.pop("request_id")
        document.pop("source_revision")
        return hashlib.sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class AdapterCapabilities:
    id: str
    version: str
    operations: tuple[str, ...]
    geometry_representations: tuple[str, ...] = ("wireframe",)
    frames: tuple[str, ...] = ("geometry_aru",)
    contract_version: int = SCHEMA_VERSION
    required_inputs: tuple[str, ...] = ("aircraft", "geometry", "operating_conditions")
    setting_types: tuple[tuple[str, str], ...] = ()
    required_settings: tuple[str, ...] = ()
    output_quantities: tuple[tuple[str, str], ...] = ()

    def __post_init__(self):
        _text(self.id)
        _text(self.version)
        if type(self.contract_version) is not int or self.contract_version != SCHEMA_VERSION or not self.operations or not self.frames or not self.geometry_representations:
            raise ValueError("Invalid adapter capabilities.")
        for values in (self.operations, self.frames, self.geometry_representations, self.required_inputs, self.required_settings):
            if not isinstance(values, tuple):
                raise ValueError("Capability collections must be immutable tuples.")
            for value in values:
                _text(value)
        if not all(frame in FRAME_AXES for frame in self.frames):
            raise ValueError("Unsupported adapter frame.")
        if not isinstance(self.setting_types, tuple) or not isinstance(self.output_quantities, tuple):
            raise ValueError("Setting/output declarations must be immutable tuples.")
        settings = dict(self.setting_types)
        outputs = dict(self.output_quantities)
        if len(settings) != len(self.setting_types) or len(outputs) != len(self.output_quantities):
            raise ValueError("Duplicate setting/output declarations.")
        if not set(self.required_settings).issubset(settings):
            raise ValueError("Required settings must have type declarations.")
        for name, kind in settings.items():
            _text(name)
            if kind not in {"number", "string", "boolean", "object"}:
                raise ValueError("Unsupported setting type.")
        for name, unit in outputs.items():
            _text(name)
            if unit != "1":
                unit_definition(unit)

    def to_document(self):
        return json.loads(json.dumps(asdict(self)))


class AnalysisAdapter(Protocol):
    capabilities: AdapterCapabilities

    def availability(self) -> dict: ...
    def execute(self, request: AnalysisRequest, directory: Path) -> dict: ...


def make_request(project, capabilities, *, configuration="baseline", settings=None, operation=None, operating_conditions=None):
    # HELIX owns the physical cutouts, captured pins and reference quantities.
    # Use its complete document for joint installations. A standalone REDPOINT
    # install can still run its own studies without the optional editor.
    if capabilities.id in {"prism.mass-cases", "prism.mass-sizing"}:
        try:
            from prism.analysis_contracts import make_request as capture
        except ModuleNotFoundError as exc:
            if exc.name != "prism":
                raise
        else:
            request = capture(project, capabilities, configuration=configuration,
                              settings=settings, operation=operation,
                              operating_conditions=operating_conditions)
            return AnalysisRequest.from_document(request.to_document())
    from .aircraft import from_workflow, resolve_configuration
    from .integrated.geometry import build_aircraft_geometry
    from .lineage import refresh
    project = refresh(project)
    model = from_workflow(project, configuration=configuration)
    effective = resolve_configuration(model.to_workflow(), configuration)
    geometry = build_aircraft_geometry(effective)
    owners = {name: component.id for component in model.components for name in component.geometry.curve_names}
    flight = effective["flight_condition"]
    document = {
        "schema_version": 1, "request_id": str(uuid4()), "adapter_id": capabilities.id,
        "adapter_version": capabilities.version, "project_id": model.project_id,
        "operation": operation or capabilities.operations[0],
        "configuration_id": model.configuration_id, "source_revision": project["lineage"]["revision"],
        "aircraft": model.to_document(), "parameter_convention": "legacy_explicit_suffixes",
        "geometry": {"representation": "wireframe", "unit": "m", "frame": "geometry_aru", "curves": [
            {"name": c.name, "component_id": owners[c.name], "closed": c.closed,
             "points": [list(point) for point in c.points_m]} for c in geometry.curves]},
        "operating_conditions": {"altitude": quantity(float(flight["altitude_m"]), "m"),
                                 "mach": quantity(float(flight["mach"]), "1"),
                                 "alpha": quantity(0.0, "rad"), "beta": quantity(0.0, "rad")},
        "settings": settings if settings is not None else {},
    }
    if operating_conditions is not None:
        document["operating_conditions"] = operating_conditions
    return AnalysisRequest.from_document(document)


def result_document(request, status, *, quantities=None, artifacts=None, warnings=None, error=None):
    source = request.to_document()
    return {"schema_version": 1, **{key: source[key] for key in (
        "request_id", "adapter_id", "adapter_version", "operation", "project_id", "configuration_id", "source_revision")},
        "input_fingerprint": request.input_fingerprint, "status": status,
        "quantities": quantities or {}, "artifacts": artifacts or [], "warnings": warnings or [], "error": error}


def validate_result_metadata(document, request):
    """Check declared result provenance/inventory; do not verify artifact bytes."""
    _version(document)
    expected = result_document(request, document.get("status"))
    for key in ("request_id", "adapter_id", "adapter_version", "operation", "project_id", "configuration_id", "source_revision", "input_fingerprint"):
        if document.get(key) != expected[key]:
            raise ValueError(f"Result provenance mismatch: {key}")
    if document.get("status") not in {"succeeded", "failed", "unavailable", "cancelled"}:
        raise ValueError("Unknown result status.")
    if not isinstance(document.get("quantities"), dict):
        raise ValueError("Result quantities must be a mapping.")
    for value in document["quantities"].values():
        validate_quantity(value)
    warnings = document.get("warnings")
    if not isinstance(warnings, list) or not all(isinstance(value, str) for value in warnings):
        raise ValueError("Warnings must be a list of text.")
    error = document.get("error")
    if document["status"] in {"failed", "unavailable"}:
        if not isinstance(error, dict):
            raise ValueError("Failure requires a structured error.")
        _text(error.get("code"))
        _text(error.get("message"))
    elif document["status"] == "succeeded" and error is not None:
        raise ValueError("A successful result cannot contain an error.")
    if not isinstance(document.get("artifacts"), list):
        raise ValueError("Result artifacts must be a list.")
    seen = set()
    for artifact in document["artifacts"]:
        if not isinstance(artifact, dict):
            raise ValueError("Artifact must be a mapping.")
        _uuid(artifact.get("id"))
        if artifact["id"] in seen:
            raise ValueError("Duplicate artifact ID.")
        seen.add(artifact["id"])
        _text(artifact.get("media_type"))
        name = artifact.get("path")
        if not isinstance(name, str) or not PurePosixPath(name).name or "\\" in name or PurePosixPath(name).is_absolute() or PureWindowsPath(name).drive or ".." in PurePosixPath(name).parts:
            raise ValueError("Output artifact paths must stay within the run folder.")
        checksum = artifact.get('sha256')
        if not isinstance(checksum, str) or len(checksum) != 64 or any(c not in '0123456789abcdef' for c in checksum):
            raise ValueError('Invalid output artifact checksum')


def artifact_digest(path, *, checkpoint=None):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while block := stream.read(1024 * 1024):
            if checkpoint: checkpoint()
            digest.update(block)
    return digest.hexdigest()


def validate_result(document, request, directory, *, checkpoint=None):
    validate_result_metadata(document, request)
    root = Path(directory).resolve()
    for artifact in document['artifacts']:
        if checkpoint: checkpoint()
        name = artifact['path']
        path = (root / name).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError("Output artifact is missing or outside the run folder.")
        if artifact_digest(path, checkpoint=checkpoint) != artifact.get("sha256"):
            raise ValueError("Output artifact checksum mismatch.")


@dataclass(frozen=True)
class AnalysisResult:
    payload_json: str

    def __post_init__(self):
        document = self.to_document()
        _version(document)
        for key in ("request_id", "project_id", "configuration_id"):
            _uuid(document.get(key))
        if document.get("status") not in {"succeeded", "failed", "unavailable", "cancelled"}:
            raise ValueError("Unknown result status.")
        quantities = document.get("quantities")
        if not isinstance(quantities, dict):
            raise ValueError("Result quantities must be a mapping.")
        for value in quantities.values():
            validate_quantity(value)

    @classmethod
    def from_document(cls, document):
        return cls(json.dumps(document, sort_keys=True, allow_nan=False))

    def to_document(self):
        return json.loads(self.payload_json)
