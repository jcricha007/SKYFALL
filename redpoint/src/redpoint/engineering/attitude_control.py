"""Sampled quaternion PD experiments with declared CG-torque magnitude/slew limits.

Simulation only: exact state feedback, fixed target, fixed full inertia. No
TVC allocation, flight-controller interface or real actuator identification.
"""
from copy import deepcopy
import csv
from io import StringIO
import json
import math
from pathlib import Path
from uuid import uuid4

import numpy as np

from .analysis_contracts import AdapterCapabilities,AnalysisRequest,quantity,result_document,validate_result
from .analysis_history import _hash
from .attitude_response import (AttitudeAdapter,draft_attitude_definition,_inputs as response_inputs,
    _number,_vector,_distance,_sample,_numeric_equivalent,quaternion_derivative,STEP_ROTATION_LIMIT_RAD)
from .tvc_assessment import capture_mass_source,verify_mass_source,_json_bytes

MODEL_VERSION=1
MAX_TICKS=250
MAX_BASE_STEPS=1500
EVENT_EPS_S=1e-12


def draft_control_definition():
    angle=math.radians(10)
    return {'schema_version':1,'description':'Review gains and ideal independent-axis net CG torque/slew limits; not measured vane authority',
        'controller':'sampled_quaternion_pd','moment_reference':'aggregate_center_of_mass','moment_frame':'body_frd',
        'orientation_convention':'active_body_to_initial_reference_wxyz','initial_orientation_wxyz':[1.,0.,0.,0.],
        'initial_body_rate_rad_s':[0.,0.,0.],'target_orientation_wxyz':[math.cos(angle/2),0.,math.sin(angle/2),0.],
        'duration_s':4.,'controller_period_s':.04,'step_s':.01,
        'attitude_gain_nm':[20.,20.,20.],'rate_gain_nm_s_per_rad':[20.,20.,20.],
        'torque_limit_nm':[5.,5.,5.],'torque_slew_limit_nm_s':[20.,20.,20.],
        'initial_actuator_torque_nm':[0.,0.,0.],'disturbance_moment_nm':[0.,0.,0.],
        'rate_tolerance_rad_s':1e-6,'attitude_tolerance_rad':1e-6,'torque_tolerance_nm':1e-6,
        'terminal_attitude_tolerance_rad':math.radians(1),'terminal_rate_tolerance_rad_s':math.radians(1)}


def _quaternion(value,name):
    _vector(value,4,name)
    if not math.isclose(math.hypot(*value),1.,rel_tol=0,abs_tol=1e-10):raise ValueError(name+' must have unit length')


def _subdivisions(duration,step):
    ratio=duration/step;nearest=round(ratio)
    return max(1,nearest if math.isclose(ratio,nearest,rel_tol=0,abs_tol=1e-12) else math.ceil(ratio))


def _period_lengths(d):
    count=_subdivisions(d['duration_s'],d['controller_period_s'])
    return [d['controller_period_s']]*(count-1)+[d['duration_s']-(count-1)*d['controller_period_s']]


