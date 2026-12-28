"""Versioned PRISM project envelopes, atomic writes, recovery, and file references."""

from copy import deepcopy
from collections.abc import Mapping
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
from tempfile import NamedTemporaryFile
from uuid import UUID, uuid4

FORMAT = "prism-project"
FORMAT_VERSION = 1


def decode_document(document, *, native=False):
    """Accept legacy workflow documents or migrate a native envelope in memory."""
    if not isinstance(document, Mapping):
        raise ValueError("Project file must contain a mapping.")
    if "format" not in document:
        if native:
            raise ValueError("A .prism file must contain a PRISM project envelope.")
        return deepcopy(dict(document))
    if document["format"] != FORMAT:
        raise ValueError(f"Unsupported project format: {document['format']!r}")
    version = document.get("format_version")
    if type(version) is not int or not 0 <= version <= FORMAT_VERSION:
        raise ValueError(f"Unsupported PRISM format_version: {version!r}")
    migrated = deepcopy(dict(document))
    # Version 0 is the explicitly supported draft envelope fixture. Future
    # migrations are sequential and must never overwrite the source on load.
    if version == 0:
        migrated["workflow"] = migrated.pop("project", None)
        migrated["format_version"] = 1
    workflow = migrated.get("workflow")
    if not isinstance(workflow, Mapping):
        raise ValueError("PRISM envelope requires a workflow mapping.")
    return deepcopy(dict(workflow))


def encode_document(project):
    from . import __version__
    from .integrated.model import to_builtin
    return json.dumps({"format": FORMAT, "format_version": FORMAT_VERSION,
                       "application_version": __version__, "workflow": to_builtin(project)},
                      indent=2, allow_nan=False) + "\n"


def atomic_write(payload, destination, backup, validate_existing):
    """Replace only fully flushed files. Preserve valid backups of corrupt primaries."""
    destination, backup = Path(destination), Path(backup)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = []

    def staged(content):
        with NamedTemporaryFile(dir=destination.parent, prefix=f".{destination.name}.", suffix=".tmp", delete=False) as stream:
            path = Path(stream.name)
            temporary.append(path)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        return path

    try:
        pending = staged(payload.encode("utf-8"))
        if destination.exists():
            try:
                previous = destination.read_bytes()
                validate_existing(destination, previous)
            except (ValueError, OSError):
                pass  # Never replace a known backup with a corrupt primary.
            else:
                # Back up the bytes we actually validated, even if the
                # destination changed on disk while validation was in progress.
                os.replace(staged(previous), backup)
        os.replace(pending, destination)
    finally:
        for path in temporary:
            path.unlink(missing_ok=True)


