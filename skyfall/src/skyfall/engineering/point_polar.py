"""Declared body-aligned point lift/drag table; no inferred aircraft polar."""
from bisect import bisect_left
import math

import numpy as np

from .attitude_response import _number, _vector

MODEL = 'body_point_lift_drag_table'
MOMENT_MODEL = 'body_point_lift_drag_pitch_moment_table'
THREE_AXIS_MODEL = 'body_point_lift_drag_three_axis_moment_table'


def example_provider():
    return {'id': 'aero', 'model': MODEL, 'source': 'SYNTHETIC example; replace with reviewed coefficient data',
        'point_reference': 'aggregate_center_of_mass', 'arm_from_cg_body_m': [0., 0., 0.],
        'coefficient_axes': 'body_xz_alpha_positive_down', 'reference_area_m2': .1,
        'minimum_speed_m_s': 1., 'maximum_speed_m_s': 100., 'maximum_abs_sideslip_deg': 5.,
        'alpha_deg': [-20., 0., 20.], 'cl': [-.5, 0., .5], 'cd': [.1, .05, .1]}


def example_moment_provider():
    p = example_provider()
    p.update(model=MOMENT_MODEL, reference_chord_m=.2, cm=[-.05, 0., .05])
    return p


def example_three_axis_provider():
    p = example_moment_provider()
    p.update(model=THREE_AXIS_MODEL, reference_span_m=1.,
             cl_roll=[0., 0., 0.], cn_yaw=[0., 0., 0.])
    return p


def validate_provider(p):
    contracts = {MODEL: example_provider, MOMENT_MODEL: example_moment_provider,
                 THREE_AXIS_MODEL: example_three_axis_provider}
    if (not isinstance(p, dict) or p.get('model') not in contracts or
            set(p) != set(contracts[p['model']]())):
        raise ValueError('Point polar requires the complete explicit lift/drag table contract')
    if (p['point_reference'] != 'aggregate_center_of_mass' or
            p['coefficient_axes'] != 'body_xz_alpha_positive_down'):
        raise ValueError('Declare body-aligned alpha axes and aggregate-CG arm')
    if not isinstance(p['source'], str) or not p['source'].strip() or len(p['source']) > 2000:
        raise ValueError('Declare polar source, 1–2000 characters')
    _vector(p['arm_from_cg_body_m'], 3, 'polar CG arm')
    if math.hypot(*p['arm_from_cg_body_m']) > 1e4:
        raise ValueError('Polar CG arm exceeds 10000 m')
    for key in ('reference_area_m2', 'minimum_speed_m_s', 'maximum_speed_m_s', 'maximum_abs_sideslip_deg'):
        _number(p[key], key)
    if not 0 < p['reference_area_m2'] <= 1000:
        raise ValueError('Polar reference area must be positive and at most 1000 m2')
    if not 0 < p['minimum_speed_m_s'] < p['maximum_speed_m_s'] <= 10000:
        raise ValueError('Declare positive increasing speed limits at most 10000 m/s')
    if not 0 <= p['maximum_abs_sideslip_deg'] <= 30:
        raise ValueError('Declare maximum absolute sideslip from 0 through 30 degrees')
    alpha = p['alpha_deg']
    if not isinstance(alpha, list) or not 2 <= len(alpha) <= 64:
        raise ValueError('Polar needs 2–64 strictly increasing alpha nodes')
    for key in ('alpha_deg', 'cl', 'cd'):
        values = p[key]
        if not isinstance(values, list) or len(values) != len(alpha):
            raise ValueError('Polar alpha/CL/CD arrays must have equal lengths')
        for value in values:
            _number(value, key)
            if not (-85 <= value <= 85 if key == 'alpha_deg' else -20 <= value <= 20 if key == 'cl' else 0 <= value <= 20):
                raise ValueError('Polar coefficients or alpha exceed software bounds')
    if any(a >= b for a, b in zip(alpha, alpha[1:])):
        raise ValueError('Polar alpha nodes must be strictly increasing')
    if p['model'] in (MOMENT_MODEL, THREE_AXIS_MODEL):
        _number(p['reference_chord_m'], 'polar reference chord')
        if not 0 < p['reference_chord_m'] <= 1000:
            raise ValueError('Polar reference chord must be positive and at most 1000 m')
        if not isinstance(p['cm'], list) or len(p['cm']) != len(alpha):
            raise ValueError('Pitching moment coefficients must match alpha nodes')
        for cm in p['cm']:
            _number(cm, 'Cm')
            if not -20 <= cm <= 20:
                raise ValueError('Pitching moment coefficient exceeds software bounds')
    if p['model'] == THREE_AXIS_MODEL:
        _number(p['reference_span_m'], 'polar reference span')
        if not 0 < p['reference_span_m'] <= 1000:
            raise ValueError('Polar reference span must be positive and at most 1000 m')
        for key in ('cl_roll', 'cn_yaw'):
            if not isinstance(p[key], list) or len(p[key]) != len(alpha):
                raise ValueError(f'{key} coefficients must match alpha nodes')
            for value in p[key]:
                _number(value, key)
                if not -20 <= value <= 20:
                    raise ValueError(f'{key} coefficient exceeds software bounds')