def validate_control_definition(d):
    if (not isinstance(d,dict) or set(d)!=set(draft_control_definition()) or type(d['schema_version']) is not int or d['schema_version']!=1 or
        not isinstance(d['description'],str) or not 1<=len(d['description'])<=4096 or d['controller']!='sampled_quaternion_pd' or
        d['moment_reference']!='aggregate_center_of_mass' or d['moment_frame']!='body_frd' or
        d['orientation_convention']!='active_body_to_initial_reference_wxyz'):raise ValueError('Control definition requires explicit schema-1 sampled quaternion PD and body-frame net CG moments')
    for key in ('initial_orientation_wxyz','target_orientation_wxyz'):_quaternion(d[key],key)
    for key in ('initial_body_rate_rad_s','initial_actuator_torque_nm','disturbance_moment_nm',
                'attitude_gain_nm','rate_gain_nm_s_per_rad','torque_limit_nm','torque_slew_limit_nm_s'):_vector(d[key],3,key)
    for key in ('attitude_gain_nm','rate_gain_nm_s_per_rad'):
        if any(v<0 for v in d[key]):raise ValueError('Controller gains must be nonnegative')
    for key in ('torque_limit_nm','torque_slew_limit_nm_s'):
        if any(v<=0 for v in d[key]):raise ValueError('Torque and slew limits must be positive')
    if any(abs(a)>lim for a,lim in zip(d['initial_actuator_torque_nm'],d['torque_limit_nm'])):raise ValueError('Initial actuator torque exceeds declared magnitude limits')
    for key in ('duration_s','controller_period_s','step_s','rate_tolerance_rad_s','attitude_tolerance_rad',
                'torque_tolerance_nm','terminal_attitude_tolerance_rad','terminal_rate_tolerance_rad_s'):_number(d[key],key,positive=True)
    if not 1e-4<=d['duration_s']<=10 or not 1e-4<=d['controller_period_s']<=1 or not 1e-5<=d['step_s']<=d['controller_period_s']:
        raise ValueError('Require duration 1e-4–10 s, controller period 1e-4–1 s, and integration step 1e-5 s through the controller period')
    if _subdivisions(d['duration_s'],d['controller_period_s'])>MAX_TICKS:raise ValueError('Control experiment exceeds 250 controller updates')
    if sum(_subdivisions(t,d['step_s']) for t in _period_lengths(d))>MAX_BASE_STEPS:raise ValueError('Control experiment exceeds 1500 nominal integration steps')
    if not 1e-12<=d['rate_tolerance_rad_s']<=1 or not 1e-12<=d['attitude_tolerance_rad']<=.1 or not 1e-12<=d['torque_tolerance_nm']<=1:
        raise ValueError('Numerical tolerances exceed documented bounds')
    if d['terminal_attitude_tolerance_rad']>math.pi or d['terminal_rate_tolerance_rad_s']>100:raise ValueError('Terminal tolerances exceed documented bounds')
    return deepcopy(d)


def _inputs(request):
    doc=request.to_document()
    if (doc['adapter_id']!=ControlAdapter.capabilities.id or doc['adapter_version']!=ControlAdapter.capabilities.version or
        doc['operation']!='attitude_control' or set(doc['settings'])!={'source_mass','control_definition','review_confirmed'} or
        doc['settings']['review_confirmed'] is not True):raise ValueError('Unsupported captured control request')
    definition=validate_control_definition(doc['settings']['control_definition'])
    # Reuse the existing frozen-context/full-CG-tensor validation, not its solver.
    proxy=deepcopy(doc);proxy.update(adapter_id=AttitudeAdapter.capabilities.id,adapter_version=AttitudeAdapter.capabilities.version,
        operation='attitude_response',settings={'source_mass':doc['settings']['source_mass'],
        'attitude_definition':draft_attitude_definition(),'review_confirmed':True})
    _,_,source,tensor=response_inputs(AnalysisRequest.from_document(proxy))
    return doc,definition,source,tensor


def captured_control_request(source,definition,*,confirmed=False):
    if confirmed is not True:raise ValueError('Confirm fixed layout inertia, exact-state feedback, gains and assumed net CG torque/slew limits')
    definition=validate_control_definition(definition)
    capture=deepcopy(source) if isinstance(source,dict) else capture_mass_source(source)
    document=deepcopy(verify_mass_source(capture)['request'])
    document.update(request_id=str(uuid4()),adapter_id=ControlAdapter.capabilities.id,adapter_version=ControlAdapter.capabilities.version,
        operation='attitude_control',settings={'source_mass':capture,'control_definition':definition,'review_confirmed':True})
    request=AnalysisRequest.from_document(document);_inputs(request);return request


def body_error_quaternion(current,target):
    current=np.asarray(current,dtype=float);target=np.asarray(target,dtype=float)
    current=current/np.linalg.norm(current);target=target/np.linalg.norm(target)
    s=current[0];v=-current[1:];t=target[0];w=target[1:]
    error=np.r_[s*t-np.dot(v,w),s*w+t*v+np.cross(v,w)]
    # Choose the shortest representative; lexicographic tie at exactly pi.
    first=next((x for x in error if x!=0),1.)
    if first<0:error=-error
    return error


def control_command(state,d):
    error=body_error_quaternion(state[:4],d['target_orientation_wxyz'])
    raw=2*np.asarray(d['attitude_gain_nm'])*error[1:]-np.asarray(d['rate_gain_nm_s_per_rad'])*state[4:]
    limited=np.clip(raw,-np.asarray(d['torque_limit_nm']),np.asarray(d['torque_limit_nm']))
    if not np.all(np.isfinite(raw)):raise ValueError('Controller torque diverged; review gains and initial state')
    return raw,limited


