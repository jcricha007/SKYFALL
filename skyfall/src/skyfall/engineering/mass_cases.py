"""Editable whole-aircraft budgets and pure, captured static loading assessments."""
from copy import deepcopy
import csv
import hashlib
import io
import json
import math
from pathlib import Path
from uuid import UUID, uuid4

from .analysis_contracts import AdapterCapabilities, AnalysisRequest, make_request, quantity, result_document, validate_result
from .atmosphere import STANDARD_GRAVITY_M_S2, standard_atmosphere
from .conventions.frames import BODY_FRAME, GEOMETRY_FRAME, convert_frame
from .lift_area import dynamic_pressure_pa
from .integrated.propulsion import installation_totals

FORMAT = 'prism-mass-cases'
MAX_ITEMS, MAX_CASES = 64, 16


def _number(value, name, *, minimum=None):
    if type(value) not in (int, float) or not math.isfinite(value) or (minimum is not None and value < minimum):
        raise ValueError(name + ' must be a finite number' + (f' >= {minimum}' if minimum is not None else ''))
    return float(value)


def _id(value):
    try:
        if not isinstance(value, str) or str(UUID(value)) != value: raise ValueError()
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError('Mass item/case identity must be a canonical UUID string') from exc


def _name(value):
    if (not isinstance(value, str) or not value.strip() or value != value.strip() or len(value) > 100 or
            any(ord(c) < 32 for c in value)):
        raise ValueError('Mass item/case name must be 1–100 printable characters without surrounding spaces')


def validate_budget(budget, *, ready=False):
    if (not isinstance(budget, dict) or set(budget) != {'schema_version', 'items', 'cases'} or
            type(budget['schema_version']) is not int or budget['schema_version'] != 1):
        raise ValueError('Unsupported mass budget schema')
    if not isinstance(budget['items'], list) or len(budget['items']) > MAX_ITEMS:
        raise ValueError('A budget supports at most 64 mass items')
    if not isinstance(budget['cases'], list) or len(budget['cases']) > MAX_CASES:
        raise ValueError('A budget supports at most 16 loading cases')
    ids, names, variable = set(), set(), {}
    for item in budget['items']:
        if not isinstance(item, dict) or set(item) != {'id', 'name', 'category', 'mass_kg', 'position_m'}:
            raise ValueError('Invalid mass item fields')
        _id(item['id']); _name(item['name'])
        if item['id'] in ids or item['name'].casefold() in names: raise ValueError('Duplicate mass item identity/name')
        ids.add(item['id']); names.add(item['name'].casefold())
        if item['category'] not in ('dry', 'payload', 'fuel'): raise ValueError('Mass category must be dry, payload or fuel')
        if _number(item['mass_kg'], 'Item mass/capacity', minimum=0) <= 0: raise ValueError('Item mass/capacity must be positive')
        pos = item['position_m']
        if pos is not None:
            if not isinstance(pos, list) or len(pos) != 3: raise ValueError('Position requires three body-frame SI coordinates or null')
            for value in pos: _number(value, 'Position')
        if item['category'] != 'dry': variable[item['id']] = item['mass_kg']
    case_ids, case_names = set(), set()
    for case in budget['cases']:
        if not isinstance(case, dict) or set(case) != {'id', 'name', 'loads_kg', 'altitude_m', 'speed_m_s', 'load_factor'}:
            raise ValueError('Invalid loading case fields')
        _id(case['id']); _name(case['name'])
        if case['id'] in case_ids or case['id'] in ids or case['name'].casefold() in case_names:
            raise ValueError('Duplicate loading case identity/name')
        case_ids.add(case['id']); case_names.add(case['name'].casefold())
        loads = case['loads_kg']
        if not isinstance(loads, dict) or set(loads) != set(variable):
            raise ValueError('Each case must explicitly assign every payload/fuel item exactly once')
        for identifier, amount in loads.items():
            if _number(amount, 'Case load', minimum=0) > variable[identifier]: raise ValueError('Case load exceeds item capacity')
        altitude = _number(case['altitude_m'], 'Altitude', minimum=0)
        if altitude > 20000: raise ValueError('ISA altitude must be within 0–20000 m')
        if _number(case['speed_m_s'], 'True airspeed', minimum=0) <= 0: raise ValueError('True airspeed must be positive')
        if not 0 < _number(case['load_factor'], 'Positive lift load factor') <= 20:
            raise ValueError('Positive lift load factor must be within (0, 20]')
    if ready and (not budget['cases'] or not any(x['category'] == 'dry' for x in budget['items'])):
        raise ValueError('Assessment requires a dry-aircraft mass item and at least one loading case')
    json.dumps(budget, allow_nan=False)


