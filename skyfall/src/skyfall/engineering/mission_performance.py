"""Captured fixed-condition mission schedules with exact declared-flow fuel accounting.

This is a prescribed schedule, not a trajectory or a throttle/trim solution.
Fuel is pooled; tank sequencing, CG changes and transitions are not modeled.
"""
from copy import deepcopy
import csv
import hashlib
import io
import json
import math
from pathlib import Path
from uuid import uuid4

from .analysis_contracts import AdapterCapabilities, AnalysisRequest, quantity, result_document, validate_result
from .atmosphere import STANDARD_GRAVITY_M_S2 as G, standard_atmosphere
from .mass_cases import _configuration, _id, _name, _number, get_budget, _conditions
from .performance_cases import (PerformanceCasesAdapter, get_aero_definition, make_performance_request,
                                assess_performance)
from .performance_aerodynamics import aerodynamic_point
from .propulsion_operating import evaluate_map

FORMAT = 'prism-mission-performance'
MODEL = 'fixed_condition_fuel_schedule'
MAX_SEGMENTS = 32


def validate_mission_plan(data):
    try:
        _validate_mission_plan(data)
    except OverflowError as exc:
        raise ValueError('Mission values must be finite and representable') from exc


def _validate_mission_plan(data):
    fields = {'schema_version', 'name', 'source', 'model', 'initial_case_id', 'unusable_fuel_kg',
              'reserve_fuel_kg', 'segments'}
    if (not isinstance(data, dict) or set(data) != fields or type(data['schema_version']) is not int or
            data['schema_version'] != 1 or data['model'] != MODEL):
        raise ValueError('Unsupported mission schedule schema')
    _name(data['name'])
    _id(data['initial_case_id'])
    if not isinstance(data['source'], str) or not data['source'].strip() or len(data['source']) > 2000:
        raise ValueError('Declare mission source and assumptions (1–2000 characters)')
    for key in ('unusable_fuel_kg', 'reserve_fuel_kg'):
        _number(data[key], key, minimum=0)
    segments = data['segments']
    if not isinstance(segments, list) or not 1 <= len(segments) <= MAX_SEGMENTS:
        raise ValueError('A mission requires 1–32 ordered segments')
    ids, names = set(), set()
    duration = 0.
    for leg in segments:
        if not isinstance(leg, dict) or set(leg) != {'id', 'name', 'duration_s', 'altitude_m', 'speed_m_s'}:
            raise ValueError('Invalid mission segment fields')
        _id(leg['id']); _name(leg['name'])
        if leg['id'] in ids or leg['name'].casefold() in names:
            raise ValueError('Duplicate mission segment identity/name')
        ids.add(leg['id']); names.add(leg['name'].casefold())
        seconds = _number(leg['duration_s'], 'Segment duration', minimum=0)
        if not 0 < seconds <= 86400:
            raise ValueError('Segment duration must be within (0, 86400] s')
        duration += seconds
        if not 0 <= _number(leg['altitude_m'], 'Segment altitude', minimum=0) <= 20000:
            raise ValueError('Segment altitude must be within 0–20000 m')
        if _number(leg['speed_m_s'], 'Segment true airspeed', minimum=0) <= 0:
            raise ValueError('Segment true airspeed must be positive')
    if duration > 86400:
        raise ValueError('Total scheduled duration must not exceed 86400 s')
    json.dumps(data, allow_nan=False)


def validate_mission_inputs(project):
    if 'mission_inputs' not in project:
        return
    data = project['mission_inputs']
    if (not isinstance(data, dict) or set(data) != {'schema_version', 'configurations'} or
            type(data['schema_version']) is not int or data['schema_version'] != 1 or not isinstance(data['configurations'], dict)):
        raise ValueError('Unsupported project mission-input schema')
    ids = {x['id'] for x in project['design_configurations']['items']}
    if set(data['configurations']) - ids:
        raise ValueError('Mission schedule refers to an unknown configuration')
    for plan in data['configurations'].values():
        validate_mission_plan(plan)


def get_mission_plan(project, configuration='baseline'):
    validate_mission_inputs(project)
    identifier = _configuration(project, configuration)['id']
    return deepcopy(project.get('mission_inputs', {}).get('configurations', {}).get(identifier))


