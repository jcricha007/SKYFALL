"""Declared linear force allocation and continuous channel slew for schema 9.

Each scalar channel acts along a fixed body direction at an explicit CG arm.
Allocation is supplied, not inferred from geometry or a backend's capabilities.
"""
from copy import deepcopy
import math

import numpy as np

from .attitude_response import _number, _vector

MODEL = 'declared_linear_body_force_channels'
LEGACY_KEYS = ('torque_slew_limit_nm_s', 'initial_actuator_torque_nm', 'torque_tolerance_nm')


def draft_force_actuated_trajectory_definition():
    from .aircraft_forces import draft_three_axis_moment_trajectory_definition
    d = draft_three_axis_moment_trajectory_definition()
    d.update(schema_version=9, description='SYNTHETIC signed force pair with pitch authority only; review supplied allocation, fixed body directions, CG arms, limits and slew')
    d['force_providers'] = []
    d['segments'][0]['duration_s'] = .4
    for key in LEGACY_KEYS:
        d['attitude_control'].pop(key)
    d['attitude_control']['actuation'] = MODEL
    d['force_actuation'] = {'model': MODEL, 'source': 'SYNTHETIC example; replace with reviewed force-channel data',
        'force_tolerance_n': 1e-6, 'channels': [
            {'id': name, 'direction_body_frd': [0., 0., -1.],
             'arm_from_cg_body_m': [arm, 0., 0.],
             'force_per_torque_n_per_nm': [0., arm/2, 0.],
             'minimum_force_n': -5., 'maximum_force_n': 5.,
             'slew_limit_n_s': 10., 'initial_force_n': 0.}
            for name, arm in [('front', 1.), ('rear', -1.)]]}
    return d


def legacy_proxy(d):
    """Reuse legacy input validation/force providers without applying ideal torque."""
    from .attitude_control import draft_control_definition
    proxy = deepcopy(d)
    proxy.pop('force_actuation')
    proxy['schema_version'] = 8
    defaults = draft_control_definition()
    for key in LEGACY_KEYS:
        proxy['attitude_control'][key] = defaults[key]
    proxy['attitude_control']['actuation'] = 'independent_cg_torque'
    return proxy


def validate_force_actuated_definition(d):
    from .aircraft_forces import validate_aircraft_trajectory_definition
    from .controlled_trajectory import CONTROL_KEYS
    if (not isinstance(d, dict) or type(d.get('schema_version')) is not int or d['schema_version'] != 9 or
            set(d) != set(draft_force_actuated_trajectory_definition())):
        raise ValueError('Force actuation requires the complete schema-9 trajectory definition')
    c = d['attitude_control']
    expected = (set(CONTROL_KEYS) - set(LEGACY_KEYS)) | {'target_frame', 'feedback', 'actuation'}
    if not isinstance(c, dict) or set(c) != expected or c['actuation'] != MODEL:
        raise ValueError('Declare force-channel actuation without legacy ideal-torque slew fields')
    a = d['force_actuation']
    if (not isinstance(a, dict) or set(a) != {'model', 'source', 'force_tolerance_n', 'channels'} or
            a['model'] != MODEL or not isinstance(a['source'], str) or not a['source'].strip() or len(a['source']) > 2000):
        raise ValueError('Declare the complete force allocation contract and source')
    _number(a['force_tolerance_n'], 'channel force tolerance')
    if not 1e-12 <= a['force_tolerance_n'] <= 1:
        raise ValueError('Channel force tolerance must be 1e-12 through 1 N')
    channels = a['channels']
    if not isinstance(channels, list) or not 1 <= len(channels) <= 8:
        raise ValueError('Declare 1–8 force channels')
    fields = set(draft_force_actuated_trajectory_definition()['force_actuation']['channels'][0])
    ids = set()
    for channel in channels:
        if not isinstance(channel, dict) or set(channel) != fields:
            raise ValueError('Force channels require explicit direction, CG arm, allocation, bounds, slew and initial force')
        label = channel['id']
        if (not isinstance(label, str) or not 1 <= len(label) <= 80 or label != label.strip() or
                any(ord(x) < 32 or ord(x) == 127 for x in label) or label in ids):
            raise ValueError('Force channel ids must be unique nonempty labels')
        ids.add(label)
        for key in ('direction_body_frd', 'arm_from_cg_body_m', 'force_per_torque_n_per_nm'):
            _vector(channel[key], 3, key)
        if not math.isclose(math.hypot(*channel['direction_body_frd']), 1., rel_tol=0, abs_tol=1e-10):
            raise ValueError('Force channel direction must be a unit body FRD vector')
        if math.hypot(*channel['arm_from_cg_body_m']) > 1e4:
            raise ValueError('Force channel CG arm exceeds 10000 m')
        if any(abs(x) > 1e4 for x in channel['force_per_torque_n_per_nm']):
            raise ValueError('Force allocation coefficients exceed 10000 N/(N*m)')
        for key in ('minimum_force_n', 'maximum_force_n', 'slew_limit_n_s', 'initial_force_n'):
            _number(channel[key], key)
        low, high = channel['minimum_force_n'], channel['maximum_force_n']
        if not -1e6 <= low <= 0 <= high <= 1e6 or low == high:
            raise ValueError('Force bounds must contain zero, differ, and lie within +/-1000000 N')
        if not low <= channel['initial_force_n'] <= high:
            raise ValueError('Initial force exceeds channel bounds')
        if not 0 < channel['slew_limit_n_s'] <= 1e9:
            raise ValueError('Force slew must be positive and at most 1e9 N/s')
    validate_aircraft_trajectory_definition(legacy_proxy(d))
    return deepcopy(d)


