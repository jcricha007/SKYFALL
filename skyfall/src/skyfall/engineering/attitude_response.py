"""Captured constant-inertia, prescribed-CG-moment rotational response.

I w_dot = M - w cross (I w); q_dot = 0.5 q Hamilton (0,w).
Quaternion is scalar-first, active body-to-initial-reference. This is a
rotational plant experiment, not a six-DOF aircraft or actuator simulation.
See docs/ATTITUDE_RESPONSE.md for equations, reference and numerical scope.
"""
from copy import deepcopy
import csv
from io import StringIO
import json
import math
from pathlib import Path
from uuid import uuid4

import numpy as np

from .analysis_contracts import AdapterCapabilities, AnalysisRequest, quantity, result_document, validate_result
from .analysis_history import _hash
from .conventions.frames import RigidTransform
from .tvc_assessment import capture_mass_source, verify_mass_source, _json_bytes

MODEL_VERSION=1
MAX_STEPS=2000
MAX_SEGMENTS=32
MAX_DURATION_S=30.
STEP_ROTATION_LIMIT_RAD=.25


def draft_attitude_definition():
    return {'schema_version':1,'description':'Review fixed layout inertia and prescribed net moments; no actuator authority is inferred',
        'moment_reference':'aggregate_center_of_mass','moment_frame':'body_frd',
        'orientation_convention':'active_body_to_initial_reference_wxyz',
        'initial_orientation_wxyz':[1.,0.,0.,0.],'initial_body_rate_rad_s':[0.,0.,0.],
        'step_s':.01,'rate_tolerance_rad_s':1e-6,'attitude_tolerance_rad':1e-6,
        'segments':[{'duration_s':.5,'moment_nm':[0.,1.,0.]},{'duration_s':.5,'moment_nm':[0.,-1.,0.]}]}


def _number(value, name, *, positive=False):
    if type(value) not in (int,float) or not math.isfinite(value) or (positive and value<=0):
        raise ValueError(name+' requires a finite '+('positive ' if positive else '')+'number')
    return value


def _vector(value, size, name):
    if not isinstance(value,list) or len(value)!=size:raise ValueError(name+' requires '+str(size)+' components')
    for v in value:_number(v,name)


def validate_attitude_definition(document):
    if (not isinstance(document,dict) or set(document)!=set(draft_attitude_definition()) or
        type(document['schema_version']) is not int or document['schema_version']!=1 or
        not isinstance(document['description'],str) or not 1<=len(document['description'])<=4096 or
        document['moment_reference']!='aggregate_center_of_mass' or document['moment_frame']!='body_frd' or
        document['orientation_convention']!='active_body_to_initial_reference_wxyz'):
        raise ValueError('Attitude definition requires schema 1, net CG moments in body_frd and the explicit active quaternion convention')
    _vector(document['initial_orientation_wxyz'],4,'initial quaternion')
    if not math.isclose(math.hypot(*document['initial_orientation_wxyz']),1.,rel_tol=0,abs_tol=1e-10):
        raise ValueError('Initial quaternion must have unit length')
    _vector(document['initial_body_rate_rad_s'],3,'initial body rate')
    for key in ('step_s','rate_tolerance_rad_s','attitude_tolerance_rad'):_number(document[key],key,positive=True)
    if document['step_s']<1e-6:raise ValueError('Step must be at least 1e-6 s')
    if not 1e-12<=document['rate_tolerance_rad_s']<=1 or not 1e-12<=document['attitude_tolerance_rad']<=.1:
        raise ValueError('Refinement tolerances must be within the documented numerical bounds')
    segments=document['segments']
    if not isinstance(segments,list) or not 1<=len(segments)<=MAX_SEGMENTS:raise ValueError('Require 1–32 explicit moment segments')
    total=0.;steps=0
    for segment in segments:
        if not isinstance(segment,dict) or set(segment)!={'duration_s','moment_nm'}:raise ValueError('Each segment requires duration_s and moment_nm')
        duration=_number(segment['duration_s'],'segment duration',positive=True)
        _vector(segment['moment_nm'],3,'body moment');total+=duration
        if duration<1e-6 or duration>MAX_DURATION_S or total>MAX_DURATION_S:raise ValueError('Segment durations must be at least 1e-6 s, with total duration at most 30 s')
        steps+=math.ceil(duration/document['step_s'])
    if steps>MAX_STEPS:raise ValueError('Attitude request exceeds 2000 coarse steps')
    return deepcopy(document)


