"""Original SKYFALL HELIX revision rules used by REDPOINT, isolated from the old launcher."""
from copy import deepcopy
from hashlib import sha256
import json
import math

VERSION = 1
LIMIT = 32 * 1024 * 1024


def _mapping(value, name):
    if not isinstance(value, dict):
        raise ValueError(name + ' must be a mapping.')
    return value


def _number(value, name, lower, upper=None):
    if (type(value) not in (int, float) or not math.isfinite(value)
            or value < lower or (upper is not None and value > upper)):
        suffix = f' through {upper:g}' if upper is not None else ' or greater'
        raise ValueError(f'{name} must be a finite number from {lower:g}{suffix}.')
    return value


def flight_signature(project):
    """Hash inputs; retain the original Mach-only identity at default conditions.

    Missing angles/altitude mean 0 degrees/sea level. Explicit nonzero source
    values are included; other mission and OpenVSP execution settings are not.
    The original numeric Mach representation is retained for saved identities.
    """
    _mapping(project, 'project')
    flight = _mapping(project.get('flight_condition', {}), 'flight_condition')
    workflow = _mapping(project.get('workflow', {}), 'workflow')
    analysis = _mapping(workflow.get('openvsp', {}), 'workflow.openvsp')
    mach = flight.get('mach')
    if mach is not None:
        _number(mach, 'flight_condition.mach', 0)
    result = {'mach': mach}
    for key, value, source, lower, upper in (
        ('altitude_m', flight.get('altitude_m', 0), 'flight_condition.altitude_m', 0, 20000),
        ('alpha_deg', analysis.get('alpha_deg', 0), 'workflow.openvsp.alpha_deg', -90, 90),
        ('beta_deg', analysis.get('beta_deg', 0), 'workflow.openvsp.beta_deg', -90, 90),
    ):
        value = _number(value, source, lower, upper)
        if value != 0:
            result[key] = float(value)
    return result


def encoded(value):
    data = json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    if len(data) > LIMIT:
        raise ValueError('Shared design metadata exceeds 32 MiB.')
    return data


def fingerprint(value):
    return sha256(encoded(value)).hexdigest()


def design_document(project, references):
    """Conservative geometry dependency; exclude only known non-design metadata."""
    project = deepcopy(project)
    physical = {key: value for key, value in project.items()
                if key not in {'name', 'project', 'project_name', 'description', 'results', 'lineage',
                               'artifacts', 'artifact_references', 'schema_version', 'engineering', 'mission', 'flight_condition',
                               'mass_properties', 'aerodynamics', 'aircraft', 'propulsion', 'nozzle',
                               'analysis', 'openvsp', 'workflow'}}
    physical['aircraft'] = {key: value for key, value in project.get('aircraft', {}).items()
                            if key.startswith('body_') or key == 'fuselage_planform_area_m2'}
    physical['engine_envelope'] = {key: value for key, value in project.get('propulsion', {}).items()
                                  if key in {'diameter_mm', 'length_mm', 'engine_count', 'duct_diameter_m',
                                             'inlet_diameter_mm', 'use_motor_inlet_diameter', 'engine_mode'}}
    # The installed stack can move or cut a new duct without changing its
    # outer dimensions. Undo history alone is not a geometry dependency.
    engine = project.get('propulsion', {})
    if engine.get('engine_mode') == 'willow':
        for key in ('willow_revision', 'willow_json', 'willow_placement', 'willow_cuts'):
            if key in engine:
                physical['engine_envelope'][key] = engine[key]
    # Engineering references can change without regenerating the aircraft mesh.
    domains = dict(geometry=fingerprint(physical), references=fingerprint(references),
                   engineering=fingerprint(dict(conventions=project.get('engineering', {}),
                       aircraft=project.get('aircraft', {}), mass_properties=project.get('mass_properties', {}),
                       controls=project.get('controls', {}))),
                   propulsion=fingerprint(project.get('propulsion', project.get('engine', {}))),
                   flight=fingerprint(flight_signature(project)),
                   mission=fingerprint(dict(flight=project.get('flight_condition', {}), mission=project.get('mission', {}))))
    revision = fingerprint(domains)
    return dict(version=VERSION, revision=revision, domains=domains,
                snapshot=fingerprint(dict(project=project, references=references)),
                project=project, references=deepcopy(references), units='m', frame='geometry_aru')


def refresh_design_document(document):
    """Validate and refresh only the historical Mach-only flight hash.

    This updates the shared input identity, never a completed/running analysis.
    Publishing the returned document makes an old CFD/pressure result stale.
    The original snapshot must still match, so this is not a tamper bypass.
    """
    checked = design_document(document['project'], document['references'])
    if (document.get('version') != VERSION or document.get('units') != 'm'
            or document.get('frame') != 'geometry_aru'
            or document.get('snapshot') != checked['snapshot']):
        raise ValueError('Saved shared design metadata does not match its source snapshot.')
    legacy = dict(checked['domains'], flight=fingerprint(
        {'mach': document['project'].get('flight_condition', {}).get('mach')}))
    if not any(document.get('domains') == domains and document.get('revision') == fingerprint(domains)
               for domains in (checked['domains'], legacy)):
        raise ValueError('Saved shared design revision does not match its source snapshot.')
    return checked
