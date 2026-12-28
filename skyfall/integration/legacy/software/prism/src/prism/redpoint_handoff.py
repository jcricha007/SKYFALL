"""Portable, explicit design/evidence handoff; never modifies the PRISM source."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
from uuid import uuid4

from . import __version__
from .integrated.model import PACKAGE_ROOT, load_project, validate_project
from .project_bundle import export_project_bundle

FORMAT = 'prism-redpoint-handoff'
MAX_INPUT_BYTES = 32 * 1024 * 1024


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def export_handoff(project, project_path, destination, *, configuration='baseline'):
    """Freeze all configurations, owned evidence and solver input files together.

    CAD, ANSYS, nTop and WHISPER histories are preserved as files. No external
    solver or flight process is started, and no fidelity/qualification is granted.
    """
    project = deepcopy(project)
    validate_project(project)
    if project["propulsion"].get("engine_mode") == "willow":
        from .integrated.willow_stack import FIT_ONLY
        raise ValueError(FIT_ONLY)
    source = Path(project_path).expanduser().resolve()
    if load_project(source)['engineering']['project_id'] != project['engineering']['project_id']:
        raise ValueError('Save this project before exporting its handoff')
    selected = next((c for c in project['design_configurations']['items'] if c['name'] == configuration), None)
    if selected is None:
        raise ValueError('Choose an existing aircraft configuration')
    destination = Path(destination).expanduser().absolute()
    if destination.exists() or destination.is_symlink():
        raise ValueError('Handoff requires a new output directory')
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = destination.parent / ('.handoff-' + str(uuid4()))
    stage.mkdir()
    inputs = []
    try:
        def capture(path, target, base):
            if len(inputs) >= 256:
                raise ValueError('Handoff supports at most 256 captured input references')
            path = Path(path).expanduser()
            path = path.resolve() if path.is_absolute() else (base / path).resolve()
            if not path.is_file() or not 0 < path.stat().st_size <= MAX_INPUT_BYTES:
                raise ValueError('Simulation input is missing or exceeds 32 MiB: ' + str(path))
            checksum = digest(path)
            name = 'inputs/' + checksum + path.suffix.lower()
            copied = stage / name
            copied.parent.mkdir(exist_ok=True)
            if not copied.exists():
                shutil.copyfile(path, copied)
            if digest(copied) != checksum or digest(path) != checksum:
                raise ValueError('Simulation input changed during handoff: ' + str(path))
            inputs.append({'target': target, 'file': name, 'sha256': checksum, 'source_path': str(path)})

        for key, path in project['workflow']['baseline_configs'].items():
            capture(path, ['workflow', 'baseline_configs', key], PACKAGE_ROOT)
        layout = project['mass_properties'].get('layout_file')
        if layout:
            capture(layout, ['mass_properties', 'layout_file'], PACKAGE_ROOT)
        for index, config in enumerate(project['design_configurations']['items']):
            layout = config['overrides'].get('mass_properties.layout_file')
            if layout:
                capture(layout, ['design_configurations', 'items', index, 'overrides', 'mass_properties.layout_file'], PACKAGE_ROOT)
        for index, ref in enumerate(project.get('artifact_references', [])):
            if ref['ownership'] != 'external':
                continue
            if 'file_asset' in ref:
                from .project_assets import verify_asset_file
                verify_asset_file(ref, Path(ref['path']))
            if any(k in ref for k in ('analysis_run', 'geometry_package', 'comparison_report', 'ntop_handoff', 'ntop_review', 'ntop_run', 'ntop_study', 'engineering_review')):
                raise ValueError('Make external evidence packages project-owned before handoff: ' + ref['path'])
            capture(ref['path'], ['artifact_references', index, 'path'], source.parent)
        bundle = export_project_bundle(project, source, stage / 'project.prismbundle')
        document = {
            'format': FORMAT, 'schema_version': 1, 'handoff_id': str(uuid4()),
            'created_utc': datetime.now(timezone.utc).isoformat(),
            # The v1 receiver uses 'PRISM' as a wire identifier.
            'producer': {'application': 'PRISM', 'display_name': 'HELIX', 'version': __version__},
            'project_id': project['engineering']['project_id'],
            'source_revision': project['lineage']['revision'],
            'configuration': {'id': selected['id'], 'name': selected['name']},
            'bundle': {'file': 'project.prismbundle', 'sha256': digest(stage / 'project.prismbundle')},
            'inputs': inputs, 'evidence_file_count': bundle['file_count'],
            'scope': 'engineering-studies',
            'model_status': 'estimated-unvalidated',
        }
        if project["geometry"].get("systems"):
            from .integrated.systems_loads import for_flight
            document.update(schema_version=2, systems=for_flight(project, configuration))
        (stage / 'handoff.json').write_text(json.dumps(document, indent=2, allow_nan=False) + '\n', encoding='utf-8')
        if destination.exists():
            raise ValueError('Handoff destination already exists')
        stage.rename(destination)
        return destination / 'handoff.json'
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def verify_receipt(handoff, receipt):
    """Read REDPOINT's acknowledgment; equality is receipt evidence, not authenticity."""
    handoff, receipt = Path(handoff), Path(receipt)
    source = json.loads(handoff.read_text(encoding='utf-8'))
    result = json.loads(receipt.read_text(encoding='utf-8'))
    if (result.get('format') != 'redpoint-prism-receipt' or result.get('schema_version') != 1
            or result.get('status') != 'received'
            or result.get('handoff_id') != source['handoff_id']
            or result.get('handoff_sha256') != digest(handoff)
            or result.get('bundle_sha256') != source['bundle']['sha256']
            or result.get('project_id') != source['project_id']
            or result.get('configuration') != source['configuration']):
        raise ValueError('Receipt does not acknowledge this exact PRISM handoff')
    if source.get("schema_version") == 2 and (
            result.get("systems_sha256") != source["systems"]["sha256"]
            or result.get("mass_source") != "declared_aircraft"
            or result.get("systems_applied") is not False):
        raise ValueError("Missing or stale REDPOINT acknowledgment of Systems and declared mass.")
    return result


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description='Export a HELIX design and simulation evidence to REDPOINT')
    parser.add_argument('--project', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--configuration', default='baseline')
    args = parser.parse_args(argv)
    print(export_handoff(load_project(args.project), args.project, args.output, configuration=args.configuration))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
