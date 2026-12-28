import csv
import json
import pytest
from redpoint.faults import validate_faults, adapt_xml, FaultRuntime
from redpoint.scenario import default_scenario
from redpoint.session import run_session


def schedule():
    return dict(schema_version=1, events=[
        dict(id='power', kind='edf-power', target='edf', start_s=2, duration_s=1, fraction=0),
        dict(id='jam', kind='control-jam', target='elevator', start_s=2, duration_s=1),
        dict(id='runaway', kind='control-runaway', target='rudder', start_s=2, duration_s=1,
             position_norm=.5, rate_norm_s=.2)])


@pytest.mark.parametrize('change', [dict(fraction=float('nan')),dict(fraction=True),dict(fraction=1.1),
    dict(kind='magneto'),dict(target='piston'),dict(start_s=-1),dict(duration_s=0),dict(unknown=1)])
def test_strict_validation(change):
    value=schedule();value['events'][0].update(change)
    with pytest.raises(ValueError):validate_faults(value,5)


def test_capability_and_duration_gates():
    with pytest.raises(ValueError):adapt_xml('<fdm_config/>',schedule())
    with pytest.raises(ValueError):validate_faults(schedule(),2)
    value=schedule();value['events'].append(dict(value['events'][0],id='overlap'))
    with pytest.raises(ValueError):validate_faults(value,5)
    value['events'][-1]['start_s']=3
    validate_faults(value,5)


def test_native_repeatability_and_evidence(tmp_path):
    s=default_scenario();s['fault_schedule']=schedule()
    from redpoint.flight_environment import default_environment
    s['flight_environment']=default_environment()
    a=run_session(s,tmp_path/'a',smoke=True);b=run_session(s,tmp_path/'b',smoke=True)
    for filename in ('truth.csv','fault-output.csv','fault-result.json','sensor-output.csv'):
        assert (a/filename).read_bytes()==(b/filename).read_bytes()
    records=json.loads((a/'fault-result.json').read_text())['events']
    assert all(r['status']=='applied' and r['samples']>0 for r in records)
    rows=list(csv.DictReader((a/'fault-output.csv').open()))
    assert all(float(r['actual_output'])==0 for r in rows if r['id']=='power')
    jam=[float(r['actual_output']) for r in rows if r['id']=='jam'];assert max(jam)==min(jam)
    runaway=[float(r['actual_output']) for r in rows if r['id']=='runaway'];assert runaway[-1]>runaway[0]
    assert all(2<=float(r['t'])<3 for r in rows)
    assert (a/'fault-requested.json').exists()


def test_unreached_does_not_claim_applied(tmp_path):
    s=default_scenario();s['fault_schedule']=schedule()
    for e in s['fault_schedule']['events']:e['start_s']=10
    run=run_session(s,tmp_path/'run',smoke=True)
    assert all(r['status']=='not-applied' for r in json.loads((run/'fault-result.json').read_text())['events'])


def test_runtime_release_and_capture(tmp_path):
    model={'controls':{s:{'max_deg':30} for s in ('aileron','elevator','rudder')}}
    engine={'fcs/elevator-pos-rad':.1,'fcs/elevator-cmd-norm':.9,
            'fcs/rudder-pos-rad':0.,'fcs/rudder-cmd-norm':0.,'edf/throttle-cmd-norm':1.}
    runtime=FaultRuntime(schedule(),model,tmp_path)
    runtime.before_step(engine,2,.004)
    assert engine['fault/elevator-position-rad']==pytest.approx(.1)
    runtime.before_step(engine,3,.004)
    assert engine['fault/elevator-active']==0 and engine['fault/edf-availability']==1
    with pytest.raises(RuntimeError):runtime.before_step(engine,1,.004)
    runtime.close()


