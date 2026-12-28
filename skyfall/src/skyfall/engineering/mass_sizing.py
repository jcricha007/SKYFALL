"""Captured mass, lift-area and static-thrust assessments using existing models.

Inputs are frozen before job submission. Results never update the live design.
Component slot masses are an inventory, not a substitute for a mass layout.
"""
from copy import deepcopy
import csv
import hashlib
import json
import math
from pathlib import Path
from uuid import uuid4

import numpy as np

from .aircraft import resolve_configuration
from .analysis_contracts import (AdapterCapabilities, AnalysisRequest, make_request,
                                 quantity, result_document, validate_result)
from .com_layout import Component, mass_properties, layout_document
from .conventions.frames import BODY_FRAME, GEOMETRY_FRAME, convert_frame
from .integrated.propulsion import installation_totals
from .atmosphere import STANDARD_GRAVITY_M_S2, standard_atmosphere
from .lift_area import dynamic_pressure_pa
from .runtime import RESOURCE_ROOT

FORMAT = 'prism-mass-sizing-assessment'
LEGACY_FRAME = 'X-forward, Y-right, Z-down; SI units (m, kg)'
MAX_LAYOUT_BYTES = 2 * 1024 * 1024
MAX_COMPONENTS = 512


class LayoutSourceError(ValueError):
    """The selected live layout is absent, unreadable or invalid."""


def _number(value, name, *, positive=True):
    if type(value) not in (int, float) or not math.isfinite(value) or (positive and value <= 0):
        raise ValueError(name + ' must be a finite number' + (' greater than zero' if positive else ''))
    return float(value)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ValueError('Duplicate mass-layout JSON key: ' + key)
        result[key] = value
    return result


def _layout(document):
    if (not isinstance(document, dict) or set(document) - {'schema_version', 'frame', 'gimbal', 'components'} or
            type(document.get('schema_version', 1)) is not int or document.get('schema_version', 1) not in (1, 2)):
        raise ValueError('Unsupported mass-layout document')
    if 'frame' in document and document['frame'] != LEGACY_FRAME:
        raise ValueError('Layout must declare the existing body-frame SI convention')
    entries = document.get('components')
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_COMPONENTS:
        raise ValueError('Mass layout requires 1–512 components')
    for item in entries:
        if not isinstance(item, dict): raise ValueError('Each mass-layout component must be an object')
        for key in ('pos', 'rot'):
            vector = item.get(key, [0, 0, 0] if key == 'rot' else None)
            if not isinstance(vector, list) or len(vector) != 3:
                raise ValueError('Component ' + key + ' requires three SI/degree numbers')
            for value in vector: _number(value, key, positive=False)
        if not isinstance(item.get('dims'), dict): raise ValueError('Component dimensions must be an object')
        for value in item['dims'].values(): _number(value, 'Primitive dimension', positive=False)
        for key in ('density', 'mass_direct'):
            if key in item: _number(item[key], key)
    try:
        components = [Component.from_dict(deepcopy(item)) for item in entries]
        normalized = layout_document(components, document.get('gimbal', [0, 0, 0]))
    except (TypeError, KeyError) as exc:
        raise ValueError('Malformed mass-layout component: ' + str(exc)) from exc
    json.dumps(normalized, allow_nan=False)
    return normalized


def _read_live_layout(reference):
    if not isinstance(reference, str) or not reference.strip():
        raise ValueError('Layout mass requires mass_properties.layout_file in the selected configuration')
    selected = Path(reference).expanduser()
    path = (selected if selected.is_absolute() else RESOURCE_ROOT / selected).resolve()
    if not path.is_file() or not 0 < path.stat().st_size <= MAX_LAYOUT_BYTES:
        raise ValueError('Choose an existing mass layout within the 2 MiB limit')
    data = path.read_bytes()
    if len(data) > MAX_LAYOUT_BYTES: raise ValueError('Mass layout grew beyond the size limit')
    document = json.loads(data.decode('utf-8-sig'), object_pairs_hook=_unique)
    json.dumps(document, allow_nan=False)
    return {'reference': str(path), 'sha256': hashlib.sha256(data).hexdigest(), 'document': _layout(document),
            'frame': BODY_FRAME, 'origin': 'nose_centerline', 'frame_confirmed_by_user': True}


