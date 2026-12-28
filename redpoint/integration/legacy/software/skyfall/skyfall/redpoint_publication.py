"""Publish an already-saved REDPOINT revision; never rewrite native project bytes."""
from dataclasses import asdict, dataclass, replace
import hashlib
import json
from pathlib import Path
from .contracts import MAX_MANIFEST_BYTES, resolve_reference, stale_artifact_ids
from .lifecycle import Pillar
from .workspace import MAX_REFERENCE_BYTES, ProjectWorkspace, _fingerprint, _read_reference


@dataclass(frozen=True)
class RedpointPublicationReceipt:
    reference_id: str
    revision: str
    stale_artifact_ids: tuple
    authority: tuple
    recovered_after_write_error: bool = False


def publish_redpoint_revision(workspace, publication):
    """One atomic host-metadata write after native Save, not a two-file transaction.

    A crash before publication leaves native bytes saved and the old manifest
    revision unchanged. Explicit reference review/reload recovers that state.
    """
    from redpoint import aircraft_project as native
    from redpoint.hosted_project import HOSTED_PROJECT_PROTOCOL
    if HOSTED_PROJECT_PROTOCOL != 1:
        raise ValueError('REDPOINT hosted project protocol unsupported; expected 1')
    authority = getattr(publication, 'authority', ())
    if type(workspace) is not ProjectWorkspace or len(authority) != 5 or authority[0] is not workspace:
        raise ValueError('REDPOINT publication is not bound to this SKYFALL workspace')
    _owner, generation, manifest, manifest_path, host_revision = authority
    with workspace.scope_guard(generation):
        current = workspace.scope_snapshot()
        if (current[1] is not manifest or current[2] != manifest_path or workspace.dirty or
                workspace._disk_revision != host_revision or
                _fingerprint(manifest_path, MAX_MANIFEST_BYTES)[0] != host_revision):
            raise ValueError('SKYFALL project changed after REDPOINT was loaded; publication refused')
        matches = [item for item in manifest.native_files if item.id == publication.reference_id]
        if len(matches) != 1:
            raise ValueError('Loaded REDPOINT reference is missing or ambiguous')
        item = matches[0]
        if Pillar(item.tool) is not Pillar.REDPOINT or item.revision != publication.base_revision:
            raise ValueError('Accepted REDPOINT reference changed after loading')
        path = resolve_reference(manifest_path.parent, item.path)
        if Path(publication.path) != path or not path.name.lower().endswith('.redpoint.json'):
            raise ValueError('Saved REDPOINT path differs from the loaded aircraft project')
        revision, _size, raw = _read_reference(path, min(MAX_REFERENCE_BYTES, native.MAX_BYTES), capture=True)
        if revision != publication.saved_revision:
            raise ValueError('REDPOINT file changed after Save; publication refused')
        document = native.load(path)
        if document['id'] != publication.native_project_id or native.read_raw(path) != raw:
            raise ValueError('REDPOINT project identity changed during publication')
        candidate = replace(manifest, native_files=tuple(
            replace(entry, revision=revision) if entry.id == item.id else entry for entry in manifest.native_files))
        payload = (json.dumps(asdict(candidate), indent=2, allow_nan=False) + '\n').encode('utf-8')
        if len(payload) > MAX_MANIFEST_BYTES:
            raise ValueError('Candidate host manifest exceeds size limit')
        candidate_revision = 'sha256:' + hashlib.sha256(payload).hexdigest()
        writer = ProjectWorkspace()
        writer.path, writer.manifest, writer._saved, writer._disk_revision = manifest_path, candidate, manifest, host_revision
        recovered = False
        try:
            writer.save()
        except Exception:
            if _fingerprint(manifest_path, MAX_MANIFEST_BYTES)[0] != candidate_revision:
                raise
            recovered = True
        if _fingerprint(path, MAX_REFERENCE_BYTES)[0] != revision:
            raise ValueError('REDPOINT changed during publication; reopen SKYFALL to review its recorded revision')
        native.verify_assets(document, path.parent)
        if _fingerprint(manifest_path, MAX_MANIFEST_BYTES)[0] != candidate_revision:
            raise ValueError('SKYFALL changed during publication; reopen it to review the saved revision')
        workspace.manifest, workspace._saved, workspace._disk_revision = candidate, candidate, candidate_revision
    updated = workspace.scope_snapshot()
    return RedpointPublicationReceipt(item.id, revision, tuple(sorted(stale_artifact_ids(candidate))),
        (workspace, updated[0], updated[1], updated[2], candidate_revision), recovered)
