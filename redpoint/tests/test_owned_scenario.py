from hashlib import sha256
import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace
import pytest
from redpoint.scenario_admission import admit_scenario,encoded
from redpoint.scenario_capsule import stage,build_receipt,once
from redpoint.owned_scenario import execute_scenario,verify_scenario_result


def source():return encoded(dict(schema_version=1,name='bounded example',speedup=1,duration_s=5,overrides={}))


@pytest.mark.parametrize('field,value',[('viewer_command',['evil']),('sitl_executable','evil.exe'),('mission_planner_command',['evil']),('require_viewer',True),('viewer_status',True),('world',{'mode':'cesium'}),('schema_version',True),('overrides',[])])
def test_admission_refuses_launch_and_malformed(field,value):
    data=json.loads(source());data[field]=value
    with pytest.raises(ValueError):admit_scenario(encoded(data))


@pytest.mark.parametrize(
    'raw',
    [b'{"a":1,"a":2}', b'{"x":NaN}', b' ' * 1024**2 + b'{}',
     b'{"x":' + b'[' * 34 + b'0' + b']' * 34 + b'}'],
    ids=['duplicate-key', 'nonfinite', 'oversize', 'excessive-depth'],
)
def test_strict_json(raw):
    with pytest.raises(ValueError):admit_scenario(raw)


@pytest.mark.parametrize('key',['aircraft_definition','fault_schedule','flight_environment'])
def test_engine_check_no_silent_adapter_drop(key):
    d=json.loads(source());d[key]={}
    with pytest.raises(ValueError):admit_scenario(encoded(d),operation='engine-check')
    assert admit_scenario(encoded(d),operation='prepare')


def write_result(root,operation='prepare'):
    run=root/'outputs/run';run.mkdir()
    model=b'{"name":"example"}';(run/'sim').mkdir();(run/'sim/model_resolved.json').write_bytes(model)
    scenario=(root/'inputs/scenario.json').read_bytes();(run/'scenario.json').write_bytes(scenario)
    meta=encoded(dict(schema_version=1,state='prepared',model_status='estimated-unvalidated',model_sha256=sha256(model).hexdigest(),scenario_sha256=sha256(scenario).hexdigest()))
    (run/'run.json').write_bytes(meta)
    request=(root/'request.json').read_bytes();d=json.loads(request)
    (root/'outputs/result.json').write_bytes(encoded(dict(protocol=1,operation=operation,source_sha256=d['source_sha256'],
        request_sha256=sha256(request).hexdigest(),status='completed',run_manifest_sha256=sha256(meta).hexdigest(),
        physical='not_assessed',numerical='not_assessed',mission_success='not_assessed')))
    if operation=='engine-check':(root/'outputs/engine-check.json').write_bytes(encoded(dict(protocol=1,status='completed',steps=10,dt_seconds=.004,sim_time_s=.04,values={'velocities/vt-fps':82.0,'position/h-sl-meters':1100.0,'attitude/phi-rad':0.0,'attitude/theta-rad':0.0},physical='not_assessed',numerical='not_assessed',mission_success='not_assessed')))


def terminal(status='completed'):
    return dict(status=status,return_code=0 if status=='completed' else 1,root_exited=True,cleanup_verified=True,
        output_budget_exceeded=False,executable_unchanged=True,runtime_unchanged=True,timed_out=False)


@pytest.fixture
def harness(tmp_path,monkeypatch):
    import redpoint.owned_scenario as mod
    p=tmp_path/'scenario.json';p.write_bytes(source());root=tmp_path/'capsule';events=[];mode={'status':'completed'}
    class Owner:
        finished=True;diagnostic_tail={'stdout':'','stderr':''};status=SimpleNamespace(state='completed')
        def __init__(self,plan,**kw):
            events.append('construct');kw['pre_resume']();kw['pre_import']();events.append('import')
            if mode['status']=='completed':write_result(root,json.loads((root/'request.json').read_bytes())['operation'])
            self.termination=terminal(mode['status'])
            self.status=SimpleNamespace(state=mode['status'])
        def close(self):events.append('close')
        def cancel(self):events.append('cancel')
    monkeypatch.setattr(mod,'require_owned_scenario',lambda:Owner)
    def runtime(root,checkpoint):checkpoint();(root/'runtime.json').write_bytes(b'{}');return root
    monkeypatch.setattr(mod,'prepare_runtime',runtime)
    monkeypatch.setattr(mod,'verify_runtime',lambda root,checkpoint:checkpoint())
    monkeypatch.setattr(mod,'process_limits',lambda:None)
    return p,root,events,mode


