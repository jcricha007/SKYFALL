"""Captured scalar-axis TVC screening anchored to a verified mass/layout run.

Preserves tvc_sizing MODEL_VERSION=2. No control law, trajectory, native runtime,
physical qualification, geometry feedback or live layout reads in evaluation.
"""
from copy import deepcopy
import csv
import hashlib
from io import StringIO
import json
import math
from pathlib import Path
import tempfile
from uuid import uuid4

import numpy as np

from .analysis_contracts import AdapterCapabilities, AnalysisRequest, quantity, result_document, validate_result
from .analysis_history import _hash
from .atmosphere import STANDARD_GRAVITY_M_S2
from .mass_sizing import read_sizing_run
from .ntop_handoff import _unique
from .project_bundle import _safe_name
from .tvc_sizing import compute_vane_sizing_external, compute_vane_sizing_internal, MODEL_VERSION

FORMAT='prism-tvc-assessment'
MAX_SOURCE_BYTES=32*1024*1024
MODEL_COUPLING_LIMIT=1e-6
AXIS_OFFSET_LIMIT_M=1e-6


def draft_tvc_definition():
    return {'schema_version':1,'description':'Review single-engine plume, vane model and assumed effectiveness before running',
        'configuration':'internal','plume_engine_count':1,'moment_arm_source':'captured_layout_gimbal',
        'theta_max_rad':math.radians(10),'correction_time_s':1.,'bench_thrust_n':100.,'installed_thrust_factor':.8,
        'duct_diameter_m':.1,'deflection_rad':math.radians(20),'moment_safety_factor':1.5,'vane_effectiveness':.65,
        'max_blockage_fraction':.3,'minimum_control_twr':1.,'pitch_disturbance_nm':0.,'yaw_disturbance_nm':0.,
        'roll_disturbance_nm':0.,'roll_arm_m':.03,'roll_correction_rad':math.radians(5),'roll_correction_time_s':1.,
        'combine_axes':False}


def validate_definition(document):
    expected=set(draft_tvc_definition())
    if (not isinstance(document,dict) or set(document)!=expected or type(document['schema_version']) is not int or
        document['schema_version']!=1 or not isinstance(document['description'],str) or not 1<=len(document['description'])<=4096 or
        document['configuration'] not in ('internal','external') or type(document['plume_engine_count']) is not int or
        document['plume_engine_count']!=1 or document['moment_arm_source']!='captured_layout_gimbal' or type(document['combine_axes']) is not bool):
        raise ValueError('TVC definition requires schema 1, explicit single-engine plume and captured-layout force point')
    numeric=expected-{'schema_version','description','configuration','plume_engine_count','moment_arm_source','combine_axes'}
    zero={'theta_max_rad','roll_correction_rad','pitch_disturbance_nm','yaw_disturbance_nm','roll_disturbance_nm'}
    for key in numeric:
        value=document[key]
        if type(value) not in (int,float) or not math.isfinite(value) or value<0 or (key not in zero and value==0):
            raise ValueError('TVC '+key+' must be a finite '+('nonnegative' if key in zero else 'positive')+' number')
    for key in ('installed_thrust_factor','vane_effectiveness','max_blockage_fraction'):
        if document[key]>1:raise ValueError(key+' cannot exceed one')
    if not 0<document['deflection_rad']<math.pi/2:raise ValueError('Vane deflection must be between zero and pi/2 radians')
    if max(document['theta_max_rad'],document['roll_correction_rad'])>math.pi:raise ValueError('Correction angles cannot exceed pi radians')
    if document['moment_safety_factor']<1:raise ValueError('Moment safety factor must be at least one')
    if document['roll_arm_m']>document['duct_diameter_m']/2:raise ValueError('Roll arm exceeds duct radius')
    if document['configuration']=='external' and (document['combine_axes'] or document['roll_correction_rad'] or document['roll_disturbance_nm']):
        raise ValueError('External arrangement has no modeled roll authority; set roll demand/disturbance to zero and combine_axes false')
    return deepcopy(document)


