import json
import threading
import time
from types import SimpleNamespace
import pytest
from redpoint import reference_viewer as v
from redpoint.visual_identity import capture
from redpoint.protocol import Pose


def test_explicit_local_world_is_supported(tmp_path):
    mesh=tmp_path/'mesh.stl';mesh.write_bytes(b'mesh')
    command=['viewer','project','-OxcartStl='+str(mesh),'-RedpointCgX=0','-RedpointCgY=0','-RedpointCgZ=0']
    identity=dict(aircraft='c172s',visual=capture(command))
    runtime=dict(viewer_command=command,world={'schema_version':1,'mode':'local'})
    assert v.viewer_command(runtime,identity,'c172s')


def test_host_failure_releases_owned_process(viewer,tmp_path,monkeypatch):
    from redpoint import viewer_dock
    runtime,identity,origin,proc,sender,_=viewer
    monkeypatch.setattr(viewer_dock,'prepare_command',lambda command,output:(command,output/'window.json'))
    def host(process,stop,receipt):
        assert process is proc and receipt.name=='window.json'
        raise RuntimeError('DPI mismatch')
    with pytest.raises(RuntimeError,match='DPI'):
        with v.ViewerSession(runtime,identity,origin,tmp_path/'host-failed',on_viewer=host):
            pytest.fail('Failed host accepted')
    assert proc.returncode==0
    report=json.loads((tmp_path/'host-failed/reference-viewer.json').read_text())
    assert report['state']=='failed' and report['samples_sent']==0


@pytest.fixture
def viewer(tmp_path,monkeypatch):
    mesh=tmp_path/'registered.stl';mesh.write_bytes(b'synthetic visual test asset')
    runtime=dict(viewer_command=['viewer','project','-OxcartStl='+str(mesh),'-RedpointCgX=0','-RedpointCgY=0','-RedpointCgZ=0'])
    identity=dict(aircraft='c172s',visual=capture(runtime['viewer_command']))
    origin=dict(aircraft='c172s',airport='TEST',latitude=0,longitude=0,elevation_m=0)
    proc=SimpleNamespace(pid=123,returncode=None)
    proc.poll=lambda:proc.returncode
    proc.terminate=lambda:setattr(proc,'returncode',0)
    proc.kill=proc.terminate;proc.wait=lambda **k:proc.returncode
    packets=[];sender=SimpleNamespace(closed=False)
    sender.sendto=lambda packet,address:packets.append((packet,address)) or len(packet)
    sender.close=lambda:setattr(sender,'closed',True)
    monkeypatch.setattr(v,'subprocess',SimpleNamespace(Popen=lambda *a,**k:proc,STDOUT=-2))
    monkeypatch.setattr(v,'ports_available',lambda **k:None)
    monkeypatch.setattr(v,'wait_for_viewer',lambda *a,**k:True)
    monkeypatch.setattr(v,'DatagramSender',lambda:sender)
    return runtime,identity,origin,proc,sender,packets


def test_owned_viewer_receipt_and_cleanup(viewer,tmp_path):
    runtime,identity,origin,proc,sender,packets=viewer
    with v.ViewerSession(runtime,identity,origin,tmp_path/'viewer') as sink:
        sink(Pose(0,0,0,-30,0,0,0,20,0,0,0,0,2))
        sink(Pose(.05,1,0,-30,0,0,0,20,0,0,0,0,2))
    receipt=json.loads((tmp_path/'viewer/reference-viewer.json').read_text())
    assert receipt['state']=='completed' and receipt['samples_sent']==2
    assert sender.closed and proc.returncode==0 and len(packets)==2
    assert not any(t.name=='redpoint-reference-viewer' and t.is_alive() for t in threading.enumerate())


def test_viewer_exit_stops_paused_producer_and_retains_failure(viewer,tmp_path):
    runtime,identity,origin,proc,sender,_=viewer;stop=threading.Event()
    with pytest.raises(RuntimeError,match='exited'):
        with v.ViewerSession(runtime,identity,origin,tmp_path/'viewer',stop_event=stop):
            proc.returncode=7
            assert stop.wait(2)
    assert sender.closed
    assert json.loads((tmp_path/'viewer/reference-viewer.json').read_text())['state']=='failed'


def test_duplicate_clock_refuses_success(viewer,tmp_path):
    runtime,identity,origin,proc,sender,_=viewer
    with pytest.raises(ValueError,match='strictly increase'):
        with v.ViewerSession(runtime,identity,origin,tmp_path/'viewer') as sink:
            p=Pose(0,0,0,-30,0,0,0,20,0,0,0,0,2);sink(p);sink(p)
    assert sender.closed
    assert json.loads((tmp_path/'viewer/reference-viewer.json').read_text())['state']=='failed'