@pytest.mark.parametrize('operation',['prepare','engine-check'])
def test_owned_roundtrip(harness,operation):
    p,root,events,mode=harness;pin=sha256(p.read_bytes()).hexdigest()
    result=execute_scenario(p,root,operation=operation,expected_source_sha256=pin)
    assert result['state']=='completed' and result['cleanup_confirmed']
    assert result['prepared_run_sha256']==sha256((root/'outputs/run/run.json').read_bytes()).hexdigest()
    assert events==['construct','import','close']
    assert verify_scenario_result(root,expected_source_sha256=pin,operation=operation,expected_receipt_sha256=result['receipt_sha256'])==result
    assert json.loads((root/'outputs/run/run.json').read_bytes())['state']=='prepared'


@pytest.mark.parametrize('state',['failed','canceled','timed_out','limit_exceeded'])
def test_terminal_failure_not_promoted(harness,state):
    p,root,events,mode=harness;mode['status']=state
    result=execute_scenario(p,root,expected_source_sha256=sha256(p.read_bytes()).hexdigest())
    assert result['state']!='completed' and result['prepared_run_sha256'] is None and events[-1]=='close'


def test_before_stage_guard_and_source_pin(harness):
    p,root,events,mode=harness
    with pytest.raises(ValueError):execute_scenario(p,root,expected_source_sha256='0'*64)
    assert not root.exists() and not events
    def fail():raise RuntimeError('scope changed')
    with pytest.raises(RuntimeError):execute_scenario(p,root,expected_source_sha256=sha256(p.read_bytes()).hexdigest(),pre_launch_guard=fail)
    assert not root.exists()


def test_cancel_before_stage(harness):
    p,root,events,mode=harness;c=Event();c.set()
    with pytest.raises(InterruptedError):execute_scenario(p,root,expected_source_sha256=sha256(p.read_bytes()).hexdigest(),cancel=c)
    assert not root.exists()


def test_missing_owner_no_stage(harness,monkeypatch):
    p,root,events,mode=harness
    def missing():raise RuntimeError('missing owner')
    monkeypatch.setattr('redpoint.owned_scenario.require_owned_scenario',missing)
    with pytest.raises(RuntimeError):execute_scenario(p,root,expected_source_sha256=sha256(p.read_bytes()).hexdigest())
    assert not root.exists()


def test_existing_stage_never_reused(harness):
    p,root,events,mode=harness;root.mkdir();(root/'sentinel').write_bytes(b'original')
    with pytest.raises(FileExistsError):execute_scenario(p,root,expected_source_sha256=sha256(p.read_bytes()).hexdigest())
    assert (root/'sentinel').read_bytes()==b'original'


@pytest.mark.parametrize('target',['completion.json','terminal.json','outputs/result.json','outputs/run/run.json','inputs/scenario.json','runtime.json'])
def test_retained_mutation_refused(harness,target):
    p,root,events,mode=harness;pin=sha256(p.read_bytes()).hexdigest();r=execute_scenario(p,root,expected_source_sha256=pin)
    (root/target).write_bytes(b'{"tampered":true}')
    with pytest.raises((ValueError,KeyError)):
        verify_scenario_result(root,expected_source_sha256=pin,operation='prepare',expected_receipt_sha256=r['receipt_sha256'])


def test_output_added_refused(harness):
    p,root,events,mode=harness;pin=sha256(p.read_bytes()).hexdigest();r=execute_scenario(p,root,expected_source_sha256=pin)
    (root/'outputs/extra.txt').write_bytes(b'new')
    with pytest.raises(ValueError):verify_scenario_result(root,expected_source_sha256=pin,operation='prepare',expected_receipt_sha256=r['receipt_sha256'])