def _json_bytes(data):
    value=json.loads(data.decode('utf-8-sig'),object_pairs_hook=_unique)
    json.dumps(value,allow_nan=False)
    return value


def _mass_csv(report):
    stream=StringIO(newline='');writer=csv.writer(stream);writer.writerow(['quantity','value','unit','frame'])
    for key,q in report['quantities'].items():writer.writerow([key,json.dumps(q['value']),q['unit'],q.get('frame','')])
    return stream.getvalue()


def capture_mass_source(directory):
    root=Path(directory).expanduser().resolve();details=read_sizing_run(root)
    artifacts=details['result']['artifacts']
    if len(artifacts)!=2 or {Path(a['path']).name for a in artifacts}!={'mass-sizing.json','mass-sizing.csv'}:
        raise ValueError('TVC source requires the two canonical mass-sizing artifacts')
    names=['request.json','result.json',*(a['path'] for a in artifacts)];files={};total=0
    for name in names:
        _safe_name(name);path=root/name
        if path.is_symlink() or not path.resolve().is_relative_to(root):raise ValueError('Unsafe mass capture path')
        with path.open('rb') as stream:raw=stream.read(MAX_SOURCE_BYTES+1)
        total+=len(raw)
        if total>MAX_SOURCE_BYTES:raise ValueError('Mass source capture exceeds 32 MiB')
        files[name]=raw.decode('utf-8')
    capture={'schema_version':1,'files':files,'pins':{n:hashlib.sha256(v.encode('utf-8')).hexdigest() for n,v in files.items()}}
    frozen=verify_mass_source(capture)
    if any(frozen[key]!=details[key] for key in ('request','result','report')):raise ValueError('Mass source changed during capture')
    return capture


def verify_mass_source(capture):
    if (not isinstance(capture,dict) or set(capture)!={'schema_version','files','pins'} or type(capture['schema_version']) is not int or
        capture['schema_version']!=1 or not isinstance(capture['files'],dict) or len(capture['files'])!=4 or
        not isinstance(capture['pins'],dict) or set(capture['files'])!=set(capture['pins'])):
        raise ValueError('Invalid captured mass source schema/inventory')
    total=0
    with tempfile.TemporaryDirectory(prefix='prism-tvc-source-') as directory:
        root=Path(directory)
        for name,content in capture['files'].items():
            _safe_name(name)
            if not isinstance(content,str):raise ValueError('Captured mass source requires UTF-8 text')
            raw=content.encode('utf-8');total+=len(raw)
            if total>MAX_SOURCE_BYTES or hashlib.sha256(raw).hexdigest()!=capture['pins'][name]:raise ValueError('Mass source pin/size mismatch')
            path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
            if name.endswith('.json'):_json_bytes(raw)
        details=read_sizing_run(root);artifacts=details['result']['artifacts']
        if (len(artifacts)!=2 or {Path(a['path']).name for a in artifacts}!={'mass-sizing.json','mass-sizing.csv'} or
            set(capture['files'])!={'request.json','result.json',*(a['path'] for a in artifacts)}):raise ValueError('Unexpected captured mass artifacts')
        path=next(a['path'] for a in artifacts if Path(a['path']).name=='mass-sizing.csv')
        if capture['files'][path]!=_mass_csv(details['report']):raise ValueError('Captured mass CSV disagrees with its inputs')
        return details


