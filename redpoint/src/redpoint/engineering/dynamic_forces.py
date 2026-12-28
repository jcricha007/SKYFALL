"""Declared isotropic point drag in uniform air; not an aircraft aerodynamic model."""
from copy import deepcopy
import math

import numpy as np

from .attitude_response import _number, _vector

MODEL = 'isotropic_quadratic_point_drag'


def draft_drag_trajectory_definition():
    from .controlled_trajectory import draft_controlled_trajectory_definition
    d = draft_controlled_trajectory_definition()
    d.update(schema_version=4, description='Review uniform air, isotropic Cd*A and CG-relative body drag points; ideal attitude-only controller, no altitude/position control')
    d['force_environment'] = {'model': 'uniform_air', 'density_kg_m3': 1.225,
        'wind_velocity_ned_m_s': [0., 0., 0.], 'wind_convention': 'air_velocity_toward_local_ned'}
    d['force_providers'] = [{'id': 'drag', 'model': MODEL, 'cd_area_m2': .02,
        'point_reference': 'aggregate_center_of_mass', 'arm_from_cg_body_m': [0., 0., 0.]}]
    return d


def controlled_definition(d):
    proxy = deepcopy(d); proxy.pop('force_environment', None); proxy.pop('force_providers', None)
    proxy['schema_version'] = 3
    return proxy


def _validate_force_inputs(d):
    air = d.get('force_environment'); providers = d.get('force_providers')
    if (not isinstance(air, dict) or set(air) != {'model', 'density_kg_m3', 'wind_velocity_ned_m_s', 'wind_convention'} or
        air['model'] != 'uniform_air' or air['wind_convention'] != 'air_velocity_toward_local_ned'):
        raise ValueError('Declare uniform air and wind as air velocity toward local NED axes')
    _number(air['density_kg_m3'], 'air density'); _vector(air['wind_velocity_ned_m_s'], 3, 'wind velocity')
    if not 0 <= air['density_kg_m3'] <= 20 or math.hypot(*air['wind_velocity_ned_m_s']) > 1e4:
        raise ValueError('Density must be 0–20 kg/m3 and wind speed at most 10000 m/s')
    if not isinstance(providers, list) or len(providers) > 8: raise ValueError('Require 0–8 explicit drag providers')
    identifiers = set()
    for p in providers:
        if (not isinstance(p, dict) or set(p) != {'id', 'model', 'cd_area_m2', 'point_reference', 'arm_from_cg_body_m'} or
            p['model'] != MODEL or p['point_reference'] != 'aggregate_center_of_mass'):
            raise ValueError('Drag provider requires explicit isotropic model and a body FRD arm from aggregate CG')
        name = p['id']
        if (not isinstance(name, str) or not 1 <= len(name) <= 80 or name != name.strip() or
            any(ord(c) < 32 or ord(c) == 127 for c in name) or name in identifiers):
            raise ValueError('Drag provider ids must be unique nonempty labels')
        identifiers.add(name); _number(p['cd_area_m2'], 'Cd*A'); _vector(p['arm_from_cg_body_m'], 3, 'body CG arm')
        if not 0 <= p['cd_area_m2'] <= 1000 or math.hypot(*p['arm_from_cg_body_m']) > 1e4:
            raise ValueError('Cd*A must be 0–1000 m2 and CG arm length at most 10000 m')


def validate_drag_trajectory_definition(d):
    from .controlled_trajectory import validate_controlled_trajectory_definition
    if (not isinstance(d, dict) or set(d) != set(draft_drag_trajectory_definition()) or
        type(d['schema_version']) is not int or d['schema_version'] != 4):
        raise ValueError('Dynamic drag requires the explicit schema-4 controlled point-load definition')
    _validate_force_inputs(d); validate_controlled_trajectory_definition(controlled_definition(d))
    state = np.array(d['initial_orientation_wxyz']+d['initial_body_rate_rad_s']+
                     d['initial_cg_position_ned_m']+d['initial_velocity_ned_m_s'], dtype=float)
    force_evaluator(d)(state, evidence=True)  # Initial overflow fails before submission.
    return deepcopy(d)


def force_evaluator(d):
    """Capture immutable parameters; return a pure callback of each path's state."""
    from .six_dof import rotation_matrix
    _validate_force_inputs(d)
    air = deepcopy(d['force_environment']); providers = deepcopy(d['force_providers'])
    wind = np.array(air['wind_velocity_ned_m_s'], dtype=float)
    entries = [(p['id'], np.array(p['arm_from_cg_body_m'], dtype=float), .5*air['density_kg_m3']*p['cd_area_m2']) for p in providers]
    def evaluate(state, evidence=False):
        y = np.asarray(state, dtype=float)
        if y.shape != (13,) or not np.all(np.isfinite(y)): raise ValueError('Drag provider requires a finite 13-component plant state')
        force = np.zeros(3); moment = np.zeros(3); rows = []
        try:
            with np.errstate(over='raise', invalid='raise', divide='raise'):
                rotation = rotation_matrix(y[:4]); cg_air_body = rotation.T@(y[10:13]-wind)
                for name, arm, k in entries:
                    relative = cg_air_body+np.cross(y[4:7], arm)
                    speed = math.hypot(*relative)
                    applied = -k*speed*relative
                    torque = np.cross(arm, applied); force += applied; moment += torque
                    if evidence:
                        rows.append({'id': name, 'relative_air_velocity_body_m_s': relative.tolist(),
                            'relative_air_speed_m_s': speed, 'force_body_n': applied.tolist(),
                            'moment_about_cg_body_nm': torque.tolist(), 'air_relative_power_w': float(np.dot(applied, relative))})
                if evidence: math.fsum(row['air_relative_power_w'] for row in rows)
                if not np.all(np.isfinite(np.r_[force, moment])) or any(not math.isfinite(r['air_relative_power_w']) for r in rows):
                    raise ValueError('Dynamic drag produced nonfinite force/moment/power')
        except (FloatingPointError, OverflowError) as exc:
            raise ValueError('Dynamic drag overflow; review state, density, Cd*A and arms') from exc
        return force, moment, rows
    return evaluate