def test_runtime_failure_preserves_incomplete_stage(harness,monkeypatch):
    p,root,events,mode=harness
    def fail(*a):raise ValueError('runtime unavailable')
    monkeypatch.setattr('redpoint.owned_scenario.prepare_runtime',fail)
    with pytest.raises(ValueError):execute_scenario(p,root,expected_source_sha256=sha256(p.read_bytes()).hexdigest())
    assert (root/'inputs/scenario.json').read_bytes()==p.read_bytes()
    assert not (root/'completion.json').exists() and not events


def test_unresolved_cleanup_keeps_caller_owned(harness,monkeypatch):
    import threading,time
    import redpoint.owned_scenario as mod
    p,root,events,mode=harness;release=Event();canceled=Event();cancel=Event();returned=Event();box={}
    class Owner:
        status=SimpleNamespace(state='unresolved');diagnostic_tail={'stdout':'bounded'}
        def __init__(self,plan,**kw):kw['pre_resume']();kw['pre_import']();events.append('launched')
        @property
        def finished(self):return release.is_set()
        @property
        def termination(self):return terminal('canceled')
        def cancel(self):canceled.set()
        def close(self):events.append('close')
    monkeypatch.setattr(mod,'require_owned_scenario',lambda:Owner)
    def sink(value):raise RuntimeError('UI sink unavailable')
    def work():
        try:box['result']=execute_scenario(p,root,expected_source_sha256=sha256(p.read_bytes()).hexdigest(),cancel=cancel,on_progress=sink)
        except Exception as exc:box['error']=exc
        finally:returned.set()
    thread=threading.Thread(target=work);thread.start()
    try:
        deadline=time.monotonic()+3
        while not (root/'ownership-pending.json').exists() and time.monotonic()<deadline:time.sleep(.01)
        cancel.set();assert canceled.wait(3)
        assert not returned.is_set()
        assert not (root/'completion.json').exists()
    finally:release.set();thread.join(5)
    assert returned.is_set() and 'error' not in box
    assert box['result']['state']=='canceled' and box['result']['cleanup_confirmed'] and events[-1]=='close'


def test_source_link_refused_before_stage(harness,tmp_path):
    p,root,events,mode=harness;link=tmp_path/'linked.json'
    try:link.symlink_to(p)
    except OSError:pytest.skip('Symlink privilege unavailable')
    with pytest.raises(ValueError):execute_scenario(link,root,expected_source_sha256=sha256(p.read_bytes()).hexdigest())
    assert not root.exists()


def test_completion_requires_cleanup_proof(tmp_path):
    root=tmp_path/'capsule';admit=admit_scenario(source());pins=stage(admit,root);(root/'runtime.json').write_bytes(b'{}')
    write_result(root)
    facts=terminal();facts['cleanup_verified']=False
    with pytest.raises(ValueError):build_receipt(root,facts,expected_admission_sha256=pins['admission.json'],expected_runtime_sha256=sha256(b'{}').hexdigest())


