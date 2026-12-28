"""Receive a frozen PRISM handoff into a new REDPOINT engineering workspace."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
from uuid import UUID, uuid4
from zipfile import ZipFile

from . import __version__
from .engineering.project_bundle import _safe_name, _verified_manifest
from .engineering.phase5_cli import read_json
from .engineering.integrated.model import load_project, save_project

FORMAT = 'prism-redpoint-handoff'
MAX_INPUT_BYTES = 32 * 1024 * 1024
MAX_INPUTS = 256


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _file(root, name, limit):
    _safe_name(name)
    path = root / name
    if path.is_symlink() or not path.resolve().is_relative_to(root) or not path.is_file():
        raise ValueError('Handoff member is missing or escapes its directory: ' + name)
    if not 0 < path.stat().st_size <= limit:
        raise ValueError('Handoff member exceeds size limit: ' + name)
    return path


def _target(project, path):
    """Only captured solver paths may be rewritten, never numerical parameters."""
    valid = (path == ['mass_properties', 'layout_file']
             or (len(path) == 3 and path[:2] == ['workflow', 'baseline_configs'] and isinstance(path[2], str))
             or (len(path) == 5 and path[:2] == ['design_configurations', 'items']
                 and type(path[2]) is int and path[2] >= 0 and path[3:] == ['overrides', 'mass_properties.layout_file'])
             or (len(path) == 3 and path[0] == 'artifact_references' and type(path[1]) is int
                 and path[1] >= 0 and path[2] == 'path'))
    if not valid:
        raise ValueError('Unsupported handoff input target')
    node = project
    try:
        for key in path[:-1]:
            node = node[key]
        if path[-1] not in node:
            raise KeyError(path[-1])
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError('Handoff input target is absent from the project') from exc
    if path[0] == 'artifact_references' and node['ownership'] != 'external':
        raise ValueError('Handoff cannot replace project-owned evidence')
    return node, path[-1]


def receive_handoff(manifest_path, destination):
    manifest_path = Path(manifest_path).expanduser().resolve()
    root = manifest_path.parent
    payload = read_json(manifest_path)
    if (payload.get('format') != FORMAT or type(payload.get('schema_version')) is not int
            or payload['schema_version'] not in (1, 2) or payload.get('scope') != 'engineering-studies'
            or payload.get('producer', {}).get('application') != 'PRISM'
            or payload.get('bundle', {}).get('file') != 'project.prismbundle'
            or type(payload.get('source_revision')) is not int or payload['source_revision'] < 0
            or not isinstance(payload.get('inputs'), list) or len(payload['inputs']) > MAX_INPUTS):
        raise ValueError('Unsupported PRISM handoff contract')
    UUID(payload['handoff_id']); UUID(payload['project_id'])
    destination = Path(destination).expanduser().absolute()
    if destination.exists() or destination.is_symlink():
        raise ValueError('Receive into a new REDPOINT workspace directory')
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = destination.parent / ('.receive-' + str(uuid4()))
    stage.mkdir()
    try:
        # Verify the private copy that will be retained, avoiding verify/reopen races.
        manifest_hash = digest(manifest_path)
        shutil.copyfile(manifest_path, stage / 'handoff.json')
        if digest(stage / 'handoff.json') != manifest_hash or read_json(stage / 'handoff.json') != payload:
            raise ValueError('Handoff changed during receive')
        bundle = _file(root, 'project.prismbundle', 2 * 1024 ** 3)
        shutil.copyfile(bundle, stage / 'source.prismbundle')
        if digest(stage / 'source.prismbundle') != payload['bundle']['sha256']:
            raise ValueError('Handoff project bundle checksum mismatch')
        work = stage / 'project'
        work.mkdir()
        with ZipFile(stage / 'source.prismbundle') as archive:
            verified = _verified_manifest(archive)
            if verified['project_id'] != payload['project_id']:
                raise ValueError('Handoff and bundle project identities disagree')
            for name in verified['files']:
                target = work / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name) as src, target.open('xb') as dst:
                    shutil.copyfileobj(src, dst)
        project_path = work / 'project.prism'
        project = load_project(project_path)
        if project['engineering']['project_id'] != payload['project_id']:
            raise ValueError('Handoff project identity mismatch')
        if not any({'id': c['id'], 'name': c['name']} == payload['configuration']
                   for c in project['design_configurations']['items']):
            raise ValueError('Handoff configuration identity mismatch')
        systems = project.get("geometry", {}).get("systems")
        if bool(systems) != (payload["schema_version"] == 2) or bool(systems) != ("systems" in payload):
            raise ValueError("Systems and handoff version disagree.")
        if systems:
            def pin(value):
                raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
                return hashlib.sha256(raw.encode()).hexdigest()
            record = dict(payload["systems"])
            checksum = record.pop("sha256")
            if (pin(record) != checksum or pin(systems) != record["source_sha256"]
                    or record.get("version") != 1 or record.get("units") != "SI"
                    or record.get("cuts_in_structure") is not False
                    or set(record["states"]) != {"empty", "selected", "full"}):
                raise ValueError("Stale HELIX Systems mass record.")
            (stage / "systems-mass.json").write_text(json.dumps(payload["systems"], indent=2,
                                                                 allow_nan=False), encoding="utf-8")
        seen = set()
        for item in payload['inputs']:
            path = item['target']
            if not isinstance(path, list):
                raise ValueError('Input target must be a path array')
            key = json.dumps(path)
            if key in seen:
                raise ValueError('Duplicate handoff input target')
            seen.add(key)
            node, field = _target(project, path)
            name = item['file']
            if not name.startswith('inputs/'):
                raise ValueError('Input must be in the inputs directory')
            source = _file(root, name, MAX_INPUT_BYTES)
            copied = stage / name
            copied.parent.mkdir(exist_ok=True)
            shutil.copyfile(source, copied)
            if digest(copied) != item['sha256']:
                raise ValueError('Simulation input checksum mismatch: ' + name)
            # PRISM's external-reference schema requires an absolute path.
            # Keep that ownership, but bind it to the captured workspace copy.
            node[field] = str(destination / name)
        required = {json.dumps(['workflow', 'baseline_configs', key]) for key in project['workflow']['baseline_configs']}
        if project['mass_properties'].get('layout_file'):
            required.add(json.dumps(['mass_properties', 'layout_file']))
        for i, c in enumerate(project['design_configurations']['items']):
            if c['overrides'].get('mass_properties.layout_file'):
                required.add(json.dumps(['design_configurations', 'items', i, 'overrides', 'mass_properties.layout_file']))
        for i, ref in enumerate(project.get('artifact_references', [])):
            if ref['ownership'] == 'external':
                required.add(json.dumps(['artifact_references', i, 'path']))
        if not required.issubset(seen):
            raise ValueError('Handoff omitted required simulation inputs or external evidence')
        # Save the working copy only; retain the original bundle bytes for provenance.
        save_project(project, project_path)
        receipt = {
            'format': 'redpoint-prism-receipt', 'schema_version': 1, 'status': 'received',
            'handoff_id': payload['handoff_id'], 'handoff_sha256': manifest_hash,
            'bundle_sha256': payload['bundle']['sha256'], 'project_id': payload['project_id'],
            'configuration': payload['configuration'], 'source_revision': payload['source_revision'],
            'receiver_version': __version__, 'received_utc': datetime.now(timezone.utc).isoformat(),
            'project': 'project/project.prism', 'inputs_captured': len(seen),
            'legacy_adapter_ids_preserved': True, 'native_flight_model_changed': False,
            'qualification': 'not-assessed',
        }
        if systems:
            receipt.update(systems_sha256=checksum, mass_source="declared_aircraft",
                           systems_applied=False, systems_review="systems-mass.json",
                           omissions=["Structural penetrations and Systems solids excluded",
                                      "Do not add these masses again to the declared aircraft"])
        (stage / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
        if destination.exists():
            raise ValueError('Receive destination already exists')
        stage.rename(destination)
        return {**receipt, 'workspace': str(destination), 'receipt': str(destination / 'receipt.json')}
    except (KeyError, TypeError, IndexError, AttributeError) as exc:
        raise ValueError('Malformed PRISM handoff: ' + str(exc)) from exc
    finally:
        if stage.exists():
            shutil.rmtree(stage)
