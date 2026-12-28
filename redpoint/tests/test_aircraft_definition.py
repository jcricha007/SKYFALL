from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from redpoint.aircraft_definition import capture, attach, validate_definition, digest
from redpoint.model import prepare, resolve
from redpoint.scenario import default_scenario
from redpoint.physics_cases import engine, initialize, run_cases
from redpoint.physics_runtime import configure_engine, check_envelope


def definition():
    return capture(default_scenario())


def test_native_mass_tensor_roundtrip_and_sources(tmp_path):
    d = definition()
    j = [[.015, .0007, -.001], [.0007, .024, .0004], [-.001, .0004, .029]]
    d['mass'].update(mass_kg=1.2, cg_structural_m=[.37, -.002, .015], inertia_body_kgm2=j)
    d['sources']['mass'] = dict(status='measured', reference='fixture measurement, not aircraft data')
    s = attach(default_scenario(), d)
    run = prepare(s, tmp_path/'run')
    f,p = engine(run, .004); initialize(f,p)
    assert np.array(f.get_mass_balance().get_J()) * 1.3558179483314004 == pytest.approx(np.array(j), abs=1e-10)
    assert f['inertia/mass-slugs']*14.593902937206363 == pytest.approx(1.2, rel=1e-7)
    assert json.loads((run/'aircraft-definition.json').read_text()) == d
    manifest = json.loads((run/'run.json').read_text())
    assert manifest['aircraft_sha256'] == digest(d)
    assert manifest['model_status'] == 'estimated-unvalidated'
    assert resolve(s)[0]['_derived']['aircraft_revision'] == 1


@pytest.mark.parametrize('tensor', [
    [[1,0,0],[0,1,0],[0,0,3]], [[1,2,0],[2,1,0],[0,0,1]],
    [[1,0,0],[1,1,0],[0,0,1]], [[1,0,0],[0,True,0],[0,0,1]],
])
def test_reject_nonphysical_tensors(tensor):
    d=definition(); d['mass']['inertia_body_kgm2']=tensor
    with pytest.raises(ValueError): validate_definition(d)


def test_capture_absorbs_scaling_and_conflicting_overrides_fail():
    s=default_scenario(); s['overrides']={'aero':{'CL_scale':1.3,'CD0_scale':1.2}}
    p,_=resolve(s); d=capture(s)
    assert d['aerodynamics']['tables']['CL'][0] == pytest.approx(p['tables']['CL'][0]*1.3)
    attached=attach(s,d); assert not attached['overrides']
    attached['overrides']['mass']={'mass_kg':9}
    with pytest.raises(ValueError,match='competing'):resolve(attached)


@pytest.mark.parametrize('path,value', [
    (('controls','elevator','rate_deg_s'),True),
    (('reference','S_m2'),'bad'),
    (('propulsion','installed_factor'),3),
    (('propulsion','position_m'),[0,0]),
])
def test_native_invalid_fields_rejected(path,value):
    d=definition(); target=d
    for k in path[:-1]:target=target[k]
    target[path[-1]]=value
    with pytest.raises(ValueError):resolve(attach(default_scenario(),d))


def test_native_bilinear_aero_and_installed_thrust(tmp_path):
    d=definition()
    d['coefficient_maps']={'CL':dict(alpha_deg=[-20,40],mach=[0,.25],
        values=[[.1,.2],[.4,.5]],source='synthetic bilinear fixture')}
    d['thrust_map']=dict(airspeed_mps=[0,100],throttle=[0,1],values=[[0,20],[0,10]],source='synthetic thrust fixture')
    run=prepare(attach(default_scenario(),d),tmp_path/'run');f,p=engine(run,.004)
    initialize(f,p,alpha=10,throttle=.5,speed=25)
    mach=f['velocities/mach']
    cl=.1+(10+20)/60*.3+mach/.25*.1
    # Remove elevator and q-rate contributions from native lift.
    actual=f['aero/force/lift']/(f['aero/qbar-psf']*f['metrics/Sw-sqft'])
    expected=cl+f['fcs/elevator-pos-rad']*p['control_derivatives_per_rad']['elevator']['CL']
    expected+=f['velocities/q-aero-rad_sec']*p['derivatives_per_rad']['CL_q']*f['aero/ci2vel']
    assert actual == pytest.approx(expected,abs=1e-6)
    assert f['external_reactions/edf/magnitude']*4.4482216 == pytest.approx(8.75,abs=1e-6)
    d['coefficient_maps']['CL']['mach']=[0,.1]
    with pytest.raises(ValueError,match='coverage|cover'):validate_definition(d)


def test_clock_filters_loaded_at_actual_step_and_envelope(tmp_path):
    d=definition();s=attach(default_scenario(),d);run=prepare(s,tmp_path/'run')
    p,_=resolve(s);bridge=SimpleNamespace(P=p,t=0,a=SimpleNamespace(max_dt=0))
    dt=configure_engine(bridge,run,s,120)
    assert dt <= .004 and dt == pytest.approx(1/360)
    assert bridge.fdm.get_delta_t() == dt
    initialize(bridge.fdm,p)
    check_envelope(bridge.fdm,d,p['reference']['cbar_m'])
    narrow=deepcopy(d);narrow['envelope']['mach']=[0,.001]
    with pytest.raises(RuntimeError,match='envelope'):check_envelope(bridge.fdm,narrow,p['reference']['cbar_m'])


def test_native_cases_converge_and_retain_independent_traces(tmp_path):
    s=attach(default_scenario(),definition())
    report=run_cases(s,tmp_path/'cases')
    assert report['status']=='passed'
    assert report['aircraft_accuracy']=='unvalidated'
    assert set(report['cases'])=={'trim','glide','pitch','roll','yaw','thrust'}
    assert report['glide_trim']['gamma_deg'] < 0
    assert abs(report['level_trim']['residual_qdot_radps2']) < 1e-4
    assert (tmp_path/'cases/physics-cases.png').is_file()
    assert len(list((tmp_path/'cases').glob('*.csv')))==18
    with pytest.raises(FileExistsError):run_cases(s,tmp_path/'cases')


def test_attached_native_worker_smoke(tmp_path):
    from redpoint.session import run_session
    s=attach(default_scenario(),definition())
    run=run_session(s,tmp_path/'native',smoke=True)
    result=json.loads((run/'bridge-result.json').read_text())
    assert result['physics_adapter'] and result['physics_step_s']==.004
    assert result['status']=='completed'


def test_cli_roundtrip(tmp_path):
    from redpoint.cli import main
    assert main(['aircraft-capture',str(tmp_path/'aircraft.json')])==0
    assert main(['aircraft-attach',str(tmp_path/'aircraft.json'),str(tmp_path/'scenario.json')])==0
    assert main(['physics-cases','--scenario',str(tmp_path/'scenario.json'),'--output',str(tmp_path/'cases')])==0
