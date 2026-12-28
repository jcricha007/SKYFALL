"""Mission/flight ownership, portable modern evidence and immutable source handoff."""
from copy import deepcopy
from importlib.util import find_spec
import pytest

if find_spec("prism") is None:
    pytest.skip("Install HELIX or set REDPOINT_HELIX_ROOT to test producer ownership", allow_module_level=True)
from prism.integrated.model import new_project,save_project
from prism.redpoint_handoff import export_handoff,verify_receipt
from redpoint.prism_handoff import receive_handoff
from redpoint.engineering_ui import open_workspace
from redpoint.engineering.flight_inputs import get_profile,set_profile,FIELDS


@pytest.mark.parametrize('method',['submit_sizing','submit_actuation_study','submit_six_dof','submit_control','submit_attitude','submit_tvc','submit_mass_cases','submit_propulsion_cases','submit_performance_cases','submit_mission','submit_performance_comparison'])
def test_helix_execution_api_stops_before_io(method,tmp_path):
    from prism.workspace import ProjectWorkspace
    workspace=ProjectWorkspace(tmp_path/'jobs')
    args={'submit_actuation_study':(None,None,None),'submit_six_dof':(None,None),'submit_control':(None,None),
          'submit_attitude':(None,None),'submit_tvc':(None,None),'submit_performance_comparison':(None,None)}.get(method,(None,))
    try:
        with pytest.raises(RuntimeError,match='REDPOINT'):getattr(workspace,method)(*args)
        assert not (tmp_path/'jobs').exists()
    finally:workspace.close()


def test_helix_design_has_no_flight_calculations_or_authoring():
    from prism.integrated.ui import FIELD_GROUPS
    from prism.integrated.wing_planform_edit import size_to_minimum_lift_area
    with pytest.raises(RuntimeError, match='REDPOINT'):
        size_to_minimum_lift_area({})
    from prism.configuration_editor import parameter_choices,parse_override
    from prism.simulation_retired import is_simulation_parameter
    from prism.integrated.design_metrics import geometry_metrics,geometry_summary
    from prism.integrated.geometry import build_aircraft_geometry
    from prism.integrated.pipeline import run_all,run_stage
    from prism.wave_drag import compare
    p=new_project();model=build_aircraft_geometry(p)
    assert not any(is_simulation_parameter(path) for _,fields in FIELD_GROUPS for _,path,_ in fields)
    for _,path,_ in FIELDS:
        with pytest.raises(ValueError,match='REDPOINT'):parse_override(p,path,'1')
    assert not parameter_choices(p,[('legacy',[(label,path,'float') for label,path,_ in FIELDS])])
    # The geometry display needs no atmospheric condition or force balance.
    p['flight_condition']=None;p['mission']=None
    assert 'dynamic_pressure_pa' not in geometry_metrics(p,model)
    assert 'REDPOINT' in geometry_summary(p,model)
    for fn,args in ((run_all,(None,)),(run_stage,(None,'nozzle')),(compare,(None,))):
        with pytest.raises(RuntimeError,match='REDPOINT'):fn(*args)


@pytest.mark.parametrize('label,path,zero',FIELDS)
def test_flight_inputs_validate_without_partial_writes(label,path,zero):
    p=new_project();before=deepcopy(p);values=get_profile(p);values[path]=float('nan')
    with pytest.raises(ValueError):set_profile(p,values)
    assert p==before


def test_configuration_flight_inputs_preserve_inheritance_and_nozzle_contract():
    from redpoint.engineering.aircraft import add_configuration
    from prism.integrated.model import validate_project
    p=add_configuration(new_project(),'Cruise',{'mission.hold_duration_s':60.})
    values=get_profile(p,'Cruise');values['nozzle.total_pressure_pa']=300000.
    updated=set_profile(p,values,'Cruise');validate_project(updated)
    assert get_profile(updated)['nozzle.total_pressure_pa']==260000.
    assert updated['design_configurations']['items'][1]['overrides']=={'mission.hold_duration_s':60.,'nozzle.total_pressure_pa':300000.}
    for key in ('aerodynamics.oswald_efficiency','propulsion.installed_thrust_factor','propulsion.thrust_uncertainty_fraction'):
        invalid=get_profile(p);invalid[key]=1.1
        with pytest.raises(ValueError):set_profile(p,invalid)