def _capture_layout(reference):
    try:
        return _read_live_layout(reference)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise LayoutSourceError('Live mass layout unavailable: ' + str(exc)) from exc


def make_sizing_request(project, *, configuration='baseline', mass_basis='design', confirm_layout_body_frame=False):
    if mass_basis not in {'design', 'layout'}:
        raise ValueError('Choose design or layout mass explicitly')
    if type(confirm_layout_body_frame) is not bool:
        raise ValueError('Layout frame confirmation must be a boolean')
    if confirm_layout_body_frame and mass_basis != 'layout':
        raise ValueError('Layout frame confirmation applies to layout mass only')
    effective = resolve_configuration(project, configuration)
    layout = None
    if mass_basis == 'layout':
        if not confirm_layout_body_frame:
            raise ValueError('Confirm layout coordinates use body_frd axes, SI units and the PRISM nose origin')
        layout = _capture_layout(effective['mass_properties'].get('layout_file'))
    inputs = {'schema_version': 1, 'mass_basis': mass_basis, 'layout': layout,
              'design_mass_kg': effective['aircraft']['design_mass_kg'],
              'dry_mass_kg': effective['aircraft']['dry_mass_kg'],
              'maximum_takeoff_mass_kg': effective['aircraft']['maximum_takeoff_mass_kg'],
              'altitude_m': effective['flight_condition']['low_speed_altitude_m'],
              'speed_m_s': effective['flight_condition']['launch_speed_m_s'],
              'maximum_lift_coefficient': effective['aerodynamics']['maximum_lift_coefficient'],
              'propulsion': deepcopy(effective['propulsion'])}
    altitude = _number(inputs['altitude_m'], 'Low-speed altitude', positive=False)
    speed = _number(inputs['speed_m_s'], 'Launch true airspeed')
    atmosphere = standard_atmosphere(altitude)
    conditions = {'altitude': quantity(altitude, 'm'), 'mach': quantity(speed / atmosphere.speed_of_sound_m_s, '1'),
                  'alpha': quantity(0.0, 'rad'), 'beta': quantity(0.0, 'rad')}
    request = make_request(project, MassSizingAdapter.capabilities, configuration=configuration,
                           settings={'assessment': inputs}, operating_conditions=conditions)
    assess_request(request)  # Fail invalid input capture before publishing a job.
    return request


def _ledger(aircraft):
    rows = []
    for component in aircraft['components']:
        if component['role'] != 'physical': continue
        value = component['mass_kg']
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
            raise ValueError('Component mass must be finite and nonnegative or unknown')
        rows.append({'id': component['id'], 'slot': component['slot'], 'name': component['name'], 'mass_kg': value,
                     'basis': 'unknown' if value is None else 'declared_or_engine_spec'})
    return {'entries': rows, 'known_mass_kg': sum(row['mass_kg'] for row in rows if row['mass_kg'] is not None),
            'unknown_slots': [row['slot'] for row in rows if row['mass_kg'] is None],
            'meaning': 'Informational slot inventory; parent/control overlap and completeness are not certified; never added to assessment mass'}


