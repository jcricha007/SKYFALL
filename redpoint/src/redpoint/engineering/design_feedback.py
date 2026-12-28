"""Reviewable design-mass feedback from verified, current captured assessments."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from uuid import UUID, uuid4

from .aircraft import resolve_configuration
from .analysis_contracts import AnalysisRequest
from .analysis_history import compare_request
from .integrated.model import validate_project
from .lineage import digest, refresh

FORMAT = 'prism-design-feedback'
MAX_RECEIPTS = 256


def _verified_run(directory):
    root = Path(directory).expanduser().resolve()
    request = AnalysisRequest.from_document(json.loads((root / 'request.json').read_text(encoding='utf-8')))
    identifier = request.to_document()['adapter_id']
    if identifier == 'prism.mass-sizing':
        from .mass_sizing import read_sizing_run
        details = read_sizing_run(root)
        if details['report']['mass_basis'] != 'layout':
            raise ValueError('Design-basis sizing has no independent mass to apply; select a layout assessment')
    elif identifier == 'prism.mass-cases':
        from .mass_cases import read_cases_run
        details = read_cases_run(root)
    elif identifier == 'prism.propulsion-cases':
        from .propulsion_operating import read_propulsion_run
        details = read_propulsion_run(root)
    else:
        raise ValueError('Choose a verified layout, mass-case or propulsion-case assessment')
    return details, AnalysisRequest.from_document(details['request'])


def _changed(project, config, mass):
    updated = deepcopy(project)
    if config['name'] == 'baseline':
        updated['aircraft']['design_mass_kg'] = mass
    else:
        item = next(x for x in updated['design_configurations']['items'] if x['id'] == config['id'])
        item['overrides']['aircraft.design_mass_kg'] = mass
    validate_project(updated)
    # A baseline change can invalidate an otherwise valid variant (e.g. its dry mass).
    for item in updated['design_configurations']['items']:
        validate_project(resolve_configuration(updated, item['name']))
    return updated


def preview_feedback(project, directory, *, case_id=None):
    """Never mutate project or run. Return a deterministic, guarded change proposal."""
    details, request = _verified_run(directory)
    match = compare_request(request, project)
    if match != 'current':
        raise ValueError('Feedback requires current captured inputs; source comparison: ' + match)
    source, report = details['request'], details['report']
    config = next(x for x in project['design_configurations']['items'] if x['id'] == source['configuration_id'])
    if 'cases' in report:
        selected = next((x for x in report['cases'] if x['id'] == case_id), None)
        if selected is None:
            raise ValueError('Select an explicit captured loading-case UUID for feedback')
        mass = selected['quantities']['assessment_mass']['value']
        selection = {'case_id': selected['id'], 'case_name': selected['name']}
    else:
        if case_id is not None:
            raise ValueError('Layout mass feedback does not accept a loading case')
        mass = report['quantities']['assessment_mass']['value']
        selection = {'case_id': None, 'case_name': None}
    before = resolve_configuration(project, config['name'])['aircraft']['design_mass_kg']
    if before == mass:
        raise ValueError('The selected assessment already matches the declared design mass')
    changed = _changed(project, config, mass)
    affected = []
    for item in project['design_configurations']['items']:
        prior = resolve_configuration(project, item['name'])['aircraft']['design_mass_kg']
        after = resolve_configuration(changed, item['name'])['aircraft']['design_mass_kg']
        if prior != after:
            affected.append({'id': item['id'], 'name': item['name'], 'before_kg': prior, 'after_kg': after})
    proposal = {'format': FORMAT, 'format_version': 1, 'project_id': source['project_id'],
        'project_guard': digest(refresh(project)), 'configuration': {'id': config['id'], 'name': config['name']},
        'source': {'directory': details['directory'], 'adapter_id': source['adapter_id'],
                   'request_id': source['request_id'], 'input_fingerprint': request.input_fingerprint,
                   'request_sha256': hashlib.sha256((Path(details['directory']) / 'request.json').read_bytes()).hexdigest(),
                   'result_sha256': hashlib.sha256((Path(details['directory']) / 'result.json').read_bytes()).hexdigest(), **selection},
        'changes': [{'path': 'aircraft.design_mass_kg', 'before': before, 'after': mass, 'unit': 'kg'}],
        'affected_configurations': affected,
        'review_notes': ['Only declared design mass changes. Dry mass, MTOW, wing geometry, engine specifications and historical reports stay as captured.',
                         'Baseline edits also affect variants inheriting design mass, listed explicitly above.',
                         'This is a reviewed input edit, not mass convergence, feasibility or engineering qualification.']}
    proposal['proposal_id'] = digest(proposal)
    return proposal


def _validate_proposal(proposal):
    def identity(value):
        if not isinstance(value, str) or str(UUID(value)) != value:
            raise ValueError('Feedback identities must be canonical UUID strings')

    def checksum(value):
        if not isinstance(value, str) or len(value) != 64 or any(c not in '0123456789abcdef' for c in value):
            raise ValueError('Feedback fingerprints must be SHA-256 strings')

    fields = {'format', 'format_version', 'project_id', 'project_guard', 'configuration', 'source', 'changes',
              'affected_configurations', 'review_notes', 'proposal_id'}
    if (not isinstance(proposal, dict) or set(proposal) != fields or proposal['format'] != FORMAT or
            type(proposal['format_version']) is not int or proposal['format_version'] != 1):
        raise ValueError('Unsupported design-feedback proposal')
    unsigned = {k: v for k, v in proposal.items() if k != 'proposal_id'}
    if proposal['proposal_id'] != digest(unsigned):
        raise ValueError('Design-feedback proposal was modified; preview it again')
    identity(proposal['project_id'])
    checksum(proposal['project_guard'])
    config = proposal['configuration']
    if not isinstance(config, dict) or set(config) != {'id', 'name'} or not isinstance(config['name'], str) or not config['name'].strip():
        raise ValueError('Invalid feedback configuration')
    identity(config['id'])
    source = proposal['source']
    if (not isinstance(source, dict) or set(source) != {'directory', 'adapter_id', 'request_id', 'input_fingerprint',
            'request_sha256', 'result_sha256', 'case_id', 'case_name'} or
            not isinstance(source['directory'], str) or not source['directory'].strip() or '\x00' in source['directory'] or
            source['adapter_id'] not in {'prism.mass-sizing', 'prism.mass-cases', 'prism.propulsion-cases'}):
        raise ValueError('Invalid feedback source record')
    identity(source['request_id'])
    for key in ('input_fingerprint', 'request_sha256', 'result_sha256'):
        checksum(source[key])
    if source['case_id'] is None:
        if source['case_name'] is not None or source['adapter_id'] != 'prism.mass-sizing':
            raise ValueError('Feedback loading-case identity is required')
    else:
        identity(source['case_id'])
        if source['adapter_id'] == 'prism.mass-sizing' or not isinstance(source['case_name'], str) or not source['case_name'].strip():
            raise ValueError('Invalid feedback loading-case record')
    change = proposal['changes']
    if (not isinstance(change, list) or len(change) != 1 or not isinstance(change[0], dict) or
            set(change[0]) != {'path', 'before', 'after', 'unit'} or
            change[0]['path'] != 'aircraft.design_mass_kg' or change[0]['unit'] != 'kg'):
        raise ValueError('Feedback supports one declared design-mass edit only')
    from .mass_cases import _number
    for field in ('before', 'after'):
        if _number(change[0][field], 'Design mass', minimum=0) <= 0:
            raise ValueError('Design mass must be positive')
    affected = proposal['affected_configurations']
    if not isinstance(affected, list) or not affected:
        raise ValueError('Feedback must list affected configurations')
    seen = set()
    for item in affected:
        if (not isinstance(item, dict) or set(item) != {'id', 'name', 'before_kg', 'after_kg'} or
                not isinstance(item['name'], str) or not item['name'].strip()):
            raise ValueError('Invalid affected feedback configuration')
        identity(item['id'])
        if item['id'] in seen:
            raise ValueError('Duplicate affected feedback configuration')
        seen.add(item['id'])
        for key in ('before_kg', 'after_kg'):
            if _number(item[key], 'Affected design mass', minimum=0) <= 0:
                raise ValueError('Affected design mass must be positive')
    if config['id'] not in seen:
        raise ValueError('Feedback target must be listed among affected configurations')
    if not isinstance(proposal['review_notes'], list) or not all(isinstance(x, str) for x in proposal['review_notes']):
        raise ValueError('Feedback review notes must be text')


def apply_feedback(project, proposal, *, confirmed=False):
    """Reverify the source and exact proposal before returning revised draft state."""
    if confirmed is not True:
        raise ValueError('Confirm review of the exact proposed design edit and affected configurations')
    _validate_proposal(proposal)
    if proposal['project_guard'] != digest(refresh(project)):
        raise ValueError('Project changed after feedback preview; preview it again')
    expected = preview_feedback(project, proposal['source']['directory'], case_id=proposal['source']['case_id'])
    if proposal != expected:
        raise ValueError('Feedback source or proposal changed; preview it again')
    updated = _changed(project, proposal['configuration'], proposal['changes'][0]['after'])
    receipts = updated.setdefault('design_feedback', {'schema_version': 1, 'receipts': []})['receipts']
    if len(receipts) >= MAX_RECEIPTS:
        raise ValueError('Feedback history is full (256 receipts); no edit applied')
    receipts.append({'id': str(uuid4()), 'reviewed_at': datetime.now(timezone.utc).isoformat(),
                     'confirmed': True, 'proposal': deepcopy(proposal)})
    validate_project(updated)
    return refresh(updated)


def validate_feedback_history(project):
    if 'design_feedback' not in project:
        return
    data = project['design_feedback']
    if (not isinstance(data, dict) or set(data) != {'schema_version', 'receipts'} or
            type(data['schema_version']) is not int or data['schema_version'] != 1 or
            not isinstance(data['receipts'], list) or len(data['receipts']) > MAX_RECEIPTS):
        raise ValueError('Unsupported design-feedback history')
    identifiers = set()
    for receipt in data['receipts']:
        if (not isinstance(receipt, dict) or set(receipt) != {'id', 'reviewed_at', 'confirmed', 'proposal'} or
                receipt['confirmed'] is not True or receipt['id'] in identifiers):
            raise ValueError('Invalid design-feedback receipt')
        if not isinstance(receipt['id'], str) or str(UUID(receipt['id'])) != receipt['id']:
            raise ValueError('Invalid feedback receipt identity')
        identifiers.add(receipt['id'])
        if datetime.fromisoformat(receipt['reviewed_at']).utcoffset() is None:
            raise ValueError('Feedback review timestamp requires a timezone')
        _validate_proposal(receipt['proposal'])


def format_feedback(proposal):
    change = proposal['changes'][0]
    lines = [f"Configuration: {proposal['configuration']['name']}",
             f"Declared design mass: {change['before']:.6g} → {change['after']:.6g} kg", 'Affected configurations:']
    lines += [f"  {x['name']}: {x['before_kg']:.6g} → {x['after_kg']:.6g} kg" for x in proposal['affected_configurations']]
    lines += ['', 'Source: ' + proposal['source']['adapter_id'], 'Run: ' + proposal['source']['directory']]
    if proposal['source']['case_name']:
        lines += ['Loading case: ' + proposal['source']['case_name']]
    return '\n'.join(lines + [''] + proposal['review_notes'])
