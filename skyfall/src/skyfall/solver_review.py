"""Compile checked, revision-bound WHISPER and ANVIL results in one review."""
from copy import deepcopy

from .engineering_inputs import compile_inputs, validate_snapshot
from .helix_properties import configuration
from .producer_inputs import load_mapping


def review_solvers(scenario, design, paths, *, replace_mass=False):
    if not design or not design.get('sha256'):
        raise ValueError('Apply HELIX properties or bind an aircraft revision before importing results.')
    if not 1 <= len(paths) <= 2:
        raise ValueError('Choose one WHISPER mapping, one ANVIL mapping, or both.')
    validate_snapshot(scenario)
    expected = configuration(design)
    previous = scenario.get('engineering_inputs', {}).get('bundle', {}).get('inputs', {})
    inputs = {}
    for path in paths:
        bundle = load_mapping(path)
        if bundle['configuration_id'] != expected:
            raise ValueError('Solver results belong to a different aircraft revision.')
        domain, item = next(iter(bundle['inputs'].items()))
        if domain in inputs:
            raise ValueError('Choose only one result per solver.')
        if domain == 'aero' and not ('coefficient_maps' in item or 'aerodynamics' in item):
            raise ValueError('WHISPER needs a reviewed aerodynamic model or coefficient maps and envelope. '
                             'Import a single CFD point separately as evidence.')
        if domain == 'structures' and 'mass' not in item:
            raise ValueError('ANVIL needs total mass, CG and inertia. Modal participation is evidence only.')
        if domain == 'aero' and 'aerodynamics' in previous.get(domain, {}) and 'aerodynamics' not in item:
            raise ValueError('Include the previously mapped aerodynamic model to retain its source.')
        inputs[domain] = item

    if 'structures' in inputs and 'mass' in previous.get('cad', {}):
        if not replace_mass:
            raise ValueError('HELIX already supplies mass. Select Use ANVIL mass to review a replacement.')
        cad = deepcopy(previous['cad'])
        cad.pop('mass')
        if 'reference' not in cad and 'evidence' not in cad:
            cad['evidence'] = 'Prior CAD mass superseded by reviewed ANVIL mass.'
        inputs['cad'] = cad
    proposal = dict(schema_version=1, kind='redpoint-engineering-inputs',
                    configuration_id=expected, inputs=inputs)
    return compile_inputs(scenario, proposal, design=design)