def make_tvc_request(source,definition,*,confirmed=False):
    if confirmed is not True:raise ValueError('Confirm layout coverage, body axes, gimbal force point, plume and TVC assumptions')
    definition=validate_definition(definition)
    capture=deepcopy(source) if isinstance(source,dict) else capture_mass_source(source)
    details=verify_mass_source(capture);document=deepcopy(details['request'])
    if details['report']['mass_basis']!='layout':raise ValueError('TVC requires a captured layout with CG and intrinsic inertia; design mass is insufficient')
    document.update(request_id=str(uuid4()),adapter_id=TVCAdapter.capabilities.id,adapter_version=TVCAdapter.capabilities.version,
        operation='tvc_screening',settings={'source_mass':capture,'tvc_definition':definition,'review_confirmed':True})
    request=AnalysisRequest.from_document(document);assess_tvc(request)
    return request


def assess_tvc(request):
    d=request.to_document()
    if (d['adapter_id']!=TVCAdapter.capabilities.id or d['adapter_version']!=TVCAdapter.capabilities.version or
        d['operation']!='tvc_screening' or set(d['settings'])!={'source_mass','tvc_definition','review_confirmed'} or
        d['settings']['review_confirmed'] is not True):raise ValueError('Unsupported TVC captured request')
    definition=validate_definition(d['settings']['tvc_definition']);source=verify_mass_source(d['settings']['source_mass'])
    for field in ('project_id','configuration_id','source_revision','aircraft','geometry','operating_conditions','parameter_convention'):
        if d[field]!=source['request'][field]:raise ValueError('TVC context differs from captured mass source: '+field)
    mass=source['report'];props=mass['mass_properties']
    if mass['mass_basis']!='layout' or props is None or props['frame']!='body_frd' or props['tensor_reference']!='aggregate_center_of_mass':
        raise ValueError('TVC requires a captured body-frame layout tensor about the aggregate CG')
    tensor=np.array(props['inertia_tensor_kg_m2'],dtype=float)
    if tensor.shape!=(3,3) or not np.all(np.isfinite(tensor)) or not np.allclose(tensor,tensor.T,atol=1e-12,rtol=0) or np.linalg.eigvalsh(tensor)[0]<=0:
        raise ValueError('TVC requires positive-definite finite symmetric inertia')
    # Scalar model 2 cannot discard appreciable products of inertia.
    moments=np.diag(tensor);coupling=max(abs(tensor[i,j])/math.sqrt(moments[i]*moments[j]) for i,j in ((0,1),(0,2),(1,2)))
    # The reviewed captured gimbal is the effective force point, not a pivot
    # that would create a gravity moment about the free aircraft CG.
    vector=props['com_to_gimbal_vector_m'];arm=abs(vector[0]);offset=math.hypot(vector[1],vector[2]);reasons=[]
    if coupling>MODEL_COUPLING_LIMIT:reasons.append('coupled_inertia_requires_full_tensor_dynamics')
    if offset>AXIS_OFFSET_LIMIT_M:reasons.append('force_point_not_on_cg_thrust_axis')
    if arm<=AXIS_OFFSET_LIMIT_M:reasons.append('axial_moment_arm_unavailable')
    engine_count=source['request']['settings']['assessment']['propulsion']['engine_count']
    if engine_count!=1:reasons.append('multi_engine_force_distribution_not_modeled')
    result=None;quantities={};screens={};coverage='blocked' if reasons else 'complete';warnings=[
        'Scalar-axis preliminary TVC sizing only; no coupled/closed-loop flight simulation or hardware qualification.',
        'Thrust, vane effectiveness and disturbances are declared static inputs; no jet-vane CFD or measured-force calibration is inferred.',
        'Source mass screening, TVC model coverage and vane margins are separate. No design values are applied.']
    if not reasons:
        kwargs={'mass_kg':props['total_mass_kg'],'d_m':math.sqrt(sum(v*v for v in vector)),'L_arm_m':arm,
            'I_pitch_kgm2':float(moments[1]),'I_yaw_kgm2':float(moments[2]),
            'theta_max_deg':math.degrees(definition['theta_max_rad']),'t_correct_s':definition['correction_time_s'],
            'thrust_N':definition['bench_thrust_n'],'duct_diameter_m':definition['duct_diameter_m'],
            'delta_deg':math.degrees(definition['deflection_rad']),'SF_moment':definition['moment_safety_factor'],
            'eta_vane':definition['vane_effectiveness'],'g':STANDARD_GRAVITY_M_S2,
            'pitch_disturbance_Nm':definition['pitch_disturbance_nm'],'yaw_disturbance_Nm':definition['yaw_disturbance_nm'],
            'installed_thrust_factor':definition['installed_thrust_factor'],'max_blockage_fraction':definition['max_blockage_fraction'],
            'minimum_control_twr':definition['minimum_control_twr']}
        if definition['configuration']=='internal':
            kwargs.update(I_roll_kgm2=float(moments[0]),roll_arm_m=definition['roll_arm_m'],combine_axes=definition['combine_axes'],
                roll_correction_angle_deg=math.degrees(definition['roll_correction_rad']),roll_correction_time_s=definition['roll_correction_time_s'],
                roll_disturbance_Nm=definition['roll_disturbance_nm'])
            result=compute_vane_sizing_internal(**kwargs);fraction=result['A_frac_worst']
        else:result=compute_vane_sizing_external(**kwargs);fraction=result['A_fraction']
        screens={k:result[k] for k in ('blockage_feasible','twr_feasible')}
        screens['physical_plume_coverage']=fraction<=1
        for name,value,unit in [('required_vane_area',result['A_fin_m2'],'m2'),('projected_vane_area',result['A_projected_m2'],'m2'),
            ('projected_plume_fraction',fraction,'1'),('force_moment_arm',arm,'m'),('effective_static_thrust',result['effective_thrust_N'],'N')]:
            quantities[name]=quantity(value,unit)
        for name,i in [('Ixx',0),('Iyy',1),('Izz',2)]:quantities[name]=quantity(float(moments[i]),'kg*m2','body_frd')
        for name,key in [('pitch_required_moment','M_ctrl_pitch_Nm'),('yaw_required_moment','M_ctrl_yaw_Nm')]:quantities[name]=quantity(result[key],'N*m')
        if definition['configuration']=='internal':quantities['roll_required_moment']=quantity(result['M_roll_Nm'],'N*m')
        if fraction<=1:
            quantities['ideal_loss_axial_thrust']=quantity(result['T_net_N'],'N');quantities['ideal_loss_control_twr']=quantity(result['TWR_net'],'1')
        else:
            coverage='model_domain_exceeded';result['T_net_N']=result['TWR_net']=None
            for k in ('T_net_pitch_N','T_net_yaw_N','T_net_roll_N'):
                if k in result:result[k]=None
            warnings.append('Required plume interception exceeds the entire plume; ideal-loss thrust/TWR are unavailable, not physical predictions.')
    report={'format':FORMAT,'format_version':1,'input_fingerprint':request.input_fingerprint,'project_id':d['project_id'],
        'configuration':d['aircraft']['configuration'],'model_version':MODEL_VERSION,'definition':definition,
        'operating_basis':'declared_static_bench_thrust; inherited conditions identify mass-source provenance only',
        'source_mass':{'request_id':source['request']['request_id'],'input_fingerprint':AnalysisRequest.from_document(source['request']).input_fingerprint,
            'configuration':source['report']['configuration'],'screening_status':source['report']['screening_status'],
            'pins':deepcopy(d['settings']['source_mass']['pins']),'mass_properties':deepcopy(props)},
        'applicability':{'coverage':coverage,'reasons':reasons,'normalized_inertia_coupling':float(coupling),
            'coupling_limit':MODEL_COUPLING_LIMIT,'lateral_force_point_offset_m':offset,'axis_offset_limit_m':AXIS_OFFSET_LIMIT_M},
        'screening_status':'blocked' if reasons else 'met' if coverage=='complete' and all(screens.values()) else 'attention',
        'quantities':quantities,'screens':screens,'sizing':result,'warnings':warnings,
        'engineering_validity':'not_assessed','design_feedback':'not_applied'}
    json.dumps(report,allow_nan=False)
    return report


