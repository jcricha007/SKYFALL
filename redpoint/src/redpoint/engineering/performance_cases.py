"""Captured polar/table aerodynamic screening for declared loading cases."""
from copy import deepcopy
import csv
import hashlib
import io
import json
import math
from pathlib import Path
from uuid import uuid4

from .performance_aerodynamics import aerodynamic_point
from .analysis_contracts import AdapterCapabilities, AnalysisRequest, quantity, result_document, validate_result
from .atmosphere import STANDARD_GRAVITY_M_S2, standard_atmosphere
from .mass_cases import _configuration, _name, _number, make_cases_request, assess_cases, MassCasesAdapter
from .propulsion_operating import get_operating_map, evaluate_map, validate_map

FORMAT = 'prism-performance-cases'


def validate_aero_definition(data):
    if isinstance(data, dict) and data.get('model') == 'tabulated_total_drag':
        from .aero_tables import validate_drag_table
        validate_drag_table(data)
        return
    fields = {'schema_version', 'name', 'source', 'model', 'reference_area_basis', 'zero_lift_drag_coefficient',
              'oswald_efficiency', 'drag_multiplier', 'minimum_mach', 'maximum_mach',
              'maximum_valid_lift_coefficient', 'maximum_dynamic_pressure_pa'}
    if (not isinstance(data, dict) or set(data) != fields or type(data['schema_version']) is not int or data['schema_version'] != 1):
        raise ValueError('Unsupported aerodynamic definition schema')
    _name(data['name'])
    if not isinstance(data['source'], str) or not data['source'].strip() or len(data['source']) > 2000:
        raise ValueError('Declare the aerodynamic source and assumptions (1–2000 characters)')
    if data['model'] != 'parabolic_polar' or data['reference_area_basis'] != 'generated_exposed_wing':
        raise ValueError('This model requires a parabolic polar referenced to generated exposed-wing area')
    _number(data['zero_lift_drag_coefficient'], 'Zero-lift drag coefficient', minimum=0)
    if not 0 < _number(data['oswald_efficiency'], 'Oswald efficiency') <= 1:
        raise ValueError('Oswald efficiency must be within (0, 1]')
    _number(data['drag_multiplier'], 'Drag allowance multiplier', minimum=1)
    low = _number(data['minimum_mach'], 'Minimum Mach', minimum=0)
    high = _number(data['maximum_mach'], 'Maximum Mach', minimum=0)
    if not low < high <= .3:
        raise ValueError('Low-speed polar bounds require 0 <= minimum Mach < maximum Mach <= 0.3')
    for key in ('maximum_valid_lift_coefficient', 'maximum_dynamic_pressure_pa'):
        if _number(data[key], key, minimum=0) <= 0:
            raise ValueError(key + ' must be positive')
    json.dumps(data, allow_nan=False)


def validate_performance_inputs(project):
    if 'performance_inputs' not in project:
        return
    data = project['performance_inputs']
    if (not isinstance(data, dict) or set(data) != {'schema_version', 'configurations'} or
            type(data['schema_version']) is not int or data['schema_version'] != 1 or not isinstance(data['configurations'], dict)):
        raise ValueError('Unsupported project performance-input schema')
    identifiers = {x['id'] for x in project['design_configurations']['items']}
    if set(data['configurations']) - identifiers:
        raise ValueError('Aerodynamic definition refers to an unknown configuration')
    for value in data['configurations'].values():
        validate_aero_definition(value)


def get_aero_definition(project, configuration='baseline'):
    validate_performance_inputs(project)
    identifier = _configuration(project, configuration)['id']
    return deepcopy(project.get('performance_inputs', {}).get('configurations', {}).get(identifier))


def set_aero_definition(project, data, configuration='baseline'):
    from .integrated.model import validate_project
    from .lineage import refresh
    if data is not None:
        validate_aero_definition(data)
    updated = deepcopy(project)
    identifier = _configuration(updated, configuration)['id']
    entries = updated.setdefault('performance_inputs', {'schema_version': 1, 'configurations': {}})['configurations']
    if data is None:
        entries.pop(identifier, None)
    else:
        entries[identifier] = deepcopy(data)
    validate_project(updated)
    return refresh(updated)


