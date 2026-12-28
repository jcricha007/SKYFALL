"""Synchronous demonstration of the external-tool contract, independent of Tk."""

import hashlib
import json
from pathlib import Path
from uuid import uuid4

from .analysis_contracts import (
    AdapterCapabilities, AnalysisRequest, AnalysisResult,
    quantity, result_document, validate_result,
)


class GeometrySummaryAdapter:
    capabilities = AdapterCapabilities("demo.geometry-summary", "1.0.0", ("geometry_summary",),
        output_quantities=(("component_count", "1"), ("curve_count", "1"), ("bounds_minimum", "m"), ("bounds_maximum", "m")))

    def availability(self):
        return {"available": True, "reason": "Built-in demonstration adapter"}

    def execute_job(self, request, directory, context):
        context.progress(0.1, "Computing geometry summary")
        result = self.execute(request, directory)
        context.progress(0.9, "Geometry summary artifact written")
        return result

    def execute(self, request, directory):
        document = request.to_document()
        points = [point for curve in document["geometry"]["curves"] for point in curve["points"]]
        minimum = [min(point[axis] for point in points) for axis in range(3)]
        maximum = [max(point[axis] for point in points) for axis in range(3)]
        quantities = {
            "component_count": quantity(len(document["aircraft"]["components"]), "1"),
            "curve_count": quantity(len(document["geometry"]["curves"]), "1"),
            "bounds_minimum": quantity(minimum, "m", document["geometry"]["frame"]),
            "bounds_maximum": quantity(maximum, "m", document["geometry"]["frame"]),
        }
        path = directory / "geometry-summary.json"
        path.write_text(json.dumps({"request_id": document["request_id"], "quantities": quantities}, indent=2) + "\n", encoding="utf-8")
        artifact = {"id": str(uuid4()), "path": path.name, "media_type": "application/json",
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        return result_document(request, "succeeded", quantities=quantities, artifacts=[artifact],
                               warnings=["Demonstration geometry summary only."])


def adapters():
    from .mass_sizing import MassSizingAdapter
    from .tvc_assessment import TVCAdapter
    from .attitude_response import AttitudeAdapter
    from .attitude_control import ControlAdapter
    from .actuation_study_jobs import ActuationStudyAdapter
    from .six_dof import SixDOFAdapter
    from .mass_cases import MassCasesAdapter
    from .propulsion_operating import PropulsionCasesAdapter
    from .performance_cases import PerformanceCasesAdapter
    from .mission_performance import MissionPerformanceAdapter
    from .performance_comparison import PerformanceComparisonAdapter
    return [{**adapter.capabilities.to_document(), "availability": adapter.availability()}
            for adapter in (GeometrySummaryAdapter(), MassSizingAdapter(), TVCAdapter(), AttitudeAdapter(), ControlAdapter(), SixDOFAdapter(), ActuationStudyAdapter(), MassCasesAdapter(), PropulsionCasesAdapter(), PerformanceCasesAdapter(), MissionPerformanceAdapter(), PerformanceComparisonAdapter())]


def execute_adapter(adapter, request: AnalysisRequest, directory) -> AnalysisResult:
    """Validate compatibility, run synchronously, verify provenance and output files.

    This establishes the boundary. Job scheduling, cancellation and cache reuse
    are deliberately separate services in Phase 1.7.
    """
    capabilities = adapter.capabilities
    document = request.to_document()
    if document["adapter_id"] != capabilities.id or document["adapter_version"] != capabilities.version:
        raise ValueError("Request adapter identity/version is incompatible.")
    if (document["operation"] not in capabilities.operations or
            document["geometry"]["representation"] not in capabilities.geometry_representations or
            document["geometry"]["frame"] not in capabilities.frames):
        raise ValueError("Adapter does not support this operation, geometry or frame.")
    for path in capabilities.required_inputs:
        node = document
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                raise ValueError(f"Missing required adapter input: {path}")
            node = node[part]
    declarations = dict(capabilities.setting_types)
    settings = document["settings"]
    if set(settings) - set(declarations) or not set(capabilities.required_settings).issubset(settings):
        raise ValueError("Unsupported or missing required adapter settings.")
    for name, value in settings.items():
        kind = declarations[name]
        valid = ((kind == "number" and type(value) in (int, float)) or
                 (kind == "string" and isinstance(value, str)) or
                 (kind == "boolean" and type(value) is bool) or
                 (kind == "object" and isinstance(value, dict)))
        if not valid:
            raise ValueError(f"Invalid adapter setting type: {name}")
    directory = Path(directory).expanduser().resolve()
    if directory.exists() and (not directory.is_dir() or any(directory.iterdir())):
        raise ValueError("Adapter execution requires a new or empty output folder.")
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "request.json").write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    try:
        availability = adapter.availability()
        if not isinstance(availability, dict) or type(availability.get("available")) is not bool:
            raise ValueError("Adapter availability must include a boolean available field.")
        if not availability["available"]:
            result = result_document(request, "unavailable", error={
                "code": "adapter_unavailable", "message": str(availability.get("reason") or "Adapter unavailable")})
        else:
            result = adapter.execute(request, directory)
        validate_result(result, request, directory)
        if result["status"] == "succeeded":
            for name, unit in capabilities.output_quantities:
                if name not in result["quantities"] or result["quantities"][name]["unit"] != unit:
                    raise ValueError(f"Missing output or incompatible unit: {name}")
    except Exception as exc:
        result = result_document(request, "failed", error={
            "code": "adapter_execution_or_contract_error", "message": f"{type(exc).__name__}: {exc}"})
        validate_result(result, request, directory)
    (directory / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return AnalysisResult.from_document(result)

