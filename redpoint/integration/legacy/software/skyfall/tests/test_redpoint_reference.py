import json
import sys
from threading import Event
from hashlib import sha256
import pytest
from skyfall.workspace import ProjectWorkspace
from skyfall.redpoint_reference import RedpointReferenceInspection
from redpoint import scoped_reference
from redpoint.cayley_bridge import COMMIT


def recording():
    return dict(schema_version=1,kind='redpoint-cayley-reference',source_commit=COMMIT,
        physics_authority='cayley-reference-only',units='SI-radians-NED-MSL',
        origin=dict(airport='LSGS',latitude=46.2,longitude=7.3,elevation_m=482,aircraft='c172s'),
        samples=[dict(t=2,north=1,east=2,altitude_msl=582,roll=.1,pitch=.2,heading_true=1.3,ias=30,tas=32)])


@pytest.fixture
def saved(tmp_path):
    p=tmp_path/'reference.json';p.write_text(json.dumps(recording()))
    w=ProjectWorkspace();w.new('host',tmp_path/'host.skyfall.json');w.add_native('reference','REDPOINT',p);w.save()
    return RedpointReferenceInspection(w,'reference'),w,p


def test_real_reference_report_does_not_execute_or_modify(saved):
    session,w,p=saved;before=(p.read_bytes(),w.path.read_bytes())
    report=session.inspect_run(Event());session.validate_delivery()
    assert (p.read_bytes(),w.path.read_bytes())==before
    assert not report['engineering_qualified'] and not report['current_execution_performed']
    native=report['native_report']
    assert native['physics_authority']=='cayley-reference-only'
    assert native['native_run'] is native['simulation_performed'] is native['playback_performed'] is False
    assert native['samples']==1 and native['duration_s']==0
    assert native['source_sha256']==sha256(p.read_bytes()).hexdigest()


@pytest.mark.parametrize('change',['source','host','scope','cancel','revoke'])
def test_reference_stale_authority(saved,change):
    session,w,p=saved;cancel=Event()
    if change=='source':p.write_bytes(b'{}')
    elif change=='host':w.path.write_bytes(b'{}')
    elif change=='scope':w.new('different',w.path.with_name('different.json'))
    elif change=='cancel':cancel.set()
    else:session.revoke()
    with pytest.raises((ValueError,InterruptedError)):session.inspect_run(cancel)


@pytest.mark.parametrize('key,value',[('protocol',True),('physics_authority','native'),('native_run',True),('playback_performed',True),('source_sha256','0'*64),('physical','passed')])
def test_promoted_or_unbound_report_refused(saved,monkeypatch,key,value):
    session,w,p=saved;real=scoped_reference.inspect_reference
    def changed(*a,**k):return {**real(*a,**k),key:value}
    monkeypatch.setattr(scoped_reference,'inspect_reference',changed)
    with pytest.raises(ValueError):session.inspect_run(Event())


@pytest.mark.parametrize('raw',[b'{"a":1,"a":2}',b'{"a":NaN}',b'[]',b'\xff'])
def test_bad_reference_json(raw):
    class Reads:
        def read_bytes(self,*a,**k):return raw
    with pytest.raises(ValueError):scoped_reference.inspect_reference(Reads())


def test_native_recheck_detects_changed_bytes():
    raw=json.dumps(recording()).encode()
    class Reads:
        count=0
        def read_bytes(self,*a,**k):
            self.count+=1
            return raw if self.count==1 else b'{}'
    with pytest.raises(ValueError,match='changed'):scoped_reference.inspect_reference(Reads())


def test_source_restored_during_parser_still_rejected(saved,monkeypatch):
    session,w,p=saved;original=p.read_bytes()
    def changed(resources,**kwargs):
        p.write_bytes(b'{}')
        try:return resources.read_bytes('reference.json')
        finally:p.write_bytes(original)
    monkeypatch.setattr(scoped_reference,'inspect_reference',changed)
    with pytest.raises(ValueError):session.inspect_run(Event())


def test_reference_symlink_rejected(saved,tmp_path):
    session,w,p=saved;other=tmp_path/'other.json';other.write_bytes(p.read_bytes());p.unlink()
    try:p.symlink_to(other)
    except OSError:pytest.skip('Symlinks unavailable')
    with pytest.raises(ValueError):session.inspect_run(Event())


def test_reference_deadline(saved,monkeypatch):
    session,w,p=saved;values=iter([0,121])
    monkeypatch.setattr('skyfall.redpoint_reference.monotonic',lambda:next(values))
    with pytest.raises(InterruptedError):session.inspect_run(Event())


def test_wrong_runtime_protocol(saved,monkeypatch):
    session,w,p=saved;monkeypatch.setattr(scoped_reference,'REFERENCE_INSPECTION_PROTOCOL',True)
    with pytest.raises(ValueError):session.inspect_run(Event())


def test_evidence_panel_routes_reference_and_marks_replay_only(saved,monkeypatch):
    from test_redpoint_ui import setup_panel, start
    from types import SimpleNamespace
    session,w,p=saved
    panel,callbacks,messages,unused,ticket=setup_panel(monkeypatch,lambda cancel:{})
    panel.workbench.workspace=w
    panel.workbench.selected_reference=lambda:SimpleNamespace(id='reference',path='reference.json')
    assert start(panel,ticket)
    panel._thread.join(5)
    callbacks.pop(0)()
    assert any('CAPTURED CAYLEY REFERENCE, NOT NATIVE FLIGHT OR PILOTING' in message for message in messages)
    assert not panel.running()


def test_reference_more_than_one_megabyte_supported(saved):
    session,w,p=saved
    document=recording()
    row=document['samples'][0]
    document['samples']=[{**row,'t':n} for n in range(10000)]
    p.write_text(json.dumps(document))
    assert p.stat().st_size > 1024**2
    w.new('large recording',w.path.with_name('large.skyfall.json'));w.add_native('reference','REDPOINT',p);w.save()
    result=RedpointReferenceInspection(w,'reference').inspect_run(Event())
    assert result['native_report']['samples']==10000
