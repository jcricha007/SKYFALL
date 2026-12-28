"""Captured fixed-mass flat-local-frame 6-DOF prescribed-wrench experiments.

Positions/velocities are CG coordinates in local NED. Active wxyz maps body FRD
vectors into NED. Forces exclude gravity; moments are net about CG in body FRD.
No aerodynamic/propulsion provider, controller or ground-contact model is inferred.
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
    _number,_vector,_distance,_numeric_equivalent,quaternion_derivative,STEP_ROTATION_LIMIT_RAD)
from .atmosphere import STANDARD_GRAVITY_M_S2
from .tvc_assessment import capture_mass_source,verify_mass_source,_json_bytes

MODEL_VERSION=1
MAX_STEPS=2000


def draft_six_dof_definition():
    return {'schema_version':1,'description':'Review constant mass/inertia and prescribed non-gravity forces/net CG moments; no aircraft force provider is inferred',
        'translation_frame':'local_ned','position_reference':'aggregate_cg_from_declared_local_origin',
        'force_frame':'body_frd','moment_frame':'body_frd','moment_reference':'aggregate_center_of_mass',
        'orientation_convention':'active_body_to_local_ned_wxyz','gravity_m_s2':STANDARD_GRAVITY_M_S2,
        'initial_orientation_wxyz':[1.,0.,0.,0.],'initial_body_rate_rad_s':[0.,0.,0.],
        'initial_cg_position_ned_m':[0.,0.,0.],'initial_velocity_ned_m_s':[10.,0.,0.],
        'step_s':.01,'position_tolerance_m':1e-5,'velocity_tolerance_m_s':1e-5,
        'rate_tolerance_rad_s':1e-6,'attitude_tolerance_rad':1e-6,
        'segments':[{'duration_s':2.,'force_n':[0.,0.,0.],'moment_nm':[0.,0.,0.]}]}


def validate_six_dof_definition(d):
    if isinstance(d,dict) and type(d.get('schema_version')) is int and d['schema_version']==10:
        from .physical_actuation import validate_physical_definition
        return validate_physical_definition(d)
    if isinstance(d,dict) and type(d.get('schema_version')) is int and d['schema_version']==9:
        from .force_actuation import validate_force_actuated_definition
        return validate_force_actuated_definition(d)
    if isinstance(d,dict) and type(d.get("schema_version")) is int and d["schema_version"] in (5,6,7,8):
        from .aircraft_forces import validate_aircraft_trajectory_definition
        return validate_aircraft_trajectory_definition(d)
    if isinstance(d,dict) and type(d.get("schema_version")) is int and d["schema_version"]==4:
        from .dynamic_forces import validate_drag_trajectory_definition
        return validate_drag_trajectory_definition(d)
    if isinstance(d,dict) and type(d.get("schema_version")) is int and d["schema_version"]==3:
        from .controlled_trajectory import validate_controlled_trajectory_definition
        return validate_controlled_trajectory_definition(d)
    if isinstance(d,dict) and type(d.get("schema_version")) is int and d["schema_version"]==2:
        from .prescribed_loads import validate_point_load_definition
        return validate_point_load_definition(d)
    if (not isinstance(d,dict) or set(d)!=set(draft_six_dof_definition()) or type(d['schema_version']) is not int or d['schema_version']!=1 or
        not isinstance(d['description'],str) or not 1<=len(d['description'])<=4096 or d['translation_frame']!='local_ned' or
        d['position_reference']!='aggregate_cg_from_declared_local_origin' or d['force_frame'] not in ('body_frd','local_ned') or
        d['moment_frame']!='body_frd' or d['moment_reference']!='aggregate_center_of_mass' or
        d['orientation_convention']!='active_body_to_local_ned_wxyz'):raise ValueError('6-DOF definition requires explicit schema-1 local NED, active quaternion and net CG moments')
    _vector(d['initial_orientation_wxyz'],4,'initial quaternion')
    if not math.isclose(math.hypot(*d['initial_orientation_wxyz']),1.,rel_tol=0,abs_tol=1e-10):raise ValueError('Initial quaternion must have unit length')
    for key in ('initial_body_rate_rad_s','initial_cg_position_ned_m','initial_velocity_ned_m_s'):_vector(d[key],3,key)
    _number(d['gravity_m_s2'],'gravity')
    if not 0<=d['gravity_m_s2']<=20:raise ValueError('Declare gravity from 0 through 20 m/s2')
    for key in ('step_s','position_tolerance_m','velocity_tolerance_m_s','rate_tolerance_rad_s','attitude_tolerance_rad'):_number(d[key],key,positive=True)
    if d['step_s']<1e-6:raise ValueError('Step must be at least 1e-6 s')
    if (not 1e-12<=d['position_tolerance_m']<=1 or not 1e-12<=d['velocity_tolerance_m_s']<=1 or
        not 1e-12<=d['rate_tolerance_rad_s']<=1 or not 1e-12<=d['attitude_tolerance_rad']<=.1):raise ValueError('Numerical tolerances exceed documented bounds')
    segments=d['segments']
    if not isinstance(segments,list) or not 1<=len(segments)<=32:raise ValueError('Require 1–32 explicit wrench segments')
    total=0.;steps=0
    for s in segments:
        if not isinstance(s,dict) or set(s)!={'duration_s','force_n','moment_nm'}:raise ValueError('Each wrench segment requires duration_s, force_n and moment_nm')
        duration=_number(s['duration_s'],'duration',positive=True);_vector(s['force_n'],3,'non-gravity force');_vector(s['moment_nm'],3,'net CG moment')
        total+=duration
        if duration<1e-6 or total>30:raise ValueError('Segment durations must be at least 1e-6 s, with total at most 30 s')
        steps+=math.ceil(duration/d['step_s'])
    if steps>MAX_STEPS:raise ValueError('6-DOF experiment exceeds 2000 coarse steps')
    return deepcopy(d)


def _inputs(request):
    doc=request.to_document()
    if (doc['adapter_id']!=SixDOFAdapter.capabilities.id or doc['adapter_version']!=SixDOFAdapter.capabilities.version or
        doc['operation']!='six_dof' or set(doc['settings'])!={'source_mass','six_dof_definition','review_confirmed'} or
        doc['settings']['review_confirmed'] is not True):raise ValueError('Unsupported captured 6-DOF request')
    d=validate_six_dof_definition(doc['settings']['six_dof_definition'])
    proxy=deepcopy(doc);proxy.update(adapter_id=AttitudeAdapter.capabilities.id,adapter_version=AttitudeAdapter.capabilities.version,
        operation='attitude_response',settings={'source_mass':doc['settings']['source_mass'],'attitude_definition':draft_attitude_definition(),'review_confirmed':True})
    _,_,source,tensor=response_inputs(AnalysisRequest.from_document(proxy))
    if d["schema_version"] in (2,3,4,5,6,7,8,9,10):
        from .prescribed_loads import assemble_point_loads
        from .controlled_trajectory import point_load_definition
        assemble_point_loads(point_load_definition(d),source["report"]["mass_properties"]["center_of_mass_m"])
    return doc,d,source,tensor


def captured_six_dof_request(source,definition,*,confirmed=False):
    if confirmed is not True:raise ValueError('Confirm fixed mass/inertia, local NED, non-gravity loads/net CG moments and declared controller/actuator assumptions')
    d=validate_six_dof_definition(definition);capture=deepcopy(source) if isinstance(source,dict) else capture_mass_source(source)
    doc=deepcopy(verify_mass_source(capture)['request'])
    doc.update(request_id=str(uuid4()),adapter_id=SixDOFAdapter.capabilities.id,adapter_version=SixDOFAdapter.capabilities.version,
        operation='six_dof',settings={'source_mass':capture,'six_dof_definition':d,'review_confirmed':True})
    request=AnalysisRequest.from_document(doc);_inputs(request);return request


def rotation_matrix(q):
    # RK4 intermediate quaternions need not have unit norm. Normalize for force
    # transformation at every stage, without changing quaternion kinematics.
    q=np.asarray(q,dtype=float);norm=np.linalg.norm(q)
    if not math.isfinite(norm) or norm==0:raise ValueError('6-DOF quaternion diverged')
    w,x,y,z=q/norm
    return np.array([[1-2*(y*y+z*z),2*(x*y-z*w),2*(x*z+y*w)],
        [2*(x*y+z*w),1-2*(x*x+z*z),2*(y*z-x*w)],
        [2*(x*z-y*w),2*(y*z+x*w),1-2*(x*x+y*y)]])


def _step(state,h,force,moment,tensor,inverse,mass,gravity,body_force,*,moment_at_s=None,force_at_s=None,start_s=0.,extra_wrench=None,extra_wrench_at_s=None):
    def derivative(y,time):
        w=y[4:7];applied=force_at_s(time) if force_at_s is not None else force;torque=moment_at_s(time) if moment_at_s is not None else moment
        if extra_wrench is not None:
            df,dm,_=extra_wrench(y);applied=applied+df;torque=torque+dm
        if extra_wrench_at_s is not None:
            df,dm,_=extra_wrench_at_s(time,y);applied=applied+df;torque=torque+dm
        f=rotation_matrix(y[:4])@applied if body_force else applied
        return np.r_[quaternion_derivative(y[:4],w),inverse@(torque-np.cross(w,tensor@w)),y[10:13],f/mass+gravity]
    with np.errstate(over='raise',invalid='raise',divide='raise'):
        k1=derivative(state,start_s);s2=state+h*k1/2;k2=derivative(s2,start_s+h/2);s3=state+h*k2/2;k3=derivative(s3,start_s+h/2);s4=state+h*k3;k4=derivative(s4,start_s+h)
        value=state+h*(k1+2*k2+2*k3+k4)/6;norm=np.linalg.norm(value[:4])
        if not np.all(np.isfinite(value)) or not math.isfinite(norm) or norm==0:raise ValueError('6-DOF integration diverged; reduce the step or review the wrench')
        value[:4]/=norm
        rotation=h*max(np.linalg.norm(y[4:7]) for y in (state,s2,s3,s4,value))
    return value,float(rotation)


def _sample(y,time,mass,tensor,g):
    rotation=rotation_matrix(y[:4]);w=y[4:7];p=y[7:10];v=y[10:13];momentum=tensor@w
    return {'time_s':float(time),'orientation_wxyz':y[:4].tolist(),'body_rate_rad_s':w.tolist(),
        'cg_position_ned_m':p.tolist(),'velocity_ned_m_s':v.tolist(),
        'mechanical_energy_j':float(.5*mass*np.dot(v,v)+.5*np.dot(w,momentum)-mass*g*p[2]),
        'ned_angular_momentum_about_cg_kg_m2_s':(rotation@momentum).tolist()}


def assess_six_dof(request,*,context=None):
    doc,d,source,tensor=_inputs(request);inverse=np.linalg.inv(tensor);props=source['report']['mass_properties'];mass=props['total_mass_kg']
    if d['schema_version'] == 10:
        from .physical_trajectory import assess_physical_trajectory
        return assess_physical_trajectory(request,doc,d,source,tensor,context=context)
    if d['schema_version'] in (3,4,5,6,7,8,9):
        from .controlled_trajectory import assess_controlled_trajectory
        return assess_controlled_trajectory(request,doc,d,source,tensor,context=context)
    segments=d['segments'];assembly=None
    if d['schema_version']==2:
        from .prescribed_loads import assemble_point_loads
        segments,assembly=assemble_point_loads(d,props['center_of_mass_m'])
    coarse=np.array(d['initial_orientation_wxyz']+d['initial_body_rate_rad_s']+d['initial_cg_position_ned_m']+d['initial_velocity_ned_m_s'],dtype=float)
    coarse[:4]/=np.linalg.norm(coarse[:4]);fine=coarse.copy();gravity=np.array([0.,0.,d['gravity_m_s2']])
    samples=[_sample(coarse,0,mass,tensor,d['gravity_m_s2'])];rate_error=angle_error=position_error=velocity_error=step_rotation=0.;time=0.;done=0
    count=sum(math.ceil(s['duration_s']/d['step_s']) for s in segments)
    for segment in segments:
        n=math.ceil(segment['duration_s']/d['step_s']);h=segment['duration_s']/n;start=time
        force=np.array(segment['force_n'],dtype=float);moment=np.array(segment['moment_nm'],dtype=float)
        args=(force,moment,tensor,inverse,mass,gravity,d['force_frame']=='body_frd')
        for i in range(n):
            if context is not None:context.checkpoint()
            coarse,rotation=_step(coarse,h,*args);fine,_=_step(fine,h/2,*args);fine,_=_step(fine,h/2,*args)
            rate_error=max(rate_error,float(np.linalg.norm(coarse[4:7]-fine[4:7])));angle_error=max(angle_error,_distance(coarse[:4],fine[:4]))
            position_error=max(position_error,float(np.linalg.norm(coarse[7:10]-fine[7:10])));velocity_error=max(velocity_error,float(np.linalg.norm(coarse[10:13]-fine[10:13])))
            step_rotation=max(step_rotation,rotation);time=start+(i+1)*h;done+=1;samples.append(_sample(coarse,time,mass,tensor,d['gravity_m_s2']))
            if context is not None and (done%50==0 or done==count):context.progress(.1+.75*done/count,'Integrating captured force/moment segments and checking half steps')
    resolved=(rate_error<=d['rate_tolerance_rad_s'] and angle_error<=d['attitude_tolerance_rad'] and position_error<=d['position_tolerance_m'] and
        velocity_error<=d['velocity_tolerance_m_s'] and step_rotation<=STEP_ROTATION_LIMIT_RAD)
    no_moment=all(not any(s['moment_nm']) for s in segments);free=no_moment and all(not any(s['force_n']) for s in segments)
    first=samples[0];last=samples[-1]
    quantities={'duration':quantity(time,'s'),'final_speed':quantity(float(np.linalg.norm(coarse[10:13])),'m/s'),
        'final_body_rate':quantity(last['body_rate_rad_s'],'rad/s','body_frd')}
    for i,axis in enumerate(('north','east','down')):
        quantities['final_cg_'+axis]=quantity(last['cg_position_ned_m'][i],'m')
        quantities['final_velocity_'+axis]=quantity(last['velocity_ned_m_s'][i],'m/s')
    warnings=['Prescribed non-gravity forces and net CG moments with fixed mass/inertia; no aero/propulsion/actuator provider or control law is inferred.',
        'Local NED is an inertial flat-frame approximation with constant declared gravity. Source flight conditions are provenance, not automatic force/lapse inputs.',
        'No ground contact, collision, terrain, geographic navigation or flight qualification. Numerical resolution is a diagnostic, not an error certificate.']
    if not resolved:warnings.append('Numerical resolution unresolved; all trajectory samples remain diagnostic. Reduce step_s and review the inputs.')
    report={'format':'prism-six-dof','format_version':1,'model_version':2 if assembly is not None else MODEL_VERSION,'input_fingerprint':request.input_fingerprint,
        'project_id':doc['project_id'],'configuration':doc['aircraft']['configuration'],'definition':d,
        'frames':{'translation':'local_ned','position':'aggregate_cg_from_declared_local_origin','orientation':'active_body_to_local_ned_wxyz','body':'body_frd'},
        'source_mass':{'request_id':source['request']['request_id'],'input_fingerprint':AnalysisRequest.from_document(source['request']).input_fingerprint,
            'pins':deepcopy(doc['settings']['source_mass']['pins']),'mass_properties':deepcopy(props),'screening_status':source['report']['screening_status']},
        'screening_status':'resolved' if resolved else 'attention','quantities':quantities,'samples':samples,
        'numerics':{'status':'resolved' if resolved else 'unresolved','method':'RK4; normalized active quaternion; segment boundaries; aligned half steps',
            'coarse_steps':count,'refined_steps':2*count,'max_rate_difference_rad_s':rate_error,'max_attitude_difference_rad':angle_error,
            'max_position_difference_m':position_error,'max_velocity_difference_m_s':velocity_error,'max_step_rotation_rad':step_rotation,'step_rotation_limit_rad':STEP_ROTATION_LIMIT_RAD},
        'conservation':{'mechanical_energy_applicable':free,'max_mechanical_energy_drift_j':max(abs(s['mechanical_energy_j']-first['mechanical_energy_j']) for s in samples) if free else None,
            'cg_angular_momentum_applicable':no_moment,'max_ned_cg_angular_momentum_drift_kg_m2_s':max(math.dist(s['ned_angular_momentum_about_cg_kg_m2_s'],first['ned_angular_momentum_about_cg_kg_m2_s']) for s in samples) if no_moment else None},
        'warnings':warnings,'engineering_validity':'not_assessed','design_feedback':'not_applied'}
    if assembly is not None:report["load_assembly"]=assembly
    json.dumps(report,allow_nan=False);return report


def six_dof_csv(report):
    stream=StringIO(newline='');writer=csv.writer(stream,lineterminator='\n')
    controlled=report['model_version']>=3
    dynamic=report['model_version']>=4
    power_key='air_relative_provider_power_w' if report['model_version']>=5 else 'air_relative_drag_power_w'
    extra_headers=['actuator_mx_nm','actuator_my_nm','actuator_mz_nm','net_mx_nm','net_my_nm','net_mz_nm',
        'raw_mx_nm','raw_my_nm','raw_mz_nm','limited_mx_nm','limited_my_nm','limited_mz_nm','attitude_error_rad','controller_update','load_segment','terminal_tracking'] if controlled else []
    if dynamic:extra_headers+=['provider_fx_body_n','provider_fy_body_n','provider_fz_body_n','provider_mx_cg_body_nm','provider_my_cg_body_nm','provider_mz_cg_body_nm',power_key]
    allocated=report['model_version']==9
    if allocated:
        extra_headers += ['actuator_fx_body_n','actuator_fy_body_n','actuator_fz_body_n',
            'torque_residual_x_nm','torque_residual_y_nm','torque_residual_z_nm']
        extra_headers += [f'channel_{i}_force_n' for i in range(len(report['force_channel_ids']))]
        extra_headers += [f'channel_{i}_target_n' for i in range(len(report['force_channel_ids']))]
    if report['model_version']==10:
        extra_headers += ['actuator_fx_body_n','actuator_fy_body_n','actuator_fz_body_n','torque_residual_x_nm','torque_residual_y_nm','torque_residual_z_nm']
        extra_headers += [f'channel_{i}_position_rad' for i in range(len(report['actuator_channel_ids']))]
        extra_headers += [f'channel_{i}_target_rad' for i in range(len(report['actuator_channel_ids']))]
    writer.writerow(['time_s','qw','qx','qy','qz','p_rad_s','q_rad_s','r_rad_s','cg_north_m','cg_east_m','cg_down_m',
        'vn_m_s','ve_m_s','vd_m_s','mechanical_energy_j','numerical_status']+extra_headers)
    for s in report['samples']:writer.writerow([s['time_s'],*s['orientation_wxyz'],*s['body_rate_rad_s'],*s['cg_position_ned_m'],
        *s['velocity_ned_m_s'],s['mechanical_energy_j'],report['numerics']['status'],
        *([*s['actuator_torque_nm'],*s['net_moment_about_cg_body_nm'],*s['raw_command_nm'],*s['limited_command_nm'],s['attitude_error_rad'],s['controller_update'],s['load_segment'],report['tracking']['status']] if controlled else []),
        *([*s['provider_force_body_n'],*s['provider_moment_about_cg_body_nm'],s[power_key]] if dynamic else []),
        *([*s['actuator_force_body_n'],*s['torque_demand_residual_nm'],*s['force_channel_values_n'],*s['force_channel_target_n']] if allocated else []),
        *([*s['actuator_force_body_n'],*s['torque_demand_residual_nm'],*s['actuator_positions_rad'],*s['actuator_targets_rad']] if report['model_version']==10 else [])])
    return stream.getvalue()


class SixDOFAdapter:
    capabilities=AdapterCapabilities('prism.six-dof','1.0.0',('six_dof',),setting_types=(('source_mass','object'),('six_dof_definition','object'),('review_confirmed','boolean')),
        required_settings=('source_mass','six_dof_definition','review_confirmed'))
    def availability(self):return {'available':True,'reason':'Captured fixed-mass 6-DOF with prescribed loads, declared point drag and optional ideal attitude feedback'}
    def verify_cached_run(self,directory):return read_six_dof_run(directory)
    def execute_job(self,request,directory,context):
        context.progress(.05,'Verifying frozen mass and wrench definition');report=assess_six_dof(request,context=context)
        context.checkpoint();return self._write(request,directory,report)
    def execute(self,request,directory):return self._write(request,directory,assess_six_dof(request))
    def _write(self,request,directory,report):
        root=Path(directory);(root/'six-dof.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        (root/'six-dof.csv').write_text(six_dof_csv(report),encoding='utf-8',newline='')
        artifacts=[{'id':str(uuid4()),'path':name,'media_type':kind,'sha256':_hash(root/name)} for name,kind in [('six-dof.json','application/json'),('six-dof.csv','text/csv')]]
        return result_document(request,'succeeded',quantities=report['quantities'],artifacts=artifacts,warnings=report['warnings'])


def read_six_dof_run(directory):
    root=Path(directory).expanduser().resolve();request=AnalysisRequest.from_document(_json_bytes((root/'request.json').read_bytes()))
    result=_json_bytes((root/'result.json').read_bytes());validate_result(result,request,root)
    if result['status']!='succeeded':raise ValueError('6-DOF experiment did not succeed')
    artifacts=result['artifacts']
    if len(artifacts)!=2 or {Path(a['path']).name for a in artifacts}!={'six-dof.json','six-dof.csv'}:raise ValueError('Missing or ambiguous 6-DOF artifacts')
    paths={Path(a['path']).name:root/a['path'] for a in artifacts};report=_json_bytes(paths['six-dof.json'].read_bytes())
    expected=assess_six_dof(request);computed={'samples','numerics','conservation','quantities'}
    if 'load_assembly' in expected:computed.add('load_assembly')
    if expected['model_version']>=3:computed.update(('controller_updates','tracking','actuator_activity'))
    metadata_match=isinstance(report,dict) and set(report)==set(expected) and all(report[k]==v for k,v in expected.items() if k not in computed)
    if (not metadata_match or not all(_numeric_equivalent(report[k],expected[k]) for k in computed) or result['quantities']!=report['quantities'] or result['warnings']!=report['warnings'] or
        paths['six-dof.csv'].read_bytes()!=six_dof_csv(report).encode('utf-8')):raise ValueError('6-DOF report differs from frozen input semantics')
    return {'status':'verified','directory':str(root),'request':request.to_document(),'result':result,'report':report}


def format_six_dof(report):
    last=report['samples'][-1]
    return '\n'.join([f"Configuration: {report['configuration']['name']}",f"Numerical status: {report['numerics']['status']}",
        f"Frozen mass request: {report['source_mass']['request_id']}",f"Mass-source screening: {report['source_mass']['screening_status']} (separate)",
        'CG position and velocity: local North/East/Down; quaternion: active body FRD to local NED',
        f"Final CG position [m]: {last['cg_position_ned_m']}",f"Final velocity [m/s]: {last['velocity_ned_m_s']}",
        f"Final quaternion: {last['orientation_wxyz']}",
        *([f"Terminal attitude tracking: {report['tracking']['status']} (end sample only; no position/altitude control)"] if 'tracking' in report else []),'Engineering validity: not assessed; design feedback: not applied',
        *([f"Force channels in CSV order: {report['force_channel_ids']}",f"Final actuator force [N, body FRD]: {last['actuator_force_body_n']}",
           f"Unmet limited torque demand [N*m, body FRD]: {last['torque_demand_residual_nm']}"] if report['model_version']==9 else []),
        *([f"Angle channels in CSV order: {report['actuator_channel_ids']}",f"Final actuator positions [rad]: {last['actuator_positions_rad']}",
           f"Unmet limited torque demand [N*m, body FRD]: {last['torque_demand_residual_nm']}",
           f"Initial local moment Jacobian rank: {report['controller_updates'][0]['local_authority']['local_rank']} (not a reachable authority envelope)"] if report['model_version']==10 else []),
        *([f"Final provider force [N, body FRD]: {last['provider_force_body_n']}",f"Final provider CG moment [N*m, body FRD]: {last['provider_moment_about_cg_body_nm']}",'Declared force providers; parameters require review and calibration.' if report['model_version']>=5 else 'Declared uniform-air isotropic drag; parameters require review and calibration.'] if 'force_model' in report else []),
        '', *(['Assembled body loads about captured CG:',json.dumps(report['load_assembly'],indent=2)] if 'load_assembly' in report else []),
        '', 'Captured experiment inputs (editor is the next-run draft):',json.dumps(report['definition'],indent=2),'',*report['warnings']])
