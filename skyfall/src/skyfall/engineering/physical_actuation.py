"""Declared surface/TVC angle channels with exact rate-limited first-order response.

All geometry, coefficient tables and control allocation are supplied inputs.
This module does not establish measured hardware authority or aircraft validity.
"""
from copy import deepcopy
import math
import numpy as np
from .attitude_response import _number, _vector
from .force_actuation import LEGACY_KEYS

MODEL = 'declared_surface_tvc_angle_channels'
SURFACE = 'incremental_body_coefficient_surface'
TVC = 'constant_thrust_single_axis_gimbal'
COEFFICIENTS = ('cx', 'cy', 'cz', 'cl', 'cm', 'cn')


def draft_physical_trajectory_definition():
    from .aircraft_forces import draft_three_axis_moment_trajectory_definition
    d = draft_three_axis_moment_trajectory_definition()
    d.update(schema_version=10, description='SYNTHETIC surface and single-axis TVC examples; replace tables, thrust, geometry, allocation and dynamics with reviewed data')
    d['force_providers'] = []; d['segments'][0]['duration_s'] = .2
    for key in LEGACY_KEYS: d['attitude_control'].pop(key)
    d['attitude_control']['actuation'] = MODEL
    channel = dict(id='elevator', source='SYNTHETIC input; engineering validity not assessed',
        arm_from_cg_body_m=[-1., 0., 0.], minimum_position_rad=-.3, maximum_position_rad=.3,
        initial_position_rad=0., trim_position_rad=0., position_per_torque_rad_per_nm=[0., -.02, 0.],
        time_constant_s=.05, rate_limit_rad_s=2., command_deadband_rad=0., mode='normal',
        law=dict(model=SURFACE, coefficient_basis='increment_relative_to_zero_deflection_aircraft_model',
            reference_area_m2=.1, reference_span_m=.5, reference_chord_m=.2,
            minimum_speed_m_s=1., maximum_speed_m_s=100., maximum_abs_sideslip_deg=10.,
            alpha_deg=[-30., 0., 30.], deflection_rad=[-.3, 0., .3],
            **{k: [[-.3, 0., .3] if k == 'cz' else [0., 0., 0.] for _ in range(3)] for k in COEFFICIENTS}))
    gimbal = deepcopy(channel)
    gimbal.update(id='pitch-tvc', arm_from_cg_body_m=[-1., 0., 0.], position_per_torque_rad_per_nm=[0., -.02, 0.],
        law=dict(model=TVC, thrust_n=4., zero_direction_body_frd=[1., 0., 0.], hinge_axis_body_frd=[0., 1., 0.]))
    d['physical_actuation'] = dict(model=MODEL, position_tolerance_rad=1e-6, channels=[channel, gimbal])
    return d


def legacy_proxy(d):
    from .attitude_control import draft_control_definition
    proxy = deepcopy(d); proxy.pop('physical_actuation'); proxy['schema_version'] = 8
    defaults = draft_control_definition()
    proxy['attitude_control'].update({k: defaults[k] for k in LEGACY_KEYS})
    proxy['attitude_control']['actuation'] = 'independent_cg_torque'
    return proxy


def _unit(value, name):
    _vector(value, 3, name)
    if not math.isclose(math.hypot(*value), 1., rel_tol=0, abs_tol=1e-10): raise ValueError(name+' must be a unit vector')