def captured_attitude_request(source,definition,*,confirmed=False):
    if confirmed is not True:raise ValueError('Confirm fixed layout inertia, body axes, initial reference and prescribed net CG moments')
    definition=validate_attitude_definition(definition)
    capture=deepcopy(source) if isinstance(source,dict) else capture_mass_source(source)
    details=verify_mass_source(capture);document=deepcopy(details['request'])
    document.update(request_id=str(uuid4()),adapter_id=AttitudeAdapter.capabilities.id,adapter_version=AttitudeAdapter.capabilities.version,
        operation='attitude_response',settings={'source_mass':capture,'attitude_definition':definition,'review_confirmed':True})
    request=AnalysisRequest.from_document(document)
    _inputs(request)  # Validate frozen context and inertia, without integrating on the UI thread.
    return request


def _inputs(request):
    d=request.to_document()
    if (d['adapter_id']!=AttitudeAdapter.capabilities.id or d['adapter_version']!=AttitudeAdapter.capabilities.version or
        d['operation']!='attitude_response' or set(d['settings'])!={'source_mass','attitude_definition','review_confirmed'} or
        d['settings']['review_confirmed'] is not True):raise ValueError('Unsupported captured attitude request')
    definition=validate_attitude_definition(d['settings']['attitude_definition']);source=verify_mass_source(d['settings']['source_mass'])
    for field in ('project_id','configuration_id','source_revision','aircraft','geometry','operating_conditions','parameter_convention'):
        if d[field]!=source['request'][field]:raise ValueError('Attitude context differs from frozen mass source: '+field)
    props=source['report']['mass_properties']
    if (source['report']['mass_basis']!='layout' or not props or props['frame']!='body_frd' or
        props['tensor_reference']!='aggregate_center_of_mass'):
        raise ValueError('Attitude response requires a captured body-frame layout tensor about aggregate CG')
    tensor=np.array(props['inertia_tensor_kg_m2'],dtype=float)
    if tensor.shape!=(3,3) or not np.all(np.isfinite(tensor)) or not np.allclose(tensor,tensor.T,rtol=0,atol=1e-12):
        raise ValueError('Attitude inertia must be finite and symmetric')
    eigen=np.linalg.eigvalsh(tensor)
    if eigen[0]<=0 or eigen[-1]/eigen[0]>1e8:raise ValueError('Attitude inertia must be positive definite with condition number at most 1e8')
    return d,definition,source,tensor


def angular_acceleration(tensor,rate,moment):
    """Euler equation in the captured body axes, retaining all cross terms."""
    return np.linalg.solve(tensor,np.asarray(moment)-np.cross(rate,tensor@rate))


def quaternion_derivative(q,rate):
    w=np.asarray(rate);s=q[0];v=np.asarray(q[1:])
    return .5*np.r_[-np.dot(v,w),s*w+np.cross(v,w)]


def _step(state,h,moment,tensor,inverse):
    def derivative(y):
        w=y[4:]
        return np.r_[quaternion_derivative(y[:4],w),inverse@(moment-np.cross(w,tensor@w))]
    with np.errstate(over='raise',invalid='raise',divide='raise'):
        k1=derivative(state);s2=state+h*k1/2;k2=derivative(s2)
        s3=state+h*k2/2;k3=derivative(s3);s4=state+h*k3;k4=derivative(s4)
        value=state+h*(k1+2*k2+2*k3+k4)/6
        norm=np.linalg.norm(value[:4])
        if not np.all(np.isfinite(value)) or not math.isfinite(norm) or norm==0:raise ValueError('Attitude integration diverged; reduce the step or review the inputs')
        value[:4]/=norm
        step_rotation=h*max(np.linalg.norm(s[4:]) for s in (state,s2,s3,s4,value))
    return value,float(step_rotation)


def _distance(q,r):
    # Antipodal quaternions describe the same attitude. atan2 avoids acos's
    # loss of precision when comparing nearly identical orientations.
    if np.dot(q,r)<0:r=-r
    return float(4*math.atan2(np.linalg.norm(q-r),np.linalg.norm(q+r)))


def _sample(state,time,tensor):
    q=state[:4];w=state[4:];momentum=tensor@w
    rotation=RigidTransform(quaternion_wxyz=tuple(q)).rotation
    return {'time_s':float(time),'orientation_wxyz':q.tolist(),'body_rate_rad_s':w.tolist(),
        'rotational_energy_j':float(.5*np.dot(w,momentum)),
        'reference_angular_momentum_kg_m2_s':(rotation@momentum).tolist()}