def validate_artifacts(project):
    references = project.get("artifact_references", [])
    if not isinstance(references, list):
        raise ValueError("artifact_references must be a list.")
    seen = set()
    for reference in references:
        if not isinstance(reference, Mapping):
            raise ValueError("Each artifact reference must be a mapping.")
        try:
            identifier = UUID(reference["id"])
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise ValueError("Artifact ID must be a UUID string.") from exc
        if identifier in seen:
            raise ValueError("Artifact IDs must be unique.")
        seen.add(identifier)
        if reference.get("kind") not in {"geometry", "analysis", "report", "other"}:
            raise ValueError("Unknown artifact kind.")
        if type(reference.get("required")) is not bool:
            raise ValueError("Artifact required flag must be a boolean.")
        path = reference.get("path")
        if not isinstance(path, str) or not path.strip() or "\x00" in path:
            raise ValueError("Artifact path must be nonempty text.")
        ownership = reference.get("ownership")
        if ownership == "project":
            portable = PurePosixPath(path)
            if "\\" in path or portable.is_absolute() or PureWindowsPath(path).drive or ".." in portable.parts:
                raise ValueError("Project-owned artifacts require a relative forward-slash path within the project folder.")
        elif ownership == "external":
            if not Path(path).is_absolute() and not PureWindowsPath(path).is_absolute():
                raise ValueError("External artifacts require an absolute path.")
        else:
            raise ValueError("Artifact ownership must be project or external.")

        if "analysis_run" in reference:
            metadata = reference["analysis_run"]
            checksum = metadata.get("manifest_sha256") if isinstance(metadata, Mapping) else None
            if (reference["kind"] != "analysis" or ownership != "project" or not isinstance(metadata, Mapping) or
                    type(metadata.get("schema_version")) is not int or metadata["schema_version"] != 1 or
                    not isinstance(checksum, str) or len(checksum) != 64 or any(char not in "0123456789abcdef" for char in checksum)):
                raise ValueError("Invalid saved analysis reference metadata.")

        if "geometry_package" in reference:
            metadata = reference["geometry_package"]
            checksum = metadata.get("manifest_sha256") if isinstance(metadata, Mapping) else None
            if (reference["kind"] != "geometry" or ownership != "project" or not isinstance(metadata, Mapping) or
                    type(metadata.get("schema_version")) is not int or metadata["schema_version"] != 1 or
                    not isinstance(checksum, str) or len(checksum) != 64 or any(char not in "0123456789abcdef" for char in checksum)):
                raise ValueError("Invalid saved geometry reference metadata.")

        if "comparison_report" in reference:
            metadata = reference["comparison_report"]
            checksum = metadata.get("manifest_sha256") if isinstance(metadata, Mapping) else None
            if (reference["kind"] != "report" or ownership != "project" or not isinstance(metadata, Mapping) or
                    type(metadata.get("schema_version")) is not int or metadata["schema_version"] != 1 or
                    not isinstance(checksum, str) or len(checksum) != 64 or any(char not in "0123456789abcdef" for char in checksum)):
                raise ValueError("Invalid saved comparison report reference metadata.")

        if "file_asset" in reference:
            metadata = reference["file_asset"]
            checksum = metadata.get("sha256") if isinstance(metadata, Mapping) else None
            if (not isinstance(metadata, Mapping) or type(metadata.get("schema_version")) is not int or
                    metadata["schema_version"] != 1 or type(metadata.get("size_bytes")) is not int or
                    metadata["size_bytes"] < 0 or not isinstance(checksum, str) or len(checksum) != 64 or
                    any(char not in "0123456789abcdef" for char in checksum) or
                    any(key in reference for key in ("analysis_run", "geometry_package", "comparison_report", "ntop_handoff", "ntop_review", "ntop_run", "ntop_study", "engineering_review"))):
                raise ValueError("Invalid pinned file asset metadata.")

        if 'engineering_review' in reference:
            metadata = reference['engineering_review']
            checksum = metadata.get('manifest_sha256') if isinstance(metadata, Mapping) else None
            if (reference['kind'] != 'report' or ownership != 'project' or not isinstance(metadata, Mapping) or
                    PurePosixPath(path).name != 'manifest.json' or
                    set(metadata) != {'schema_version', 'review_type', 'manifest_sha256'} or
                    type(metadata['schema_version']) is not int or metadata['schema_version'] != 1 or
                    metadata['review_type'] not in ('pipeline_plan', 'pressure_loads', 'mapping_audit', 'mapdl_loads', 'mapdl_comparison', 'ntop_requirements', 'pipeline_run', 'pipeline_study', 'pipeline_acceptance', 'phase9_closeout', 'cad_roundtrip', 'geometry_review', 'cad_clearance', 'cad_acceptance', 'control_motion') or
                    not isinstance(checksum, str) or len(checksum) != 64 or
                    any(char not in '0123456789abcdef' for char in checksum) or
                    any(key in reference for key in ('analysis_run', 'geometry_package', 'comparison_report',
                        'ntop_handoff', 'ntop_review', 'ntop_run', 'ntop_study', 'file_asset', 'study_definition', 'study_run'))):
                raise ValueError('Invalid saved engineering review metadata')


        if "study_definition" in reference:
            metadata = reference["study_definition"]
            fingerprint = metadata.get("fingerprint") if isinstance(metadata, Mapping) else None
            if (reference["kind"] != "other" or ownership != "project" or "file_asset" not in reference or
                    not isinstance(metadata, Mapping) or type(metadata.get("schema_version")) is not int or
                    metadata["schema_version"] != 1 or not isinstance(fingerprint, str) or len(fingerprint) != 64 or
                    any(char not in "0123456789abcdef" for char in fingerprint)):
                raise ValueError("Invalid saved study reference metadata.")
            try:
                UUID(metadata["study_id"])
            except (KeyError, ValueError, TypeError, AttributeError) as exc:
                raise ValueError("Invalid saved study ID.") from exc

        if "study_run" in reference:
            metadata = reference['study_run']
            fingerprint = metadata.get('definition_fingerprint') if isinstance(metadata, Mapping) else None
            if (reference['kind'] != 'other' or ownership != 'project' or 'file_asset' not in reference or
                    'study_definition' in reference or not isinstance(metadata, Mapping) or
                    type(metadata.get('schema_version')) is not int or metadata['schema_version'] != 1 or
                    not isinstance(fingerprint, str) or len(fingerprint) != 64 or
                    any(char not in '0123456789abcdef' for char in fingerprint)):
                raise ValueError('Invalid saved study run metadata')
            try:
                UUID(metadata['run_id'])
                UUID(metadata['study_id'])
            except (KeyError, ValueError, TypeError, AttributeError) as exc:
                raise ValueError('Invalid saved study run ID') from exc


        for package_key in ('ntop_handoff', 'ntop_review', 'ntop_run', 'ntop_study'):
            if package_key not in reference:
                continue
            metadata = reference[package_key]
            checksum = metadata.get('manifest_sha256') if isinstance(metadata, Mapping) else None
            if (reference['kind'] != 'other' or ownership != 'project' or not isinstance(metadata, Mapping) or
                    type(metadata.get('schema_version')) is not int or metadata['schema_version'] != 1 or
                    not isinstance(checksum, str) or len(checksum) != 64 or
                    any(char not in '0123456789abcdef' for char in checksum) or
                    any(key in reference for key in ('analysis_run', 'geometry_package', 'comparison_report', 'file_asset', 'study_definition', 'study_run', 'engineering_review',
                                                                       *(key for key in ('ntop_handoff', 'ntop_review', 'ntop_run', 'ntop_study') if key != package_key)))):
                raise ValueError('Invalid saved nTop package metadata')