def validate_mass_cases(project):
    if 'mass_cases' not in project: return
    data = project['mass_cases']
    if (not isinstance(data, dict) or set(data) != {'schema_version', 'configurations'} or
            type(data['schema_version']) is not int or data['schema_version'] != 1 or not isinstance(data['configurations'], dict)):
        raise ValueError('Unsupported project mass-cases schema')
    identifiers = {x['id'] for x in project['design_configurations']['items']}
    if set(data['configurations']) - identifiers: raise ValueError('Mass budget refers to an unknown configuration')
    for budget in data['configurations'].values(): validate_budget(budget)


def _configuration(project, name):
    item = next((x for x in project['design_configurations']['items'] if x['name'] == name), None)
    if item is None: raise ValueError('Unknown configuration: ' + name)
    return item


def get_budget(project, configuration='baseline'):
    validate_mass_cases(project)
    identifier = _configuration(project, configuration)['id']
    return deepcopy(project.get('mass_cases', {}).get('configurations', {}).get(identifier))


def set_budget(project, budget, configuration='baseline'):
    """Return revised editable state; never save a file or apply an assessment."""
    from .integrated.model import validate_project
    from .lineage import refresh
    validate_budget(budget)
    updated = deepcopy(project)
    identifier = _configuration(updated, configuration)['id']
    updated.setdefault('mass_cases', {'schema_version': 1, 'configurations': {}})['configurations'][identifier] = deepcopy(budget)
    validate_project(updated)
    return refresh(updated)


def seed_budget(project, configuration='baseline'):
    """An explicit draft containing declared dry mass only; no inferred fuel/payload."""
    from .aircraft import resolve_configuration
    effective = resolve_configuration(project, configuration)
    return {'schema_version': 1, 'items': [{'id': str(uuid4()), 'name': 'Declared dry aircraft', 'category': 'dry',
        'mass_kg': effective['aircraft']['dry_mass_kg'], 'position_m': None}], 'cases': [{
        'id': str(uuid4()), 'name': 'Dry case', 'loads_kg': {},
        'altitude_m': effective['flight_condition']['low_speed_altitude_m'],
        'speed_m_s': effective['flight_condition']['launch_speed_m_s'], 'load_factor': 1.0}]}


def edit_item(budget, item):
    """Keep stable IDs and explicit case amounts; never clamp an overloaded case."""
    updated = deepcopy(budget)
    old = next((x for x in updated['items'] if x['id'] == item['id']), None)
    if old is None: updated['items'].append(deepcopy(item))
    else: updated['items'][updated['items'].index(old)] = deepcopy(item)
    for case in updated['cases']:
        if item['category'] == 'dry': case['loads_kg'].pop(item['id'], None)
        else: case['loads_kg'].setdefault(item['id'], 0.0)
    validate_budget(updated)
    return updated


def remove_item(budget, identifier):
    updated = deepcopy(budget)
    if not any(x['id'] == identifier for x in updated['items']): raise ValueError('Unknown mass item')
    updated['items'] = [x for x in updated['items'] if x['id'] != identifier]
    for case in updated['cases']: case['loads_kg'].pop(identifier, None)
    validate_budget(updated)
    return updated