def assess_attitude(request,*,context=None):
    d,definition,source,tensor=_inputs(request);inverse=np.linalg.inv(tensor)
    coarse=np.array(definition['initial_orientation_wxyz']+definition['initial_body_rate_rad_s'],dtype=float)
    coarse[:4]/=np.linalg.norm(coarse[:4]);fine=coarse.copy()
    samples=[_sample(coarse,0,tensor)];max_rate_error=0.;max_angle_error=0.;max_step_rotation=0.;time=0.
    count=sum(math.ceil(s['duration_s']/definition['step_s']) for s in definition['segments']);done=0
    for index,segment in enumerate(definition['segments']):
        n=math.ceil(segment['duration_s']/definition['step_s']);h=segment['duration_s']/n
        start=time;moment=np.asarray(segment['moment_nm'],dtype=float)
        for step in range(n):
            if context is not None:context.checkpoint()
            coarse,rotation=_step(coarse,h,moment,tensor,inverse)
            fine,_=_step(fine,h/2,moment,tensor,inverse);fine,_=_step(fine,h/2,moment,tensor,inverse)
            max_step_rotation=max(max_step_rotation,rotation)
            max_rate_error=max(max_rate_error,float(np.linalg.norm(coarse[4:]-fine[4:])))
            max_angle_error=max(max_angle_error,_distance(coarse[:4],fine[:4]))
            time=start+(step+1)*h;samples.append(_sample(coarse,time,tensor));done+=1
            if context is not None and (done%50==0 or done==count):context.progress(.1+.75*done/count,'Integrating prescribed moments and checking half steps')
    resolved=(max_rate_error<=definition['rate_tolerance_rad_s'] and max_angle_error<=definition['attitude_tolerance_rad'] and
              max_step_rotation<=STEP_ROTATION_LIMIT_RAD)
    torque_free=all(not any(s['moment_nm']) for s in definition['segments'])
    first=samples[0];energy_drift=max(abs(s['rotational_energy_j']-first['rotational_energy_j']) for s in samples)
    momentum_drift=max(math.dist(s['reference_angular_momentum_kg_m2_s'],first['reference_angular_momentum_kg_m2_s']) for s in samples)
    q={'duration':quantity(time,'s'),'final_body_rate':quantity(samples[-1]['body_rate_rad_s'],'rad/s','body_frd'),
       'final_rotational_energy':quantity(samples[-1]['rotational_energy_j'],'J'),
       'max_refinement_rate_difference':quantity(max_rate_error,'rad/s'),'max_refinement_attitude_difference':quantity(max_angle_error,'rad')}
    warnings=['Prescribed net CG moments with fixed layout inertia; no actuator/TVC authority, aerodynamic derivatives, translation or control law is inferred.',
        'Reference axes are an inertial mathematical frame aligned with body FRD at identity; they are not Earth/NED axes. Source operating conditions are provenance only.',
        'Half-step agreement and sampling guard are numerical diagnostics, not physical validation, an error bound or a stability/controllability certificate.']
    if not resolved:warnings.append('Numerical resolution unresolved: reduce step_s and rerun; coarse samples remain diagnostic only.')
    report={'format':'prism-attitude-response','format_version':1,'model_version':MODEL_VERSION,'input_fingerprint':request.input_fingerprint,
        'project_id':d['project_id'],'configuration':d['aircraft']['configuration'],'definition':definition,
        'source_mass':{'request_id':source['request']['request_id'],'input_fingerprint':AnalysisRequest.from_document(source['request']).input_fingerprint,
            'pins':deepcopy(d['settings']['source_mass']['pins']),
            'mass_properties':deepcopy(source['report']['mass_properties']),'screening_status':source['report']['screening_status']},
        'screening_status':'resolved' if resolved else 'attention','quantities':q,'samples':samples,
        'numerics':{'method':'RK4; normalized active wxyz; segment-boundary steps; aligned half-step comparison',
            'status':'resolved' if resolved else 'unresolved','coarse_steps':count,'refined_steps':2*count,
            'max_step_rotation_rad':max_step_rotation,'step_rotation_limit_rad':STEP_ROTATION_LIMIT_RAD,
            'max_rate_difference_rad_s':max_rate_error,'max_attitude_difference_rad':max_angle_error},
        'conservation':{'applicable':torque_free,'max_absolute_energy_drift_j':energy_drift if torque_free else None,
            'max_reference_momentum_vector_drift_kg_m2_s':momentum_drift if torque_free else None},
        'warnings':warnings,'engineering_validity':'not_assessed','design_feedback':'not_applied'}
    json.dumps(report,allow_nan=False);return report


def attitude_csv(report):
    stream=StringIO(newline='');writer=csv.writer(stream,lineterminator='\n')
    writer.writerow(['time_s','qw','qx','qy','qz','p_rad_s','q_rad_s','r_rad_s','energy_j','reference_hx_kg_m2_s','reference_hy_kg_m2_s','reference_hz_kg_m2_s','numerical_status'])
    for s in report['samples']:writer.writerow([s['time_s'],*s['orientation_wxyz'],*s['body_rate_rad_s'],s['rotational_energy_j'],*s['reference_angular_momentum_kg_m2_s'],report['numerics']['status']])
    return stream.getvalue()