def assess_request(request):
    """Pure evaluation of captured JSON; no layout file, geometry builder, GUI or native runtime access."""
    source = request.to_document()
    if (source['adapter_id'] != MassSizingAdapter.capabilities.id or source['adapter_version'] != MassSizingAdapter.capabilities.version or
            source['operation'] != 'mass_sizing' or set(source['settings']) != {'assessment'}):
        raise ValueError('Incompatible mass-sizing request')
    inputs = deepcopy(source['settings']['assessment'])
    expected = {'schema_version', 'mass_basis', 'layout', 'design_mass_kg', 'dry_mass_kg', 'maximum_takeoff_mass_kg',
                'altitude_m', 'speed_m_s', 'maximum_lift_coefficient', 'propulsion'}
    if not isinstance(inputs, dict) or set(inputs) != expected or type(inputs['schema_version']) is not int or inputs['schema_version'] != 1:
        raise ValueError('Unsupported captured assessment inputs')
    design = _number(inputs['design_mass_kg'], 'Design mass')
    dry = _number(inputs['dry_mass_kg'], 'Dry mass')
    mtow = _number(inputs['maximum_takeoff_mass_kg'], 'Maximum takeoff mass')
    if dry > min(design, mtow): raise ValueError('Dry mass exceeds design or maximum takeoff mass')
    speed = _number(inputs['speed_m_s'], 'Launch true airspeed')
    altitude = _number(inputs['altitude_m'], 'Low-speed altitude', positive=False)
    cl_max = _number(inputs['maximum_lift_coefficient'], 'Maximum lift coefficient')
    area = _number(source['aircraft']['references']['area_m2'], 'Generated exposed-wing area')
    properties = None
    warnings = ['Preliminary lift-equation and static-thrust screening; no drag, thrust lapse, stability, mission fuel or structural qualification.']
    if inputs['mass_basis'] == 'design':
        if inputs['layout'] is not None: raise ValueError('Design-mass assessment cannot contain layout inputs')
        mass = design
        warnings.append('Design mass is a declared scalar; center of mass and inertia are unavailable for this basis.')
    elif inputs['mass_basis'] == 'layout':
        layout = inputs['layout']
        if (not isinstance(layout, dict) or set(layout) != {'reference', 'sha256', 'document', 'frame', 'origin', 'frame_confirmed_by_user'} or
                layout['frame'] != BODY_FRAME or layout['origin'] != 'nose_centerline' or layout['frame_confirmed_by_user'] is not True or
                not isinstance(layout['reference'], str) or not layout['reference'].strip() or
                not isinstance(layout['sha256'], str) or len(layout['sha256']) != 64 or any(c not in '0123456789abcdef' for c in layout['sha256'])):
            raise ValueError('Invalid captured layout identity/frame confirmation')
        document = _layout(layout['document'])
        p = mass_properties([Component.from_dict(item) for item in document['components']], document['gimbal'])
        mass = p['total_mass_kg']
        tensor = np.asarray(p['inertia_kg_m2'])
        properties = {'frame': BODY_FRAME, 'origin': 'nose_centerline', 'tensor_reference': 'aggregate_center_of_mass',
                      'total_mass_kg': mass, 'center_of_mass_m': p['com_m'].tolist(),
                      'center_of_mass_geometry_m': convert_frame(p['com_m'], BODY_FRAME, GEOMETRY_FRAME).tolist(),
                      'inertia_tensor_kg_m2': tensor.tolist(), 'gimbal_m': p['gimbal_m'].tolist(),
                      'com_to_gimbal_vector_m': p['com_to_gimbal_vector_m'].tolist(),
                      'thrust_axis_offset_m': p['thrust_axis_offset_m']}
        warnings.append('Layout axes and nose origin were confirmed by the user; component estimates and layout completeness still require review.')
        if not math.isclose(mass, design, rel_tol=1e-6): warnings.append('Layout mass differs from the declared design mass; neither value has been applied to the project.')
    else: raise ValueError('Unsupported mass basis')
    for key in ('static_thrust_n', 'installed_thrust_factor', 'weight_g', 'fuel_consumption_g_min'):
        _number(inputs['propulsion'][key], 'Propulsion ' + key)
    if type(inputs['propulsion']['engine_count']) is not int:
        raise ValueError('Engine count must be an integer')
    totals = installation_totals({'propulsion': inputs['propulsion']})
    uncertainty = _number(inputs['propulsion'].get('thrust_uncertainty_fraction', .1), 'Thrust uncertainty', positive=False)
    if not 0 <= uncertainty < 1: raise ValueError('Thrust uncertainty must be from 0 up to 1')
    thrust = totals['installed_static_thrust_n']
    lower = thrust * (1 - uncertainty)
    atmosphere = standard_atmosphere(altitude)
    conditions = source['operating_conditions']
    if (conditions['altitude']['value'] != altitude or
            not math.isclose(conditions['mach']['value'], speed / atmosphere.speed_of_sound_m_s, rel_tol=1e-12) or
            conditions['alpha']['value'] != 0 or conditions['beta']['value'] != 0):
        raise ValueError('Captured operating conditions disagree with the low-speed screening inputs')
    pressure = dynamic_pressure_pa(atmosphere.density_kg_m3, speed)
    weight = mass * STANDARD_GRAVITY_M_S2
    required_area = weight / (pressure * cl_max)
    quantities = {key: quantity(value, unit) for key, value, unit in (
        ('design_mass', design, 'kg'), ('assessment_mass', mass, 'kg'), ('mass_difference', mass - design, 'kg'),
        ('takeoff_mass_headroom', mtow - mass, 'kg'), ('installed_static_thrust', thrust, 'N'),
        ('lower_static_thrust', lower, 'N'), ('available_wing_area', area, 'm2'), ('required_wing_area', required_area, 'm2'),
        ('required_lift_coefficient', weight / (pressure * area), '1'), ('wing_area_ratio', area / required_area, '1'),
        ('static_thrust_to_weight', thrust / weight, '1'), ('lower_static_thrust_to_weight', lower / weight, '1'))}
    if properties is not None:
        quantities['center_of_mass_body'] = quantity(properties['center_of_mass_m'], 'm', BODY_FRAME)
        quantities['center_of_mass_geometry'] = quantity(properties['center_of_mass_geometry_m'], 'm', GEOMETRY_FRAME)
        for name, i, j in [('Ixx',0,0), ('Iyy',1,1), ('Izz',2,2), ('Ixy',0,1), ('Ixz',0,2), ('Iyz',1,2)]:
            quantities[name] = quantity(properties['inertia_tensor_kg_m2'][i][j], 'kg*m2', BODY_FRAME)
    screens = {'mass_within_takeoff_limit': mass <= mtow, 'mass_not_below_declared_dry': mass >= dry,
               'lift_at_launch_speed': area >= required_area, 'lower_static_thrust_exceeds_weight': lower >= weight}
    if not all(screens.values()): warnings.append('One or more screening margins are unmet. A completed calculation is not a feasible-aircraft finding.')
    ledger = _ledger(source['aircraft'])
    if ledger['unknown_slots']: warnings.append('Some physical component slot masses are unknown; the slot inventory is partial.')
    report = {'format': FORMAT, 'format_version': 1, 'input_fingerprint': request.input_fingerprint,
              'project_id': source['project_id'], 'configuration': source['aircraft']['configuration'],
              'mass_basis': inputs['mass_basis'], 'quantities': quantities, 'mass_properties': properties,
              'mass_inventory': ledger, 'conditions': {'altitude_m': altitude, 'true_airspeed_m_s': speed,
              'density_kg_m3': atmosphere.density_kg_m3, 'dynamic_pressure_pa': pressure, 'maximum_lift_coefficient': cl_max,
              'gravity_m_s2': STANDARD_GRAVITY_M_S2, 'load_factor': 1.0, 'area_basis': 'generated_exposed_wing'},
              'propulsion': {**totals, 'thrust_uncertainty_fraction': uncertainty, 'thrust_basis': 'installed_static_no_flight_lapse'},
              'screens': screens, 'screening_status': 'margins_met' if all(screens.values()) else 'attention', 'warnings': warnings}
    json.dumps(report, allow_nan=False)
    return report


