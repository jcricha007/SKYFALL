from hashlib import sha256
import json
import pytest
from redpoint.scoped_inspection import inspect_run


def records(state='engine-smoke-completed'):
    encode = lambda value: json.dumps(value, allow_nan=False).encode()
    model = encode({'name':'test_aircraft'})
    report = dict(schema_version=1,samples=2,sim_time_s=1.0,max_altitude_agl_m=2.0,
                  max_airspeed_mps=20.0,phases=[2],model_status='estimated-unvalidated')
    pose = dict(t=0.0,north=0.0,east=0.0,down=-2.0,roll=0.,pitch=0.,yaw=0.,
                airspeed=20.,aileron=0.,elevator=0.,rudder=0.,throttle=.5,phase=2)
    meta = dict(schema_version=1,state=state,mode='engine-smoke',model_status='estimated-unvalidated',
                model_sha256=sha256(model).hexdigest())
    result = {'sim/model_resolved.json':model}
    if state != 'prepared':
        meta['report'] = report
        result.update({'report.json':encode(report),'poses.jsonl':encode(pose)+b'\n'+encode(dict(pose,t=1.0))+b'\n'})
    result['run.json']=encode(meta)
    return result


class Reader:
    def __init__(self, files): self.files=files; self.reads=[]
    def read_bytes(self, relative, *, scope='project'):
        assert scope=='project'; self.reads.append(relative)
        if relative not in self.files: raise FileNotFoundError(relative)
        return self.files[relative]


def change(files, filename, **changes):
    data=json.loads(files[filename]); data.update(changes); files[filename]=json.dumps(data).encode()


@pytest.mark.parametrize('state',['prepared','failed','stopped','mission-ended','checks-completed','engine-smoke-completed','duration-reached'])
def test_terminal_states_are_not_promoted(state):
    files=records(state); before=files.copy();reader=Reader(files);r=inspect_run(reader)
    assert r['consistent'] and r['state']==state
    assert r['numerical']==r['physical']==r['mission_success']=='not_assessed'
    assert not r['simulation_performed'] and files==before
    assert (r['recording'] is None)==(state=='prepared')
    assert r['source_sha256']==sha256(files['run.json']).hexdigest()
    for name in files: assert reader.reads.count(name)==2


@pytest.mark.parametrize('state',['running','starting','unknown',None,True,[]])
def test_active_unknown_refused(state):
    files=records();change(files,'run.json',state=state)
    with pytest.raises(ValueError):inspect_run(Reader(files))


def test_scoped_inspection_checks_pose_digest_even_if_report_still_matches():
    files = records()
    change(files, 'run.json', poses_sha256=sha256(files['poses.jsonl']).hexdigest())
    assert inspect_run(Reader(files))['consistent']
    files['poses.jsonl'] = files['poses.jsonl'].replace(b'"north": 0.0', b'"north": 1.0')
    result = inspect_run(Reader(files))
    assert not result['consistent'] and 'poses_sha256' in result['issues'][0]


@pytest.mark.parametrize('field,value',[('schema_version',True),('model_status','validated'),('mode',[]),('mode','x'*129)])
def test_invalid_manifest(field,value):
    files=records();change(files,'run.json',**{field:value})
    with pytest.raises(ValueError):inspect_run(Reader(files))


@pytest.mark.parametrize('raw',[b'{"x":1,"x":2}',b'{"x":NaN}',b'{"x":1e999}',b'[]',b'\xff',b'{'])
def test_strict_json(raw):
    files=records();files['run.json']=raw
    with pytest.raises(ValueError):inspect_run(Reader(files))


def test_depth_and_metadata_bounds():
    files=records();files['run.json']=b'{"x":'+b'['*35+b'0'+b']'*35+b'}'
    with pytest.raises(ValueError):inspect_run(Reader(files))
    files['run.json']=b' '* (1024**2+1)
    with pytest.raises(ValueError):inspect_run(Reader(files))


@pytest.mark.parametrize('field,value',[('phase',True),('phase',1.0),('phase',9),('t',-1),('north','1'),('east',1e100)])
def test_pose_types(field,value):
    files=records();pose=json.loads(files['poses.jsonl'].splitlines()[0]);pose[field]=value
    files['poses.jsonl']=json.dumps(pose).encode()+b'\n'
    with pytest.raises(ValueError):inspect_run(Reader(files))


def test_pose_budgets_and_cancel(monkeypatch):
    files=records();files['poses.jsonl']=b' '*4097
    with pytest.raises(ValueError):inspect_run(Reader(files))
    monkeypatch.setattr('redpoint.scoped_inspection.MAX_POSES',1)
    with pytest.raises(ValueError):inspect_run(Reader(records()))
    def cancel():raise InterruptedError()
    with pytest.raises(InterruptedError):inspect_run(Reader(records()),checkpoint=cancel)


def test_changed_file_and_new_optional_file_refused():
    for prepared in (False,True):
        files=records('prepared' if prepared else 'failed')
        class Changed(Reader):
            def read_bytes(self,name,**kwargs):
                if name=='run.json' and name in self.reads:
                    self.files['report.json']=b'{}'
                return super().read_bytes(name,**kwargs)
        with pytest.raises(ValueError):inspect_run(Changed(files))


def test_report_model_mismatch_remain_failure():
    files=records();change(files,'report.json',samples=True)
    files['sim/model_resolved.json']=b'{"name":"changed"}'
    report=inspect_run(Reader(files));assert not report['consistent']
    assert any('samples' in issue for issue in report['issues'])
    assert any('model_sha256' in issue for issue in report['issues'])


@pytest.mark.parametrize('name',['../outside','a/b','C:evil','é','x'*129,''])
def test_xml_name_cannot_delegate_paths(name):
    files=records();change(files,'sim/model_resolved.json',name=name)
    change(files,'run.json',model_xml_sha256='a'*64)
    reader=Reader(files)
    with pytest.raises(ValueError):inspect_run(reader)
    assert not any('outside' in p or 'C:' in p for p in reader.reads)


def test_optional_native_input_digests():
    files=records();definition={'mass':4};raw=json.dumps(definition).encode()
    files.update({'scenario.json':b'{}','aircraft-definition.json':raw,
        'jsbsim_root/aircraft/test_aircraft/test_aircraft.xml':b'<test/>'})
    change(files,'run.json',scenario_sha256=sha256(b'{}').hexdigest(),model_xml_sha256=sha256(b'<test/>').hexdigest(),
        aircraft_sha256=sha256(json.dumps(definition,sort_keys=True,separators=(',',':')).encode()).hexdigest())
    assert inspect_run(Reader(files))['consistent']


def test_native_writer_parity(tmp_path):
    from redpoint.model import prepare, write_json
    from redpoint.scenario import default_scenario
    from redpoint.session import report
    from redpoint.protocol import Pose
    root=prepare(default_scenario(),tmp_path/'run')
    (root/'poses.jsonl').write_text(''.join(json.dumps(Pose(t,t,t,-t,0,0,0,20,0,0,0,.5,2).dict())+'\n' for t in (10,11,13)),encoding='utf-8')
    meta=json.loads((root/'run.json').read_text())
    write_json(root/'run.json',{**meta,'state':'engine-smoke-completed','mode':'engine-smoke','report':report(root)})
    files={p.relative_to(root).as_posix():p.read_bytes() for p in root.rglob('*') if p.is_file()}
    result=inspect_run(Reader(files))
    assert result['consistent'],result['issues']
    assert result['recording']['elapsed_s']==3
    assert result['recording']['max_sample_gap_s']==2
