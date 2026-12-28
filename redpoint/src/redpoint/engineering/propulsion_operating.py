"""Declared installed-engine maps and captured loading-case propulsion reports.

Map cells describe one identical engine at one explicitly named power setting.
Interpolation is bounded by the declared grid; no engine or flight model is fitted.
"""
from bisect import bisect_left
from copy import deepcopy
import csv
import hashlib
import io
import json
from pathlib import Path
from uuid import uuid4

from .analysis_contracts import AdapterCapabilities, AnalysisRequest, quantity, result_document, validate_result
from .atmosphere import STANDARD_GRAVITY_M_S2
from .mass_cases import _configuration, _name, _number, make_cases_request, assess_cases, MassCasesAdapter, format_cases

FORMAT = 'prism-propulsion-cases'
MAX_AXIS = 16


def validate_map(data):
    fields = {'schema_version', 'name', 'source', 'power_setting', 'basis', 'altitudes_m', 'speeds_m_s',
              'net_thrust_n', 'fuel_flow_kg_s', 'thrust_reduction_fraction'}
    if (not isinstance(data, dict) or set(data) != fields or
            type(data['schema_version']) is not int or data['schema_version'] != 1):
        raise ValueError('Unsupported propulsion operating map schema')
    for key in ('name', 'power_setting'):
        _name(data[key])
    if not isinstance(data['source'], str) or not data['source'].strip() or len(data['source']) > 2000:
        raise ValueError('Declare the operating map source (1–2000 characters)')
    if data['basis'] != 'per_engine_installed_net':
        raise ValueError('Map basis must be per_engine_installed_net; installation losses are already included')
    for key in ('altitudes_m', 'speeds_m_s'):
        axis = data[key]
        if not isinstance(axis, list) or not 1 <= len(axis) <= MAX_AXIS:
            raise ValueError('Each map axis requires 1–16 sorted distinct nodes')
        for value in axis:
            _number(value, key, minimum=0)
        if any(a >= b for a, b in zip(axis, axis[1:])):
            raise ValueError('Map axes must be strictly increasing')
    if data['altitudes_m'][-1] > 20000:
        raise ValueError('Map altitude must be within 0–20000 m')
    for key in ('net_thrust_n', 'fuel_flow_kg_s'):
        matrix = data[key]
        if not isinstance(matrix, list) or len(matrix) != len(data['altitudes_m']):
            raise ValueError('Map requires one matrix row per altitude')
        for row in matrix:
            if not isinstance(row, list) or len(row) != len(data['speeds_m_s']):
                raise ValueError('Map requires a complete rectangular altitude/TAS grid')
            for value in row:
                _number(value, key, minimum=0)
    if _number(data['thrust_reduction_fraction'], 'Map thrust reduction', minimum=0) >= 1:
        raise ValueError('Map thrust reduction must be below one')
    json.dumps(data, allow_nan=False)


def validate_operating_maps(project):
    if 'propulsion_operating' not in project:
        return
    data = project['propulsion_operating']
    if (not isinstance(data, dict) or set(data) != {'schema_version', 'configurations'} or
            type(data['schema_version']) is not int or data['schema_version'] != 1 or
            not isinstance(data['configurations'], dict)):
        raise ValueError('Unsupported project operating-map schema')
    identifiers = {x['id'] for x in project['design_configurations']['items']}
    if set(data['configurations']) - identifiers:
        raise ValueError('Operating map refers to an unknown configuration')
    for value in data['configurations'].values():
        validate_map(value)


def get_operating_map(project, configuration='baseline'):
    validate_operating_maps(project)
    identifier = _configuration(project, configuration)['id']
    return deepcopy(project.get('propulsion_operating', {}).get('configurations', {}).get(identifier))


def set_operating_map(project, data, configuration='baseline'):
    from .integrated.model import validate_project
    from .lineage import refresh
    if data is not None:
        validate_map(data)
    updated = deepcopy(project)
    identifier = _configuration(updated, configuration)['id']
    entries = updated.setdefault('propulsion_operating', {'schema_version': 1, 'configurations': {}})['configurations']
    if data is None:
        entries.pop(identifier, None)
    else:
        entries[identifier] = deepcopy(data)
    validate_project(updated)
    return refresh(updated)