def test_substep_clock_and_failed_engine(tmp_path):
    from redpoint.physics_runtime import GuardedEngine
    class Engine(dict):
        def get_delta_t(self):return .004
        def run(self):return self.ok
    class Faults:
        def __init__(self):self.before=[];self.after=[]
        def before_step(self,engine,t,dt):self.before.append(t)
        def after_step(self,engine,t):self.after.append(t)
    engine=Engine();engine.ok=True;faults=Faults();clock=[2.]
    guarded=GuardedEngine(engine,None,1,clock=lambda:clock[0],faults=faults)
    guarded.run();guarded.run();clock[0]=2.008;guarded.run()
    assert faults.before==pytest.approx([2,2.004,2.008])
    assert faults.after==faults.before
    engine.ok=False
    with pytest.raises(RuntimeError,match='unconfirmed'):guarded.run()
    assert len(faults.after)==3


def test_partial_thrust_native_model(tmp_path):
    from redpoint.model import prepare
    from redpoint.physics_cases import engine, initialize
    s=default_scenario();s['fault_schedule']=dict(schema_version=1,events=[])
    run=prepare(s,tmp_path/'r');f,p=engine(run,.004)
    initialize(f,p,altitude=1000,speed=25,alpha=0,elevator=0,throttle=1)
    f['fault/edf-availability']=1
    # Hold integration to compare identical state and spool command.
    f.suspend_integration();f.run()
    nominal=f['external_reactions/edf/magnitude']
    f['fault/edf-availability']=.4;f.run()
    assert nominal>0
    assert f['external_reactions/edf/magnitude']==pytest.approx(nominal*.4,rel=1e-5)


@pytest.mark.parametrize('mutate', [
    lambda s:s.update(schema_version=True),
    lambda s:s.update(events='invalid'),
    lambda s:s['events'][0].update(id=''),
    lambda s:s['events'][1].update(id='power'),
    lambda s:s['events'][2].update(position_norm=2),
    lambda s:s['events'][2].update(rate_norm_s=float('inf')),
    lambda s:s['events'][2].update(rate_norm_s=0),
])
def test_additional_schema_guards(mutate):
    s=schedule();mutate(s)
    with pytest.raises(ValueError):validate_faults(s,5)


def test_nominal_has_no_fault_artifacts(tmp_path):
    s=default_scenario();run=run_session(s,tmp_path/'run',smoke=True)
    assert not list(run.glob('fault-*'))
    assert 'fault/' not in next((run/'jsbsim_root/aircraft').glob('*/*.xml')).read_text()


def test_native_jam_captures_output_and_restores_tracking(tmp_path):
    from redpoint.model import prepare
    from redpoint.physics_cases import engine, initialize
    s=default_scenario();s['fault_schedule']=dict(schema_version=1,events=[
        dict(id='jam',kind='control-jam',target='elevator',start_s=1,duration_s=1)])
    run=prepare(s,tmp_path/'r');f,p=engine(run,.004)
    initialize(f,p,altitude=1000,speed=25,alpha=0,elevator=.2,throttle=.1)
    runtime=FaultRuntime(s['fault_schedule'],p,run)
    original=f['fcs/elevator-pos-rad']
    runtime.before_step(f,1,.004)
    f['fcs/elevator-cmd-norm']=-.8
    for _ in range(200):f.run_ic()
    runtime.after_step(f,1)
    assert f['fcs/elevator-pos-rad']==pytest.approx(original)
    nominal=f['fcs/elevator-pos-rad-nominal']
    assert nominal<0
    runtime.before_step(f,2,.004);f.run_ic()
    assert f['fcs/elevator-pos-rad']==pytest.approx(nominal)
    runtime.close()


def test_window_boundaries_skipped_window_and_fractional_start(tmp_path):
    model={'controls':{s:{'max_deg':30} for s in ('aileron','elevator','rudder')}}
    event=dict(id='fractional',kind='edf-power',target='edf',start_s=1.001,duration_s=.006,fraction=.4)
    runtime=FaultRuntime(dict(schema_version=1,events=[event]),model,tmp_path)
    f={'edf/throttle-cmd-norm':1,'external_reactions/edf/magnitude':4}
    for t in (1.,1.004,1.008):
        runtime.before_step(f,t,.004);runtime.after_step(f,t)
    assert f['fault/edf-availability']==1
    runtime.close()
    r=json.loads((tmp_path/'fault-result.json').read_text())['events'][0]
    assert r['first_applied_s']==1.004 and r['last_applied_s']==1.004 and r['samples']==1