def tvc_csv(report):
    stream=StringIO(newline='');writer=csv.writer(stream,lineterminator='\n')
    writer.writerow(['quantity','value','unit','frame','coverage','screening'])
    for name,q in report['quantities'].items():writer.writerow([name,json.dumps(q['value']),q['unit'],q.get('frame',''),report['applicability']['coverage'],report['screening_status']])
    if not report['quantities']:writer.writerow(['','','','',report['applicability']['coverage'],report['screening_status']])
    return stream.getvalue()


class TVCAdapter:
    capabilities=AdapterCapabilities('prism.tvc-assessment','1.0.0',('tvc_screening',),
        setting_types=(('source_mass','object'),('tvc_definition','object'),('review_confirmed','boolean')),
        required_settings=('source_mass','tvc_definition','review_confirmed'))
    def availability(self):return {'available':True,'reason':'Captured scalar-axis model-version-2 TVC screening'}
    def verify_cached_run(self,directory):return read_tvc_run(directory)
    def execute_job(self,request,directory,context):
        context.progress(.1,'Verifying frozen layout and TVC assumptions');context.checkpoint()
        result=self.execute(request,directory);context.progress(.9,'Captured TVC report written');return result
    def execute(self,request,directory):
        report=assess_tvc(request);root=Path(directory)
        (root/'tvc-assessment.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        (root/'tvc-assessment.csv').write_text(tvc_csv(report),encoding='utf-8',newline='')
        artifacts=[{'id':str(uuid4()),'path':name,'media_type':kind,'sha256':_hash(root/name)} for name,kind in
            [('tvc-assessment.json','application/json'),('tvc-assessment.csv','text/csv')]]
        return result_document(request,'succeeded',quantities=report['quantities'],artifacts=artifacts,warnings=report['warnings'])


def read_tvc_run(directory):
    root=Path(directory).expanduser().resolve();request=AnalysisRequest.from_document(_json_bytes((root/'request.json').read_bytes()))
    result=_json_bytes((root/'result.json').read_bytes());validate_result(result,request,root)
    if result['status']!='succeeded':raise ValueError('TVC assessment did not succeed')
    artifacts=result['artifacts']
    if len(artifacts)!=2 or {Path(a['path']).name for a in artifacts}!={'tvc-assessment.json','tvc-assessment.csv'}:raise ValueError('Missing or ambiguous TVC artifacts')
    paths={Path(a['path']).name:root/a['path'] for a in artifacts};report=_json_bytes(paths['tvc-assessment.json'].read_bytes())
    if (report!=assess_tvc(request) or result['quantities']!=report['quantities'] or result['warnings']!=report['warnings'] or
        paths['tvc-assessment.csv'].read_bytes()!=tvc_csv(report).encode('utf-8')):raise ValueError('TVC report differs from frozen input semantics')
    return {'status':'verified','directory':str(root),'request':request.to_document(),'result':result,'report':report}


def format_tvc(report):
    lines=[f"Configuration: {report['configuration']['name']}",f"TVC arrangement: {report['definition']['configuration']} — model {report['model_version']}",
        f"Coverage: {report['applicability']['coverage']}",f"Screening: {report['screening_status']} — engineering validity not assessed",
        f"Frozen mass request: {report['source_mass']['request_id']}",f"Mass-source screening: {report['source_mass']['screening_status']}",
        'Axes: roll X / pitch Y / yaw Z; tensor about captured aggregate CG','']
    lines += [f"{name}: {q['value']} {q['unit']}"+(f" [{q['frame']}]" if 'frame' in q else '') for name,q in report['quantities'].items()]
    lines += ['', 'Applicability / review']+report['applicability']['reasons']+report['warnings']
    return '\n'.join(lines)
