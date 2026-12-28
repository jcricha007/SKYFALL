from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
import time
import pytest

from skyfall.redpoint_prepare_ui import RedpointPreparationPanel
from skyfall.project_mutations import _journal_check, MutationRefused


def setup_panel(monkeypatch,operation):
    panel=object.__new__(RedpointPreparationPanel);callbacks=[];messages=[]
    panel.frame=SimpleNamespace(after=lambda delay,fn:callbacks.append(fn) or len(callbacks),after_cancel=lambda ident:None)
    panel.closed=False;panel._thread=panel._cancel=panel._session=panel._poll_id=None
    panel._serial=0;panel._poll_failed=False;panel._selection=None
    panel.workbench=SimpleNamespace(workspace=object(),frame=object(),app=SimpleNamespace(root=None),
        selected_reference=lambda:SimpleNamespace(id='run'))
    panel.workbench.redpoint_preparation_panel=panel
    session=SimpleNamespace(reference_id='run',directory='fresh-evidence',revoke=lambda:None,discard_registration=lambda:None,validate_delivery=lambda:None,execute=lambda cancel,**kwargs:operation(cancel))
    monkeypatch.setattr('skyfall.redpoint_prepare_ui.RedpointScenarioPreparation',lambda *a:session)
    ticket=SimpleNamespace(run=lambda f:f(),dialog=lambda *a,**k:True,check=lambda:None)
    panel.show=messages.append
    return panel,callbacks,messages,session,ticket


def start(panel,ticket): return panel.prepare_redpoint_scenario.__wrapped__(panel,ticket)


def test_cancel_repeated_navigation_owned_until_exit(monkeypatch):
    release=Event();panel,callbacks,messages,session,ticket=setup_panel(monkeypatch,lambda c:release.wait(3))
    try:
        assert start(panel,ticket) and panel.running()
        assert start(panel,ticket) is False
        with pytest.raises(MutationRefused):_journal_check(panel.workbench,'new')
        with patch('skyfall.redpoint_prepare_ui.messagebox.askyesno',return_value=True):assert panel.can_close() is False
        assert panel._cancel.is_set() and panel.running()
        with pytest.raises(RuntimeError):panel.unmount()
    finally:
        release.set();panel._thread.join(5)
    callbacks.pop(0)()
    assert not panel.running() and panel.can_close()
    assert not any('REDPOINT OWNED OPERATION' in m for m in messages)


@pytest.mark.parametrize('failure',[False,True])
@pytest.mark.parametrize('stale',['serial','workspace','frame','disk','selection'])
def test_stale_results_and_errors_not_rendered(monkeypatch,failure,stale):
    def operation(cancel):
        if failure:raise ValueError('private/untrusted native details')
        return {'test':'report'}
    panel,callbacks,messages,session,ticket=setup_panel(monkeypatch,operation)
    assert start(panel,ticket);panel._thread.join(5)
    if stale=='serial':panel._serial+=1
    elif stale=='workspace':panel.workbench.workspace=object()
    elif stale=='frame':panel.workbench.frame=object()
    elif stale=='selection':panel.workbench.selected_reference=lambda:None
    else:
        def changed():raise ValueError()
        session.validate_delivery=changed
    callbacks.pop(0)()
    assert not panel.running()
    assert not any('report' in m and 'CAPTURED' in m for m in messages)
    assert not any('private/untrusted' in m for m in messages)


def test_after_failure_retains_ownership(monkeypatch):
    release=Event();panel,callbacks,messages,session,ticket=setup_panel(monkeypatch,lambda c:release.wait(3))
    def broken(*a):raise RuntimeError('scheduler failed')
    panel.frame.after=broken
    try:
        assert not start(panel,ticket)
        assert panel.running() and panel._cancel.is_set()
    finally:
        release.set();panel._thread.join(5)
    assert not panel.running()


