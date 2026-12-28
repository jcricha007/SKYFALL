"""Bounded body-fixed point loads, assembled about the captured aggregate CG.

This is a prescribed provider, not an aerodynamic or actuator prediction. Points
are body FRD metres from the same nose origin as the frozen mass layout.
"""
from copy import deepcopy
import math

import numpy as np

from .attitude_response import _vector

LOAD_MODEL = 'prescribed_body_point_loads'
MAX_LOADS_PER_SEGMENT = 32


def draft_point_load_definition():
    from .six_dof import draft_six_dof_definition
    d = draft_six_dof_definition()
    d.update(schema_version=2, load_model=LOAD_MODEL,
             point_frame='body_frd', point_origin='nose_centerline',
             description='Review body-fixed non-gravity loads at nose-referenced points and free couples; zero-load ballistic example')
    d['segments'] = [{'duration_s': 2., 'loads': [], 'free_moment_body_nm': [0., 0., 0.]}]
    return d


def validate_point_load_definition(d):
    """Validate schema 2, reusing schema-1 plant bounds through a net-wrench view."""
    from .six_dof import validate_six_dof_definition
    if (not isinstance(d, dict) or set(d) != set(draft_point_load_definition()) or
        type(d['schema_version']) is not int or d['schema_version'] != 2 or
        d['load_model'] != LOAD_MODEL or d['point_frame'] != 'body_frd' or
        d['point_origin'] != 'nose_centerline' or d['force_frame'] != 'body_frd'):
        raise ValueError('Point loads require schema 2, prescribed body loads and body FRD nose-origin points')
    if not isinstance(d['segments'], list) or not 1 <= len(d['segments']) <= 32:
        raise ValueError('Require 1–32 explicit point-load segments')
    proxy = deepcopy(d)
    for key in ('load_model', 'point_frame', 'point_origin'):
        del proxy[key]
    proxy['schema_version'] = 1
    proxy['segments'] = []
    for segment in d['segments']:
        if not isinstance(segment, dict) or set(segment) != {'duration_s', 'loads', 'free_moment_body_nm'}:
            raise ValueError('Point-load segment requires duration_s, loads and free_moment_body_nm')
        _vector(segment['free_moment_body_nm'], 3, 'free body couple')
        loads = segment['loads']
        if not isinstance(loads, list) or len(loads) > MAX_LOADS_PER_SEGMENT:
            raise ValueError('Require 0–32 point loads per segment')
        identifiers = set()
        for load in loads:
            if not isinstance(load, dict) or set(load) != {'id', 'force_body_n', 'point_body_m'}:
                raise ValueError('Each point load requires id, force_body_n and point_body_m')
            name = load['id']
            if (not isinstance(name, str) or not 1 <= len(name) <= 80 or name != name.strip() or
                any(ord(c) < 32 or ord(c) == 127 for c in name) or name in identifiers):
                raise ValueError('Load ids must be unique nonempty labels within each segment')
            identifiers.add(name)
            _vector(load['force_body_n'], 3, 'non-gravity body force')
            _vector(load['point_body_m'], 3, 'nose-referenced body point')
        proxy['segments'].append({'duration_s': segment['duration_s'], 'force_n': [0, 0, 0], 'moment_nm': [0, 0, 0]})
    validate_six_dof_definition(proxy)
    return deepcopy(d)


def assemble_point_loads(definition, cg_body_m):
    """Return net plant segments and independently inspectable load contributions."""
    d = validate_point_load_definition(definition)
    _vector(cg_body_m, 3, 'captured body CG')
    cg = np.array(cg_body_m, dtype=float)
    segments, audit = [], []
    try:
        with np.errstate(over='raise', invalid='raise'):
            for segment in d['segments']:
                forces, moments, entries = [], [], []
                for load in segment['loads']:
                    force = np.array(load['force_body_n'], dtype=float)
                    arm = np.array(load['point_body_m'], dtype=float) - cg
                    moment = np.cross(arm, force)
                    forces.append(force); moments.append(moment)
                    entries.append({'id': load['id'], 'arm_from_cg_body_m': arm.tolist(),
                                    'force_body_n': force.tolist(), 'moment_about_cg_body_nm': moment.tolist()})
                force = [math.fsum(f[i] for f in forces) for i in range(3)]
                moment = [math.fsum([segment['free_moment_body_nm'][i], *(m[i] for m in moments)]) for i in range(3)]
                if not all(math.isfinite(x) for x in force + moment):
                    raise ValueError('Point-load assembly produced nonfinite net wrench')
                segments.append({'duration_s': segment['duration_s'], 'force_n': force, 'moment_nm': moment})
                audit.append({'duration_s': segment['duration_s'], 'loads': entries,
                              'free_moment_body_nm': deepcopy(segment['free_moment_body_nm']),
                              'net_force_body_n': force, 'net_moment_about_cg_body_nm': moment})
    except (FloatingPointError, OverflowError) as exc:
        raise ValueError('Point-load assembly overflow; review force magnitudes and points') from exc
    return segments, {'model': LOAD_MODEL, 'point_origin': 'nose_centerline', 'frame': 'body_frd',
                      'captured_cg_body_m': cg.tolist(), 'segments': audit}