def actuator_torque(start,demand,slew,elapsed):
    """Exact continuous ramp toward a held magnitude-limited command."""
    return start+np.clip(demand-start,-slew*elapsed,slew*elapsed)


def _step(state,t,h,torque,tensor,inverse):
    def derivative(y,time):
        w=y[4:]
        return np.r_[quaternion_derivative(y[:4],w),inverse@(torque(time)-np.cross(w,tensor@w))]
    with np.errstate(over='raise',invalid='raise',divide='raise'):
        k1=derivative(state,t);s2=state+h*k1/2;k2=derivative(s2,t+h/2)
        s3=state+h*k2/2;k3=derivative(s3,t+h/2);s4=state+h*k3;k4=derivative(s4,t+h)
        value=state+h*(k1+2*k2+2*k3+k4)/6;norm=np.linalg.norm(value[:4])
        if not np.all(np.isfinite(value)) or not math.isfinite(norm) or norm==0:raise ValueError('Control integration diverged; reduce the step or review the experiment')
        value[:4]/=norm
        rotation=h*max(np.linalg.norm(y[4:]) for y in (state,s2,s3,s4,value))
    return value,float(rotation)


def _advance(state,start,end,actual,demand,slew,disturbance,tensor,inverse):
    # Split each path internally at its own analytic ramp completion times.
    # Output/refinement endpoints stay on an input-defined grid, independent
    # of state-dependent event times and platform roundoff.
    points=sorted(set([start,end,*[float(t) for t in abs(demand-actual)/slew if start<t<end]]))
    kept=[start]
    for time in points[1:]:
        if time-kept[-1]<=EVENT_EPS_S:
            if time==end:kept[-1]=time
        else:kept.append(time)
    def torque(time):return actuator_torque(actual,demand,slew,time)+disturbance
    peak_rate=0.
    for a,b in zip(kept,kept[1:]):
        state,rotation=_step(state,a,b-a,torque,tensor,inverse)
        peak_rate=max(peak_rate,rotation/(b-a))
    return state,peak_rate