def make_cases_request(project, *, configuration='baseline', confirm_budget=False):
    from .aircraft import resolve_configuration
    if confirm_budget is not True: raise ValueError('Confirm the whole-aircraft budget, absence of duplicate masses, and body-frame SI/nose coordinates')
    budget = get_budget(project, configuration)
    if budget is None: raise ValueError('Create a mass budget for the selected configuration first')
    validate_budget(budget, ready=True)
    effective = resolve_configuration(project, configuration)
    screen = {key: effective['aircraft'][key] for key in ('design_mass_kg', 'dry_mass_kg', 'maximum_takeoff_mass_kg')}
    screen.update(maximum_lift_coefficient=effective['aerodynamics']['maximum_lift_coefficient'], propulsion=deepcopy(effective['propulsion']))
    request = make_request(project, MassCasesAdapter.capabilities, configuration=configuration,
        settings={'budget': budget, 'screening': screen, 'review_confirmed': True}, operating_conditions=_conditions(budget['cases'][0]))
    assess_cases(request)
    return request


def _conditions(case):
    atmosphere = standard_atmosphere(case['altitude_m'])
    return {'altitude': quantity(case['altitude_m'], 'm'), 'mach': quantity(case['speed_m_s'] / atmosphere.speed_of_sound_m_s, '1'),
            'alpha': quantity(0.0, 'rad'), 'beta': quantity(0.0, 'rad')}