def test_received_modern_cad_history_and_flight_edits_preserve_source(tmp_path):
    from prism.geometry_review import capture_review,export_review
    from prism.engineering_review_history import retain_review
    from redpoint.engineering.integrated.model import save_project as receiver_save
    from redpoint.engineering.mission_profile import get_profile as mission_get,set_profile as mission_set
    from redpoint.engineering.workspace import ProjectWorkspace
    p=new_project();path=save_project(p,tmp_path/'design.helix')
    review=export_review(capture_review(p)[0],tmp_path/'geometry-review')
    p,identifier=retain_review(p,path,review,'geometry_review')
    handoff=export_handoff(p,path,tmp_path/'handoff')
    frozen={f:f.read_bytes() for f in handoff.parent.rglob('*') if f.is_file()};before=path.read_bytes()
    received=receive_handoff(handoff,tmp_path/'received')
    working,project,_=open_workspace(received['workspace'])
    ref=next(r for r in project['artifact_references'] if r['id']==identifier)
    assert ref['engineering_review']['review_type']=='geometry_review'
    assert (working.parent/ref['path']).is_file()
    values=get_profile(project);values['aerodynamics.zero_lift_drag_coefficient']=.04
    project=set_profile(project,values)
    mission=mission_get(project);mission['mission.hold_duration_s']=35.
    project=mission_set(project,mission);receiver_save(project,working)
    assert get_profile(open_workspace(received['workspace'])[1])==values
    workspace=ProjectWorkspace(tmp_path/'receiver-jobs')
    try:
        job=workspace.submit_sizing(project,use_cache=False)
        assert job.wait(30).to_document()['status']=='succeeded'
    finally:workspace.close()
    assert path.read_bytes()==before and all(f.read_bytes()==b for f,b in frozen.items())
    assert verify_receipt(handoff,received['receipt'])['status']=='received'


@pytest.mark.parametrize('kind',['cad_roundtrip','geometry_review','cad_clearance','cad_acceptance','control_motion'])
def test_receiver_accepts_modern_opaque_review_reference_types(kind):
    from uuid import uuid4
    from redpoint.engineering.persistence import validate_artifacts
    p=new_project();p['artifact_references']=[dict(id=str(uuid4()),kind='report',ownership='project',required=False,path='evidence/manifest.json',engineering_review=dict(schema_version=1,review_type=kind,manifest_sha256='a'*64))]
    validate_artifacts(p)


def test_wave_worker_is_receiver_owned_and_missing_optional_backend_is_explicit(monkeypatch,tmp_path):
    from redpoint.engineering import wave_drag as wave
    monkeypatch.setenv('REDPOINT_SUAVE_PYTHON',str(tmp_path/'missing-python'))
    assert wave.worker_python('SUAVE')==tmp_path/'missing-python'
    with pytest.raises(ValueError,match='REDPOINT_SUAVE_PYTHON'):wave._run_backend('SUAVE',{})
    g=wave.capture_geometry(new_project(),stations=21)
    def backend(name,request):
        return dict(backend=name,mach=request['mach'],cd_volume=[request['anchor_cd']]*len(request['mach']))
    monkeypatch.setattr(wave,'_run_backend',backend)
    report=wave.compare(g,backends=('SUAVE',))
    assert report['status']=='preliminary' and report['geometry']['project_sha256']


def test_historical_flight_failure_does_not_block_current_geometry_review():
    from prism.integrated.design_review import review_project
    p=new_project();p['results']['vtol_transition']={'status':'failed','error':'Old captured flight failure'}
    report=review_project(p)
    row=next(i for i in report['issues'] if i['code']=='workflow_vtol_transition')
    assert row['severity']=='info' and 'REDPOINT' in row['action']
    assert next(r for r in report['workflow'] if r['id']=='vtol_transition')['status']=='failed'