def set_mission_plan(project, data, configuration='baseline'):
    from .integrated.model import validate_project
    from .lineage import refresh
    if data is not None:
        validate_mission_plan(data)
    updated = deepcopy(project)
    identifier = _configuration(updated, configuration)['id']
    entries = updated.setdefault('mission_inputs', {'schema_version': 1, 'configurations': {}})['configurations']
    if data is None:
        entries.pop(identifier, None)
    else:
        entries[identifier] = deepcopy(data)
    validate_project(updated)
    return refresh(updated)


def draft_mission_plan(project, configuration='baseline'):
    budget = get_budget(project, configuration)
    if budget is None or not budget['cases']:
        raise ValueError('Create a Mass Cases budget and initial loading case first')
    case = budget['cases'][0]
    return {'schema_version': 1, 'name': 'Declared mission schedule', 'source': '', 'model': MODEL,
        'initial_case_id': case['id'], 'unusable_fuel_kg': 0., 'reserve_fuel_kg': 0.,
        'segments': [{'id': str(uuid4()), 'name': 'Scheduled level segment', 'duration_s': 60.,
                      'altitude_m': case['altitude_m'], 'speed_m_s': case['speed_m_s']}]}


def make_mission_request(project, *, configuration='baseline', confirm_inputs=False):
    if confirm_inputs is not True:
        raise ValueError('Confirm the initial loading case, pooled fuel/reserve, prescribed schedule, aerodynamic source and declared engine setting')
    plan = get_mission_plan(project, configuration)
    if plan is None:
        raise ValueError('Declare a mission schedule for the selected configuration first')
    source = make_performance_request(project, configuration=configuration, confirm_inputs=True).to_document()
    case = next((x for x in source['settings']['budget']['cases'] if x['id'] == plan['initial_case_id']), None)
    if case is None:
        raise ValueError('Mission initial loading case is missing from this configuration’s budget')
    # Only the selected initial case affects the schedule; its original conditions
    # remain loading-case provenance, not the first mission segment's conditions.
    source['settings']['budget']['cases'] = [case]
    source['operating_conditions'] = _conditions(case)
    source.update(adapter_id=MissionPerformanceAdapter.capabilities.id,
                  adapter_version=MissionPerformanceAdapter.capabilities.version, operation='mission_performance')
    source['settings']['mission_plan'] = plan
    request = AnalysisRequest.from_document(source)
    assess_mission(request)
    return request


def _point(model, geometry, screen, altitude, speed, mass, reduced_thrust):
    atmosphere = standard_atmosphere(altitude)
    pressure = .5 * atmosphere.density_kg_m3 * speed**2
    cl = mass * G / (pressure * geometry['area_m2'])
    aero = aerodynamic_point(model, mach=speed / atmosphere.speed_of_sound_m_s, cl=cl, pressure=pressure,
        area=geometry['area_m2'], aspect_ratio=geometry['aspect_ratio'],
        lift_ok=cl <= screen['maximum_lift_coefficient'])
    q = aero['quantities']
    if aero['status'] == 'available' and reduced_thrust is not None:
        q['lower_thrust_margin'] = quantity(reduced_thrust - q['allowed_drag']['value'], 'N')
    checks = {'mass_within_takeoff_limit': mass <= screen['maximum_takeoff_mass_kg'],
              'mass_not_below_declared_dry': mass >= screen['dry_mass_kg'],
              'lift_within_declared_limit': cl <= screen['maximum_lift_coefficient'],
              'dynamic_pressure_within_limit': pressure <= model['maximum_dynamic_pressure_pa'],
              'reduced_thrust_covers_drag': None if 'lower_thrust_margin' not in q else q['lower_thrust_margin']['value'] >= 0}
    return {'aerodynamic_status': aero['status'], 'quantities': q, 'checks': checks,
            'aerodynamic_interpolation': aero['interpolation']}


def assess_mission(request, *, checkpoint=None):
    try:
        return _assess_mission(request, checkpoint=checkpoint)
    except ArithmeticError as exc:
        raise ValueError('Mission arithmetic is outside finite representable bounds') from exc