class MassSizingAdapter:
    capabilities = AdapterCapabilities('prism.mass-sizing', '1.0.0', ('mass_sizing',),
        setting_types=(('assessment', 'object'),), required_settings=('assessment',),
        output_quantities=(('assessment_mass','kg'), ('required_wing_area','m2'), ('static_thrust_to_weight','1')))

    def availability(self): return {'available': True, 'reason': 'Built-in captured preliminary engineering assessment'}

    def execute_job(self, request, directory, context):
        context.progress(.1, 'Evaluating captured mass and sizing inputs')
        result = self.execute(request, directory)
        context.progress(.9, 'Assessment and quantity table written')
        return result

    def execute(self, request, directory):
        report = assess_request(request)
        folder = Path(directory)
        (folder / 'mass-sizing.json').write_text(json.dumps(report, indent=2, allow_nan=False) + '\n', encoding='utf-8')
        with (folder / 'mass-sizing.csv').open('w', encoding='utf-8', newline='') as stream:
            writer = csv.writer(stream); writer.writerow(['quantity', 'value', 'unit', 'frame'])
            for key, q in report['quantities'].items(): writer.writerow([key, json.dumps(q['value']), q['unit'], q.get('frame','')])
        artifacts = [{'id':str(uuid4()), 'path':name, 'media_type':kind,
                      'sha256':hashlib.sha256((folder / name).read_bytes()).hexdigest()}
                     for name,kind in [('mass-sizing.json','application/json'),('mass-sizing.csv','text/csv')]]
        return result_document(request, 'succeeded', quantities=report['quantities'], artifacts=artifacts, warnings=report['warnings'])


