"""Sampled attitude PD acting on the captured translational/rotational plant.

Legacy schemas use ideal CG torque; schema 9 applies declared force channels.
Controller ticks are global across load changes; authority is never inferred.
"""
from copy import deepcopy
import json
import math

import numpy as np

from .analysis_contracts import AnalysisRequest, quantity
from .attitude_control import (draft_control_definition, validate_control_definition,
    control_command, actuator_torque, _subdivisions, EVENT_EPS_S)
from .attitude_response import _distance, STEP_ROTATION_LIMIT_RAD
from .prescribed_loads import draft_point_load_definition, validate_point_load_definition, assemble_point_loads

CONTROL_KEYS = ('controller', 'target_orientation_wxyz', 'controller_period_s',
    'attitude_gain_nm', 'rate_gain_nm_s_per_rad', 'torque_limit_nm', 'torque_slew_limit_nm_s',
    'initial_actuator_torque_nm', 'torque_tolerance_nm',
    'terminal_attitude_tolerance_rad', 'terminal_rate_tolerance_rad_s')
MAX_INTERNAL_STEPS = 6000


def draft_controlled_trajectory_definition():
    d = draft_point_load_definition(); control = draft_control_definition()
    d.update(schema_version=3,
        description='Review exact-state attitude PD with ideal CG torque/slew limits and prescribed loads; ballistic translation, no position/altitude control')
    d['segments'][0]['duration_s'] = control['duration_s']
    d['attitude_control'] = {key: deepcopy(control[key]) for key in CONTROL_KEYS}
    d['attitude_control'].update(target_frame='local_ned', feedback='exact_state', actuation='independent_cg_torque')
    return d


def point_load_definition(d):
    proxy = deepcopy(d); proxy.pop('attitude_control', None); proxy.pop('force_environment', None); proxy.pop('force_providers', None); proxy['schema_version'] = 2
    proxy.pop('force_actuation', None); proxy.pop('physical_actuation', None)
    return proxy


def _control_definition(d):
    c = d['attitude_control']; control = draft_control_definition()
    control.update({key: deepcopy(c[key]) for key in CONTROL_KEYS})
    # Validation reuses the existing inertial-reference PD contract. The actual
    # experiment reference is explicitly local NED, declared by the outer schema.
    control.update(duration_s=math.fsum(s['duration_s'] for s in d['segments']), step_s=d['step_s'],
        initial_orientation_wxyz=deepcopy(d['initial_orientation_wxyz']),
        initial_body_rate_rad_s=deepcopy(d['initial_body_rate_rad_s']),
        rate_tolerance_rad_s=d['rate_tolerance_rad_s'], attitude_tolerance_rad=d['attitude_tolerance_rad'])
    return validate_control_definition(control)


def _events(d, control):
    duration = control['duration_s']; period = control['controller_period_s']
    entries = [(0., False, 0), (duration, False, None)]
    entries += [(i*period, True, None) for i in range(_subdivisions(duration, period))]
    for i in range(1, len(d['segments'])):
        entries.append((math.fsum(s['duration_s'] for s in d['segments'][:i]), False, i))
    groups = []
    for entry in sorted(entries, key=lambda x: x[0]):
        if not groups or entry[0]-groups[-1][0][0] > EVENT_EPS_S: groups.append([entry])
        else: groups[-1].append(entry)
    result = []
    for group in groups:
        tick = any(e[1] for e in group)
        stamp = next((e[0] for e in group if e[1]), group[0][0])
        if any(e[0] == duration for e in group): stamp = duration
        result.append((stamp, tick, next((e[2] for e in group if e[2] is not None), None)))
    return result


def validate_controlled_trajectory_definition(d):
    if (not isinstance(d, dict) or set(d) != set(draft_controlled_trajectory_definition()) or
        type(d['schema_version']) is not int or d['schema_version'] != 3):
        raise ValueError('Controlled 6-DOF requires the explicit schema-3 point-load/controller definition')
    c = d['attitude_control']; expected = set(CONTROL_KEYS) | {'target_frame', 'feedback', 'actuation'}
    if (not isinstance(c, dict) or set(c) != expected or c['target_frame'] != 'local_ned' or
        c['feedback'] != 'exact_state' or c['actuation'] != 'independent_cg_torque'):
        raise ValueError('Declare local NED target, exact state feedback and ideal independent CG torque actuation')
    validate_point_load_definition(point_load_definition(d)); control = _control_definition(d)
    events = _events(d, control)
    count = sum(_subdivisions(b[0]-a[0], d['step_s']) for a, b in zip(events, events[1:]))
    if count > 1500: raise ValueError('Controlled 6-DOF exceeds 1500 event-aligned integration steps')
    return deepcopy(d)


