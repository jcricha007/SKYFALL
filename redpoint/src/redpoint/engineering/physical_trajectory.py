"""Schema-10 physical-actuator integration; legacy schema results remain unchanged."""
from copy import deepcopy
import json
import math
import numpy as np
from .analysis_contracts import AnalysisRequest, quantity
from .attitude_control import control_command, _subdivisions, EVENT_EPS_S
from .attitude_response import _distance, STEP_ROTATION_LIMIT_RAD
from .prescribed_loads import assemble_point_loads
from .controlled_trajectory import _control_definition, _events, point_load_definition, MAX_INTERNAL_STEPS

def assess_physical_trajectory(request, doc, d, source, tensor, *, context=None):
    from .six_dof import _sample
    from .physical_actuation import AngleChannels, legacy_proxy
    from .aircraft_forces import force_evaluator
    channels = AngleChannels(d)
    runtime_definition = legacy_proxy(d)
    dynamic = force_evaluator(runtime_definition)
    power_key='air_relative_provider_power_w'
    control = _control_definition(runtime_definition); inverse = np.linalg.inv(tensor)
    props = source['report']['mass_properties']; mass = props['total_mass_kg']
    segments, assembly = assemble_point_loads(point_load_definition(runtime_definition), props['center_of_mass_m'])
    coarse = np.array(d['initial_orientation_wxyz']+d['initial_body_rate_rad_s']+
        d['initial_cg_position_ned_m']+d['initial_velocity_ned_m_s'], dtype=float)
    coarse[:4] /= np.linalg.norm(coarse[:4]); fine = coarse.copy()
    ac = channels.initial.copy(); af = ac.copy()
    gravity = np.array([0., 0., d['gravity_m_s2']])
    events = _events(d, control); samples = []; updates = []; segment_index = 0; tick = -1; tick_start = 0.
    raw_c = cmd_c = cmd_f = target_c = target_f = raw_position_c = None
    rate_error = angle_error = position_error = velocity_error = actuator_error = step_rotation = 0.
    count = coarse_internal = fine_internal = 0
    def actual_at(initial, target, elapsed):
        return channels.actual(initial, target, elapsed)

    def sample(state, stamp, actual, force, moment):
        row = _sample(state, stamp, mass, tensor, d['gravity_m_s2'])
        aforce, atorque = channels.wrench(actual, state)[:2]
        row.update(actuator_torque_nm=atorque.tolist(), raw_command_nm=raw_c.tolist(), limited_command_nm=cmd_c.tolist(),
            net_moment_about_cg_body_nm=(moment+atorque).tolist(), prescribed_force_body_n=force.tolist(),
            prescribed_moment_about_cg_body_nm=moment.tolist(), controller_update=tick, load_segment=segment_index,
            attitude_error_rad=_distance(state[:4], np.asarray(control['target_orientation_wxyz'])))
        row['physical_channel_evaluation'] = channels.wrench(actual, state, evidence=True)[2]
        row.update(actuator_force_body_n=aforce.tolist(),
            actuator_positions_rad=actual.tolist(), actuator_targets_rad=target_c.tolist(),
            torque_demand_residual_nm=(cmd_c-atorque).tolist())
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
            raw_position_c, target_c = channels.command(cmd_c, ac)
            _, target_f = channels.command(cmd_f, af)
            record = {'time_s': float(time), 'raw_command_nm': raw_c.tolist(), 'limited_command_nm': cmd_c.tolist(),
                'start_actuator_torque_nm': channels.wrench(ac, coarse)[1].tolist(),
                'magnitude_limited_axes': (abs(raw_c)>np.asarray(control['torque_limit_nm'])).tolist()}
            record.update(start_position_rad=ac.tolist(), raw_position_rad=raw_position_c.tolist(),
                target_position_rad=target_c.tolist(), position_limited_channels=(raw_position_c != np.clip(raw_position_c, channels.low, channels.high)).tolist(),
                held_channels=(target_c == ac).tolist(), jammed_channels=channels.jammed.tolist(),
                slew_active_channels=(abs(target_c-ac)>channels.rate*channels.tau).tolist(),
                target_force_body_n=channels.wrench(target_c, coarse)[0].tolist(),
                target_moment_body_nm=channels.wrench(target_c, coarse)[1].tolist(),
                allocation_residual_nm=(cmd_c-channels.wrench(target_c, coarse)[1]).tolist())
            record['local_authority'] = channels.authority(coarse, ac)
            updates.append(record)
        if not samples: samples.append(sample(coarse, time, ac, force, moment))
        n = _subdivisions(end_time-time, d['step_s'])
        for i in range(n):
            if context is not None: context.checkpoint()
            start = time+(end_time-time)*i/n-tick_start
            end = time+(end_time-time)*(i+1)/n-tick_start; h = end-start
            args = (force, moment, tensor, inverse, mass, gravity, dynamic)
            coarse, pc, nc = channels.advance(coarse, start, end, ac, target_c, *args)
            fine, pf1, nf1 = channels.advance(fine, start, start+h/2, af, target_f, *args)
            fine, pf2, nf2 = channels.advance(fine, start+h/2, end, af, target_f, *args)
            coarse_internal += nc; fine_internal += nf1+nf2
            if coarse_internal+fine_internal > MAX_INTERNAL_STEPS:
                raise ValueError('Controlled 6-DOF exceeded its 6000 internal-step budget')
            actual_c = actual_at(ac, target_c, end); actual_f = actual_at(af, target_f, end)
            rate_error = max(rate_error, float(np.linalg.norm(coarse[4:7]-fine[4:7])))
            angle_error = max(angle_error, _distance(coarse[:4], fine[:4]))
            position_error = max(position_error, float(np.linalg.norm(coarse[7:10]-fine[7:10])))
            velocity_error = max(velocity_error, float(np.linalg.norm(coarse[10:13]-fine[10:13])))
            actuator_error = max(actuator_error, float(np.linalg.norm(actual_c-actual_f)))
            step_rotation = max(step_rotation, h*max(pc, pf1, pf2)); count += 1
            stamp = end_time if i+1 == n else time+(end_time-time)*(i+1)/n
            samples.append(sample(coarse, stamp, actual_c, force, moment))
        if context is not None: context.progress(.1+.75*end_time/control['duration_s'], 'Integrating sampled attitude feedback and prescribed loads')
    resolved = (rate_error <= d['rate_tolerance_rad_s'] and angle_error <= d['attitude_tolerance_rad'] and
        position_error <= d['position_tolerance_m'] and velocity_error <= d['velocity_tolerance_m_s'] and
        actuator_error <= d['physical_actuation']['position_tolerance_rad'] and step_rotation <= STEP_ROTATION_LIMIT_RAD)
    last = samples[-1]; final_error = last['attitude_error_rad']; final_rate = float(np.linalg.norm(coarse[4:7]))
    terminal_met = final_error <= control['terminal_attitude_tolerance_rad'] and final_rate <= control['terminal_rate_tolerance_rad_s']
    quantities = {'duration': quantity(control['duration_s'], 's'), 'final_speed': quantity(float(np.linalg.norm(coarse[10:13])), 'm/s'),
        'final_body_rate': quantity(last['body_rate_rad_s'], 'rad/s', 'body_frd'),
        'final_attitude_error': quantity(final_error, 'rad'), 'final_actuator_torque': quantity(last['actuator_torque_nm'], 'N*m', 'body_frd')}
    for i, axis in enumerate(('north', 'east', 'down')):
        quantities['final_cg_'+axis] = quantity(last['cg_position_ned_m'][i], 'm')
        quantities['final_velocity_'+axis] = quantity(last['velocity_ned_m_s'][i], 'm/s')
    warnings = []
    report = {'format': 'prism-six-dof', 'format_version': 1, 'model_version': d['schema_version'], 'input_fingerprint': request.input_fingerprint,
        'project_id': doc['project_id'], 'configuration': doc['aircraft']['configuration'], 'definition': d,
        'frames': {'translation': 'local_ned', 'position': 'aggregate_cg_from_declared_local_origin', 'orientation': 'active_body_to_local_ned_wxyz', 'body': 'body_frd'},
        'source_mass': {'request_id': source['request']['request_id'], 'input_fingerprint': AnalysisRequest.from_document(source['request']).input_fingerprint,
            'pins': deepcopy(doc['settings']['source_mass']['pins']), 'mass_properties': deepcopy(props), 'screening_status': source['report']['screening_status']},
        'screening_status': 'met' if resolved and terminal_met else 'attention', 'load_assembly': assembly,
        'tracking': {'status': ('met' if terminal_met else 'not_met') if resolved else 'not_assessed', 'criteria': 'terminal_sample_only',
            'final_attitude_error_rad': final_error, 'final_rate_norm_rad_s': final_rate},
        'numerics': {'status': 'resolved' if resolved else 'unresolved',
            'method': 'RK4; exact rate-limited first-order position response; independent half-step paths; physical wrench at each stage state/time',
            'coarse_steps': count, 'refined_steps': 2*count, 'coarse_internal_steps': coarse_internal, 'refined_internal_steps': fine_internal,
            'controller_updates': len(updates), 'max_rate_difference_rad_s': rate_error, 'max_attitude_difference_rad': angle_error,
            'max_position_difference_m': position_error, 'max_velocity_difference_m_s': velocity_error,
            'max_position_difference_rad': actuator_error, 'max_step_rotation_rad': step_rotation,
            'step_rotation_limit_rad': STEP_ROTATION_LIMIT_RAD, 'event_merge_threshold_s': EVENT_EPS_S},
        'conservation': {'mechanical_energy_applicable': False, 'max_mechanical_energy_drift_j': None,
            'cg_angular_momentum_applicable': False, 'max_ned_cg_angular_momentum_drift_kg_m2_s': None,
            'reason': 'Controller can perform work and apply net CG moment; no driven work balance is claimed'},
        'actuator_activity': {'magnitude_limited_updates': sum(any(u['magnitude_limited_axes']) for u in updates),
            'slew_active_updates': sum(any(u['slew_active_channels']) for u in updates)},
        'quantities': quantities, 'samples': samples, 'controller_updates': updates, 'warnings': warnings,
        'engineering_validity': 'not_assessed', 'design_feedback': 'not_applied'}
    report['physical_actuation'] = deepcopy(d['physical_actuation'])
    report['actuator_channel_ids'] = channels.ids
    report['force_model'] = dict(model='declared_aircraft_and_physical_actuator_forces',
        evaluation='each_rk4_stage_own_state_and_time', environment=deepcopy(d['force_environment']), providers=deepcopy(d['force_providers']))
    report['actuator_activity']['position_limited_updates'] = sum(any(u['position_limited_channels']) for u in updates)
    report['actuator_activity']['jammed_channel_count'] = int(np.sum(channels.jammed))
    quantities['final_actuator_force'] = quantity(last['actuator_force_body_n'], 'N', 'body_frd')
    quantities['final_torque_demand_residual'] = quantity(last['torque_demand_residual_nm'], 'N*m', 'body_frd')
    warnings[:] = [
        'Exact-state attitude PD with supplied angle allocation, position limits, rate-limited first-order response, sampled command deadband and declared jammed channels.',
        'Surface coefficients are incremental body-axis tables in point alpha and deflection, using local rotational velocity and uniform air. Coverage violations fail; no extrapolation.',
        'Each single-axis gimbal applies its full constant declared thrust with Rodrigues rotation and CG-arm moment. Do not also declare the same engine in baseline force providers.',
        'Local moment Jacobian rank is a supplied-model derivative, not a reachable torque envelope. Lag, saturation and allocation residual remain separate.',
        'Fixed mass/inertia. No automatic trim, position/altitude control, sensor/transport-delay model, two-axis shared-engine gimbal, aeroelasticity or hardware output. Aircraft validity and measured actuator performance remain unqualified.'
    ]
    if not resolved: warnings.append('Numerical resolution unresolved; terminal tracking is not assessed. Reduce step_s and review inputs.')
    json.dumps(report, allow_nan=False)
    return report