def _bracket(axis, value):
    if not axis[0] <= value <= axis[-1]:
        return None
    upper = bisect_left(axis, value)
    if axis[upper] == value:
        return upper, upper, 0.0
    lower = upper - 1
    return lower, upper, (value - axis[lower]) / (axis[upper] - axis[lower])


def evaluate_map(data, altitude_m, speed_m_s, engine_count):
    validate_map(data)
    return _evaluate_validated_map(data, altitude_m, speed_m_s, engine_count)


def _evaluate_validated_map(data, altitude_m, speed_m_s, engine_count):
    """Internal evaluation of an already validated, detached map."""
    _number(altitude_m, 'Altitude', minimum=0)
    _number(speed_m_s, 'True airspeed', minimum=0)
    if type(engine_count) is not int or engine_count not in (1, 2):
        raise ValueError('Map installation requires one or two identical engines')
    altitude = _bracket(data['altitudes_m'], altitude_m)
    speed = _bracket(data['speeds_m_s'], speed_m_s)
    if altitude is None or speed is None:
        return {'status': 'outside_declared_map', 'quantities': {}, 'interpolation': None}
    a, b, t = altitude
    c, d, u = speed
    values = {}
    for key in ('net_thrust_n', 'fuel_flow_kg_s'):
        grid = data[key]
        lower = (1 - u) * grid[a][c] + u * grid[a][d]
        upper = (1 - u) * grid[b][c] + u * grid[b][d]
        values[key] = engine_count * ((1 - t) * lower + t * upper)
    thrust = values['net_thrust_n']
    return {'status': 'available', 'quantities': {
        'installed_operating_thrust': quantity(thrust, 'N'),
        'lower_operating_thrust': quantity(thrust * (1 - data['thrust_reduction_fraction']), 'N'),
        'installed_fuel_flow': quantity(values['fuel_flow_kg_s'], 'kg/s')},
        'interpolation': {'altitude_indices': [a, b], 'speed_indices': [c, d],
                          'altitude_fraction': t, 'speed_fraction': u}}


def make_propulsion_request(project, *, configuration='baseline', confirm_budget=False):
    data = get_operating_map(project, configuration)
    if data is None:
        raise ValueError('Declare an operating map for the selected configuration first')
    source = make_cases_request(project, configuration=configuration, confirm_budget=confirm_budget).to_document()
    source.update(adapter_id=PropulsionCasesAdapter.capabilities.id,
                  adapter_version=PropulsionCasesAdapter.capabilities.version, operation='propulsion_cases')
    source['settings']['operating_map'] = data
    request = AnalysisRequest.from_document(source)
    assess_propulsion(request)
    return request