def draft_aero_definition(project, configuration='baseline'):
    """An explicitly unvalidated editable draft; never silently adopted by a run."""
    from .aircraft import resolve_configuration
    effective = resolve_configuration(project, configuration)
    return {'schema_version': 1, 'name': 'Declared low-speed polar',
        'source': 'Unvalidated project assumptions; review coefficients, reference area and validity limits before use',
        'model': 'parabolic_polar', 'reference_area_basis': 'generated_exposed_wing',
        'zero_lift_drag_coefficient': effective['aerodynamics']['zero_lift_drag_coefficient'],
        'oswald_efficiency': effective['aerodynamics']['oswald_efficiency'], 'drag_multiplier': 1.0,
        'minimum_mach': 0.0, 'maximum_mach': .3,
        'maximum_valid_lift_coefficient': effective['aerodynamics']['maximum_lift_coefficient'],
        'maximum_dynamic_pressure_pa': effective['workflow'].get('maximum_dynamic_pressure_pa', 50000.0)}


def make_performance_request(project, *, configuration='baseline', confirm_inputs=False):
    if confirm_inputs is not True:
        raise ValueError('Confirm the whole-aircraft budget, aerodynamic source/reference basis, limits and any operating map')
    model = get_aero_definition(project, configuration)
    if model is None:
        raise ValueError('Declare an aerodynamic definition for the selected configuration first')
    source = make_cases_request(project, configuration=configuration, confirm_budget=True).to_document()
    source.update(adapter_id=PerformanceCasesAdapter.capabilities.id,
                  adapter_version=PerformanceCasesAdapter.capabilities.version, operation='performance_cases')
    source['settings']['aerodynamic_model'] = model
    operating = get_operating_map(project, configuration)
    if operating is not None:
        source['settings']['operating_map'] = operating
    request = AnalysisRequest.from_document(source)
    assess_performance(request)
    return request


def _extrema(rows, name, reducer):
    eligible = [x for x in rows if name in x['performance']['quantities']]
    entry = {'status': 'available' if eligible else 'unavailable', 'quantity': None, 'case_ids': [],
             'excluded_case_ids': [x['id'] for x in rows if name not in x['performance']['quantities']]}
    if eligible:
        value = reducer(x['performance']['quantities'][name]['value'] for x in eligible)
        entry['quantity'] = quantity(value, eligible[0]['performance']['quantities'][name]['unit'])
        entry['case_ids'] = [x['id'] for x in eligible if x['performance']['quantities'][name]['value'] == value]
    return entry