def assess_control(request,*,context=None):
    doc,d,source,tensor=_inputs(request);inverse=np.linalg.inv(tensor)
    coarse=np.array(d['initial_orientation_wxyz']+d['initial_body_rate_rad_s'],dtype=float);coarse[:4]/=np.linalg.norm(coarse[:4]);fine=coarse.copy()
    ac=np.array(d['initial_actuator_torque_nm'],dtype=float);af=ac.copy();slew=np.asarray(d['torque_slew_limit_nm_s'])
    disturbance=np.asarray(d['disturbance_moment_nm']);samples=[];updates=[];time=0.;count=0
    rate_error=angle_error=torque_error=step_rotation=0.
    lengths=_period_lengths(d)
    def sample(state,stamp,actual,raw,limited,tick):
        row=_sample(state,stamp,tensor)
        row.update(actuator_torque_nm=actual.tolist(),raw_command_nm=raw.tolist(),limited_command_nm=limited.tolist(),
            controller_update=tick,attitude_error_rad=_distance(state[:4],np.asarray(d['target_orientation_wxyz'])))
        return row
    for tick,length in enumerate(lengths):
        if context is not None:context.checkpoint()
        raw_c,cmd_c=control_command(coarse,d);raw_f,cmd_f=control_command(fine,d)
        updates.append({'time_s':float(time),'hold_duration_s':float(length),'raw_command_nm':raw_c.tolist(),'limited_command_nm':cmd_c.tolist(),
            'start_actuator_torque_nm':ac.tolist(),'magnitude_limited_axes':(abs(raw_c)>np.asarray(d['torque_limit_nm'])).tolist(),
            'slew_active_axes':(abs(cmd_c-ac)>0).tolist()})
        if not samples:samples.append(sample(coarse,0.,ac,raw_c,cmd_c,tick))
        n=_subdivisions(length,d['step_s'])
        for index in range(n):
            if context is not None:context.checkpoint()
            start=index*length/n;end=(index+1)*length/n;h=end-start
            coarse,peak_c=_advance(coarse,start,end,ac,cmd_c,slew,disturbance,tensor,inverse)
            fine,peak_f1=_advance(fine,start,start+h/2,af,cmd_f,slew,disturbance,tensor,inverse)
            fine,peak_f2=_advance(fine,start+h/2,end,af,cmd_f,slew,disturbance,tensor,inverse)
            actual_c=actuator_torque(ac,cmd_c,slew,end);actual_f=actuator_torque(af,cmd_f,slew,end)
            rate_error=max(rate_error,float(np.linalg.norm(coarse[4:]-fine[4:])))
            angle_error=max(angle_error,_distance(coarse[:4],fine[:4]));torque_error=max(torque_error,float(np.linalg.norm(actual_c-actual_f)))
            step_rotation=max(step_rotation,h*max(peak_c,peak_f1,peak_f2));count+=1
            stamp=(d['duration_s'] if tick+1==len(lengths) else (tick+1)*d['controller_period_s']) if index+1==n else time+end
            samples.append(sample(coarse,stamp,actual_c,raw_c,cmd_c,tick))
        ac=actuator_torque(ac,cmd_c,slew,length);af=actuator_torque(af,cmd_f,slew,length)
        time=(tick+1)*d['controller_period_s'] if tick+1<len(lengths) else d['duration_s']
        if context is not None:context.progress(.1+.75*(tick+1)/len(lengths),'Simulating sampled feedback with declared actuator limits')
    resolved=(rate_error<=d['rate_tolerance_rad_s'] and angle_error<=d['attitude_tolerance_rad'] and
        torque_error<=d['torque_tolerance_nm'] and step_rotation<=STEP_ROTATION_LIMIT_RAD)
    last=samples[-1];final_error=last['attitude_error_rad'];final_rate=float(np.linalg.norm(coarse[4:]))
    terminal_met=final_error<=d['terminal_attitude_tolerance_rad'] and final_rate<=d['terminal_rate_tolerance_rad_s']
    warnings=['Simulated stationary-target PD with exact state feedback and declared independent-axis net CG torque/ramp limits; these are not measured vane/engine authority.',
        'Fixed full inertia and reference axes; no translation, aero derivatives, sensors, delays, allocation, actuator lag or flight-controller output.',
        'Terminal tolerances are sampled end-state criteria, not settling-time, stability, robustness or flight-qualification certificates. Numerical agreement is not physical validation.']
    if not resolved:warnings.append('Numerical resolution unresolved; terminal criteria are not assessed. Reduce step_s and review the inputs.')
    report={'format':'prism-attitude-control','format_version':1,'model_version':MODEL_VERSION,'input_fingerprint':request.input_fingerprint,
        'project_id':doc['project_id'],'configuration':doc['aircraft']['configuration'],'definition':d,
        'source_mass':{'request_id':source['request']['request_id'],'input_fingerprint':AnalysisRequest.from_document(source['request']).input_fingerprint,
            'pins':deepcopy(doc['settings']['source_mass']['pins']),'mass_properties':deepcopy(source['report']['mass_properties']),
            'screening_status':source['report']['screening_status']},
        'screening_status':'met' if resolved and terminal_met else 'attention',
        'tracking':{'status':('met' if terminal_met else 'not_met') if resolved else 'not_assessed','criteria':'terminal_sample_only',
            'final_attitude_error_rad':final_error,'final_rate_norm_rad_s':final_rate},
        'numerics':{'status':'resolved' if resolved else 'unresolved','method':'RK4; continuous analytic slew ramps; fixed controller ticks; aligned half-step plant refinement',
            'coarse_steps':count,'refined_steps':2*count,'controller_updates':len(updates),'max_rate_difference_rad_s':rate_error,
            'max_attitude_difference_rad':angle_error,'max_actuator_difference_nm':torque_error,'max_step_rotation_rad':step_rotation,
            'step_rotation_limit_rad':STEP_ROTATION_LIMIT_RAD,'ramp_event_merge_threshold_s':EVENT_EPS_S},
        'actuator_activity':{'magnitude_limited_updates':sum(any(u['magnitude_limited_axes']) for u in updates),
            'slew_active_updates':sum(any(u['slew_active_axes']) for u in updates)},
        'quantities':{'duration':quantity(d['duration_s'],'s'),'final_body_rate':quantity(last['body_rate_rad_s'],'rad/s','body_frd'),
            'final_attitude_error':quantity(final_error,'rad'),'final_actuator_torque':quantity(ac.tolist(),'N*m','body_frd')},
        'samples':samples,'controller_updates':updates,'warnings':warnings,'engineering_validity':'not_assessed','design_feedback':'not_applied'}
    json.dumps(report,allow_nan=False);return report


