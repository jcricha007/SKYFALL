from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import queue
from types import SimpleNamespace
import tkinter as tk
import pytest
from redpoint import aircraft_project as native
from redpoint.desktop import Workbench
from redpoint.hosted_project import HostedProject
from redpoint.scenario import default_scenario
from skyfall.contracts import Artifact, InputRevision, fingerprint_file, stale_artifact_ids
from skyfall.native_references import available_native_references, prepare_native_open
from skyfall.native_sessions import NativeSession, PROTOCOL
from skyfall.redpoint_publication import publish_redpoint_revision
from skyfall.workspace import ProjectWorkspace


def saved_project(tmp_path):
    path = tmp_path/'aircraft.redpoint.json'
    document = native.create('Aircraft', default_scenario())
    native.save(path, document)
    workspace = ProjectWorkspace();workspace.new('Host', tmp_path/'project.skyfall.json')
    workspace.add_native('flight', 'REDPOINT', path)
    artifact_path = tmp_path/'result.json';artifact_path.write_text('{}')
    artifact = Artifact('flight-result', fingerprint_file(artifact_path), 'fixture', '1',
        (InputRevision('flight', workspace.manifest.native_files[0].revision),), artifact_path.name,
        '2026-11-17T00:00:00Z', (('altitude', 'm'),), 'NED', ('aircraft',))
    workspace.manifest = replace(workspace.manifest, artifacts=(artifact,));workspace.save()
    return workspace, path, document


def test_redpoint_loaded_identity_authorizes_the_matching_save(tmp_path):
    workspace, _path, document = saved_project(tmp_path)
    request = prepare_native_open(workspace, 'REDPOINT', 'flight')
    session = NativeSession.__new__(NativeSession)
    session.application = 'REDPOINT'
    session.state = 'opening_reference'
    session.detail = ''
    session.events = queue.Queue()
    session.loaded_reference = request
    session.publication = None
    session._opening_prior = None
    session.process = SimpleNamespace(poll=lambda: None)
    session.events.put({'protocol': PROTOCOL, 'application': 'REDPOINT',
        'event': 'reference_loaded', 'reference_id': request.reference_id,
        'native_project_id': document['id']})
    session.poll()
    assert session.state == 'ready' and session._native_project_id == document['id']
    saved = 'sha256:' + '1' * 64
    session.events.put({'protocol': PROTOCOL, 'application': 'REDPOINT',
        'event': 'reference_saved', 'reference_id': request.reference_id,
        'path': request.path, 'base_revision': request.revision,
        'saved_revision': saved, 'native_project_id': document['id']})
    session.poll()
    assert session.state == 'ready'
    assert session.publication.saved_revision == saved


@pytest.fixture
def workbench():
    root=tk.Tk();root.withdraw();app=Workbench(root);events=[]
    adapter=HostedProject(app, lambda kind, **values:events.append((kind, values)))
    try:yield root,app,adapter,events
    finally:app._project_close_accepted=True;app.close()


def test_real_editor_save_publish_and_reopen_preserves_design_and_stales_results(tmp_path, workbench):
    root,app,adapter,events=workbench
    workspace,path,document=saved_project(tmp_path)
    assert [item.id for item in available_native_references(workspace, 'REDPOINT')]==['flight']
    request=prepare_native_open(workspace,'REDPOINT','flight')
    assert adapter.open(request.reference_id,request.path,request.revision)==document['id']
    scenario=app.scenario();scenario['name']='Hosted edit';app.configuration.set(scenario)
    old_host=workspace.path.read_bytes();app.aircraft_project.save()
    assert workspace.path.read_bytes()==old_host
    kind, values=events[-1];assert kind=='reference_saved'
    publication=SimpleNamespace(**values,authority=request.authority)
    receipt=publish_redpoint_revision(workspace,publication)
    assert receipt.stale_artifact_ids==('flight-result',)
    assert stale_artifact_ids(workspace.manifest)=={'flight-result'}
    restored=ProjectWorkspace();restored.open(workspace.path)
    assert restored.manifest==workspace.manifest and not workspace.dirty
    result=native.load(path)
    assert result['scenario']['name']=='Hosted edit' and result['id']==document['id']
    assert result['design']==document['design']
    assert app.aircraft_project.flight_binding(app.scenario())['project_id']==document['id']


@pytest.mark.parametrize('change',['native','asset','host','scope','identity'])
def test_publication_refuses_changed_authority_and_preserves_manifest(tmp_path,change):
    workspace,path,document=saved_project(tmp_path)
    request=prepare_native_open(workspace,'REDPOINT','flight')
    asset=tmp_path/'input.dat';asset.write_bytes(b'source')
    document=native.attach_asset(document,asset,tmp_path)
    pin=native.save(path,document,expected_sha256=request.revision[7:])
    publication=SimpleNamespace(reference_id='flight',path=str(path.resolve()),base_revision=request.revision,
        saved_revision='sha256:'+pin,native_project_id=document['id'],authority=request.authority)
    if change=='native':path.write_bytes(path.read_bytes()+b' ')
    if change=='asset':(tmp_path/document['assets'][0]['path']).write_bytes(b'changed')
    if change=='host':workspace.path.write_bytes(workspace.path.read_bytes()+b' ')
    if change=='scope':workspace.open(workspace.path)
    if change=='identity':publication.native_project_id='other'
    before=workspace.path.read_bytes()
    with pytest.raises(ValueError):publish_redpoint_revision(workspace,publication)
    assert workspace.path.read_bytes()==before