def assess_cases(request, *, checkpoint=None):
    """Evaluate captured budgets without live project files, geometry or native solvers."""
    source = request.to_document(); settings = source['settings']
    if (source['adapter_id'] != MassCasesAdapter.capabilities.id or source['adapter_version'] != MassCasesAdapter.capabilities.version or
            source['operation'] != 'mass_cases' or set(settings) != {'budget', 'screening', 'review_confirmed'} or settings['review_confirmed'] is not True):
        raise ValueError('Incompatible mass-cases request or missing budget review')
    budget, screen = settings['budget'], settings['screening']
    validate_budget(budget, ready=True)
    if not isinstance(screen, dict) or set(screen) != {'design_mass_kg', 'dry_mass_kg', 'maximum_takeoff_mass_kg', 'maximum_lift_coefficient', 'propulsion'}:
        raise ValueError('Invalid captured sizing inputs')
    for key in ('design_mass_kg', 'dry_mass_kg', 'maximum_takeoff_mass_kg', 'maximum_lift_coefficient'):
        if _number(screen[key], key, minimum=0) <= 0: raise ValueError('Sizing input must be positive: ' + key)
    if screen['dry_mass_kg'] > min(screen['design_mass_kg'], screen['maximum_takeoff_mass_kg']): raise ValueError('Declared dry mass exceeds design/maximum mass')
    if source['operating_conditions'] != _conditions(budget['cases'][0]): raise ValueError('Captured operating conditions must describe the first sampled case')
    prop = screen['propulsion']
    if not isinstance(prop, dict): raise ValueError('Captured propulsion must be an object')
    for key in ('static_thrust_n', 'installed_thrust_factor', 'weight_g', 'fuel_consumption_g_min'):
        if _number(prop.get(key), key, minimum=0) <= 0: raise ValueError('Propulsion input must be positive')
    if type(prop.get('engine_count')) is not int: raise ValueError('Engine count must be an integer')
    totals = installation_totals({'propulsion': prop})
    reduction = _number(prop.get('thrust_uncertainty_fraction', .1), 'Static thrust reduction', minimum=0)
    if reduction >= 1: raise ValueError('Static thrust reduction must be below one')
    lower = totals['installed_static_thrust_n'] * (1 - reduction)
    area = _number(source['aircraft']['references']['area_m2'], 'Solved exposed wing area', minimum=0)
    if area <= 0: raise ValueError('Solved exposed wing area must be positive')
    rows = []
    for index, case in enumerate(budget['cases']):
        if checkpoint: checkpoint(.1 + .7 * index / len(budget['cases']), 'Evaluating loading case: ' + case['name'])
        inventory, subtotal = [], {'dry': 0.0, 'payload': 0.0, 'fuel': 0.0}
        moment, unknown = [0.0, 0.0, 0.0], []
        for item in budget['items']:
            mass = float(item['mass_kg'] if item['category'] == 'dry' else case['loads_kg'][item['id']])
            subtotal[item['category']] += mass
            inventory.append({**item, 'loaded_mass_kg': mass})
            if mass > 0:
                if item['position_m'] is None: unknown.append(item['id'])
                else:
                    for axis in range(3): moment[axis] += mass * item['position_m'][axis]
        mass = sum(subtotal.values()); weight = mass * STANDARD_GRAVITY_M_S2
        atmosphere = standard_atmosphere(case['altitude_m'])
        pressure = dynamic_pressure_pa(atmosphere.density_kg_m3, case['speed_m_s'])
        lift = case['load_factor'] * weight
        required_area = lift / (pressure * screen['maximum_lift_coefficient'])
        q = {name: quantity(value, unit) for name, value, unit in (
            ('assessment_mass', mass, 'kg'), ('dry_mass', subtotal['dry'], 'kg'), ('payload_mass', subtotal['payload'], 'kg'),
            ('fuel_mass', subtotal['fuel'], 'kg'), ('design_mass_difference', mass - screen['design_mass_kg'], 'kg'),
            ('takeoff_mass_headroom', screen['maximum_takeoff_mass_kg'] - mass, 'kg'), ('required_wing_area', required_area, 'm2'),
            ('available_wing_area', area, 'm2'), ('required_lift_coefficient', lift / (pressure * area), '1'),
            ('wing_area_ratio', area / required_area, '1'), ('static_thrust_to_weight', totals['installed_static_thrust_n'] / weight, '1'),
            ('lower_static_thrust_to_weight', lower / weight, '1'))}
        cg = None if unknown else [value / mass for value in moment]
        if cg is not None:
            q['center_of_mass_body'] = quantity(cg, 'm', BODY_FRAME)
            q['center_of_mass_geometry'] = quantity(convert_frame(cg, BODY_FRAME, GEOMETRY_FRAME).tolist(), 'm', GEOMETRY_FRAME)
        screens = {'mass_within_takeoff_limit': mass <= screen['maximum_takeoff_mass_kg'],
                   'mass_not_below_declared_dry': mass >= screen['dry_mass_kg'], 'lift_at_case_condition': area >= required_area,
                   'lower_static_thrust_exceeds_weight': lower >= weight}
        rows.append({'id': case['id'], 'name': case['name'], 'quantities': q, 'inventory': inventory,
            'conditions': {**{k: case[k] for k in ('altitude_m', 'speed_m_s', 'load_factor')}, 'density_kg_m3': atmosphere.density_kg_m3,
                           'dynamic_pressure_pa': pressure, 'maximum_lift_coefficient': screen['maximum_lift_coefficient']},
            'cg_status': 'unknown_locations' if unknown else 'declared_locations', 'unknown_location_item_ids': unknown,
            'inertia_tensor_kg_m2': None, 'screens': screens, 'screening_status': 'margins_met' if all(screens.values()) else 'attention'})
    envelope = {}
    quantities = {'case_count': quantity(len(rows), '1')}
    for label, name, reducer in [('maximum_mass','assessment_mass',max), ('maximum_required_wing_area','required_wing_area',max),
                                  ('minimum_takeoff_headroom','takeoff_mass_headroom',min), ('minimum_lower_static_thrust_to_weight','lower_static_thrust_to_weight',min)]:
        value = reducer(row['quantities'][name]['value'] for row in rows)
        unit = rows[0]['quantities'][name]['unit']
        envelope[label] = {'quantity': quantity(value, unit), 'case_ids': [row['id'] for row in rows if row['quantities'][name]['value'] == value]}
        quantities[label] = quantity(value, unit)
    warnings = ['Whole-aircraft budget replaces the assessment mass; design mass, slot inventory, engines and layout masses are never added automatically.',
        'Fuel/payload cases are independent declared masses at fixed locations, not fuel burn, tank free-surface, slosh or mission simulations.',
        'CG uses declared item locations. Intrinsic inertias are unavailable; use the captured layout assessment for full inertia.',
        'Sampled positive-load lift screening only; no drag, thrust lapse, flight envelope, stability, structural or engineering qualification.',
        'Static thrust is the same declared installed value in every case, regardless of altitude/speed; no flight-thrust model is inferred.']
    if any(row['cg_status'] != 'declared_locations' for row in rows): warnings.append('Some loaded item locations are unknown; those cases have no aircraft CG.')
    report = {'format': FORMAT, 'format_version': 1, 'input_fingerprint': request.input_fingerprint,
        'project_id': source['project_id'], 'configuration': source['aircraft']['configuration'], 'mass_basis': 'whole_aircraft_budget',
        'frame': BODY_FRAME, 'origin': 'nose_centerline', 'area_basis': 'generated_exposed_wing',
        'propulsion': {**totals, 'thrust_uncertainty_fraction': reduction, 'lower_static_thrust_n': lower, 'basis': 'installed_static_no_flight_lapse'},
        'cases': rows, 'sampled_case_envelope': envelope, 'quantities': quantities,
        'screening_status': 'margins_met' if all(row['screening_status'] == 'margins_met' for row in rows) else 'attention', 'warnings': warnings}
    json.dumps(report, allow_nan=False)
    return report