def add_artifact_reference(project, kind, path, *, ownership="project", required=False):
    result = deepcopy(dict(project))
    result.setdefault("artifact_references", []).append({"id": str(uuid4()), "kind": kind,
        "path": str(path), "ownership": ownership, "required": required})
    validate_artifacts(result)
    return result


def artifact_report(project, project_path):
    validate_artifacts(project)
    root = Path(project_path).expanduser().resolve().parent
    report = []
    for reference in project.get("artifact_references", []):
        path = Path(reference["path"])
        candidate = (root / path).resolve() if reference["ownership"] == "project" else path
        if reference["ownership"] == "project" and not candidate.is_relative_to(root):
            status = "outside_project"
        elif not candidate.exists():
            status = "missing"
        else:
            status = "available" if candidate.is_file() else "not_a_file"
        report.append({**reference, "resolved_path": str(candidate), "status": status})
    return report


def recover_project(source, destination=None):
    """Validate a rolling backup and recover to a new file, leaving originals intact."""
    from .integrated.model import load_project, save_project, project_backup_path
    source = Path(source).expanduser().resolve()
    backup = project_backup_path(source)
    target = Path(destination).expanduser().resolve() if destination else source.with_name(f"{source.stem}.recovered{source.suffix}")
    if target in {source, backup} or target.exists():
        raise ValueError("Recovery requires a new destination file.")
    return save_project(load_project(backup), target)


