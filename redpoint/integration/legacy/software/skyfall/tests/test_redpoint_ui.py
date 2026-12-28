from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
import time
import pytest

from skyfall.redpoint_ui import RedpointEvidencePanel
from skyfall.project_mutations import _journal_check, MutationRefused


def setup_panel(monkeypatch,operation):
    panel=object.__new__(RedpointEvidencePanel);callbacks=[];messages=[]
    panel.frame=SimpleNamespace(after=lambda delay,fn:callbacks.append(fn) or len(callbacks),after_cancel=lambda ident:None)
    panel.closed=False;panel._thread=panel._cancel=panel._session=panel._poll_id=None
    panel._serial=0;panel._poll_failed=False;panel._selection=None
    panel.workbench=SimpleNamespace(workspace=object(),frame=object(),app=SimpleNamespace(root=None),
        selected_reference=lambda:SimpleNamespace(id='run'))
    panel.workbench.redpoint_inspection_panel=panel
    session=SimpleNamespace(reference_id='run',revoke=lambda:None,validate_delivery=lambda:None,inspect_run=operation)
    monkeypatch.setattr('skyfall.redpoint_ui.RedpointRunInspection',lambda *a:session)
    ticket=SimpleNamespace(run=lambda f:f(),dialog=lambda *a,**k:True,check=lambda:None)
    panel.show=messages.append
    return panel,callbacks,messages,session,ticket


def start(panel,ticket): return panel.inspect_redpoint_run.__wrapped__(panel,ticket)


def test_cancel_repeated_navigation_owned_until_exit(monkeypatch):
    release=Event();panel,callbacks,messages,session,ticket=setup_panel(monkeypatch,lambda c:release.wait(3))
    try:
        assert start(panel,ticket) and panel.running()
        assert start(panel,ticket) is False
        with pytest.raises(MutationRefused):_journal_check(panel.workbench,'new')
        with patch('skyfall.redpoint_ui.messagebox.askyesno',return_value=True):assert panel.can_close() is False
        assert panel._cancel.is_set() and panel.running()
        with pytest.raises(RuntimeError):panel.unmount()
    finally:
        release.set();panel._thread.join(5)
    callbacks.pop(0)()
    assert not panel.running() and panel.can_close()
    assert not any('CAPTURED REDPOINT RUN' in m for m in messages)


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
    with patch('skyfall.redpoint_ui.Thread.start',side_effect=RuntimeError()):
        assert not start(panel,ticket)
    assert not panel.running() and panel.can_close()


def test_modal_selection_change_no_launch(monkeypatch):
    panel,callbacks,messages,session,ticket=setup_panel(monkeypatch,lambda c:pytest.fail('No worker'))
    def dialog(*a,**k):panel.workbench.selected_reference=lambda:None;return True
    ticket.dialog=dialog
    assert not start(panel,ticket) and not panel.running()


def test_actual_workspace_tab_read_cancel_reopen(tmp_path,monkeypatch):
    import tkinter as tk
    from skyfall.project_ui import WorkspaceApp
    try:root=tk.Tk()
    except tk.TclError:pytest.skip('Actual Tk requires a display')
    app=None
    try:
        app=WorkspaceApp(root);app.open_project();root.geometry('1050x700');root.update()
        w=app.project.workspace;source=tmp_path/'run.json';source.write_bytes(b'{}')
        w.new('host',tmp_path/'host.skyfall.json');w.add_native('run','REDPOINT',source);w.save()
        app.project.refresh();app.project.table.selection_set('0');app.project.inspect_selected()
        panel=app.project.redpoint_inspection_panel
        index=list(app.project.view_picker['values']).index('REDPOINT run evidence')
        app.project.view_picker.current(index);app.project._pick_workspace_view();root.update()
        assert panel.inspect_button.winfo_ismapped() and panel.inspect_button.winfo_width()>20
        session=SimpleNamespace(reference_id='run',revoke=lambda:None,validate_delivery=lambda:None,
            inspect_run=lambda c:{'simulation_performed':False,'physical':'not_assessed'})
        monkeypatch.setattr('skyfall.redpoint_ui.RedpointRunInspection',lambda *a:session)
        monkeypatch.setattr('skyfall.redpoint_ui.messagebox.askyesno',lambda *a,**k:True)
        assert panel.inspect_redpoint_run()
        assert panel.inspect_redpoint_run() is False
        deadline=time.monotonic()+5
        while panel.running() and time.monotonic()<deadline:root.update();time.sleep(.01)
        assert not panel.running()
        assert 'CAPTURED REDPOINT RUN' in panel.detail.get('1.0','end')
        app.project.selection_before=None
        app.project.table.selection_remove('0');app.project.inspect_selected();root.update()
        assert 'Selection changed' in panel.detail.get('1.0','end')
    finally:
        if app is not None:
            panel=app.project.redpoint_inspection_panel
            if panel.running():
                panel.cancel();panel._thread.join(5)
                root.update()
        root.destroy()


@pytest.mark.parametrize("workspace_changed", [False, True])
def test_cancel_reports_completion_only_in_the_current_workspace(monkeypatch, workspace_changed):
    release = Event()

    def operation(cancel):
        assert release.wait(5)
        return {"fixture": "discard this report"}

    panel, callbacks, messages, session, ticket = setup_panel(monkeypatch, operation)
    try:
        assert start(panel, ticket)
        panel.cancel()
        assert panel.running()
        assert messages[-1].startswith("Cancellation requested.")
        assert not start(panel, ticket)
        if workspace_changed:
            panel.workbench.workspace = object()
            panel.show("New workspace selected.")
    finally:
        release.set()
        panel._thread.join(5)

    callbacks.pop(0)()
    assert not panel.running()
    assert panel.can_close()
    assert not any("discard this report" in message for message in messages)
    if workspace_changed:
        assert messages[-1] == "New workspace selected."
    else:
        assert messages[-1] == "Inspection canceled. You can inspect saved evidence again."