def test_mesh_changed_after_start_refuses_success(viewer,tmp_path):
    from pathlib import Path
    runtime,identity,origin,proc,sender,_=viewer
    with pytest.raises(ValueError,match='changed'):
        with v.ViewerSession(runtime,identity,origin,tmp_path/'viewer') as sink:
            Path(sink.runtime_identity['visual']['asset']).write_bytes(b'changed during flight')
    assert sender.closed and proc.returncode==0
    assert json.loads((tmp_path/'viewer/reference-viewer.json').read_text())['state']=='failed'


def test_cancelled_startup_releases_process(viewer,tmp_path,monkeypatch):
    runtime,identity,origin,proc,sender,_=viewer;stop=threading.Event()
    def wait(*args,**kwargs):stop.set();return False
    monkeypatch.setattr(v,'wait_for_viewer',wait)
    with pytest.raises(InterruptedError):
        with v.ViewerSession(runtime,identity,origin,tmp_path/'viewer',stop_event=stop):pytest.fail('Should not enter')
    assert proc.returncode==0
    assert json.loads((tmp_path/'viewer/reference-viewer.json').read_text())['state']=='stopped'


def test_viewer_uses_retained_mesh_when_source_is_changed(viewer,tmp_path):
    from pathlib import Path
    runtime,identity,origin,proc,sender,_=viewer
    original=Path(identity['visual']['asset']).read_bytes()
    with v.ViewerSession(runtime,identity,origin,tmp_path/'viewer') as sink:
        frozen=Path(sink.runtime_identity['visual']['asset'])
        assert frozen.read_bytes()==original and str(frozen) in ' '.join(sink.command)
        assert json.loads((tmp_path/'viewer/visual-identity.json').read_text())==sink.runtime_identity
        Path(identity['visual']['asset']).write_bytes(b'new source revision')
    assert frozen.read_bytes()==original
    assert json.loads((tmp_path/'viewer/reference-viewer.json').read_text())['runtime_identity']['visual']['sha256']==identity['visual']['sha256']


def test_cancel_before_viewer_start_does_not_launch(viewer,tmp_path,monkeypatch):
    runtime,identity,origin,proc,sender,_=viewer;stop=threading.Event();stop.set()
    monkeypatch.setattr(v.subprocess,'Popen',lambda *a,**k:pytest.fail('Cancelled viewer launched'))
    with pytest.raises(InterruptedError):
        with v.ViewerSession(runtime,identity,origin,tmp_path/'viewer',stop_event=stop):pytest.fail('Entered')
    assert json.loads((tmp_path/'viewer/reference-viewer.json').read_text())['state']=='stopped'


@pytest.mark.parametrize('field,value',[('schema_version',True),('scale',True),('cg_stl_mm',[False,0,0])])
def test_visual_registration_rejects_boolean_numeric_values(viewer,field,value):
    runtime,identity,origin,*_=viewer;identity['visual'][field]=value
    with pytest.raises(ValueError):v.viewer_command(runtime,identity,origin['aircraft'])


def test_live_reference_reaches_visual_sink_before_completion(viewer,tmp_path):
    pytest.importorskip('redpoint.live_session',reason='Combined integration requires continuous-session PR')
    from redpoint.cayley_headless import default_request
    from redpoint.cayley_bridge import load
    runtime,identity,origin,proc,sender,packets=viewer
    request=default_request();request['duration_s']=.2;seen=[]
    def receive(pose):
        assert proc.returncode is None and packets
        seen.append(pose)
    v.live(request,tmp_path/'live',runtime=runtime,identity=identity,callback=receive)
    _,doc,poses=load(tmp_path/'live/flight/reference.json')
    assert len(poses)==len(packets)==len(seen)>2
    assert doc['execution']['live'] and sender.closed
    assert json.loads((tmp_path/'live/visual-session.json').read_text())['state']=='completed'


def test_real_workbench_launches_combined_visual_session(viewer,tmp_path,monkeypatch):
    pytest.importorskip('redpoint.live_session',reason='Combined integration requires continuous-session PR')
    import tkinter as tk
    from redpoint.desktop import Workbench
    from redpoint.reference_flight_ui import AIRCRAFT_LABELS
    runtime,identity,origin,proc,sender,packets=viewer
    root=tk.Tk();root.withdraw();w=Workbench(root)
    try:
        w.aircraft_choice.set(next(iter(AIRCRAFT_LABELS)));w.select_aircraft()
        request=w.reference_setup.get();request['duration_s']=.2;w.reference_setup.set_request(request)
        monkeypatch.setattr(w,'scenario',lambda:runtime)
        monkeypatch.setattr('redpoint.desktop.run_path',lambda:tmp_path/'gui')
        w.live_reference.visual.identity=identity;w.live_reference.visual.enabled.set(True)
        w.live_reference.start();deadline=time.monotonic()+10
        while w.task_active and time.monotonic()<deadline:root.update();time.sleep(.01)
        assert not w.task_active and len(w.samples)==len(packets)>2
        assert sender.closed and proc.returncode==0
        assert json.loads((tmp_path/'live-reference-gui/visual-session.json').read_text())['state']=='completed'
    finally:w.close()