def test_thread_start_failure_allows_retry(monkeypatch):
    panel,callbacks,messages,session,ticket=setup_panel(monkeypatch,lambda c:{})
    with patch('skyfall.redpoint_prepare_ui.Thread.start',side_effect=RuntimeError()):
        assert not start(panel,ticket)
    assert not panel.running() and panel.can_close()


def test_modal_selection_change_no_launch(monkeypatch):
    panel,callbacks,messages,session,ticket=setup_panel(monkeypatch,lambda c:pytest.fail('No worker'))
    def dialog(*a,**k):panel.workbench.selected_reference=lambda:None;return True
    ticket.dialog=dialog
    assert not start(panel,ticket) and not panel.running()


def test_register_requires_same_session_after_modal(monkeypatch):
    panel,callbacks,messages,session,ticket=setup_panel(monkeypatch,lambda c:{})
    panel._session=session
    session.register_and_save=lambda:pytest.fail('Stale dialog must not register')
    def dialog(*a,**kw):panel._serial+=1;return True
    ticket.dialog=dialog
    assert panel.register_redpoint_run.__wrapped__(panel,ticket) is False


def test_register_success_refreshes_only_owner(monkeypatch):
    panel,callbacks,messages,session,ticket=setup_panel(monkeypatch,lambda c:{})
    panel._session=session;events=[]
    proof=object();session.verify_registration=lambda cancel:proof
    session.register_and_save=lambda value:events.append('registered') if value is proof else pytest.fail('Wrong proof')
    panel.workbench.refresh=lambda:events.append('refreshed')
    assert panel.register_redpoint_run.__wrapped__(panel,ticket)
    panel._thread.join(5);callbacks.pop(0)()
    assert events==['registered','refreshed']


def test_actual_tk_owned_cancel_navigation_and_restart(tmp_path,monkeypatch):
    import tkinter as tk
    from skyfall.project_ui import WorkspaceApp
    try:root=tk.Tk()
    except tk.TclError:pytest.skip('Actual Tk requires a display')
    app=None;release=Event();active=None
    try:
        app=WorkspaceApp(root);app.open_project();root.geometry('1050x700');root.update()
        w=app.project.workspace;source=tmp_path/'scenario.json';source.write_bytes(b'{}')
        w.new('host',tmp_path/'host.json');w.add_native('scenario','REDPOINT',source);w.save()
        app.project.refresh();app.project.table.selection_set('0');app.project.inspect_selected()
        panel=app.project.redpoint_preparation_panel
        index=list(app.project.view_picker['values']).index('REDPOINT preparation')
        app.project.view_picker.current(index);app.project._pick_workspace_view();root.update()
        assert panel.prepare_button.winfo_ismapped() and panel.cancel_button.winfo_width()>20
        def execute(cancel,**kwargs):
            assert release.wait(5),'Test must release its own fake operation'
            return {'state':'completed'}
        session=SimpleNamespace(reference_id='scenario',directory=tmp_path/'new-evidence',
            revoke=lambda:None,validate_delivery=lambda:None,execute=execute)
        monkeypatch.setattr('skyfall.redpoint_prepare_ui.RedpointScenarioPreparation',lambda *a:session)
        monkeypatch.setattr('skyfall.redpoint_prepare_ui.messagebox.askyesno',lambda *a,**kw:True)
        assert panel.prepare_redpoint_scenario();active=panel
        assert panel.prepare_redpoint_scenario() is False
        frame=app.project.frame
        app.home();root.update()
        assert app.project.frame is frame and panel.running() and panel._cancel.is_set()
        release.set()
        deadline=time.monotonic()+5
        while panel.running() and time.monotonic()<deadline:root.update();time.sleep(.01)
        assert not panel.running()
        assert 'REDPOINT OWNED OPERATION' not in panel.detail.get('1.0','end')
        app.home();root.update();app.open_project();root.update()
        assert app.project.redpoint_preparation_panel is not panel
        assert not app.project.redpoint_preparation_panel.running()
    finally:
        release.set()
        if active is not None and active._thread is not None:
            active.cancel();active._thread.join(5);root.update()
        root.destroy()