def _advance(state, start, end, actual, demand, slew, force, moment, tensor, inverse, mass, gravity, dynamic=None):
    from .six_dof import _step
    points = sorted(set([start, end, *[float(t) for t in abs(demand-actual)/slew if start < t < end]]))
    kept = [start]
    for time in points[1:-1]:
        if time-kept[-1] > EVENT_EPS_S and end-time > EVENT_EPS_S: kept.append(time)
    kept.append(end)  # Every positive plant/refinement interval is integrated.
    def torque(time): return moment + actuator_torque(actual, demand, slew, time)
    peak = 0.; count = 0
    for a, b in zip(kept, kept[1:]):
        state, rotation = _step(state, b-a, force, moment, tensor, inverse, mass, gravity, True,
                               moment_at_s=torque, start_s=a, extra_wrench=dynamic)
        peak = max(peak, rotation/(b-a)); count += 1
    return state, peak, count


def assess_controlled_trajectory(request, doc, d, source, tensor, *, context=None):
    from .six_dof import _sample
    channels = None
    runtime_definition = d
    if d['schema_version'] == 9:
        from .force_actuation import ForceChannels, legacy_proxy
        channels = ForceChannels(d)
        runtime_definition = legacy_proxy(d)
    dynamic=None
    if d['schema_version']==4:
        from .dynamic_forces import force_evaluator
        dynamic=force_evaluator(d)
    if d['schema_version'] in (5,6,7,8,9):
        from .aircraft_forces import force_evaluator
        dynamic=force_evaluator(runtime_definition)
    power_key='air_relative_provider_power_w' if d['schema_version']>=5 else 'air_relative_drag_power_w'
    control = _control_definition(runtime_definition); inverse = np.linalg.inv(tensor)
    props = source['report']['mass_properties']; mass = props['total_mass_kg']
    segments, assembly = assemble_point_loads(point_load_definition(d), props['center_of_mass_m'])
    coarse = np.array(d['initial_orientation_wxyz']+d['initial_body_rate_rad_s']+
        d['initial_cg_position_ned_m']+d['initial_velocity_ned_m_s'], dtype=float)
    coarse[:4] /= np.linalg.norm(coarse[:4]); fine = coarse.copy()
    ac = np.array(control['initial_actuator_torque_nm'], dtype=float) if channels is None else channels.initial.copy(); af = ac.copy()
    slew = np.asarray(control['torque_slew_limit_nm_s']); gravity = np.array([0., 0., d['gravity_m_s2']])
    events = _events(d, control); samples = []; updates = []; segment_index = 0; tick = -1; tick_start = 0.
    raw_c = cmd_c = cmd_f = target_c = target_f = raw_force_c = None
    rate_error = angle_error = position_error = velocity_error = torque_error = step_rotation = 0.
    count = coarse_internal = fine_internal = 0
    def advance(state, start, end, actual, target, *args):
        if channels is None:
            return _advance(state, start, end, actual, target, *args)
        # args[0] is the unused legacy torque slew; channel rates own this path.
        return channels.advance(state, start, end, actual, target, *args[1:])

    def actual_at(initial, target, elapsed):
        return (actuator_torque(initial, target, slew, elapsed) if channels is None else
                channels.actual(initial, target, elapsed))

    def sample(state, stamp, actual, force, moment):
        row = _sample(state, stamp, mass, tensor, d['gravity_m_s2'])
        aforce, atorque = (np.zeros(3), actual) if channels is None else channels.wrench(actual)
        row.update(actuator_torque_nm=atorque.tolist(), raw_command_nm=raw_c.tolist(), limited_command_nm=cmd_c.tolist(),
            net_moment_about_cg_body_nm=(moment+atorque).tolist(), prescribed_force_body_n=force.tolist(),
            prescribed_moment_about_cg_body_nm=moment.tolist(), controller_update=tick, load_segment=segment_index,
            attitude_error_rad=_distance(state[:4], np.asarray(control['target_orientation_wxyz'])))
        if channels is not None:
            row.update(actuator_force_body_n=aforce.tolist(),
                force_channel_values_n=actual.tolist(), force_channel_target_n=target_c.tolist(),
                torque_demand_residual_nm=(cmd_c-atorque).tolist())
        if dynamic is not None:
            df,dm,evidence=dynamic(state,evidence=True)
            row.update(provider_force_body_n=df.tolist(),provider_moment_about_cg_body_nm=dm.tolist(),
                force_provider_evaluation=evidence,net_force_body_n=(force+aforce+df).tolist(),
                net_moment_about_cg_body_nm=(moment+atorque+dm).tolist(),
                **{power_key: math.fsum(e['air_relative_power_w'] for e in evidence)})
        return row
    for event, following in zip(events, events[1:]):
        time, update, new_segment = event; end_time = following[0]
        if context is not None: context.checkpoint()
        if new_segment is not None: segment_index = new_segment
        force = np.array(segments[segment_index]['force_n'], dtype=float)
        moment = np.array(segments[segment_index]['moment_nm'], dtype=float)
        if update:
            if tick >= 0:
                ac = actual_at(ac, target_c, time-tick_start)
                af = actual_at(af, target_f, time-tick_start)
            tick += 1; tick_start = time
            raw_c, cmd_c = control_command(coarse[:7], control)
            _, cmd_f = control_command(fine[:7], control)
            target_c, target_f = cmd_c, cmd_f
            if channels is not None:
                raw_force_c, target_c = channels.command(cmd_c)
                _, target_f = channels.command(cmd_f)
            record = {'time_s': float(time), 'raw_command_nm': raw_c.tolist(), 'limited_command_nm': cmd_c.tolist(),
                'start_actuator_torque_nm': (ac if channels is None else channels.wrench(ac)[1]).tolist(),
                'magnitude_limited_axes': (abs(raw_c)>np.asarray(control['torque_limit_nm'])).tolist(),
                'slew_active_axes': (abs(cmd_c-ac)>0).tolist() if channels is None else None}
            if channels is not None:
                record.pop('slew_active_axes')
                record.update(start_channel_force_n=ac.tolist(), raw_channel_force_n=raw_force_c.tolist(),
                    limited_channel_force_n=target_c.tolist(), force_limited_channels=(raw_force_c != target_c).tolist(),
                    slew_active_channels=(abs(target_c-ac)>0).tolist(),
                    target_force_body_n=channels.wrench(target_c)[0].tolist(),
                    target_moment_body_nm=channels.wrench(target_c)[1].tolist(),
                    allocation_residual_nm=(cmd_c-channels.wrench(target_c)[1]).tolist())
            updates.append(record)
        if not samples: samples.append(sample(coarse, time, ac, force, moment))
        n = _subdivisions(end_time-time, d['step_s'])
        for i in range(n):
            if context is not None: context.checkpoint()
            start = time+(end_time-time)*i/n-tick_start
            end = time+(end_time-time)*(i+1)/n-tick_start; h = end-start
            args = (slew, force, moment, tensor, inverse, mass, gravity, dynamic)
            coarse, pc, nc = advance(coarse, start, end, ac, target_c, *args)
            fine, pf1, nf1 = advance(fine, start, start+h/2, af, target_f, *args)
            fine, pf2, nf2 = advance(fine, start+h/2, end, af, target_f, *args)
            coarse_internal += nc; fine_internal += nf1+nf2
            if coarse_internal+fine_internal > MAX_INTERNAL_STEPS:
                raise ValueError('Controlled 6-DOF exceeded its 6000 internal-step budget')
            actual_c = actual_at(ac, target_c, end); actual_f = actual_at(af, target_f, end)
            rate_error = max(rate_error, float(np.linalg.norm(coarse[4:7]-fine[4:7])))
            angle_error = max(angle_error, _distance(coarse[:4], fine[:4]))
            position_error = max(position_error, float(np.linalg.norm(coarse[7:10]-fine[7:10])))
            velocity_error = max(velocity_error, float(np.linalg.norm(coarse[10:13]-fine[10:13])))
            torque_error = max(torque_error, float(np.linalg.norm(actual_c-actual_f)))
            step_rotation = max(step_rotation, h*max(pc, pf1, pf2)); count += 1
            stamp = end_time if i+1 == n else time+(end_time-time)*(i+1)/n
            samples.append(sample(coarse, stamp, actual_c, force, moment))
        if context is not None: context.progress(.1+.75*end_time/control['duration_s'], 'Integrating sampled attitude feedback and prescribed loads')
    resolved = (rate_error <= d['rate_tolerance_rad_s'] and angle_error <= d['attitude_tolerance_rad'] and
        position_error <= d['position_tolerance_m'] and velocity_error <= d['velocity_tolerance_m_s'] and
        torque_error <= (control['torque_tolerance_nm'] if channels is None else d['force_actuation']['force_tolerance_n']) and step_rotation <= STEP_ROTATION_LIMIT_RAD)
    last = samples[-1]; final_error = last['attitude_error_rad']; final_rate = float(np.linalg.norm(coarse[4:7]))
    terminal_met = final_error <= control['terminal_attitude_tolerance_rad'] and final_rate <= control['terminal_rate_tolerance_rad_s']
    quantities = {'duration': quantity(control['duration_s'], 's'), 'final_speed': quantity(float(np.linalg.norm(coarse[10:13])), 'm/s'),
        'final_body_rate': quantity(last['body_rate_rad_s'], 'rad/s', 'body_frd'),
        'final_attitude_error': quantity(final_error, 'rad'), 'final_actuator_torque': quantity(last['actuator_torque_nm'], 'N*m', 'body_frd')}
    for i, axis in enumerate(('north', 'east', 'down')):
        quantities['final_cg_'+axis] = quantity(last['cg_position_ned_m'][i], 'm')
        quantities['final_velocity_'+axis] = quantity(last['velocity_ned_m_s'][i], 'm/s')
    warnings = ['Sampled attitude-only PD with exact state feedback and ideal independent net CG torque/slew limits; not measured TVC/engine authority or actuator allocation.',
        'Translation uses prescribed body point loads, fixed captured mass/inertia and constant local NED gravity. No position, velocity or altitude controller; no aero/propulsion prediction, sensors, delays, lag or flight-controller output.',
        'Terminal tracking is an end-sample criterion, not a stability, robustness or flight-qualification certificate. Source screening and numerical resolution are separate.']
    if not resolved: warnings.append('Numerical resolution unresolved; terminal tracking is not assessed. Reduce step_s and review the inputs.')
    report = {'format': 'prism-six-dof', 'format_version': 1, 'model_version': d['schema_version'], 'input_fingerprint': request.input_fingerprint,
        'project_id': doc['project_id'], 'configuration': doc['aircraft']['configuration'], 'definition': d,
        'frames': {'translation': 'local_ned', 'position': 'aggregate_cg_from_declared_local_origin', 'orientation': 'active_body_to_local_ned_wxyz', 'body': 'body_frd'},
        'source_mass': {'request_id': source['request']['request_id'], 'input_fingerprint': AnalysisRequest.from_document(source['request']).input_fingerprint,
            'pins': deepcopy(doc['settings']['source_mass']['pins']), 'mass_properties': deepcopy(props), 'screening_status': source['report']['screening_status']},
        'screening_status': 'met' if resolved and terminal_met else 'attention', 'load_assembly': assembly,
        'tracking': {'status': ('met' if terminal_met else 'not_met') if resolved else 'not_assessed', 'criteria': 'terminal_sample_only',
            'final_attitude_error_rad': final_error, 'final_rate_norm_rad_s': final_rate},
        'numerics': {'status': 'resolved' if resolved else 'unresolved',
            'method': 'RK4; continuous analytic torque slew; global controller/load event grid; independent aligned half-step plant refinement',
            'coarse_steps': count, 'refined_steps': 2*count, 'coarse_internal_steps': coarse_internal, 'refined_internal_steps': fine_internal,
            'controller_updates': len(updates), 'max_rate_difference_rad_s': rate_error, 'max_attitude_difference_rad': angle_error,
            'max_position_difference_m': position_error, 'max_velocity_difference_m_s': velocity_error,
            'max_actuator_difference_nm': torque_error, 'max_step_rotation_rad': step_rotation,
            'step_rotation_limit_rad': STEP_ROTATION_LIMIT_RAD, 'event_merge_threshold_s': EVENT_EPS_S},
        'conservation': {'mechanical_energy_applicable': False, 'max_mechanical_energy_drift_j': None,
            'cg_angular_momentum_applicable': False, 'max_ned_cg_angular_momentum_drift_kg_m2_s': None,
            'reason': 'Controller can perform work and apply net CG moment; no driven work balance is claimed'},
        'actuator_activity': {'magnitude_limited_updates': sum(any(u['magnitude_limited_axes']) for u in updates),
            'slew_active_updates': sum(any(u['slew_active_axes' if channels is None else 'slew_active_channels']) for u in updates)},
        'quantities': quantities, 'samples': samples, 'controller_updates': updates, 'warnings': warnings,
        'engineering_validity': 'not_assessed', 'design_feedback': 'not_applied'}
    if dynamic is not None:
        quantities['final_provider_force']=quantity(last['provider_force_body_n'],'N','body_frd')
        quantities['final_provider_cg_moment']=quantity(last['provider_moment_about_cg_body_nm'],'N*m','body_frd')
        warnings[1]='Translation and rotation include declared isotropic point drag in uniform air plus prescribed loads and ideal attitude torque. No lift, aero derivatives, engine prediction, position/altitude control, sensors, delays or hardware output.'
        warnings.append('Cd*A and drag-point placement are reviewed assumptions, not CAD-derived or calibrated aircraft aerodynamics. Wind is air velocity toward local NED; density is constant, not altitude-derived.')
        report['force_model']={'model':'isotropic_quadratic_point_drag','evaluation':'each_rk4_stage_own_state',
            'environment':deepcopy(d['force_environment']),'providers':deepcopy(d['force_providers'])}
        report['numerics']['method']+='; dynamic forces evaluated at every stage from each path state'
    if d['schema_version']>=5:
        report['force_model']['model']='declared_aircraft_force_providers'
        warnings[1]='Declared installed-engine maps and optional point drag; fixed mass/inertia and ideal attitude torque. No fuel depletion, thrust-vector actuator dynamics, position/altitude control or flight qualification.'
        warnings.append('One installed engine per provider at its fixed declared power setting; map uses CG airspeed and origin altitude minus CG Down. Leaving map coverage fails; no extrapolation. Fuel flow is reported only.')
    if d['schema_version'] in (6,7,8):
        warnings[1]='Declared point lift/drag tables, installed-engine maps and optional isotropic drag; fixed mass, ideal attitude torque, no aircraft qualification.'
        warnings.append('Lift/drag tables are body-aligned and bounded in point speed, alpha and sideslip; no stall extrapolation, intrinsic pitching moment, control-surface model or inferred trim. Avoid duplicate drag areas/engines.')
    if d['schema_version']==7:
        warnings[-1]='Point polar coefficients and optional intrinsic pitch moments use body FRD, bounded point speed/alpha/sideslip and declared area/chord; no stall extrapolation, other aerodynamic moments, control-surface model or inferred trim. Avoid duplicate drag areas/engines.'
    if d['schema_version']==8:
        warnings[-1]='Point polar intrinsic roll/pitch/yaw couples use body FRD and declared area/span/chord with bounded point speed/alpha/sideslip. Coefficients depend only on alpha; no beta/rate derivatives, control surfaces, stall extrapolation or inferred trim.'
    if channels is not None:
        report['numerics'].pop('max_actuator_difference_nm')
        report['numerics']['max_channel_force_difference_n'] = torque_error
        report['numerics']['method'] = report['numerics']['method'].replace('analytic torque slew', 'analytic force-channel slew')
        report['actuator_activity']['force_limited_updates'] = sum(any(u['force_limited_channels']) for u in updates)
        report['force_actuation'] = deepcopy(d['force_actuation'])
        report['force_channel_ids'] = channels.ids
        quantities['final_actuator_force'] = quantity(last['actuator_force_body_n'], 'N', 'body_frd')
        quantities['final_torque_demand_residual'] = quantity(last['torque_demand_residual_nm'], 'N*m', 'body_frd')
        warnings[:] = [
            'Exact-state sampled attitude PD with supplied linear allocation, fixed body force directions/CG arms and continuous channel force slew. Forces and arm moments are both applied; no ideal CG control torque is added.',
            'Declared aircraft force providers remain bounded in their supplied coverage; no extrapolation. Fixed mass/inertia; fuel flow does not deplete mass.',
            'Allocation residual is limited torque demand minus channel moment. Rank, coefficients and force limits do not establish measured hardware authority or stability.',
            'No surface/gimbal-angle dynamics, actuator lag, sensor model, position/altitude control, trim, flight qualification or hardware output.']
        if not resolved:
            warnings.append('Numerical resolution unresolved; terminal tracking is not assessed. Reduce step_s and review the inputs.')
    json.dumps(report, allow_nan=False)
    return report