def _assess_mission(request, *, checkpoint=None):
    source = request.to_document()
    settings = source['settings']
    required = {'budget', 'screening', 'review_confirmed', 'aerodynamic_model', 'mission_plan'}
    if (source['adapter_id'] != MissionPerformanceAdapter.capabilities.id or
            source['adapter_version'] != MissionPerformanceAdapter.capabilities.version or
            source['operation'] != 'mission_performance' or not required <= set(settings) or
            set(settings) - required - {'operating_map'}):
        raise ValueError('Incompatible mission-performance request')
    plan = settings['mission_plan']
    validate_mission_plan(plan)
    base = deepcopy(source)
    base['settings'].pop('mission_plan')
    base.update(adapter_id=PerformanceCasesAdapter.capabilities.id,
                adapter_version=PerformanceCasesAdapter.capabilities.version, operation='performance_cases')
    initial = assess_performance(AnalysisRequest.from_document(base))
    if len(initial['cases']) != 1 or initial['cases'][0]['id'] != plan['initial_case_id']:
        raise ValueError('Captured mission requires exactly its selected initial loading case')
    initial_case = initial['cases'][0]
    initial_fuel = initial_case['quantities']['fuel_mass']['value']
    initial_mass = initial_case['quantities']['assessment_mass']['value']
    unusable, reserve = plan['unusable_fuel_kg'], plan['reserve_fuel_kg']
    if unusable > initial_fuel:
        raise ValueError('Unusable fuel exceeds loaded fuel in the selected initial case')
    geometry, model, operating = initial['reference_geometry'], initial['aerodynamic_model'], initial['operating_map']
    fuel, elapsed, distance = initial_fuel, 0., 0.
    rows, stop_reason = [], None
    for index, leg in enumerate(plan['segments']):
        if checkpoint:
            checkpoint(.1 + .7 * index / len(plan['segments']), 'Accounting scheduled segment: ' + leg['name'])
        row = {**deepcopy(leg), 'status': 'not_run' if stop_reason else 'pending', 'stop_reason': stop_reason,
               'quantities': {}, 'samples': [], 'checks': {}}
        rows.append(row)
        if stop_reason:
            continue
        start_mass = initial_mass - (initial_fuel - fuel)
        map_result = evaluate_map(operating, leg['altitude_m'], leg['speed_m_s'], settings['screening']['propulsion']['engine_count']) if operating is not None else {
            'status': 'operating_map_missing', 'quantities': {}, 'interpolation': None}
        row['propulsion_status'] = map_result['status']
        row['operating_interpolation'] = map_result['interpolation']
        thrust = map_result['quantities'].get('lower_operating_thrust', {}).get('value')
        point = _point(model, geometry, settings['screening'], leg['altitude_m'], leg['speed_m_s'], start_mass, thrust)
        row['samples'] = [{'time_in_segment_s': 0., 'mass_kg': start_mass, 'fuel_kg': fuel, **point}]
        if point['aerodynamic_status'] != 'available' or map_result['status'] != 'available':
            stop_reason = point['aerodynamic_status'] if point['aerodynamic_status'] != 'available' else map_result['status']
            row.update(status='stopped', stop_reason=stop_reason)
            row['checks'] = deepcopy(point['checks'])
            continue
        flow = map_result['quantities']['installed_fuel_flow']['value']
        requested = leg['duration_s']
        seconds, reason = requested, None
        if flow > 0 and (fuel - unusable) / flow < seconds:
            seconds, reason = (fuel - unusable) / flow, 'usable_fuel_exhausted'
        # Source CL decreases with fuel mass. Stop exactly at a table's lower CL
        # boundary; all other aero/lift limits are checked at the starting mass.
        if model['model'] == 'tabulated_total_drag' and flow > 0:
            pressure = point['quantities']['dynamic_pressure']['value']
            minimum_mass = model['lift_coefficient_values'][0] * pressure * model['reference_area_m2'] / G
            # Round inward to keep the terminal sample inside source coverage.
            for _ in range(4):
                minimum_mass = math.nextafter(minimum_mass, math.inf)
            limit_time = max(0., (start_mass - minimum_mass) / flow)
            if limit_time < seconds:
                seconds, reason = limit_time, 'source_cl_lower_boundary'
        burn = min(fuel - unusable, flow * seconds)
        end_fuel = max(unusable, fuel - burn)
        burn = fuel - end_fuel
        end_mass = start_mass - burn
        times = {0., seconds}
        if model['model'] == 'tabulated_total_drag' and flow > 0:
            pressure = point['quantities']['dynamic_pressure']['value']
            for cl_node in model['lift_coefficient_values']:
                target_mass = cl_node * pressure * model['reference_area_m2'] / G
                t = (start_mass - target_mass) / flow
                if 0 < t < seconds:
                    times.add(t)
        knots = sorted(times)
        # Simpson quadrature is exact here: polar drag is quadratic in linear
        # fuel mass, and table drag is linear between each captured CL knot.
        sample_times = sorted(set(knots + [(a+b)/2 for a, b in zip(knots, knots[1:])]))
        samples = []
        for sample_index, t in enumerate(sample_times):
            if checkpoint:
                checkpoint(.1 + .7 * (index + sample_index / len(sample_times)) / len(plan['segments']), 'Evaluating scheduled mass/drag sample')
            used = min(burn, flow * t)
            m = start_mass - used
            sample = _point(model, geometry, settings['screening'], leg['altitude_m'], leg['speed_m_s'], m, thrust)
            samples.append({'time_in_segment_s': t, 'mass_kg': m, 'fuel_kg': fuel - used, **sample})
        # A coverage failure is explicit even if caused by arithmetic extremes;
        # never fill an uncovered sample or credit the unverified segment.
        if any(x['aerodynamic_status'] != 'available' for x in samples):
            row.update(status='stopped', stop_reason='sample_coverage_unavailable', samples=samples)
            row['checks'] = deepcopy(point['checks'])
            stop_reason = row['stop_reason']
            continue
        row['samples'] = samples
        by_time = {x['time_in_segment_s']: x for x in samples}
        integral = sum((b-a)/6 * (by_time[a]['quantities']['allowed_drag']['value'] +
            4*by_time[(a+b)/2]['quantities']['allowed_drag']['value'] + by_time[b]['quantities']['allowed_drag']['value'])
            for a, b in zip(knots, knots[1:]))
        drag = [x['quantities']['allowed_drag']['value'] for x in samples]
        margins = [x['quantities']['lower_thrust_margin']['value'] for x in samples]
        row['checks'] = {key: all(x['checks'][key] for x in samples) for key in point['checks']}
        row['checks'].update(reserve_preserved=end_fuel - unusable >= reserve,
            requested_duration_credited=True if seconds == requested else False if reason == 'usable_fuel_exhausted' else None)
        row['quantities'] = {key: quantity(value, unit) for key, value, unit in [
            ('credited_duration', seconds, 's'), ('credited_distance', seconds * leg['speed_m_s'], 'm'),
            ('start_mass', start_mass, 'kg'), ('end_mass', end_mass, 'kg'), ('start_fuel', fuel, 'kg'),
            ('end_fuel', end_fuel, 'kg'), ('fuel_burn', burn, 'kg'), ('installed_fuel_flow', flow, 'kg/s'),
            ('lower_operating_thrust', thrust, 'N'), ('maximum_allowed_drag', max(drag), 'N'),
            ('minimum_lower_thrust_margin', min(margins), 'N'), ('reserve_headroom', end_fuel-unusable-reserve, 'kg')]}
        if seconds > 0:
            row['quantities']['average_allowed_drag'] = quantity(integral/seconds, 'N')
        row.update(status='completed' if reason is None else 'stopped', stop_reason=reason)
        fuel, elapsed, distance = end_fuel, elapsed + seconds, distance + seconds * leg['speed_m_s']
        stop_reason = reason
    checks = [value for row in rows for value in row['checks'].values()]
    reserve_ok = fuel - unusable >= reserve
    status = 'attention' if not reserve_ok or any(x is False for x in checks) else 'incomplete' if stop_reason else 'margins_met'
    quantities = {key: quantity(value, unit) for key, value, unit in [
        ('segment_count', len(rows), '1'), ('completed_segment_count', sum(x['status']=='completed' for x in rows), '1'),
        ('requested_duration', sum(x['duration_s'] for x in rows), 's'), ('credited_duration', elapsed, 's'),
        ('requested_distance', sum(x['duration_s']*x['speed_m_s'] for x in rows), 'm'), ('credited_distance', distance, 'm'),
        ('initial_mass', initial_mass, 'kg'), ('final_mass', initial_mass-(initial_fuel-fuel), 'kg'),
        ('initial_fuel', initial_fuel, 'kg'), ('final_fuel', fuel, 'kg'), ('fuel_burn', initial_fuel-fuel, 'kg'),
        ('reserve_headroom', fuel-unusable-reserve, 'kg')]}
    report = {'format': FORMAT, 'format_version': 1, 'input_fingerprint': request.input_fingerprint,
        'project_id': source['project_id'], 'configuration': deepcopy(source['aircraft']['configuration']),
        'mission_plan': deepcopy(plan), 'initial_loading_case': {key: deepcopy(initial_case[key]) for key in ('id', 'name', 'inventory', 'quantities', 'cg_status')},
        'reference_geometry': deepcopy(geometry), 'aerodynamic_model': deepcopy(model), 'operating_map': deepcopy(operating),
        'mass_basis': 'whole_aircraft_budget', 'fuel_basis': 'pooled_loaded_fuel', 'load_factor': 1.,
        'completion': 'stopped' if stop_reason else 'completed', 'stop_reason': stop_reason,
        'screening_status': status, 'checks': {'reserve_preserved': reserve_ok, 'all_requested_segments_credited': stop_reason is None},
        'segments': rows, 'quantities': quantities, 'warnings': [
            'Prescribed constant-altitude/TAS level segments, not a trajectory, climb/acceleration, trim or throttle solution. Segment transitions consume no modeled time/fuel/distance and are excluded.',
            'Fuel flow is the declared installed-net map setting, counted once per identical engine; it is not adjusted to match drag. Surplus thrust is a capacity margin, not proof of steady flight at that setting.',
            'Only the selected loading-case masses initialize the schedule. No design/engine/layout mass is added. Loaded fuel is pooled; tank sequencing, CG movement, usable-fuel qualification and reserves policy require separate review.',
            'Unusable fuel is a hard burn floor. Reserve is checked, not a burn floor; reserve use remains a signed unmet margin. Missing aero/propulsion coverage stops credit and blocks later segments.',
            'Fuel burn and TAS-times-duration distance follow declared conditions; they are not demonstrated endurance/range or mission feasibility. Zero declared flow gives zero scheduled burn, not unlimited endurance.',
            'Drag averaging uses Simpson quadrature split at source CL nodes, exact for the supported fixed-condition models with linear mass burn. It does not interpolate unmodeled physics or qualify source applicability.',
            'Checks concern only the prescribed segments and captured sources. Successful execution and met margins do not qualify an aircraft. No design inputs are applied.']}
    json.dumps(report, allow_nan=False)
    return report