def compare_sizing_request(request, project):
    source = request.to_document()
    if source['project_id'] != project['engineering']['project_id']: return 'different_project'
    configuration = next((item for item in project['design_configurations']['items'] if item['id'] == source['configuration_id']), None)
    if configuration is None: return 'configuration_missing'
    if source['adapter_version'] != MassSizingAdapter.capabilities.version: return 'adapter_unsupported'
    try:
        current = make_sizing_request(project, configuration=configuration['name'], mass_basis=source['settings']['assessment']['mass_basis'],
                                      confirm_layout_body_frame=source['settings']['assessment']['mass_basis'] == 'layout')
    except LayoutSourceError:
        return 'source_unavailable'
    except (OSError, ValueError, KeyError, TypeError):
        return 'inputs_invalid'
    return 'current' if current.input_fingerprint == request.input_fingerprint else 'stale'


def read_sizing_run(directory):
    from .analysis_history import _relative
    root = Path(directory).expanduser().resolve()
    request = AnalysisRequest.from_document(json.loads((root / 'request.json').read_text(encoding='utf-8')))
    result = json.loads((root / 'result.json').read_text(encoding='utf-8'))
    validate_result(result, request, root)
    if result['status'] != 'succeeded': raise ValueError('Assessment did not succeed: ' + result['status'])
    if request.to_document()['adapter_id'] != MassSizingAdapter.capabilities.id: raise ValueError('This is not a mass-sizing run')
    paths = [item['path'] for item in result['artifacts'] if Path(item['path']).name == 'mass-sizing.json']
    if len(paths) != 1: raise ValueError('Missing or ambiguous mass-sizing report')
    report = json.loads(_relative(root, paths[0]).read_text(encoding='utf-8'))
    # Recompute from captured data, never from current project files or geometry.
    if report != assess_request(request) or result['quantities'] != report['quantities']:
        raise ValueError('Mass-sizing result disagrees with its captured request')
    return {'status':'verified', 'directory':str(root), 'request':request.to_document(), 'result':result, 'report':report}


def format_assessment(report):
    q = report['quantities']
    lines = [f"Configuration: {report['configuration']['name']}", f"Mass basis: {report['mass_basis']}",
             f"Screening: {report['screening_status']} (preliminary, no engineering qualification)",
             f"Captured condition: {report['conditions']['altitude_m']:.6g} m altitude, {report['conditions']['true_airspeed_m_s']:.6g} m/s true airspeed, CLmax {report['conditions']['maximum_lift_coefficient']:.6g}",
             f"Static installation: {report['propulsion']['engine_count']} engine(s); declared thrust reduction {report['propulsion']['thrust_uncertainty_fraction']:.1%}", '']
    for name, item in q.items():
        value = item['value']
        shown = ', '.join(f'{x:.6g}' for x in value) if isinstance(value,list) else f'{value:.6g}'
        lines.append(f"{name.replace('_',' ')}: {shown} {item['unit']}" + (f" [{item['frame']}]" if 'frame' in item else ''))
    lines += ['', 'Screening margins'] + [f"{key.replace('_',' ')}: {'met' if value else 'unmet'}" for key,value in report['screens'].items()]
    ledger = report['mass_inventory']
    lines += ['', f"Known slot subtotal: {ledger['known_mass_kg']:.6g} kg (inventory only)", 'Unknown slot masses: ' + (', '.join(ledger['unknown_slots']) or 'none')]
    lines += ['', 'Review notes'] + report['warnings']
    return '\n'.join(lines)