def validate_physical_definition(d):
    from .aircraft_forces import validate_aircraft_trajectory_definition
    if (not isinstance(d, dict) or type(d.get('schema_version')) is not int or d['schema_version'] != 10 or
        set(d) != set(draft_physical_trajectory_definition())): raise ValueError('Physical actuation requires the complete schema-10 definition')
    expected = set(draft_physical_trajectory_definition()['attitude_control'])
    if not isinstance(d['attitude_control'], dict) or set(d['attitude_control']) != expected or d['attitude_control']['actuation'] != MODEL:
        raise ValueError('Declare physical angle actuation without legacy ideal-torque fields')
    a = d['physical_actuation']
    if not isinstance(a, dict) or set(a) != {'model', 'position_tolerance_rad', 'channels'} or a['model'] != MODEL:
        raise ValueError('Declare the physical-actuation model, tolerance and channels')
    _number(a['position_tolerance_rad'], 'position tolerance')
    if not 1e-12 <= a['position_tolerance_rad'] <= .01: raise ValueError('Angle tolerance must be 1e-12 through .01 rad')
    channels = a['channels']
    if not isinstance(channels, list) or not 1 <= len(channels) <= 8: raise ValueError('Declare 1–8 angle channels')
    example = draft_physical_trajectory_definition()['physical_actuation']['channels']; names = set()
    for c in channels:
        if not isinstance(c, dict) or set(c) != set(example[0]): raise ValueError('Incomplete physical channel')
        label = c['id']
        if (not isinstance(label, str) or not label.strip() or label != label.strip() or len(label) > 80 or
            any(ord(x)<32 or ord(x)==127 for x in label) or label in names): raise ValueError('Channel IDs must be unique bounded labels')
        names.add(label)
        if not isinstance(c['source'], str) or not c['source'].strip() or len(c['source']) > 2000: raise ValueError('Declare channel data provenance')
        _vector(c['arm_from_cg_body_m'], 3, 'CG arm'); _vector(c['position_per_torque_rad_per_nm'], 3, 'angle allocation')
        if math.hypot(*c['arm_from_cg_body_m']) > 1e4 or max(map(abs, c['position_per_torque_rad_per_nm'])) > 1e4:
            raise ValueError('Channel arm/allocation exceeds software bounds')
        for k in ('minimum_position_rad', 'maximum_position_rad', 'initial_position_rad', 'trim_position_rad', 'time_constant_s', 'rate_limit_rad_s', 'command_deadband_rad'): _number(c[k], k)
        low, high = c['minimum_position_rad'], c['maximum_position_rad']
        if not -math.pi/3 <= low <= 0 <= high <= math.pi/3 or high-low < 1e-9: raise ValueError('Position bounds must contain zero within +/-pi/3')
        if any(not low <= c[k] <= high for k in ('initial_position_rad', 'trim_position_rad')): raise ValueError('Initial/trim position exceeds bounds')
        if not 1e-5 <= c['time_constant_s'] <= 60 or not 0 < c['rate_limit_rad_s'] <= 1000 or not 0 <= c['command_deadband_rad'] <= high-low:
            raise ValueError('Invalid lag, rate limit or command deadband')
        if c['mode'] not in ('normal', 'jammed'): raise ValueError('Channel mode must be normal or jammed')
        law = c['law']
        if not isinstance(law, dict): raise ValueError('Declare surface or single-axis TVC law')
        if law.get('model') == TVC:
            if set(law) != set(example[1]['law']): raise ValueError('Incomplete TVC law')
            _number(law['thrust_n'], 'declared thrust')
            if not 0 <= law['thrust_n'] <= 1e6: raise ValueError('Thrust must be 0–1000000 N')
            _unit(law['zero_direction_body_frd'], 'zero thrust direction'); _unit(law['hinge_axis_body_frd'], 'hinge axis')
            if abs(np.dot(law['zero_direction_body_frd'], law['hinge_axis_body_frd'])) > 1e-10: raise ValueError('Single-axis gimbal hinge must be perpendicular to zero thrust')
        elif law.get('model') == SURFACE:
            if set(law) != set(example[0]['law']) or law['coefficient_basis'] != example[0]['law']['coefficient_basis']: raise ValueError('Declare incremental body-axis coefficient surface')
            for k in ('reference_area_m2', 'reference_span_m', 'reference_chord_m', 'minimum_speed_m_s', 'maximum_speed_m_s', 'maximum_abs_sideslip_deg'): _number(law[k], k)
            if any(not 0 < law[k] <= 1000 for k in ('reference_area_m2', 'reference_span_m', 'reference_chord_m')): raise ValueError('Invalid surface reference dimensions')
            if not 0 < law['minimum_speed_m_s'] < law['maximum_speed_m_s'] <= 10000 or not 0 <= law['maximum_abs_sideslip_deg'] <= 30: raise ValueError('Invalid surface flow coverage')
            for key, bound in [('alpha_deg', 85), ('deflection_rad', math.pi/3)]:
                nodes = law[key]
                if not isinstance(nodes, list) or not 2 <= len(nodes) <= 16: raise ValueError('Surface axes need 2–16 nodes')
                for x in nodes:
                    _number(x, key)
                    if abs(x) > bound: raise ValueError('Surface axis exceeds bounds')
                if any(x >= y for x,y in zip(nodes,nodes[1:])): raise ValueError('Surface axes must increase strictly')
            if law['deflection_rad'][0] > low or law['deflection_rad'][-1] < high or 0. not in law['deflection_rad']:
                raise ValueError('Deflection table must cover channel bounds and include zero')
            zero = law['deflection_rad'].index(0.)
            for key in COEFFICIENTS:
                grid = law[key]
                if not isinstance(grid, list) or len(grid) != len(law['alpha_deg']): raise ValueError('Coefficient grid must match alpha/deflection axes')
                for row in grid:
                    if not isinstance(row, list) or len(row) != len(law['deflection_rad']): raise ValueError('Coefficient grid must match alpha/deflection axes')
                    for value in row:
                        _number(value, key)
                        if abs(value) > 20: raise ValueError('Surface coefficient exceeds +/-20')
                    if row[zero] != 0: raise ValueError('Incremental surface coefficients must be zero at zero deflection')
        else: raise ValueError('Unsupported physical actuator law')
    validate_aircraft_trajectory_definition(legacy_proxy(d))
    state = np.array(d['initial_orientation_wxyz']+d['initial_body_rate_rad_s']+d['initial_cg_position_ned_m']+d['initial_velocity_ned_m_s'])
    channels = AngleChannels(d); channels.wrench(channels.initial, state)
    return deepcopy(d)


