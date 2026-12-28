from hashlib import sha256
import json
import sys
from threading import Event
from types import SimpleNamespace
import pytest

from skyfall.workspace import ProjectWorkspace
from skyfall.redpoint_inspection import RedpointRunInspection, RedpointInspectionInactive


@pytest.fixture
def saved(tmp_path,monkeypatch):
    source=tmp_path/'run'/'run.json';source.parent.mkdir();source.write_bytes(b'{}')
    w=ProjectWorkspace();w.new('host',tmp_path/'host.skyfall.json');w.add_native('flight','REDPOINT',source);w.save()
    def inspect(resources,checkpoint):
        raw=resources.read_bytes('run.json');checkpoint()
        return dict(protocol=1,kind='redpoint-saved-run-inspection',source_sha256=sha256(raw).hexdigest(),
            simulation_performed=False,numerical='not_assessed',physical='not_assessed',mission_success='not_assessed')
    native=SimpleNamespace(RUN_INSPECTION_PROTOCOL=1,inspect_run=inspect)
    monkeypatch.setitem(sys.modules,'redpoint',SimpleNamespace(scoped_inspection=native))
    return RedpointRunInspection(w,'flight'),w,source,native


def test_bound_readonly_report(saved):
    session,w,p,n=saved;before=(p.read_bytes(),w.path.read_bytes())
    result=session.inspect_run(Event());session.validate_delivery()
    assert not result['current_execution_performed'] and not result['engineering_qualified']
    assert (p.read_bytes(),w.path.read_bytes())==before


@pytest.mark.parametrize('change',['source','host','scope','cancel','revoke'])
def test_stale_authority(saved,change):
    session,w,p,n=saved;cancel=Event()
    if change=='source':p.write_bytes(b'{"changed":1}')
    elif change=='host':w.path.write_bytes(b'{}')
    elif change=='scope':w.new('different',w.path.with_name('different.json'))
    elif change=='cancel':cancel.set()
    else:session.revoke()
    with pytest.raises((ValueError,InterruptedError)):session.inspect_run(cancel)


def test_pin_checked_on_actual_read(saved):
    session,w,p,n=saved
    def changed(resources,checkpoint):
        p.write_bytes(b'{"changed":1}')
        try:return resources.read_bytes('run.json')
        finally:p.write_bytes(b'{}')
    n.inspect_run=changed
    with pytest.raises(RedpointInspectionInactive):session.inspect_run(Event())


@pytest.mark.parametrize('protocol',[True,2,None])
def test_protocol_refusal(saved,protocol):
    session,w,p,n=saved;n.RUN_INSPECTION_PROTOCOL=protocol
    with pytest.raises(ValueError):session.inspect_run(Event())


def test_no_native_import_at_ui_load():
    import subprocess,os
    p=subprocess.run([sys.executable,'-c',"import sys; import skyfall.redpoint_ui; assert 'redpoint' not in sys.modules; assert 'jsbsim' not in sys.modules"],capture_output=True,text=True,env=os.environ.copy())
    assert p.returncode==0,p.stderr


def test_real_prepared_native_roundtrip(tmp_path):
    # Both installed protocols, no test double, no simulation runtimes required.
    pytest.importorskip('redpoint.scoped_inspection')
    root=tmp_path/'run';(root/'sim').mkdir(parents=True)
    model=b'{"name":"example"}'
    (root/'sim/model_resolved.json').write_bytes(model)
    source=root/'run.json'
    source.write_text(json.dumps(dict(schema_version=1,state='prepared',
        model_status='estimated-unvalidated',model_sha256=sha256(model).hexdigest())),encoding='utf-8')
    w=ProjectWorkspace();w.new('host',tmp_path/'host.json');w.add_native('flight','REDPOINT',source);w.save()
    session=RedpointRunInspection(w,'flight');result=session.inspect_run(Event());session.validate_delivery()
    assert result['native_report']['consistent']
    assert result['native_report']['recording'] is None
    assert result['native_report']['state']=='prepared'
    assert result['native_report']['simulation_performed'] is False
    assert result['resource_bytes_charged']==2*(source.stat().st_size+len(model)+2)


def test_linked_saved_run_refused(saved,tmp_path):
    session,w,p,n=saved;other=tmp_path/'other.json';other.write_bytes(p.read_bytes());p.unlink()
    try:p.symlink_to(other)
    except OSError:pytest.skip('Symlink privilege unavailable')
    with pytest.raises(ValueError):session.inspect_run(Event())


def test_cooperative_deadline(saved,monkeypatch):
    session,w,p,n=saved;values=iter([0,121])
    monkeypatch.setattr('skyfall.redpoint_inspection.monotonic',lambda:next(values))
    with pytest.raises(InterruptedError):session.inspect_run(Event())