def cases_csv(report):
    stream = io.StringIO(newline=''); writer = csv.writer(stream)
    writer.writerow(['case_id','case','mass_kg','dry_kg','payload_kg','fuel_kg','altitude_m','true_airspeed_m_s','load_factor',
                     'required_wing_area_m2','static_thrust_to_weight','lower_static_thrust_to_weight','cg_body_x_m','cg_body_y_m','cg_body_z_m','cg_status','screening'])
    for row in report['cases']:
        q, c = row['quantities'], row['conditions']; cg = q.get('center_of_mass_body', {}).get('value', ['', '', ''])
        writer.writerow([row['id'], row['name'], *[q[k]['value'] for k in ('assessment_mass','dry_mass','payload_mass','fuel_mass')],
            c['altitude_m'], c['speed_m_s'], c['load_factor'], *[q[k]['value'] for k in ('required_wing_area','static_thrust_to_weight','lower_static_thrust_to_weight')],
            *cg, row['cg_status'], row['screening_status']])
    return stream.getvalue()


class MassCasesAdapter:
    capabilities = AdapterCapabilities('prism.mass-cases', '1.0.0', ('mass_cases',),
        setting_types=(('budget','object'), ('screening','object'), ('review_confirmed','boolean')),
        required_settings=('budget','screening','review_confirmed'), output_quantities=(('case_count','1'), ('maximum_mass','kg')))

    def availability(self): return {'available': True, 'reason': 'Built-in captured mass budgets and static loading cases'}

    def execute_job(self, request, directory, context):
        return self._write(request, directory, checkpoint=context.progress)

    def execute(self, request, directory): return self._write(request, directory)

    @staticmethod
    def _write(request, directory, *, checkpoint=None):
        report = assess_cases(request, checkpoint=checkpoint); root = Path(directory)
        (root/'mass-cases.json').write_text(json.dumps(report, indent=2, allow_nan=False)+'\n', encoding='utf-8')
        (root/'mass-cases.csv').write_bytes(cases_csv(report).encode('utf-8'))
        artifacts = [{'id': str(uuid4()), 'path': name, 'media_type': media,
            'sha256': hashlib.sha256((root/name).read_bytes()).hexdigest()} for name, media in [('mass-cases.json','application/json'),('mass-cases.csv','text/csv')]]
        if checkpoint: checkpoint(.9, 'Loading case report and CSV written')
        return result_document(request, 'succeeded', quantities=report['quantities'], artifacts=artifacts, warnings=report['warnings'])