def mission_csv(report):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    metrics = [('credited_duration', 's'), ('credited_distance', 'm'), ('start_mass', 'kg'), ('end_mass', 'kg'),
        ('start_fuel', 'kg'), ('end_fuel', 'kg'), ('fuel_burn', 'kg'), ('installed_fuel_flow', 'kg/s'),
        ('maximum_allowed_drag', 'N'), ('average_allowed_drag', 'N'), ('minimum_lower_thrust_margin', 'N'), ('reserve_headroom', 'kg')]
    writer.writerow(['segment_id', 'segment', 'status', 'stop_reason', 'requested_duration_s', 'altitude_m', 'true_airspeed_m_s'] +
        [f'{key} [{unit}]' for key, unit in metrics])
    for row in report['segments']:
        writer.writerow([row['id'], row['name'], row['status'], row['stop_reason'] or '', row['duration_s'], row['altitude_m'], row['speed_m_s']] +
            [row['quantities'].get(key, {}).get('value', '') for key, _ in metrics])
    return stream.getvalue()


class MissionPerformanceAdapter:
    capabilities = AdapterCapabilities('prism.mission-performance', '1.0.0', ('mission_performance',),
        setting_types=(('budget', 'object'), ('screening', 'object'), ('review_confirmed', 'boolean'),
            ('aerodynamic_model', 'object'), ('operating_map', 'object'), ('mission_plan', 'object')),
        required_settings=('budget', 'screening', 'review_confirmed', 'aerodynamic_model', 'mission_plan'),
        output_quantities=(('segment_count', '1'), ('credited_duration', 's'), ('fuel_burn', 'kg')))

    def availability(self):
        return {'available': True, 'reason': 'Built-in captured fixed-condition fuel/performance schedule'}

    def execute(self, request, directory):
        return self._write(request, directory)

    def execute_job(self, request, directory, context):
        return self._write(request, directory, checkpoint=context.progress)

    @staticmethod
    def verify_cached_run(directory):
        read_mission_run(directory)

    @staticmethod
    def _write(request, directory, *, checkpoint=None):
        report = assess_mission(request, checkpoint=checkpoint)
        root = Path(directory)
        (root/'mission-performance.json').write_text(json.dumps(report, indent=2, allow_nan=False)+'\n', encoding='utf-8')
        (root/'mission-performance.csv').write_bytes(mission_csv(report).encode('utf-8'))
        artifacts = [{'id': str(uuid4()), 'path': name, 'media_type': media,
            'sha256': hashlib.sha256((root/name).read_bytes()).hexdigest()} for name, media in
            [('mission-performance.json', 'application/json'), ('mission-performance.csv', 'text/csv')]]
        if checkpoint:
            checkpoint(.9, 'Captured mission schedule and CSV written')
        return result_document(request, 'succeeded', quantities=report['quantities'], artifacts=artifacts, warnings=report['warnings'])