@pytest.mark.parametrize('failure',['before','after'])
def test_publication_write_error_is_classified_from_exact_disk_bytes(tmp_path,monkeypatch,failure):
    workspace,path,document=saved_project(tmp_path);request=prepare_native_open(workspace,'REDPOINT','flight')
    document=native.revise(document,scenario=dict(document['scenario'],name='Edited'))
    pin=native.save(path,document,expected_sha256=request.revision[7:])
    publication=SimpleNamespace(reference_id='flight',path=str(path.resolve()),base_revision=request.revision,
        saved_revision='sha256:'+pin,native_project_id=document['id'],authority=request.authority)
    import skyfall.workspace as module
    original=module.save_manifest;before=workspace.path.read_bytes()
    def fail(*args):
        if failure=='after':original(*args)
        raise OSError('injected write failure')
    monkeypatch.setattr(module,'save_manifest',fail)
    if failure=='before':
        with pytest.raises(OSError):publish_redpoint_revision(workspace,publication)
        assert workspace.path.read_bytes()==before and not workspace.dirty
    else:
        receipt=publish_redpoint_revision(workspace,publication)
        assert receipt.recovered_after_write_error
        assert workspace.manifest.native_files[0].revision==publication.saved_revision


def test_hosted_open_refuses_dirty_busy_stale_and_changed_assets(tmp_path,workbench):
    root,app,adapter,events=workbench
    workspace,path,document=saved_project(tmp_path);request=prepare_native_open(workspace,'REDPOINT','flight')
    scenario=app.scenario();app.configuration.set(dict(scenario,name='Unsaved'))
    with pytest.raises(ValueError,match='unsaved'):adapter.open('flight',path,request.revision)
    assert app.scenario()['name']=='Unsaved' and not events
    app.configuration.set(scenario)
    with pytest.raises(ValueError,match='changed'):adapter.open('flight',path,'sha256:'+'0'*64)
    assert adapter.open('flight',path,request.revision)==document['id']
    app.aircraft_project.modified=True
    with pytest.raises(ValueError,match='unsaved'):adapter.open('flight',path,request.revision)
    assert adapter.binding['native_project_id']==document['id']


def test_save_as_detaches_shared_reference_without_publishing(tmp_path,workbench,monkeypatch):
    root,app,adapter,events=workbench
    workspace,path,document=saved_project(tmp_path);request=prepare_native_open(workspace,'REDPOINT','flight')
    adapter.open('flight',path,request.revision);original=path.read_bytes();manifest=workspace.path.read_bytes()
    destination=tmp_path/'copy.redpoint.json'
    monkeypatch.setattr('redpoint.aircraft_project_ui.filedialog.asksaveasfilename',lambda **kw:str(destination))
    app.aircraft_project.save(True)
    assert adapter.binding is None and events[-1][0]=='reference_detached'
    assert path.read_bytes()==original and workspace.path.read_bytes()==manifest and destination.is_file()


def test_actual_owned_tk_worker_load_save_publish_and_close(tmp_path):
    import subprocess,sys,time
    from skyfall.native_sessions import NativeSession
    workspace,path,document=saved_project(tmp_path)
    request=prepare_native_open(workspace,'REDPOINT','flight')
    # Test fixture drives the real editor on its own Tk thread and answers only
    # its owned close dialog. Production protocol and launch path are unchanged.
    fixture=tmp_path/'worker_fixture.py'
    fixture.write_text('''from tkinter import messagebox
from skyfall import native_worker as worker
messagebox.askokcancel=lambda *a,**kw:True
original_mount=worker.mount
original_emit=worker.emit
apps=[]
def mount(*args):
    app=original_mount(*args);apps.append(app);return app
def emit(application,event,**values):
    original_emit(application,event,**values)
    if event=='reference_loaded':
        def save():
            app=apps[0];scenario=app.scenario();scenario['name']='Owned process edit'
            app.configuration.set(scenario);app.aircraft_project.save()
        apps[0].root.after(50,save)
worker.mount=mount;worker.emit=emit
raise SystemExit(worker.main())
''',encoding='utf-8')
    root=tk.Tk();root.geometry('900x700')
    container=tk.Frame(root,container=True);container.pack(fill='both',expand=True);root.update()
    process=None
    log=(tmp_path/'worker.log').open('w',encoding='utf-8')
    def launch(command,**options):
        nonlocal process
        options['stderr']=log
        process=subprocess.Popen(command[:3]+[str(fixture)]+command[4:],**options)
        return process
    session=NativeSession('REDPOINT',container.winfo_id(),popen=launch)
    def until(predicate,seconds=15):
        deadline=time.monotonic()+seconds
        while not predicate() and time.monotonic()<deadline:
            root.update();session.poll();time.sleep(.01)
            if session.state=='failed':pytest.fail(session.detail)
        assert predicate(),session.detail
    try:
        until(lambda:session.state=='ready')
        assert session.request_open_reference(request)
        until(lambda:session.publication is not None)
        assert native.load(path)['scenario']['name']=='Owned process edit'
        receipt=publish_redpoint_revision(workspace,session.publication)
        session.accept_publication(receipt)
        assert session.publication is None and receipt.stale_artifact_ids==('flight-result',)
        session.request_close();until(lambda:not session.alive)
        session.poll();assert session.state=='closed' and process.returncode==0
    finally:
        if process is not None and process.poll() is None:
            process.terminate();process.wait(timeout=5)
        if process is not None:
            session._reader.join(2)
        log.close();root.destroy()