@pytest.mark.parametrize('change',['cancel','serial','workspace','selection'])
def test_registration_verifier_never_saves_after_authority_change(monkeypatch,change):
    release=Event();panel,callbacks,messages,session,ticket=setup_panel(monkeypatch,lambda c:{})
    events=[];panel._session=session
    session.verify_registration=lambda cancel:release.wait(5) or object()
    session.register_and_save=lambda proof:events.append('unexpected save')
    try:
        assert panel.register_redpoint_run.__wrapped__(panel,ticket)
        with pytest.raises(MutationRefused):_journal_check(panel.workbench,'new')
        assert not panel.register_redpoint_run.__wrapped__(panel,ticket)
        if change=='cancel':panel.cancel()
        elif change=='serial':panel._serial+=1
        elif change=='workspace':panel.workbench.workspace=object()
        else:panel.workbench.selected_reference=lambda:None
    finally:
        release.set();panel._thread.join(5)
    callbacks.pop(0)()
    assert not events and not panel.running()


@pytest.mark.parametrize('cancel_verification',[False,True])
def test_actual_tk_registration_verifier_success_or_cancel(tmp_path,monkeypatch,cancel_verification):
    import tkinter as tk
    from threading import get_ident
    from skyfall.project_ui import WorkspaceApp
    try:root=tk.Tk()
    except tk.TclError:pytest.skip('Actual Tk requires a display')
    release=Event();entered=Event();panel=None;events=[];owner=get_ident();proof=object()
    try:
        app=WorkspaceApp(root);app.open_project();root.geometry('1050x700');root.update()
        w=app.project.workspace;source=tmp_path/'scenario.json';source.write_bytes(b'{}')
        w.new('host',tmp_path/'host.json');w.add_native('scenario','REDPOINT',source);w.save()
        app.project.refresh();app.project.table.selection_set('0');app.project.inspect_selected()
        panel=app.project.redpoint_preparation_panel
        index=list(app.project.view_picker['values']).index('REDPOINT preparation')
        app.project.view_picker.current(index);app.project._pick_workspace_view();root.update()
        def verify(cancel):
            assert get_ident()!=owner
            entered.set();assert release.wait(5),'Test must release verification'
            return proof
        def register(value):
            assert value is proof and get_ident()==owner
            events.append('saved')
            output=tmp_path/'run.json';output.write_bytes(b'{}')
            w.add_native('rp_fake-run','REDPOINT',output);w.save()
        session=SimpleNamespace(reference_id='scenario',operation_id='rp_fake',directory=tmp_path/'fresh',
            revoke=lambda:None,discard_registration=lambda:events.append('discarded'),
            validate_delivery=lambda:None,verify_registration=verify,register_and_save=register)
        panel._session=session
        monkeypatch.setattr('skyfall.redpoint_prepare_ui.messagebox.askyesno',lambda *a,**kw:True)
        assert panel.register_redpoint_run();assert entered.wait(2)
        assert panel.register_redpoint_run() is False
        if cancel_verification:panel.cancel_button.invoke()
        release.set();deadline=time.monotonic()+5
        while panel.running() and time.monotonic()<deadline:root.update();time.sleep(.01)
        assert not panel.running()
        assert ('saved' in events) is (not cancel_verification)
        if cancel_verification:assert 'discarded' in events
        else:
            assert 'registered and host saved' in panel.detail.get('1.0','end')
            assert app.project.selected_reference().id=='rp_fake-run'
            assert app.project.tabs.select()==str(app.project.redpoint_inspection_panel.frame)
    finally:
        release.set()
        if panel is not None and panel._thread is not None:
            panel.cancel();panel._thread.join(5);root.update()
        root.destroy()