def read_mission_run(directory):
    from .analysis_history import _relative
    root = Path(directory).expanduser().resolve()
    request = AnalysisRequest.from_document(json.loads((root/'request.json').read_text(encoding='utf-8')))
    result = json.loads((root/'result.json').read_text(encoding='utf-8'))
    validate_result(result, request, root)
    if result['status'] != 'succeeded':
        raise ValueError('Mission assessment did not succeed: '+result['status'])
    paths = {}
    for name in ('mission-performance.json', 'mission-performance.csv'):
        matches = [x['path'] for x in result['artifacts'] if Path(x['path']).name == name]
        if len(matches) != 1:
            raise ValueError('Missing or ambiguous mission artifact: '+name)
        paths[name] = _relative(root, matches[0])
    report = json.loads(paths['mission-performance.json'].read_text(encoding='utf-8'))
    if (report != assess_mission(request) or result['quantities'] != report['quantities'] or result['warnings'] != report['warnings'] or
            paths['mission-performance.csv'].read_bytes() != mission_csv(report).encode('utf-8')):
        raise ValueError('Mission assessment disagrees with captured inputs')
    return {'status': 'verified', 'directory': str(root), 'request': request.to_document(), 'result': result, 'report': report}


def compare_mission_request(request, project):
    source = request.to_document()
    if source['project_id'] != project['engineering']['project_id']:
        return 'different_project'
    config = next((x for x in project['design_configurations']['items'] if x['id']==source['configuration_id']), None)
    if config is None:
        return 'configuration_missing'
    if source['adapter_version'] != MissionPerformanceAdapter.capabilities.version:
        return 'adapter_unsupported'
    try:
        if get_mission_plan(project, config['name']) is None:
            return 'mission_plan_missing'
        if get_aero_definition(project, config['name']) is None:
            return 'aerodynamic_definition_missing'
        if get_budget(project, config['name']) is None:
            return 'budget_missing'
        current = make_mission_request(project, configuration=config['name'], confirm_inputs=True)
    except (OSError, ValueError, KeyError, TypeError):
        return 'inputs_invalid'
    return 'current' if current.input_fingerprint == request.input_fingerprint else 'stale'