class ForceChannels:
    """Frozen validated channel arithmetic; commands are held between controller ticks."""
    def __init__(self, definition):
        channels = deepcopy(definition['force_actuation']['channels'])
        self.ids = [c['id'] for c in channels]
        self.initial = np.array([c['initial_force_n'] for c in channels])
        self.slew = np.array([c['slew_limit_n_s'] for c in channels])
        self.low = np.array([c['minimum_force_n'] for c in channels])
        self.high = np.array([c['maximum_force_n'] for c in channels])
        self.allocation = np.array([c['force_per_torque_n_per_nm'] for c in channels])
        self.force_matrix = np.array([c['direction_body_frd'] for c in channels]).T
        self.moment_matrix = np.array([np.cross(c['arm_from_cg_body_m'], c['direction_body_frd']) for c in channels]).T

    def command(self, torque):
        with np.errstate(over='raise', invalid='raise'):
            raw = self.allocation @ torque
        if not np.all(np.isfinite(raw)):
            raise ValueError('Force allocation command is nonfinite')
        return raw, np.clip(raw, self.low, self.high)

    def wrench(self, force):
        return self.force_matrix @ force, self.moment_matrix @ force

    def actual(self, initial, target, elapsed):
        return initial + np.clip(target-initial, -self.slew*elapsed, self.slew*elapsed)

    def advance(self, state, start, end, initial, target, force, moment, tensor, inverse, mass, gravity, dynamic):
        from .six_dof import _step
        from .attitude_control import EVENT_EPS_S
        points = sorted(set([start, end, *[float(t) for t in abs(target-initial)/self.slew if start < t < end]]))
        kept = [start]
        for t in points[1:-1]:
            if t-kept[-1] > EVENT_EPS_S and end-t > EVENT_EPS_S:
                kept.append(t)
        kept.append(end)
        def force_at(t): return force + self.wrench(self.actual(initial, target, t))[0]
        def moment_at(t): return moment + self.wrench(self.actual(initial, target, t))[1]
        peak = 0.
        for a, b in zip(kept, kept[1:]):
            state, rotation = _step(state, b-a, force, moment, tensor, inverse, mass, gravity, True,
                force_at_s=force_at, moment_at_s=moment_at, start_s=a, extra_wrench=dynamic)
            peak = max(peak, rotation/(b-a))
        return state, peak, len(kept)-1