@pytest.mark.parametrize('fault',['status','finished','termination','cancel','close','persistent_status'])
def test_supervision_faults_never_abandon_live_owner(harness,monkeypatch,fault):
    import threading,time
    import redpoint.owned_scenario as mod
    p,root,events,mode=harness
    launched=Event();release=Event();closed=Event();returned=Event();cancel=Event();progress=[];box={};seen={}
    def fail(name):
        seen[name]=seen.get(name,0)+1
        if fault==name and seen[name]==1:raise RuntimeError('injected '+name)
        if fault=='persistent_status' and name=='status':raise RuntimeError('persistent status failure')
    class Owner:
        def __init__(self,plan,**kw):
            kw['pre_resume']();kw['pre_import']();write_result(root);launched.set()
        @property
        def diagnostic_tail(self):raise AssertionError('Native logs must not cross progress boundary')
        @property
        def status(self):fail('status');return SimpleNamespace(state='running')
        @property
        def finished(self):fail('finished');return release.is_set()
        @property
        def termination(self):
            fail('termination')
            if not release.is_set():raise RuntimeError('cleanup pending')
            return terminal('completed')
        def cancel(self):fail('cancel')
        def close(self):
            assert release.is_set();fail('close');closed.set()
    monkeypatch.setattr(mod,'require_owned_scenario',lambda:Owner)
    def work():
        try:box['result']=execute_scenario(p,root,expected_source_sha256=sha256(p.read_bytes()).hexdigest(),cancel=cancel,on_progress=progress.append)
        except BaseException as exc:box['error']=exc
        finally:returned.set()
    thread=threading.Thread(target=work);thread.start()
    try:
        assert launched.wait(3)
        if fault=='cancel':cancel.set()
        time.sleep(.08)
        assert thread.is_alive() and not returned.is_set() and not closed.is_set()
    finally:release.set();thread.join(5)
    assert not thread.is_alive() and closed.is_set() and returned.is_set()
    assert 'error' not in box and box['result']['state']=='failed'
    assert box['result']['cleanup_confirmed'] and box['result']['prepared_run_sha256'] is None
    assert (root/'ownership-pending.json').exists()
    assert progress and all(set(p)=={'phase','status','cleanup_pending'} for p in progress)
    assert progress[-1]['cleanup_pending'] is False


def test_pending_persistence_failure_raises_only_after_cleanup(harness,monkeypatch):
    import threading,time
    import redpoint.owned_scenario as mod
    p,root,events,mode=harness;release=Event();returned=Event();box={}
    real_once=mod.once
    def fail_pending(path,raw):
        if path.name=='ownership-pending.json':raise OSError('disk unavailable')
        return real_once(path,raw)
    monkeypatch.setattr(mod,'once',fail_pending)
    class Owner:
        status=SimpleNamespace(state='unresolved')
        def __init__(self,plan,**kw):pass
        @property
        def finished(self):return release.is_set()
        @property
        def termination(self):return terminal('canceled')
        def cancel(self):pass
        def close(self):events.append('closed')
    monkeypatch.setattr(mod,'require_owned_scenario',lambda:Owner)
    def work():
        try:execute_scenario(p,root,expected_source_sha256=sha256(p.read_bytes()).hexdigest())
        except Exception as exc:box['error']=exc
        finally:returned.set()
    thread=threading.Thread(target=work);thread.start()
    try:time.sleep(.08);assert thread.is_alive() and not returned.is_set()
    finally:release.set();thread.join(5)
    assert events==['closed'] and isinstance(box.get('error'),RuntimeError)
    assert (root/'terminal.json').exists()


@pytest.mark.parametrize('text',['x\"><output type="SOCKET" name="evil"/>','../escape','x&entity;','x-->','naïve','x y','x'*129])
def test_contact_xml_injection_refused_before_stage(text):
    data=json.loads(source());data['overrides']={'ground_contacts':{'points':[{'name':text,'pos':[0,0,0]}]}}
    with pytest.raises(ValueError):admit_scenario(encoded(data))


@pytest.mark.parametrize('pos',[[0,True,0],[0,'identifier',0],[0,0],{'x':0},None])
def test_contact_position_strict_types(pos):
    data=json.loads(source());data['overrides']={'ground_contacts':{'points':[{'name':'nose','pos':pos}]}}
    with pytest.raises(ValueError):admit_scenario(encoded(data))


def test_bounded_safe_contact_admitted():
    data=json.loads(source());data['overrides']={'ground_contacts':{'points':[{'name':'nose_1','pos':[0,.5,-.1]}]}}
    admission=admit_scenario(encoded(data));assert json.loads(admission.admission)['document_commands_allowed'] is False


@pytest.mark.parametrize('fragment',[
    '<output type="SOCKET" name="127.0.0.1"/>','<input port="123"/>','<script/>','<system file="elsewhere"/>',
    '<metrics href="file:///secret"/>','<include>outside.xml</include>',
    '<x:include xmlns:x="http://www.w3.org/2001/XInclude" href="outside"/>'])
