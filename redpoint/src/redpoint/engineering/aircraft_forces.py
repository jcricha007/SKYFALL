"""Frozen, bounded force providers for the fixed-mass 6-DOF plant.

The propulsion map is supplied evidence, not a calibrated engine model.
"""
from copy import deepcopy
import math

import numpy as np

from .attitude_response import _number, _vector
from .dynamic_forces import MODEL as DRAG, draft_drag_trajectory_definition
from .propulsion_operating import validate_map, _evaluate_validated_map

from .point_polar import (MODEL as POLAR, MOMENT_MODEL as PITCH_POLAR,
    THREE_AXIS_MODEL as THREE_AXIS_POLAR, validate_provider, evaluate_provider,
    evaluate_moment_provider, evaluate_three_axis_provider)

THRUST = 'installed_engine_map'


def draft_propulsion_trajectory_definition():
    d = draft_drag_trajectory_definition()
    d.update(schema_version=5, description='EXAMPLE ONLY: review supplied installed engine map, local-origin altitude, fixed thrust direction and CG arm; fixed mass, no fuel depletion or actuator allocation')
    d['force_environment']['local_origin_altitude_m'] = 1000.
    d['force_providers'].append({'id': 'engine', 'model': THRUST,
        'point_reference': 'aggregate_center_of_mass', 'arm_from_cg_body_m': [0., 0., 0.],
        'direction_body_frd': [1., 0., 0.], 'map_speed_reference': 'cg_air_relative_speed',
        'thrust_basis': 'lower_operating_thrust',
        'operating_map': {'schema_version': 1, 'name': 'EXAMPLE constant engine',
            'source': 'Synthetic example; replace with reviewed installed engine data',
            'power_setting': 'fixed example setting', 'basis': 'per_engine_installed_net',
            'altitudes_m': [0., 20000.], 'speeds_m_s': [0., 1000.],
            'net_thrust_n': [[4., 4.], [4., 4.]], 'fuel_flow_kg_s': [[0., 0.], [0., 0.]],
            'thrust_reduction_fraction': 0.}})
    return d


def draft_aircraft_trajectory_definition():
    from .point_polar import example_provider
    d = draft_propulsion_trajectory_definition()
    d.update(schema_version=6, description='SYNTHETIC body-aligned lift/drag table plus installed-engine example; review all sources, coverage, area and CG arms')
    d['force_providers'] = [example_provider(), d['force_providers'][1]]
    d['segments'][0]['duration_s'] = .2  # Short example, not a trimmed-flight claim.
    return d


def draft_pitch_moment_trajectory_definition():
    from .point_polar import example_moment_provider
    d = draft_aircraft_trajectory_definition()
    d.update(schema_version=7, description='SYNTHETIC point lift/drag/pitching-moment table and engine; review Cm source, reference chord, area, axes, coverage and CG arm')
    d['force_providers'][0] = example_moment_provider()
    return d


def draft_three_axis_moment_trajectory_definition():
    from .point_polar import example_three_axis_provider
    d = draft_pitch_moment_trajectory_definition()
    d.update(schema_version=8, description='SYNTHETIC alpha-only lift/drag and body-axis roll/pitch/yaw couple table; review supplied coefficients, area, chord, span, coverage and CG arm')
    d['force_providers'][0] = example_three_axis_provider()
    return d


def _drag_proxy(d):
    proxy = deepcopy(d)
    proxy['schema_version'] = 4
    proxy['force_environment'].pop('local_origin_altitude_m', None)
    proxy['force_providers'] = [p for p in proxy['force_providers'] if p['model'] == DRAG]
    return proxy


def _validate(d):
    from .dynamic_forces import validate_drag_trajectory_definition
    if (not isinstance(d, dict) or set(d) != set(draft_propulsion_trajectory_definition()) or
            type(d['schema_version']) is not int or d['schema_version'] not in (5, 6, 7, 8)):
        raise ValueError('Aircraft force providers require explicit schema 5, 6, 7 or 8')
    air = d['force_environment']
    if not isinstance(air, dict) or 'local_origin_altitude_m' not in air:
        raise ValueError('Declare local_origin_altitude_m for altitude = origin altitude minus CG Down')
    _number(air['local_origin_altitude_m'], 'local origin altitude')
    if not 0 <= air['local_origin_altitude_m'] <= 20000:
        raise ValueError('Local origin altitude must be 0–20000 m')
    providers = d['force_providers']
    if not isinstance(providers, list) or len(providers) > 8:
        raise ValueError('Require 0–8 explicit force providers')
    ids = set()
    for p in providers:
        allowed = ((DRAG, THRUST) if d['schema_version'] == 5 else
                   (DRAG, THRUST, POLAR) if d['schema_version'] == 6 else
                   (DRAG, THRUST, POLAR, PITCH_POLAR) if d['schema_version'] == 7 else
                   (DRAG, THRUST, POLAR, PITCH_POLAR, THREE_AXIS_POLAR))
        if not isinstance(p, dict) or p.get('model') not in allowed:
            raise ValueError('Unsupported aircraft force provider')
        name = p.get('id')
        if (not isinstance(name, str) or not 1 <= len(name) <= 80 or name != name.strip() or
                any(ord(c) < 32 or ord(c) == 127 for c in name) or name in ids):
            raise ValueError('Force provider ids must be unique nonempty labels')
        ids.add(name)
        if p['model'] in (POLAR, PITCH_POLAR, THREE_AXIS_POLAR):
            validate_provider(p)
            continue
        if p['model'] == DRAG:
            continue  # Full legacy validation below.
        if (set(p) != {'id', 'model', 'point_reference', 'arm_from_cg_body_m', 'direction_body_frd',
                       'map_speed_reference', 'thrust_basis', 'operating_map'} or
                p['point_reference'] != 'aggregate_center_of_mass' or
                p['map_speed_reference'] != 'cg_air_relative_speed' or
                p['thrust_basis'] not in ('installed_operating_thrust', 'lower_operating_thrust')):
            raise ValueError('Engine requires explicit CG arm, CG airspeed reference and thrust basis')
        _vector(p['arm_from_cg_body_m'], 3, 'engine CG arm')
        _vector(p['direction_body_frd'], 3, 'engine direction')
        if math.hypot(*p['arm_from_cg_body_m']) > 1e4:
            raise ValueError('Engine CG arm exceeds 10000 m')
        if not math.isclose(math.hypot(*p['direction_body_frd']), 1., rel_tol=0, abs_tol=1e-10):
            raise ValueError('Engine direction must be a unit body FRD vector')
        validate_map(p['operating_map'])
    validate_drag_trajectory_definition(_drag_proxy(d))