def assess_performance(request, *, checkpoint=None):
    """Reuse captured mass/lift and the existing induced-drag model; no live reads."""
    source = request.to_document()
    required = {'budget', 'screening', 'review_confirmed', 'aerodynamic_model'}
    settings = source['settings']
    if (source['adapter_id'] != PerformanceCasesAdapter.capabilities.id or
            source['adapter_version'] != PerformanceCasesAdapter.capabilities.version or source['operation'] != 'performance_cases' or
            not required <= set(settings) or set(settings) - required - {'operating_map'}):
        raise ValueError('Incompatible performance-cases request')
    base = deepcopy(source)
    model = base['settings'].pop('aerodynamic_model')
    operating_map = base['settings'].pop('operating_map', None)
    validate_aero_definition(model)
    if operating_map is not None:
        validate_map(operating_map)
    elif 'operating_map' in settings:
        raise ValueError('Omit an unavailable operating map; null is not an operating-map object')
    base.update(adapter_id=MassCasesAdapter.capabilities.id, adapter_version=MassCasesAdapter.capabilities.version, operation='mass_cases')
    report = assess_cases(AnalysisRequest.from_document(base), checkpoint=checkpoint)
    refs = source['aircraft']['references']
    area = _number(refs['area_m2'], 'Solved exposed wing area', minimum=0)
    span = _number(refs['span_m'], 'Solved wing span', minimum=0)
    if area <= 0 or span <= 0:
        raise ValueError('Performance requires positive solved wing area and span')
    aspect_ratio = span * span / area
    if not math.isfinite(aspect_ratio) or aspect_ratio <= 0:
        raise ValueError('Solved aspect ratio must be finite and positive')
    report.update(format=FORMAT, input_fingerprint=request.input_fingerprint, aerodynamic_model=deepcopy(model),
        operating_map=deepcopy(operating_map), reference_geometry={'area_m2': area, 'span_m': span,
        'aspect_ratio': aspect_ratio, 'area_basis': 'generated_exposed_wing'}, static_screening_status=report['screening_status'])
    tabulated = model['model'] == 'tabulated_total_drag'
    if tabulated:
        report['aerodynamic_reference'] = {'coefficient_area_m2': model['reference_area_m2'],
            'area_basis': model['reference_area_basis'], 'force_basis': model['force_basis'],
            'reported_coefficient_area_m2': area, 'reported_area_basis': 'generated_exposed_wing'}
    count = settings['screening']['propulsion']['engine_count']
    for row in report['cases']:
        if checkpoint:
            checkpoint(.8, 'Evaluating captured aerodynamic coverage and operating margins')
        conditions, mass_q = row['conditions'], row['quantities']
        speed = conditions['speed_m_s']
        mach = speed / standard_atmosphere(conditions['altitude_m']).speed_of_sound_m_s
        cl = mass_q['required_lift_coefficient']['value']
        pressure = conditions['dynamic_pressure_pa']
        lift_ok = row['screens']['lift_at_case_condition']
        aero = aerodynamic_point(model, mach=mach, cl=cl, pressure=pressure, area=area,
            aspect_ratio=aspect_ratio, lift_ok=lift_ok)
        aero_status = aero['status']
        operating = (evaluate_map(operating_map, conditions['altitude_m'], speed, count) if operating_map is not None else
                     {'status': 'operating_map_missing', 'quantities': {}, 'interpolation': None})
        q = aero['quantities']
        checks = {'lift_within_declared_limit': lift_ok,
                  'mass_within_takeoff_limit': row['screens']['mass_within_takeoff_limit'],
                  'mass_not_below_declared_dry': row['screens']['mass_not_below_declared_dry'],
                  'dynamic_pressure_within_limit': pressure <= model['maximum_dynamic_pressure_pa'],
                  'reduced_thrust_covers_drag': None}
        if operating['status'] == 'available':
            q.update(deepcopy(operating['quantities']))
            flow = q['installed_fuel_flow']['value']
            if flow > 0:
                q['constant_flow_fuel_duration'] = quantity(mass_q['fuel_mass']['value'] / flow, 's')
            if aero_status == 'available':
                margin = q['lower_operating_thrust']['value'] - q['allowed_drag']['value']
                q.update(lower_thrust_margin=quantity(margin, 'N'),
                         force_balance_acceleration=quantity(margin / mass_q['assessment_mass']['value'], 'm/s2'),
                         excess_power=quantity(margin * speed, 'W'))
                checks['reduced_thrust_covers_drag'] = margin >= 0
        status = ('attention' if any(x is False for x in checks.values()) else
                  'incomplete' if aero_status != 'available' or operating['status'] != 'available' else 'margins_met')
        row['static_screening_status'], row['static_screens'] = row['screening_status'], row['screens']
        row['screening_status'], row['screens'] = status, deepcopy(checks)
        row['performance'] = {'aerodynamic_status': aero_status, 'propulsion_status': operating['status'],
            'quantities': q, 'checks': checks, 'status': status, 'operating_interpolation': operating['interpolation'],
            'fuel_duration_status': ('constant_flow_only' if q.get('installed_fuel_flow', {}).get('value', 0) > 0 else
                                     'zero_declared_flow' if operating['status'] == 'available' else 'unavailable')}
        if tabulated:
            row['performance']['aerodynamic_interpolation'] = aero['interpolation']
    rows = report['cases']
    report['coverage'] = {'aerodynamic_cases': sum(x['performance']['aerodynamic_status'] == 'available' for x in rows),
                          'propulsion_cases': sum(x['performance']['propulsion_status'] == 'available' for x in rows),
                          'joint_cases': sum(x['performance']['checks']['reduced_thrust_covers_drag'] is not None for x in rows),
                          'total_cases': len(rows)}
    report['sampled_performance_envelope'] = {}
    for key, metric, reducer in [('maximum_allowed_drag', 'allowed_drag', max),
                                 ('minimum_lower_thrust_margin', 'lower_thrust_margin', min),
                                 ('minimum_force_balance_acceleration', 'force_balance_acceleration', min)]:
        entry = _extrema(rows, metric, reducer)
        report['sampled_performance_envelope'][key] = entry
        if entry['quantity'] is not None:
            report['quantities'][key] = deepcopy(entry['quantity'])
    states = [x['performance']['status'] for x in rows]
    report['screening_status'] = 'attention' if 'attention' in states else 'incomplete' if 'incomplete' in states else 'margins_met'
    report['warnings'] = [
        'Preliminary sampled point screening using declared whole-aircraft masses; no design parameters are updated.',
        'CD = CD0 + CL²/(pi*e*AR), with AR = solved span² / generated exposed-wing area. CD0 includes the aircraft drag referenced to that same area.',
        'Polar coverage is confined to the declared Mach/CL bounds and Mach <= 0.3. No post-stall, wave-drag or compressibility model is applied.',
        'Drag allowance is an explicit multiplier, not a probabilistic uncertainty bound or hidden CFD-to-flight adder.',
        'Only the declared installed-net operating map supplies thrust and fuel flow; missing/out-of-grid conditions never use static thrust as a fallback.',
        'Force-balance acceleration and excess power use thrust aligned with local flight velocity at a fixed sampled load and altitude; they are not integrated trajectories or climb predictions.',
        'Fuel/constant flow is not mission endurance. Source data, usable fuel, reference-area conventions and operating assumptions require engineering review.',
        'Sampled extrema exclude unavailable quantities explicitly. Completed calculations and met margins do not establish a continuous flight envelope or engineering qualification.']
    if tabulated:
        report['warnings'][1:3] = [
            'Whole-aircraft total wind-axis CD is bilinearly interpolated in declared Mach/source-area CL only. Source CL = generated-area CL * generated area / declared source area; reported CD uses the inverse area conversion.',
            'No Mach/CL extrapolation, induced-drag addition, compressibility/wave correction, alpha/trim solution or automatic CFD qualification is applied. Source applicability is declared by the user, not established by grid coverage.',
            'Source applicability: ' + model['applicability'],
            'A fixed reference-area conversion preserves forces; it does not scale source physics to a redesigned aircraft. Review geometry, Reynolds number, surface state, trim and operating assumptions before every new capture.']
    json.dumps(report, allow_nan=False)
    return report