def assess_propulsion(request, *, checkpoint=None):
    source = request.to_document()
    if (source['adapter_id'] != PropulsionCasesAdapter.capabilities.id or
            source['adapter_version'] != PropulsionCasesAdapter.capabilities.version or
            source['operation'] != 'propulsion_cases' or
            set(source['settings']) != {'budget', 'screening', 'review_confirmed', 'operating_map'}):
        raise ValueError('Incompatible propulsion-cases request')
    base = deepcopy(source)
    data = base['settings'].pop('operating_map')
    validate_map(data)
    base.update(adapter_id=MassCasesAdapter.capabilities.id, adapter_version=MassCasesAdapter.capabilities.version,
                operation='mass_cases')
    report = assess_cases(AnalysisRequest.from_document(base), checkpoint=checkpoint)
    report.update(format=FORMAT, input_fingerprint=request.input_fingerprint)
    report['operating_map'] = deepcopy(data)
    report['operating_engine_count'] = source['settings']['screening']['propulsion']['engine_count']
    for row in report['cases']:
        conditions = row['conditions']
        operating = evaluate_map(data, conditions['altitude_m'], conditions['speed_m_s'], report['operating_engine_count'])
        row['operating'] = operating
        if operating['status'] != 'available':
            continue
        q = operating['quantities']
        weight = row['quantities']['assessment_mass']['value'] * STANDARD_GRAVITY_M_S2
        q['operating_thrust_to_weight'] = quantity(q['installed_operating_thrust']['value'] / weight, '1')
        q['lower_operating_thrust_to_weight'] = quantity(q['lower_operating_thrust']['value'] / weight, '1')
        flow = q['installed_fuel_flow']['value']
        operating['fuel_duration_status'] = 'constant_flow_only' if flow > 0 else 'zero_declared_flow'
        if flow > 0:
            q['constant_flow_fuel_duration'] = quantity(row['quantities']['fuel_mass']['value'] / flow, 's')
    report['operating_coverage'] = 'complete' if all(x['operating']['status'] == 'available' for x in report['cases']) else 'incomplete'
    report['sampled_operating_envelope'] = {}
    for name, reducer in [('lower_operating_thrust_to_weight', min), ('installed_fuel_flow', max),
                          ('constant_flow_fuel_duration', min)]:
        eligible = [x for x in report['cases'] if name in x['operating']['quantities']]
        key = ('maximum_' if reducer is max else 'minimum_') + name
        entry = {'status': 'available' if eligible else 'unavailable', 'quantity': None, 'case_ids': [],
                 'excluded_case_ids': [x['id'] for x in report['cases'] if name not in x['operating']['quantities']]}
        if eligible:
            value = reducer(x['operating']['quantities'][name]['value'] for x in eligible)
            entry['quantity'] = quantity(value, eligible[0]['operating']['quantities'][name]['unit'])
            entry['case_ids'] = [x['id'] for x in eligible if x['operating']['quantities'][name]['value'] == value]
            report['quantities'][key] = deepcopy(entry['quantity'])
        report['sampled_operating_envelope'][key] = entry
    report['warnings'] += [
        'Operating thrust and fuel flow use the declared map at its named power setting; values are per-engine installed net and are multiplied by engine count once. No further installation factor is applied.',
        'Bilinear interpolation is confined to the declared grid; out-of-grid cases have no operating quantities and never fall back to static thrust.',
        'Fuel divided by constant declared flow is a duration estimate at that fixed condition, not mission endurance, usable-fuel certification or fuel-burn simulation.',
        'Static screens remain separate. Operating T/W is informational; no drag or required flight thrust has been assessed.']
    json.dumps(report, allow_nan=False)
    return report


def propulsion_csv(report):
    from .mass_cases import cases_csv
    rows = list(csv.DictReader(io.StringIO(cases_csv(report))))
    metrics = ('installed_operating_thrust', 'lower_operating_thrust', 'installed_fuel_flow',
               'operating_thrust_to_weight', 'lower_operating_thrust_to_weight', 'constant_flow_fuel_duration')
    labels = ('installed_operating_thrust_n', 'lower_operating_thrust_n', 'installed_fuel_flow_kg_s',
              'operating_thrust_to_weight', 'lower_operating_thrust_to_weight', 'constant_flow_fuel_duration_s')
    columns = list(rows[0]) + ['operating_status', 'fuel_duration_status'] + list(labels)
    for row, case in zip(rows, report['cases']):
        op = case['operating']
        row.update(operating_status=op['status'], fuel_duration_status=op.get('fuel_duration_status', 'unavailable'))
        row.update({label: op['quantities'].get(key, {}).get('value', '') for key, label in zip(metrics, labels)})
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


class PropulsionCasesAdapter:
    capabilities = AdapterCapabilities('prism.propulsion-cases', '1.0.0', ('propulsion_cases',),
        setting_types=(('budget', 'object'), ('screening', 'object'), ('review_confirmed', 'boolean'), ('operating_map', 'object')),
        required_settings=('budget', 'screening', 'review_confirmed', 'operating_map'),
        output_quantities=(('case_count', '1'), ('maximum_mass', 'kg')))

    def availability(self):
        return {'available': True, 'reason': 'Built-in declared propulsion maps and captured loading cases'}

    def execute_job(self, request, directory, context):
        return self._write(request, directory, checkpoint=context.progress)

    def execute(self, request, directory):
        return self._write(request, directory)

    @staticmethod
    def verify_cached_run(directory):
        read_propulsion_run(directory)

    @staticmethod
    def _write(request, directory, *, checkpoint=None):
        report = assess_propulsion(request, checkpoint=checkpoint)
        root = Path(directory)
        (root / 'propulsion-cases.json').write_text(json.dumps(report, indent=2, allow_nan=False) + '\n', encoding='utf-8')
        (root / 'propulsion-cases.csv').write_bytes(propulsion_csv(report).encode('utf-8'))
        artifacts = [{'id': str(uuid4()), 'path': name, 'media_type': media,
                      'sha256': hashlib.sha256((root / name).read_bytes()).hexdigest()}
                     for name, media in [('propulsion-cases.json', 'application/json'), ('propulsion-cases.csv', 'text/csv')]]
        if checkpoint:
            checkpoint(.9, 'Operating map report and CSV written')
        return result_document(request, 'succeeded', quantities=report['quantities'], artifacts=artifacts, warnings=report['warnings'])


