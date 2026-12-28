# UI regression moved from PRISM to the REDPOINT owner.
"""Actual Tk schedule editing, frozen history and desktop close cancellation."""
from copy import deepcopy
import gc
import json
from threading import Event
import time

import pytest

from redpoint.engineering.integrated.model import new_project, save_project
from redpoint.engineering.mass_cases import set_budget
from legacy_fixtures import example_budget
from redpoint.engineering.mission_performance import get_mission_plan, set_mission_plan, MissionPerformanceAdapter
from legacy_fixtures import example_mission_plan
from redpoint.engineering.performance_cases import set_aero_definition, draft_aero_definition
from legacy_fixtures import example_operating_map
from redpoint.engineering.propulsion_operating import set_operating_map
from redpoint.engineering.workspace import ProjectWorkspace


@pytest.fixture
def project():
    p=new_project();b=example_budget(p)
    for case in b['cases']:case.update(speed_m_s=40.,load_factor=1.)
    p=set_budget(p,b);p=set_aero_definition(p,draft_aero_definition(p))
    return set_operating_map(p,example_operating_map())


@pytest.fixture
def desktop(project,tmp_path,monkeypatch):
    import tkinter as tk
    from tkinter import ttk
    from redpoint.engineering.mission_performance_ui import MissionPerformancePanel
    from redpoint.engineering import mass_sizing_ui
    try:root=tk.Tk()
    except tk.TclError:pytest.skip('Tk display unavailable')
    root.geometry('1040x850')
    errors=[]
    monkeypatch.setattr(mass_sizing_ui.messagebox,'showerror',lambda *a,**kw:errors.append(str(a)))
    state={'project':project};path=save_project(project,tmp_path/'desktop.prism')
    workspace=ProjectWorkspace(tmp_path/'jobs')
    notebook=ttk.Notebook(root);notebook.pack(fill='both',expand=True)
    def set_project(p,**kwargs):state['project']=p
    panel=MissionPerformancePanel(notebook,workspace=workspace,get_project=lambda:state['project'],get_path=lambda:path,
        set_project=set_project,can_write=lambda:True)
    panel.refresh_saved();root.update()
    yield root,panel,state,errors,path
    workspace.close();root.destroy();gc.collect()


def _apply(dialog):
    from tkinter import ttk
    for row in dialog.winfo_children():
        for child in row.winfo_children():
            if isinstance(child,ttk.Button) and child.cget('text')=='Apply to draft project':
                child.invoke();return
    raise AssertionError('Apply button missing')


def _edit(panel,plan):
    data=deepcopy(plan);data.pop('initial_case_id')
    panel.plan_json_editor.delete('1.0','end');panel.plan_json_editor.insert('1.0',json.dumps(data))


def test_desktop_edit_review_run_retain_and_stale_frozen_report(desktop):
    root,panel,state,errors,path=desktop
    dialog=panel.edit_plan();_apply(dialog)
    assert errors and dialog.winfo_exists() and get_mission_plan(state['project']) is None
    errors.clear()
    plan=example_mission_plan(state['project']);plan['source']='Synthetic desktop source; '*50
    _edit(panel,plan);panel.confirm.set(True);_apply(dialog);root.update()
    assert not dialog.winfo_exists() and not panel.confirm.get()
    assert len(panel.plan_summary.get())<500
    panel.confirm.set(True);panel.run()
    deadline=time.monotonic()+30
    while panel.busy() and time.monotonic()<deadline:root.update();time.sleep(.01)
    panel._poll()
    assert not panel.busy() and len(panel.segment_table.get_children())==2
    assert 'prescribed mission schedule' in panel.summary.get('1.0','end')
    panel.retain();panel.open_saved()
    assert 'current' in panel.message.get()
    frozen=[panel.segment_table.item(x,'values') for x in panel.segment_table.get_children()]
    before=path.read_bytes();previous=get_mission_plan(state['project'])
    revised={**previous,'reserve_fuel_kg':1.}
    panel._commit_plan(revised,previous,'baseline',panel._owner('baseline'));panel.compare()
    assert 'stale' in panel.message.get() and not panel.confirm.get()
    assert [panel.segment_table.item(x,'values') for x in panel.segment_table.get_children()]==frozen
    assert path.read_bytes()==before and not errors
    panel.confirm.set(True);state['project']['aircraft']['maximum_takeoff_mass_kg']+=1;panel._refresh_editor()
    assert not panel.confirm.get()


def test_desktop_rejects_duplicate_json_and_stale_editor_and_cancel_is_readonly(desktop):
    root,panel,state,errors,path=desktop
    dialog=panel.edit_plan();panel.plan_json_editor.delete('1.0','end');panel.plan_json_editor.insert('1.0','{"model":1,"model":2}')
    _apply(dialog)
    assert 'Duplicate' in errors[-1] and get_mission_plan(state['project']) is None
    state['project']=set_mission_plan(state['project'],example_mission_plan(state['project']))
    _edit(panel,example_mission_plan(state['project']));_apply(dialog)
    assert 'changed while editing' in errors[-1]
    dialog.destroy();before=deepcopy(state['project'])
    dialog=panel.edit_plan();dialog.destroy()
    assert state['project']==before


def test_actual_workspace_selector_and_close_waits_for_mission_cancellation(project,tmp_path,monkeypatch):
    import tkinter as tk
    from ui_harness import EngineeringTestWindow as IntegratedWorkflowUI
    import ui_harness as workspace_ui
    from redpoint.engineering import mass_sizing_ui
    try:root=tk.Tk()
    except tk.TclError:pytest.skip('Tk display unavailable')
    root.withdraw();errors=[];release=Event();entered=Event();app=None
    monkeypatch.setattr(workspace_ui,'APP_DATA_DIRECTORY',tmp_path/'desktop-data')
    monkeypatch.setattr(mass_sizing_ui.messagebox,'showerror',lambda *a,**kw:errors.append(str(a)))
    original=MissionPerformanceAdapter.execute_job
    def controlled(self,request,directory,context):
        entered.set();assert release.wait(15)
        return original(self,request,directory,context)
    monkeypatch.setattr(MissionPerformanceAdapter,'execute_job',controlled)
    try:
        app=IntegratedWorkflowUI(root)
        app.project=set_mission_plan(project,example_mission_plan(project))
        app.project_path=save_project(app.project,tmp_path/'app.prism');app.refresh()
        app.book.select(app.mission_panel)
        root.deiconify();root.geometry('1040x850');root.update()
        panel=app.mission_panel
        assert app.notebook.select()==str(panel)
        panel.confirm.set(True);panel.run();assert entered.wait(15)
        closed=[];app.request_close(lambda:closed.append(True));assert not closed
        release.set();deadline=time.monotonic()+30
        while not closed and time.monotonic()<deadline:root.update();time.sleep(.01)
        assert closed==[True] and panel.job.snapshot()['status']=='cancelled' and not errors
    finally:
        release.set()
        if app:app.close()
        root.destroy();gc.collect()