def evaluate_provider(p, density, relative):
    """Caller supplies a detached validated provider and finite point velocity.

    Lift is perpendicular to point velocity and body +Y. At positive forward
    flow, positive CL acts upward (-Z). Drag opposes the full point velocity.
    """
    speed = math.hypot(*relative)
    if not p['minimum_speed_m_s'] <= speed <= p['maximum_speed_m_s']:
        raise ValueError(f"Polar {p['id']}: outside_declared_speed at {speed:g} m/s")
    u, v, w = relative
    alpha = math.degrees(math.atan2(w, u))
    beta = math.degrees(math.atan2(v, math.hypot(u, w)))
    if abs(beta) > p['maximum_abs_sideslip_deg']:
        raise ValueError(f"Polar {p['id']}: outside_declared_sideslip at {beta:g} deg")
    nodes = p['alpha_deg']
    if not nodes[0] <= alpha <= nodes[-1]:
        raise ValueError(f"Polar {p['id']}: outside_declared_alpha at {alpha:g} deg")
    upper = bisect_left(nodes, alpha)
    lower = upper if nodes[upper] == alpha else upper - 1
    fraction = 0. if lower == upper else (alpha - nodes[lower])/(nodes[upper] - nodes[lower])
    cl, cd = ((1-fraction)*p[key][lower] + fraction*p[key][upper] for key in ('cl', 'cd'))
    pressure = .5*density*speed*speed
    lift_direction = np.array([w, 0., -u])/math.hypot(u, w)
    lift = pressure*p['reference_area_m2']*cl*lift_direction
    drag = -pressure*p['reference_area_m2']*cd*np.asarray(relative)/speed
    return lift + drag, {'alpha_deg': alpha, 'sideslip_deg': beta,
        'dynamic_pressure_pa': pressure, 'cl': cl, 'cd': cd,
        'interpolation': {'alpha_indices': [lower, upper], 'fraction': fraction},
        'lift_force_body_n': lift.tolist(), 'drag_force_body_n': drag.tolist()}


def evaluate_moment_provider(p, density, relative):
    """Intrinsic body +Y moment about the declared application point; +Cm pitches up."""
    force, details = evaluate_provider(p, density, relative)
    bracket = details['interpolation']
    lower, upper = bracket['alpha_indices']; fraction = bracket['fraction']
    cm = (1-fraction)*p['cm'][lower] + fraction*p['cm'][upper]
    pitch = details['dynamic_pressure_pa']*p['reference_area_m2']*p['reference_chord_m']*cm
    if not math.isfinite(pitch):
        raise ValueError('Polar pitching moment overflow')
    details.update(cm=cm, reference_chord_m=p['reference_chord_m'],
        intrinsic_pitch_moment_body_nm=[0., pitch, 0.])
    return force, np.array([0., pitch, 0.]), details


def evaluate_three_axis_provider(p, density, relative):
    """Body FRD +X/+Y/+Z intrinsic couple; alpha-only, no rate/beta derivatives."""
    force, pitch, details = evaluate_moment_provider(p, density, relative)
    lower, upper = details['interpolation']['alpha_indices']
    fraction = details['interpolation']['fraction']
    coefficients = {key: (1-fraction)*p[key][lower] + fraction*p[key][upper]
                    for key in ('cl_roll', 'cn_yaw')}
    scale = details['dynamic_pressure_pa']*p['reference_area_m2']*p['reference_span_m']
    moment = np.array([scale*coefficients['cl_roll'], pitch[1], scale*coefficients['cn_yaw']])
    if not np.all(np.isfinite(moment)):
        raise ValueError('Polar three-axis moment overflow')
    details.update(**coefficients, reference_span_m=p['reference_span_m'],
                   intrinsic_moment_body_nm=moment.tolist())
    return force, moment, details