def read_propulsion_run(directory):
    from .analysis_history import _relative
    root = Path(directory).expanduser().resolve()
    request = AnalysisRequest.from_document(json.loads((root / 'request.json').read_text(encoding='utf-8')))
    result = json.loads((root / 'result.json').read_text(encoding='utf-8'))
    validate_result(result, request, root)
    if result['status'] != 'succeeded':
        raise ValueError('Propulsion assessment did not succeed: ' + result['status'])
    paths = {}
    for name in ('propulsion-cases.json', 'propulsion-cases.csv'):
        matches = [x['path'] for x in result['artifacts'] if Path(x['path']).name == name]
        if len(matches) != 1:
            raise ValueError('Missing or ambiguous propulsion artifact: ' + name)
        paths[name] = _relative(root, matches[0])
    report = json.loads(paths['propulsion-cases.json'].read_text(encoding='utf-8'))
    if (report != assess_propulsion(request) or result['quantities'] != report['quantities'] or
            result['warnings'] != report['warnings'] or
            paths['propulsion-cases.csv'].read_bytes() != propulsion_csv(report).encode('utf-8')):
        raise ValueError('Propulsion assessment disagrees with captured inputs')
    return {'status': 'verified', 'directory': str(root), 'request': request.to_document(), 'result': result, 'report': report}


def compare_propulsion_request(request, project):
    source = request.to_document()
    if source['project_id'] != project['engineering']['project_id']:
        return 'different_project'
    config = next((x for x in project['design_configurations']['items'] if x['id'] == source['configuration_id']), None)
    if config is None:
        return 'configuration_missing'
    if source['adapter_version'] != PropulsionCasesAdapter.capabilities.version:
        return 'adapter_unsupported'
    try:
        if get_operating_map(project, config['name']) is None:
            return 'operating_map_missing'
        from .mass_cases import get_budget
        if get_budget(project, config['name']) is None:
            return 'budget_missing'
        current = make_propulsion_request(project, configuration=config['name'], confirm_budget=True)
    except (OSError, ValueError, KeyError, TypeError):
        return 'inputs_invalid'
    return 'current' if current.input_fingerprint == request.input_fingerprint else 'stale'


def format_propulsion(report):
    lines = [format_cases(report), '', f"Operating map: {report['operating_map']['name']} | {report['operating_map']['power_setting']}",
             'Source: ' + report['operating_map']['source'], 'Operating coverage: ' + report['operating_coverage']]
    for row in report['cases']:
        op = row['operating']
        lines += ['', row['name'] + ': ' + op['status']]
        for key, value in op['quantities'].items():
            lines.append(f"  {key.replace('_', ' ')}: {value['value']:.6g} {value['unit']}")
    lines += ['', 'Sampled operating extrema (available cases only)']
    for key, entry in report['sampled_operating_envelope'].items():
        value = entry['quantity']
        names = [x['name'] for x in report['cases'] if x['id'] in entry['case_ids']]
        lines.append(key.replace('_', ' ') + ': ' + (f"{value['value']:.6g} {value['unit']} ({', '.join(names)})" if value else 'unavailable'))
        if entry['excluded_case_ids']:
            lines.append(f"  {len(entry['excluded_case_ids'])} case(s) excluded: quantity unavailable; full-envelope claim not established.")
    return '\n'.join(lines)