def control_csv(report):
    stream=StringIO(newline='');writer=csv.writer(stream,lineterminator='\n')
    writer.writerow(['time_s','qw','qx','qy','qz','p_rad_s','q_rad_s','r_rad_s','actuator_mx_nm','actuator_my_nm','actuator_mz_nm',
        'raw_mx_nm','raw_my_nm','raw_mz_nm','limited_mx_nm','limited_my_nm','limited_mz_nm','attitude_error_rad','controller_update','numerical_status','terminal_tracking'])
    for s in report['samples']:writer.writerow([s['time_s'],*s['orientation_wxyz'],*s['body_rate_rad_s'],*s['actuator_torque_nm'],
        *s['raw_command_nm'],*s['limited_command_nm'],s['attitude_error_rad'],s['controller_update'],report['numerics']['status'],report['tracking']['status']])
    return stream.getvalue()


class ControlAdapter:
    capabilities=AdapterCapabilities('prism.attitude-control','1.0.0',('attitude_control',),
        setting_types=(('source_mass','object'),('control_definition','object'),('review_confirmed','boolean')),
        required_settings=('source_mass','control_definition','review_confirmed'))
    def availability(self):return {'available':True,'reason':'Captured sampled attitude-control simulation with declared torque/slew limits'}
    def verify_cached_run(self,directory):return read_control_run(directory)
    def execute_job(self,request,directory,context):
        context.progress(.05,'Verifying captured control experiment');report=assess_control(request,context=context)
        context.checkpoint();return self._write(request,directory,report)
    def execute(self,request,directory):return self._write(request,directory,assess_control(request))
    def _write(self,request,directory,report):
        root=Path(directory)
        (root/'attitude-control.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        (root/'attitude-control.csv').write_text(control_csv(report),encoding='utf-8',newline='')
        artifacts=[{'id':str(uuid4()),'path':name,'media_type':kind,'sha256':_hash(root/name)} for name,kind in
            [('attitude-control.json','application/json'),('attitude-control.csv','text/csv')]]
        return result_document(request,'succeeded',quantities=report['quantities'],artifacts=artifacts,warnings=report['warnings'])


def read_control_run(directory):
    root=Path(directory).expanduser().resolve();request=AnalysisRequest.from_document(_json_bytes((root/'request.json').read_bytes()))
    result=_json_bytes((root/'result.json').read_bytes());validate_result(result,request,root)
    if result['status']!='succeeded':raise ValueError('Control experiment did not succeed')
    artifacts=result['artifacts']
    if len(artifacts)!=2 or {Path(a['path']).name for a in artifacts}!={'attitude-control.json','attitude-control.csv'}:raise ValueError('Missing or ambiguous control artifacts')
    paths={Path(a['path']).name:root/a['path'] for a in artifacts};report=_json_bytes(paths['attitude-control.json'].read_bytes())
    expected=assess_control(request);computed={'samples','controller_updates','numerics','tracking','quantities','actuator_activity'}
    metadata_match=isinstance(report,dict) and set(report)==set(expected) and all(report[k]==v for k,v in expected.items() if k not in computed)
    if (not metadata_match or not all(_numeric_equivalent(report[k],expected[k]) for k in computed) or result['quantities']!=report['quantities'] or result['warnings']!=report['warnings'] or
        paths['attitude-control.csv'].read_bytes()!=control_csv(report).encode('utf-8')):raise ValueError('Control report differs from frozen input semantics')
    return {'status':'verified','directory':str(root),'request':request.to_document(),'result':result,'report':report}


def format_control(report):
    return '\n'.join([f"Configuration: {report['configuration']['name']}",f"Numerical status: {report['numerics']['status']}",
        f"Terminal tracking: {report['tracking']['status']} (end sample only)",f"Frozen mass request: {report['source_mass']['request_id']}",
        f"Mass-source screening: {report['source_mass']['screening_status']} (separate)", 'Engineering validity: not assessed; design feedback: not applied', 'Body axes: roll X / pitch Y / yaw Z; net moments about aggregate CG',
        f"Final attitude error [rad]: {report['tracking']['final_attitude_error_rad']:.6g}",f"Final rate norm [rad/s]: {report['tracking']['final_rate_norm_rad_s']:.6g}",
        f"Magnitude-limited / slew-active updates: {report['actuator_activity']['magnitude_limited_updates']} / {report['actuator_activity']['slew_active_updates']}",
        '', 'Captured definition (editor is the next-run draft):',json.dumps(report['definition'],indent=2),'',*report['warnings']])