def performance_csv(report):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    metrics = [('mach', '1'), ('required_lift_coefficient', '1'), ('dynamic_pressure', 'Pa'),
        ('total_drag_coefficient', '1'), ('model_lift_to_drag', '1'), ('allowed_lift_to_drag', '1'),
        ('model_drag', 'N'), ('allowed_drag', 'N'),
        ('installed_operating_thrust', 'N'), ('lower_operating_thrust', 'N'), ('lower_thrust_margin', 'N'),
        ('force_balance_acceleration', 'm/s2'), ('excess_power', 'W'), ('installed_fuel_flow', 'kg/s'), ('constant_flow_fuel_duration', 's')]
    if report['aerodynamic_model']['model'] == 'tabulated_total_drag':
        metrics += [('source_required_lift_coefficient', '1'), ('source_total_drag_coefficient', '1')]
    writer.writerow(['case_id', 'case', 'mass_kg', 'altitude_m', 'true_airspeed_m_s', 'load_factor',
                     'aerodynamic_status', 'propulsion_status', 'screening'] + [f'{name} [{unit}]' for name, unit in metrics])
    for row in report['cases']:
        p, c = row['performance'], row['conditions']
        writer.writerow([row['id'], row['name'], row['quantities']['assessment_mass']['value'], c['altitude_m'], c['speed_m_s'],
            c['load_factor'], p['aerodynamic_status'], p['propulsion_status'], p['status']] +
            [p['quantities'].get(name, {}).get('value', '') for name, _ in metrics])
    return stream.getvalue()


class PerformanceCasesAdapter:
    capabilities = AdapterCapabilities('prism.performance-cases', '1.0.0', ('performance_cases',),
        setting_types=(('budget', 'object'), ('screening', 'object'), ('review_confirmed', 'boolean'),
                       ('aerodynamic_model', 'object'), ('operating_map', 'object')),
        required_settings=('budget', 'screening', 'review_confirmed', 'aerodynamic_model'),
        output_quantities=(('case_count', '1'), ('maximum_mass', 'kg')))

    def availability(self):
        return {'available': True, 'reason': 'Built-in bounded polar/declared drag-table and propulsion screening'}

    def execute_job(self, request, directory, context):
        return self._write(request, directory, checkpoint=context.progress)

    def execute(self, request, directory):
        return self._write(request, directory)

    @staticmethod
    def verify_cached_run(directory):
        read_performance_run(directory)

    @staticmethod
    def _write(request, directory, *, checkpoint=None):
        report = assess_performance(request, checkpoint=checkpoint)
        root = Path(directory)
        (root / 'performance-cases.json').write_text(json.dumps(report, indent=2, allow_nan=False) + '\n', encoding='utf-8')
        (root / 'performance-cases.csv').write_bytes(performance_csv(report).encode('utf-8'))
        artifacts = [{'id': str(uuid4()), 'path': name, 'media_type': media,
            'sha256': hashlib.sha256((root / name).read_bytes()).hexdigest()} for name, media in
            [('performance-cases.json', 'application/json'), ('performance-cases.csv', 'text/csv')]]
        if checkpoint:
            checkpoint(.9, 'Captured aerodynamic/performance report and CSV written')
        return result_document(request, 'succeeded', quantities=report['quantities'], artifacts=artifacts, warnings=report['warnings'])