def test_generated_xml_external_mechanisms_refused(tmp_path,fragment):
    from redpoint.scenario_bootstrap import _safe_model_xml
    path=tmp_path/'model.xml';path.write_text('<fdm_config>'+fragment+'</fdm_config>')
    with pytest.raises(ValueError):_safe_model_xml(path)


def test_generated_xml_internal_property_input_admitted(tmp_path):
    from redpoint.scenario_bootstrap import _safe_model_xml
    path=tmp_path/'model.xml';path.write_text('<?xml version="1.0"?><!-- review --><fdm_config><flight_control><channel><actuator><input>fcs/elevator-cmd-norm</input></actuator></channel></flight_control></fdm_config>')
    assert _safe_model_xml(path)


def test_generated_xml_entity_refused(tmp_path):
    from redpoint.scenario_bootstrap import _safe_model_xml
    path=tmp_path/'model.xml';path.write_text('<!DOCTYPE x [<!ENTITY y "inside">]><fdm_config/>')
    with pytest.raises(ValueError):_safe_model_xml(path)


@pytest.mark.parametrize('field,value',[
    ('protocol',None),('protocol',True),('protocol',1.0),('protocol',2),
    ('steps',True),('steps',10.0),('steps',9),
    ('dt_seconds',False),('dt_seconds','0.004'),('dt_seconds',float('nan')),('dt_seconds',.005),
    ('sim_time_s',False),('sim_time_s','0.04'),('sim_time_s',float('inf')),('sim_time_s',.05),
    ('values',None),('values',{}),('values',[]),
    ('physical','qualified'),('numerical','verified'),('mission_success','passed'),
])
def test_engine_completion_strict_protocol_and_numeric_evidence(tmp_path,field,value):
    root=tmp_path/'capsule';pins=stage(admit_scenario(source(),operation='engine-check'),root)
    (root/'runtime.json').write_bytes(b'{}');write_result(root,'engine-check')
    path=root/'outputs/engine-check.json';check=json.loads(path.read_bytes());check[field]=value
    path.write_text(json.dumps(check))
    with pytest.raises(ValueError):build_receipt(root,terminal(),expected_admission_sha256=pins['admission.json'],expected_runtime_sha256=sha256(b'{}').hexdigest())


@pytest.mark.parametrize('change',['missing_protocol','missing_values','missing_value','extra_value','bool_value','string_value','nonfinite_value'])
def test_engine_completion_requires_exact_finite_values(tmp_path,change):
    root=tmp_path/'capsule';pins=stage(admit_scenario(source(),operation='engine-check'),root)
    (root/'runtime.json').write_bytes(b'{}');write_result(root,'engine-check')
    path=root/'outputs/engine-check.json';check=json.loads(path.read_bytes())
    if change=='missing_protocol':check.pop('protocol')
    elif change=='missing_values':check.pop('values')
    elif change=='missing_value':check['values'].pop('attitude/phi-rad')
    elif change=='extra_value':check['values']['unreviewed']=0.0
    else:check['values']['attitude/phi-rad']={'bool_value':False,'string_value':'0','nonfinite_value':float('nan')}[change]
    path.write_text(json.dumps(check))
    with pytest.raises(ValueError):build_receipt(root,terminal(),expected_admission_sha256=pins['admission.json'],expected_runtime_sha256=sha256(b'{}').hexdigest())


@pytest.mark.parametrize('state,expected',[('cancelled','canceled'),('canceled','canceled'),('blocked','failed')])
def test_shared_owner_terminal_vocabulary(harness,state,expected):
    p,root,events,mode=harness;mode['status']=state
    result=execute_scenario(p,root,expected_source_sha256=sha256(p.read_bytes()).hexdigest())
    assert result['state']==expected and result['cleanup_confirmed']
    facts=json.loads((root/'terminal.json').read_bytes())
    assert facts['status']==state and 'supervision_error' not in facts
    assert result['prepared_run_sha256'] is None and events[-1]=='close'