class AttitudeAdapter:
    capabilities=AdapterCapabilities('prism.attitude-response','1.0.0',('attitude_response',),
        setting_types=(('source_mass','object'),('attitude_definition','object'),('review_confirmed','boolean')),
        required_settings=('source_mass','attitude_definition','review_confirmed'))
    def availability(self):return {'available':True,'reason':'Captured prescribed-CG-moment rotational response'}
    def verify_cached_run(self,directory):return read_attitude_run(directory)
    def execute_job(self,request,directory,context):
        context.progress(.05,'Verifying frozen inertia');report=assess_attitude(request,context=context)
        context.checkpoint();return self._write(request,directory,report)
    def execute(self,request,directory):return self._write(request,directory,assess_attitude(request))
    def _write(self,request,directory,report):
        root=Path(directory)
        (root/'attitude-response.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        (root/'attitude-response.csv').write_text(attitude_csv(report),encoding='utf-8',newline='')
        artifacts=[{'id':str(uuid4()),'path':name,'media_type':kind,'sha256':_hash(root/name)} for name,kind in
            [('attitude-response.json','application/json'),('attitude-response.csv','text/csv')]]
        return result_document(request,'succeeded',quantities=report['quantities'],artifacts=artifacts,warnings=report['warnings'])


def _numeric_equivalent(actual,expected):
    """Bound roundoff from different BLAS/platforms, retaining exact structure."""
    if type(actual) is not type(expected):return False
    if isinstance(expected,float):return math.isfinite(actual) and math.isclose(actual,expected,abs_tol=1e-12,rel_tol=2e-12)
    if isinstance(expected,dict):return set(actual)==set(expected) and all(_numeric_equivalent(actual[k],v) for k,v in expected.items())
    if isinstance(expected,list):return len(actual)==len(expected) and all(_numeric_equivalent(a,b) for a,b in zip(actual,expected))
    return actual==expected


def read_attitude_run(directory):
    root=Path(directory).expanduser().resolve();request=AnalysisRequest.from_document(_json_bytes((root/'request.json').read_bytes()))
    result=_json_bytes((root/'result.json').read_bytes());validate_result(result,request,root)
    if result['status']!='succeeded':raise ValueError('Attitude response did not succeed')
    artifacts=result['artifacts']
    if len(artifacts)!=2 or {Path(a['path']).name for a in artifacts}!={'attitude-response.json','attitude-response.csv'}:raise ValueError('Missing or ambiguous attitude artifacts')
    paths={Path(a['path']).name:root/a['path'] for a in artifacts};report=_json_bytes(paths['attitude-response.json'].read_bytes())
    expected=assess_attitude(request);computed={'samples','numerics','quantities','conservation'}
    metadata_match=isinstance(report,dict) and set(report)==set(expected) and all(report[k]==v for k,v in expected.items() if k not in computed)
    if (not metadata_match or not all(_numeric_equivalent(report[k],expected[k]) for k in computed) or result['quantities']!=report['quantities'] or result['warnings']!=report['warnings'] or
        paths['attitude-response.csv'].read_bytes()!=attitude_csv(report).encode('utf-8')):raise ValueError('Attitude report differs from frozen input semantics')
    return {'status':'verified','directory':str(root),'request':request.to_document(),'result':result,'report':report}


def format_attitude(report):
    last=report['samples'][-1]
    return '\n'.join([f"Configuration: {report['configuration']['name']}",f"Numerical status: {report['numerics']['status']}",
        f"Frozen mass request: {report['source_mass']['request_id']}",
        f"Mass-source screening: {report['source_mass']['screening_status']} (separate from numerical status)",
        'Engineering validity: not assessed; design feedback: not applied', 'Axes: roll X / pitch Y / yaw Z; full inertia about aggregate CG',
        'Orientation: active body-to-initial-reference quaternion (w,x,y,z)',f"Final quaternion: {last['orientation_wxyz']}",
        f"Final body rate [rad/s]: {last['body_rate_rad_s']}",f"Coarse steps: {report['numerics']['coarse_steps']}",
        f"Maximum refinement differences: {report['numerics']['max_rate_difference_rad_s']:.6g} rad/s; {report['numerics']['max_attitude_difference_rad']:.6g} rad",
        '', 'Captured experiment inputs (editor is the next-run draft):',
        f"Initial quaternion: {report['definition']['initial_orientation_wxyz']}",
        f"Initial body rate [rad/s]: {report['definition']['initial_body_rate_rad_s']}",
        *[f"Segment {index+1}: {segment['duration_s']} s; net CG moment [N*m, body_frd]: {segment['moment_nm']}" for index,segment in enumerate(report['definition']['segments'])],
        '',*report['warnings']])
