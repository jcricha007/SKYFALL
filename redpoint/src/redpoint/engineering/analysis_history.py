"""Portable, verified analysis archives linked from existing project references."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
from uuid import uuid4
from .transaction_paths import require_new_paths

from .analysis_contracts import AnalysisRequest, make_request, validate_result
from .persistence import validate_artifacts

FORMAT = "prism-analysis-run"


def _hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _relative(root, name):
    if (not isinstance(name, str) or not name or "\\" in name or
            PurePosixPath(name).is_absolute() or PureWindowsPath(name).drive or
            ".." in PurePosixPath(name).parts):
        raise ValueError("Analysis archive paths must stay inside their owning folder")
    path = (root / name).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Analysis archive path escapes its owning folder")
    return path


def compare_request(request, project):
    """Freshness is input equality, independent of whether a run succeeded."""
    from .analysis_adapters import GeometrySummaryAdapter
    source = request.to_document()
    if source["project_id"] != project["engineering"]["project_id"]:
        return "different_project"
    if source['adapter_id']=='prism.ansys':
        return 'adapter_unsupported'  # External ANSYS execution stays in PRISM.
    if source['adapter_id']=='prism.actuation-study':
        return 'historical_capture' if source['adapter_version']=='1.0.0' else 'adapter_unsupported'
    if source['adapter_id']=='prism.six-dof':
        from .six_dof import SixDOFAdapter
        return 'historical_capture' if source['adapter_version']==SixDOFAdapter.capabilities.version else 'adapter_unsupported'
    if source['adapter_id']=='prism.attitude-control':
        from .attitude_control import ControlAdapter
        return 'historical_capture' if source['adapter_version']==ControlAdapter.capabilities.version else 'adapter_unsupported'
    if source['adapter_id']=='prism.attitude-response':
        from .attitude_response import AttitudeAdapter
        return 'historical_capture' if source['adapter_version']==AttitudeAdapter.capabilities.version else 'adapter_unsupported'
    if source['adapter_id']=='prism.tvc-assessment':
        from .tvc_assessment import TVCAdapter
        return 'historical_capture' if source['adapter_version']==TVCAdapter.capabilities.version else 'adapter_unsupported'
    if source['adapter_id']=='prism.performance-comparison':
        from .performance_comparison import PerformanceComparisonAdapter
        return 'historical_capture' if source['adapter_version']==PerformanceComparisonAdapter.capabilities.version else 'adapter_unsupported'
    configuration = next((item for item in project["design_configurations"]["items"]
                          if item["id"] == source["configuration_id"]), None)
    if configuration is None:
        return "configuration_missing"
    if source["adapter_id"] == "prism.performance-cases":
        from .performance_cases import compare_performance_request
        return compare_performance_request(request, project)
    if source['adapter_id'] == 'prism.mission-performance':
        from .mission_performance import compare_mission_request
        return compare_mission_request(request, project)
    if source["adapter_id"] == "prism.mass-sizing":
        from .mass_sizing import compare_sizing_request
        return compare_sizing_request(request, project)
    if source["adapter_id"] == "prism.propulsion-cases":
        from .propulsion_operating import compare_propulsion_request
        return compare_propulsion_request(request, project)
    if source["adapter_id"] == "prism.mass-cases":
        from .mass_cases import compare_cases_request
        return compare_cases_request(request, project)
    capabilities = GeometrySummaryAdapter.capabilities
    if source["adapter_id"] != capabilities.id or source["adapter_version"] != capabilities.version:
        return "adapter_unsupported"
    current = make_request(project, capabilities, configuration=configuration["name"],
                           settings=source["settings"], operation=source["operation"])
    return "current" if current.input_fingerprint == request.input_fingerprint else "stale"


def _read_bundle(directory):
    manifest = _json(_relative(directory, "manifest.json"))
    if manifest.get("format") != FORMAT or type(manifest.get("format_version")) is not int or manifest["format_version"] != 1:
        raise ValueError("Unsupported analysis archive format")
    files = manifest.get("files")
    if not isinstance(files, dict) or not {"request.json", "result.json"}.issubset(files):
        raise ValueError("Analysis archive requires captured request/result checksums")
    for name, checksum in files.items():
        if name == "manifest.json" or _hash(_relative(directory, name)) != checksum:
            raise ValueError(f"Analysis archive checksum mismatch: {name}")
    request = AnalysisRequest.from_document(_json(directory / "request.json"))
    result = _json(directory / "result.json")
    validate_result(result, request, directory)
    if any(artifact["path"] not in files for artifact in result["artifacts"]):
        raise ValueError("Analysis archive has an untracked artifact")
    if request.to_document()['adapter_id'] == 'prism.mission-performance' and result['status'] == 'succeeded':
        from .mission_performance import read_mission_run
        read_mission_run(directory)
    if request.to_document()['adapter_id']=='prism.performance-comparison' and result['status']=='succeeded':
        from .performance_comparison import read_comparison_run
        read_comparison_run(directory)
    if request.to_document()['adapter_id']=='prism.tvc-assessment' and result['status']=='succeeded':
        from .tvc_assessment import read_tvc_run
        read_tvc_run(directory)
    if request.to_document()['adapter_id']=='prism.attitude-response' and result['status']=='succeeded':
        from .attitude_response import read_attitude_run
        read_attitude_run(directory)
    if request.to_document()['adapter_id']=='prism.attitude-control' and result['status']=='succeeded':
        from .attitude_control import read_control_run
        read_control_run(directory)
    if request.to_document()['adapter_id']=='prism.six-dof' and result['status']=='succeeded':
        from .six_dof import read_six_dof_run
        read_six_dof_run(directory)
    if request.to_document()['adapter_id']=='prism.actuation-study' and result['status']=='succeeded':
        from .actuation_study_jobs import read_study_run
        read_study_run(directory)
    return manifest, request, result


def archive_analysis(project, project_path, run_directory):
    """Copy a completed run, then atomically save its reference with the project.

    The caller owns the current design. No result values are applied to it.
    Normal project backup rules apply. On save failure the new archive is removed.
    """
    from .integrated.model import load_project, save_project, validate_project
    validate_project(project)
    destination = Path(project_path).expanduser().resolve()
    if not destination.is_file():
        raise ValueError("Save the project before retaining analysis results")
    if load_project(destination)["engineering"]["project_id"] != project["engineering"]["project_id"]:
        raise ValueError("Saved file belongs to a different project")
    source = Path(run_directory).expanduser().resolve()
    request = AnalysisRequest.from_document(_json(_relative(source, "request.json")))
    result = _json(_relative(source, "result.json"))
    validate_result(result, request, source)
    if request.to_document()["project_id"] != project["engineering"]["project_id"]:
        raise ValueError("Analysis run belongs to a different project")
    identifier = str(uuid4())
    parent = _relative(destination.parent, destination.stem + ".analysis")
    parent.mkdir(exist_ok=True)
    final = parent / identifier
    stage = parent / ("." + identifier + ".tmp")
    require_new_paths(stage, final)
    stage.mkdir()
    committed = published = False
    try:
        names = {"request.json", "result.json"} | {artifact["path"] for artifact in result["artifacts"]}
        for optional in ("events.jsonl", "capabilities.json"):
            if (source / optional).exists():
                names.add(optional)
        if "manifest.json" in names:
            raise ValueError("manifest.json is reserved for analysis archive metadata")
        for name in names:
            target = _relative(stage, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(_relative(source, name), target)
        manifest = {"format": FORMAT, "format_version": 1,
                    "saved_at": datetime.now(timezone.utc).isoformat(),
                    "files": {name: _hash(_relative(stage, name)) for name in sorted(names)}}
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        _read_bundle(stage)
        stage.rename(final)
        published = True
        updated = deepcopy(project)
        reference = {"id": identifier, "kind": "analysis", "ownership": "project", "required": False,
                     "path": (final / "manifest.json").relative_to(destination.parent).as_posix(),
                     "analysis_run": {"schema_version": 1, "manifest_sha256": _hash(final / "manifest.json")}}
        updated.setdefault("artifact_references", []).append(reference)
        save_project(updated, destination)
        committed = True
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        if not committed and published:
            shutil.rmtree(final, ignore_errors=True)
    return load_project(destination), identifier


def saved_analysis(project, project_path, reference_id):
    validate_artifacts(project)
    reference = next((item for item in project.get("artifact_references", []) if item["id"] == reference_id), None)
    if reference is None or "analysis_run" not in reference:
        raise ValueError("Unknown saved analysis reference")
    root = Path(project_path).expanduser().resolve().parent
    manifest_path = _relative(root, reference["path"])
    if manifest_path.name != "manifest.json":
        raise ValueError("Saved analysis must reference manifest.json")
    if _hash(manifest_path) != reference["analysis_run"]["manifest_sha256"]:
        raise ValueError("Analysis archive manifest checksum mismatch")
    manifest, request, result = _read_bundle(manifest_path.parent)
    source = request.to_document()
    events = ""
    event_path = manifest_path.parent / "events.jsonl"
    if "events.jsonl" in manifest["files"]:
        with event_path.open("rb") as stream:
            stream.seek(max(0, event_path.stat().st_size - 65536))
            events = stream.read().decode("utf-8", errors="replace")
    return {"reference_id": reference_id, "directory": str(manifest_path.parent), "saved_at": manifest["saved_at"],
            "captured_configuration": source["aircraft"]["configuration"]["name"],
            "captured_revision": source["source_revision"], "adapter_id": source["adapter_id"],
            "status": result["status"], "comparison": compare_request(request, project),
            "result": result, "events": events}


def analysis_history(project, project_path):
    """Report corrupt/missing entries individually so other history remains usable."""
    validate_artifacts(project)
    entries = []
    for reference in project.get("artifact_references", []):
        if "analysis_run" not in reference:
            continue
        try:
            details = saved_analysis(project, project_path, reference["id"])
            entries.append({key: value for key, value in details.items() if key not in {"result", "events"}})
        except (OSError, ValueError, KeyError, TypeError) as exc:
            entries.append({"reference_id": reference["id"], "status": "unavailable", "comparison": "unverified", "error": str(exc)})
    return entries


def copy_analysis_archive(project, project_path, reference_id, destination):
    """Copy a verified bundle into a new folder without changing its provenance."""
    details = saved_analysis(project, project_path, reference_id)
    source = Path(details["directory"])
    target = Path(destination).resolve()
    target.mkdir(parents=True, exist_ok=False)
    manifest = _json(source / "manifest.json")
    for name in ["manifest.json", *manifest["files"]]:
        output = _relative(target, name)
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(_relative(source, name), output)
    reference = next(item for item in project["artifact_references"] if item["id"] == reference_id)
    if _hash(target / "manifest.json") != reference["analysis_run"]["manifest_sha256"]:
        raise ValueError("Copied analysis manifest checksum mismatch")
    _read_bundle(target)