def lag_position(initial, target, rate, tau, elapsed):
    """Exact solution of dx/dt=clip((target-x)/tau, -rate, rate)."""
    delta = target-initial; error = np.abs(delta)
    transition = np.maximum(0., error/rate-tau)
    linear = np.minimum(elapsed, transition)
    remaining = error-rate*linear
    exponential = -np.expm1(-np.maximum(0., elapsed-transition)/tau)
    return np.clip(initial+np.sign(delta)*(rate*linear+remaining*exponential), np.minimum(initial,target), np.maximum(initial,target))


def _bracket(nodes, value):
    if not nodes[0] <= value <= nodes[-1]: raise ValueError('Surface outside_declared_table_coverage')
    i = max(0, min(len(nodes)-2, int(np.searchsorted(nodes, value, side='right'))-1))
    return i, float((value-nodes[i])/(nodes[i+1]-nodes[i]))


class AngleChannels:
    def __init__(self, d):
        self.channels = deepcopy(d['physical_actuation']['channels']); self.ids = [c['id'] for c in self.channels]
        self.air = deepcopy(d['force_environment'])
        def array(key): return np.array([c[key] for c in self.channels], dtype=float)
        self.initial = array('initial_position_rad'); self.low = array('minimum_position_rad'); self.high = array('maximum_position_rad')
        self.trim = array('trim_position_rad'); self.allocation = array('position_per_torque_rad_per_nm')
        self.rate = array('rate_limit_rad_s'); self.tau = array('time_constant_s'); self.deadband = array('command_deadband_rad')
        self.jammed = np.array([c['mode']=='jammed' for c in self.channels])

    def command(self, torque, actual):
        raw = self.trim+self.allocation@torque
        if not np.all(np.isfinite(raw)): raise ValueError('Angle allocation overflow')
        bounded = np.clip(raw, self.low, self.high)
        target = np.where(self.jammed | (abs(bounded-actual) <= self.deadband), actual, bounded)
        return raw, target

    def actual(self, initial, target, elapsed): return lag_position(initial, target, self.rate, self.tau, elapsed)

    def wrench(self, positions, state, *, evidence=False):
        from .six_dof import rotation_matrix
        cg_air = rotation_matrix(state[:4]).T@(state[10:13]-self.air['wind_velocity_ned_m_s'])
        force = np.zeros(3); moment = np.zeros(3); rows = []
        for c, angle in zip(self.channels, positions):
            law = c['law']; arm = np.array(c['arm_from_cg_body_m']); relative = cg_air+np.cross(state[4:7], arm)
            details = {}
            if law['model'] == TVC:
                direction = np.array(law['zero_direction_body_frd']); axis = np.array(law['hinge_axis_body_frd'])
                applied = law['thrust_n']*(direction*math.cos(angle)+np.cross(axis,direction)*math.sin(angle)+axis*np.dot(axis,direction)*(1-math.cos(angle)))
                intrinsic = np.zeros(3)
            else:
                u,v,w = relative; speed = math.hypot(u,v,w)
                alpha = math.degrees(math.atan2(w,u)); beta = math.degrees(math.atan2(v,math.hypot(u,w)))
                if not law['minimum_speed_m_s'] <= speed <= law['maximum_speed_m_s'] or abs(beta) > law['maximum_abs_sideslip_deg']:
                    raise ValueError('Surface '+c['id']+': outside_declared_speed_or_sideslip')
                i,a = _bracket(law['alpha_deg'],alpha); j,b = _bracket(law['deflection_rad'],angle)
                coeff = {k: (1-a)*((1-b)*law[k][i][j]+b*law[k][i][j+1])+a*((1-b)*law[k][i+1][j]+b*law[k][i+1][j+1]) for k in COEFFICIENTS}
                pressure = .5*self.air['density_kg_m3']*speed**2; scale = pressure*law['reference_area_m2']
                applied = scale*np.array([coeff[k] for k in ('cx','cy','cz')])
                intrinsic = scale*np.array([coeff['cl']*law['reference_span_m'], coeff['cm']*law['reference_chord_m'], coeff['cn']*law['reference_span_m']])
                details = dict(alpha_deg=alpha, sideslip_deg=beta, dynamic_pressure_pa=pressure, coefficients=coeff)
            torque = np.cross(arm,applied)+intrinsic; force += applied; moment += torque
            if evidence: rows.append(dict(id=c['id'], model=law['model'], position_rad=float(angle), force_body_n=applied.tolist(),
                moment_about_cg_body_nm=torque.tolist(), intrinsic_moment_body_nm=intrinsic.tolist(), **details))
        if not np.all(np.isfinite(np.r_[force,moment])): raise ValueError('Physical actuator wrench overflow')
        return force, moment, rows

    def authority(self, state, positions):
        # Geometric local derivative; this is not a reachable torque envelope.
        columns = []
        for i in range(len(self.ids)):
            lo = positions.copy(); hi = positions.copy()
            lo[i] = max(self.low[i], positions[i]-1e-6); hi[i] = min(self.high[i], positions[i]+1e-6)
            columns.append(np.zeros(3) if self.jammed[i] else (self.wrench(hi,state)[1]-self.wrench(lo,state)[1])/(hi[i]-lo[i]))
        jac = np.array(columns).T; singular = np.linalg.svd(jac, compute_uv=False)
        threshold = float(max(1e-12, (singular[0] if len(singular) else 0)*1e-10))
        return dict(moment_jacobian_nm_per_rad=jac.tolist(), singular_values_nm_per_rad=singular.tolist(),
                    local_rank=int(np.sum(singular>threshold)), rank_threshold_nm_per_rad=threshold,
                    scope='local supplied-model derivative; not reachable authority or stability')

    def advance(self,state,start,end,initial,target,force,moment,tensor,inverse,mass,gravity,dynamic):
        from .six_dof import _step
        from .attitude_control import EVENT_EPS_S
        transitions = np.maximum(0., abs(target-initial)/self.rate-self.tau)
        points = sorted(set([start,end,*[float(t) for t in transitions if start<t<end]])); kept=[start]
        for t in points[1:-1]:
            if t-kept[-1]>EVENT_EPS_S and end-t>EVENT_EPS_S: kept.append(t)
        kept.append(end)
        def applied(t,y):
            f,m,_ = self.wrench(self.actual(initial,target,t),y)
            if dynamic is not None:
                df,dm,_ = dynamic(y); f+=df; m+=dm
            return f,m,[]
        peak=0.
        for a,b in zip(kept,kept[1:]):
            state,rotation=_step(state,b-a,force,moment,tensor,inverse,mass,gravity,True,start_s=a,extra_wrench_at_s=applied)
            peak=max(peak,rotation/(b-a))
        return state,peak,len(kept)-1