def validate_aircraft_trajectory_definition(d):
    _validate(d)
    state = np.array(d['initial_orientation_wxyz'] + d['initial_body_rate_rad_s'] +
                     d['initial_cg_position_ned_m'] + d['initial_velocity_ned_m_s'], dtype=float)
    force_evaluator(d)(state, evidence=True)
    return deepcopy(d)


def force_evaluator(d):
    from .dynamic_forces import force_evaluator as drag_evaluator
    from .six_dof import rotation_matrix
    _validate(d)
    frozen = deepcopy(d)
    drag = drag_evaluator(_drag_proxy(frozen))
    wind = np.array(frozen['force_environment']['wind_velocity_ned_m_s'], dtype=float)
    origin = frozen['force_environment']['local_origin_altitude_m']
    polars = [p for p in frozen['force_providers'] if p['model'] in (POLAR, PITCH_POLAR, THREE_AXIS_POLAR)]
    engines = [p for p in frozen['force_providers'] if p['model'] == THRUST]

    def evaluate(state, evidence=False):
        y = np.asarray(state, dtype=float)
        force, moment, rows = drag(y, evidence=evidence)
        try:
            with np.errstate(over='raise', invalid='raise', divide='raise'):
                relative = rotation_matrix(y[:4]).T @ (y[10:13] - wind)
                speed = math.hypot(*relative)
                altitude = origin - float(y[9])
                for p in engines:
                    result = _evaluate_validated_map(p['operating_map'], altitude, speed, 1)
                    if result['status'] != 'available':
                        raise ValueError(f"Engine {p['id']}: outside_declared_map at altitude {altitude:g} m, CG airspeed {speed:g} m/s")
                    thrust = result['quantities'][p['thrust_basis']]['value']
                    applied = thrust * np.asarray(p['direction_body_frd'])
                    arm = np.asarray(p['arm_from_cg_body_m'])
                    torque = np.cross(arm, applied)
                    force += applied; moment += torque
                    if evidence:
                        point_velocity = relative + np.cross(y[4:7], arm)
                        rows.append({'id': p['id'], 'model': THRUST,
                            'relative_air_velocity_body_m_s': point_velocity.tolist(),
                            'relative_air_speed_m_s': math.hypot(*point_velocity),
                            'map_cg_airspeed_m_s': speed, 'map_altitude_m': altitude,
                            'map_interpolation': result['interpolation'], 'thrust_basis': p['thrust_basis'],
                            'installed_fuel_flow_kg_s': result['quantities']['installed_fuel_flow']['value'],
                            'force_body_n': applied.tolist(), 'moment_about_cg_body_nm': torque.tolist(),
                            'air_relative_power_w': float(np.dot(applied, point_velocity))})
                for p in polars:
                    arm = np.asarray(p['arm_from_cg_body_m'])
                    point_velocity = relative + np.cross(y[4:7], arm)
                    if p['model'] == THREE_AXIS_POLAR:
                        applied, intrinsic, details = evaluate_three_axis_provider(p, frozen['force_environment']['density_kg_m3'], point_velocity)
                    elif p['model'] == PITCH_POLAR:
                        applied, intrinsic, details = evaluate_moment_provider(p, frozen['force_environment']['density_kg_m3'], point_velocity)
                    else:
                        applied, details = evaluate_provider(p, frozen['force_environment']['density_kg_m3'], point_velocity)
                        intrinsic = np.zeros(3)
                    torque = np.cross(arm, applied) + intrinsic
                    force += applied; moment += torque
                    if evidence:
                        rows.append({'id': p['id'], 'model': p['model'], **details,
                            'relative_air_velocity_body_m_s': point_velocity.tolist(),
                            'relative_air_speed_m_s': math.hypot(*point_velocity),
                            'force_body_n': applied.tolist(), 'moment_about_cg_body_nm': torque.tolist(),
                            'air_relative_power_w': float(np.dot(applied, point_velocity))})
                if not np.all(np.isfinite(np.r_[force, moment])) or any(not math.isfinite(r['air_relative_power_w']) for r in rows):
                    raise ValueError('Aircraft provider produced nonfinite force/moment/power')
        except (FloatingPointError, OverflowError) as exc:
            raise ValueError('Aircraft force overflow; review supplied map and state') from exc
        return force, moment, rows
    return evaluate