def read_performance_run(directory):
    from .analysis_history import _relative
    root = Path(directory).expanduser().resolve()
    request = AnalysisRequest.from_document(json.loads((root / 'request.json').read_text(encoding='utf-8')))
    result = json.loads((root / 'result.json').read_text(encoding='utf-8'))
    validate_result(result, request, root)
    if result['status'] != 'succeeded':
        raise ValueError('Performance assessment did not succeed: ' + result['status'])
    paths = {}
    for name in ('performance-cases.json', 'performance-cases.csv'):
        matches = [x['path'] for x in result['artifacts'] if Path(x['path']).name == name]
        if len(matches) != 1:
            raise ValueError('Missing or ambiguous performance artifact: ' + name)
        paths[name] = _relative(root, matches[0])
    report = json.loads(paths['performance-cases.json'].read_text(encoding='utf-8'))
    if (report != assess_performance(request) or result['quantities'] != report['quantities'] or
            result['warnings'] != report['warnings'] or paths['performance-cases.csv'].read_bytes() != performance_csv(report).encode('utf-8')):
        raise ValueError('Performance assessment disagrees with captured inputs')
    return {'status': 'verified', 'directory': str(root), 'request': request.to_document(), 'result': result, 'report': report}


def compare_performance_request(request, project):
    source = request.to_document()
    if source['project_id'] != project['engineering']['project_id']:
        return 'different_project'
    config = next((x for x in project['design_configurations']['items'] if x['id'] == source['configuration_id']), None)
    if config is None:
        return 'configuration_missing'
    if source['adapter_version'] != PerformanceCasesAdapter.capabilities.version:
        return 'adapter_unsupported'
    try:
        if get_aero_definition(project, config['name']) is None:
            return 'aerodynamic_definition_missing'
        from .mass_cases import get_budget
        if get_budget(project, config['name']) is None:
            return 'budget_missing'
        current = make_performance_request(project, configuration=config['name'], confirm_inputs=True)
    except (OSError, ValueError, KeyError, TypeError):
        return 'inputs_invalid'
    return 'current' if current.input_fingerprint == request.input_fingerprint else 'stale'


def format_performance(report):
    geometry = report['reference_geometry']
    tabulated = report['aerodynamic_model']['model'] == 'tabulated_total_drag'
    label = 'tabulated aerodynamic performance screening' if tabulated else 'low-speed performance screening'
    lines = [f"Configuration: {report['configuration']['name']} | {label}", 'Screening: ' + report['screening_status'],
        f"Solved exposed area {geometry['area_m2']:.6g} m2; span {geometry['span_m']:.6g} m; AR {geometry['aspect_ratio']:.6g}",
        'Aerodynamic source: ' + report['aerodynamic_model']['source'], 'Coverage: ' + str(report['coverage'])]
    if tabulated:
        lines += [f"Source CL/CD area: {report['aerodynamic_model']['reference_area_m2']:.6g} m2; whole-aircraft wind axes",
                  'Applicability: ' + report['aerodynamic_model']['applicability']]
    for row in report['cases']:
        p, c = row['performance'], row['conditions']
        lines += ['', f"{row['name']}: {p['status']} | {row['quantities']['assessment_mass']['value']:.6g} kg",
            f"  {c['altitude_m']:.6g} m / {c['speed_m_s']:.6g} m/s TAS / load {c['load_factor']:.6g}",
            '  Aerodynamics: ' + p['aerodynamic_status'] + '; propulsion: ' + p['propulsion_status']]
        lines += [f"  {name.replace('_', ' ')}: {value['value']:.6g} {value['unit']}" for name, value in p['quantities'].items()]
        if tabulated:
            lines.append('  Aerodynamic interpolation: ' + str(p['aerodynamic_interpolation']))
        lines += [f"  {key.replace('_', ' ')}: {'unavailable' if value is None else 'met' if value else 'unmet'}" for key, value in p['checks'].items()]
    lines += ['', 'Sampled performance extrema']
    for key, entry in report['sampled_performance_envelope'].items():
        value = entry['quantity']
        names = [x['name'] for x in report['cases'] if x['id'] in entry['case_ids']]
        lines.append(key.replace('_', ' ') + ': ' + (f"{value['value']:.6g} {value['unit']} ({', '.join(names)})" if value else 'unavailable'))
        if entry['excluded_case_ids']:
            lines.append(f"  {len(entry['excluded_case_ids'])} sampled case(s) excluded because this quantity is unavailable")
    return '\n'.join(lines + ['', 'Review notes'] + report['warnings'])
