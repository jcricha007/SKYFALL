from hashlib import sha256
import json
from threading import Thread
import pytest
from skyfall.workspace import ProjectWorkspace
from skyfall.redpoint_preparation import RedpointDemoScenario, _demo_bytes


@pytest.fixture
def demo(tmp_path,monkeypatch):
    w=ProjectWorkspace();w.new('host',tmp_path/'host.json');w.save()
    raw=json.dumps(dict(schema_version=1,name='Demonstration',overrides={},
        fidelity={'status':'estimated-unvalidated'},sitl_executable='',viewer_command=[])).encode()
    monkeypatch.setattr('skyfall.redpoint_preparation._demo_bytes',lambda:raw)
    return RedpointDemoScenario(w),w,raw


def test_create_explicit_demo_and_save_reference(demo):
    plan,w,raw=demo
    assert not plan.destination.exists()
    reference=plan.create_and_save()
    assert plan.destination.read_bytes()==raw and not w.dirty
    item=w._native(reference)
    assert item.tool=='REDPOINT' and item.revision=='sha256:'+sha256(raw).hexdigest()
    assert not w.manifest.artifacts
    assert not list(w.root.rglob('capsule'))
    with pytest.raises(ValueError):plan.create_and_save()


@pytest.mark.parametrize('change',['disk','scope','dirty','template'])
def test_changed_confirmation_authority_refuses(demo,change):
    plan,w,raw=demo
    if change=='disk':w.path.write_bytes(b'{}')
    elif change=='scope':w.new('other',w.path.with_name('other.json'))
    elif change=='dirty':
        source=w.root/'other.json';source.write_bytes(b'{}');w.add_native('other','REDPOINT',source)
    else:plan.raw=b'{}'
    with pytest.raises(ValueError):plan.create_and_save()
    assert not plan.destination.exists()


def test_exclusive_creation_never_overwrites(demo):
    plan,w,raw=demo;plan.destination.parent.mkdir(parents=True);plan.destination.write_bytes(b'user data')
    with pytest.raises(FileExistsError):plan.create_and_save()
    assert plan.destination.read_bytes()==b'user data' and not w.manifest.native_files


def test_failed_save_retains_demo_without_claiming_registration(demo,monkeypatch):
    plan,w,raw=demo;prior=w.manifest;disk=w.path.read_bytes()
    def failed():raise OSError('save failed')
    monkeypatch.setattr(w,'save',failed)
    with pytest.raises(OSError):plan.create_and_save()
    assert w.manifest is prior and w.path.read_bytes()==disk
    assert plan.destination.read_bytes()==raw


def test_demo_owner_thread_only(demo):
    plan,w,raw=demo;errors=[]
    def run():
        try:plan.create_and_save()
        except Exception as exc:errors.append(exc)
    worker=Thread(target=run);worker.start();worker.join(5)
    assert len(errors)==1 and isinstance(errors[0],ValueError)
    assert not plan.destination.exists()


def test_missing_native_template_creates_nothing(demo,monkeypatch):
    plan,w,raw=demo
    def missing():raise ImportError('native missing')
    monkeypatch.setattr('skyfall.redpoint_preparation._demo_bytes',missing)
    with pytest.raises(ImportError):RedpointDemoScenario(w)
    assert not (w.root/'.skyfall-redpoint').exists()


def test_linked_demo_parent_refused(demo,tmp_path):
    plan,w,raw=demo;target=tmp_path/'external';target.mkdir()
    try:(w.root/'.skyfall-redpoint').symlink_to(target,target_is_directory=True)
    except OSError:pytest.skip('Symlink privilege unavailable')
    with pytest.raises(ValueError):plan.create_and_save()
    assert not list(target.iterdir())


def test_installed_template_capture_does_not_import_numerical_runtime():
    import subprocess,sys,os
    pytest.importorskip('redpoint.owned_scenario')
    p=subprocess.run([sys.executable,'-c',"import sys,json;from skyfall.redpoint_preparation import _demo_bytes;v=json.loads(_demo_bytes());assert v['fidelity']['status']=='estimated-unvalidated';assert not any(n in sys.modules for n in ('numpy','jsbsim','yaml','oxcart_owned_process','redpoint.session'))"],env=os.environ.copy(),text=True,capture_output=True)
    assert p.returncode==0,p.stderr


def test_actual_tk_create_demo_selects_saved_reference(tmp_path,monkeypatch):
    import tkinter as tk
    from skyfall.project_ui import WorkspaceApp
    try:root=tk.Tk()
    except tk.TclError:pytest.skip('Actual Tk requires a display')
    try:
        app=WorkspaceApp(root);app.open_project();root.geometry('1050x700');root.update()
        w=app.project.workspace;w.new('host',tmp_path/'host.json');w.save();app.project.refresh()
        panel=app.project.redpoint_preparation_panel
        index=list(app.project.view_picker['values']).index('REDPOINT preparation')
        app.project.view_picker.current(index);app.project._pick_workspace_view();root.update()
        monkeypatch.setattr('skyfall.redpoint_preparation._demo_bytes',lambda:b'{"name":"demo"}')
        monkeypatch.setattr('skyfall.redpoint_prepare_ui.messagebox.askyesno',lambda *a,**k:True)
        assert panel.demo_button.winfo_ismapped() and panel.new_redpoint_demo_scenario()
        assert len(w.manifest.native_files)==1 and not w.dirty
        assert app.project.selected_reference().id==w.manifest.native_files[0].id
        assert not panel.running() and 'Demo scenario saved' in panel.detail.get('1.0','end')
        app.home();root.update()
    finally:root.destroy()


@pytest.mark.parametrize('response',['decline','scope_change'])
def test_demo_modal_cannot_authorize_new_scope(monkeypatch,response):
    from types import SimpleNamespace
    from skyfall.redpoint_prepare_ui import RedpointPreparationPanel
    panel=object.__new__(RedpointPreparationPanel);panel.closed=False;panel._serial=0
    panel.running=lambda:False;messages=[];panel.show=messages.append;writes=[]
    panel.workbench=SimpleNamespace(workspace=object(),app=SimpleNamespace(root=None))
    plan=SimpleNamespace(destination='fresh-demo.json',create_and_save=lambda:writes.append('write'))
    monkeypatch.setattr('skyfall.redpoint_prepare_ui.RedpointDemoScenario',lambda w:plan)
    def dialog(*a,**kw):
        if response=='scope_change':panel._serial+=1;return True
        return False
    ticket=SimpleNamespace(run=lambda action:action(),dialog=dialog,check=lambda:None)
    assert panel.new_redpoint_demo_scenario.__wrapped__(panel,ticket) is False
    assert not writes