def format_mission(report):
    lines = [f"Configuration: {report['configuration']['name']} | prescribed mission schedule",
        f"Completion: {report['completion']} | screening: {report['screening_status']} | stop: {report['stop_reason'] or 'none'}",
        'Schedule source: '+report['mission_plan']['source'], 'Aerodynamic source: '+report['aerodynamic_model']['source'],
        'Operating setting: '+(report['operating_map']['power_setting'] if report['operating_map'] else 'unavailable')]
    geometry = report['reference_geometry']
    lines.append(f"Generated exposed wing area {geometry['area_m2']:.6g} m2; span {geometry['span_m']:.6g} m; AR {geometry['aspect_ratio']:.6g}")
    if report['aerodynamic_model']['model']=='tabulated_total_drag':
        lines += [f"Source CL/CD area: {report['aerodynamic_model']['reference_area_m2']:.6g} m2; whole-aircraft wind axes",
                  'Applicability: '+report['aerodynamic_model']['applicability']]
    lines += [f"{key.replace('_', ' ')}: {value['value']:.6g} {value['unit']}" for key,value in report['quantities'].items()]
    for row in report['segments']:
        lines += ['', f"{row['name']}: {row['status']} | {row['stop_reason'] or 'none'}",
            f"  Requested {row['duration_s']:g} s at {row['altitude_m']:g} m / {row['speed_m_s']:g} m/s TAS"]
        lines += [f"  {key.replace('_', ' ')}: {value['value']:.6g} {value['unit']}" for key,value in row['quantities'].items()]
        lines += [f"  {key.replace('_', ' ')}: {'unavailable' if value is None else 'met' if value else 'unmet'}" for key,value in row['checks'].items()]
        for sample in row['samples']:
            lines.append(f"  t={sample['time_in_segment_s']:.6g} s, mass={sample['mass_kg']:.6g} kg, aero={sample['aerodynamic_status']}; interpolation={sample['aerodynamic_interpolation']}")
    return '\n'.join(lines+['', 'Review notes']+report['warnings'])