def compare_cases_request(request, project):
    source = request.to_document()
    if source['project_id'] != project['engineering']['project_id']: return 'different_project'
    config = next((x for x in project['design_configurations']['items'] if x['id'] == source['configuration_id']), None)
    if config is None: return 'configuration_missing'
    if source['adapter_version'] != MassCasesAdapter.capabilities.version: return 'adapter_unsupported'
    try:
        if get_budget(project, config['name']) is None: return 'budget_missing'
        current = make_cases_request(project, configuration=config['name'], confirm_budget=True)
    except (OSError, ValueError, KeyError, TypeError): return 'inputs_invalid'
    return 'current' if current.input_fingerprint == request.input_fingerprint else 'stale'


def read_cases_run(directory):
    from .analysis_history import _relative
    root = Path(directory).expanduser().resolve()
    request = AnalysisRequest.from_document(json.loads((root/'request.json').read_text(encoding='utf-8')))
    result = json.loads((root/'result.json').read_text(encoding='utf-8')); validate_result(result, request, root)
    if result['status'] != 'succeeded': raise ValueError('Loading assessment did not succeed: ' + result['status'])
    paths = {}
    for name in ('mass-cases.json','mass-cases.csv'):
        matches = [x['path'] for x in result['artifacts'] if Path(x['path']).name == name]
        if len(matches) != 1: raise ValueError('Missing or ambiguous loading assessment artifact: ' + name)
        paths[name] = _relative(root, matches[0])
    report = json.loads(paths['mass-cases.json'].read_text(encoding='utf-8'))
    if (report != assess_cases(request) or result['quantities'] != report['quantities'] or
            paths['mass-cases.csv'].read_bytes() != cases_csv(report).encode('utf-8')):
        raise ValueError('Loading assessment disagrees with captured inputs')
    return {'status': 'verified', 'directory': str(root), 'request': request.to_document(), 'result': result, 'report': report}


def format_cases(report):
    lines = [f"Configuration: {report['configuration']['name']} | whole-aircraft mass budget", f"Sampled case screening: {report['screening_status']}",
        'Body coordinates: X forward, Y right, Z down; metres from the PRISM nose origin.', '']
    for row in report['cases']:
        q, c = row['quantities'], row['conditions']
        lines += [f"{row['name']}: {q['assessment_mass']['value']:.6g} kg — {row['screening_status']}",
            f"  Dry / payload / fuel: {q['dry_mass']['value']:.6g} / {q['payload_mass']['value']:.6g} / {q['fuel_mass']['value']:.6g} kg",
            f"  {c['altitude_m']:.6g} m, {c['speed_m_s']:.6g} m/s TAS, positive lift load factor {c['load_factor']:.6g}",
            f"  Required / available wing area: {q['required_wing_area']['value']:.6g} / {q['available_wing_area']['value']:.6g} m2",
            f"  Static T/W: {q['static_thrust_to_weight']['value']:.6g}; reduced static T/W: {q['lower_static_thrust_to_weight']['value']:.6g}",
            f"  Takeoff mass headroom: {q['takeoff_mass_headroom']['value']:.6g} kg",
            '  CG body [m]: ' + (', '.join(f'{x:.6g}' for x in q['center_of_mass_body']['value']) if 'center_of_mass_body' in q else 'unknown — loaded item locations missing'),
            '  Inertia: unavailable for item-location budgets']
        lines += ['  ' + key.replace('_',' ') + ': ' + ('met' if value else 'unmet') for key, value in row['screens'].items()]
    lines += ['', 'Sampled case extrema (no continuous flight envelope)']
    for key, entry in report['sampled_case_envelope'].items():
        names = [row['name'] for row in report['cases'] if row['id'] in entry['case_ids']]
        lines.append(f"{key.replace('_',' ')}: {entry['quantity']['value']:.6g} {entry['quantity']['unit']} ({', '.join(names)})")
    return '\n'.join(lines + ['', 'Review notes'] + report['warnings'])
