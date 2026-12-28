# UI regression moved from PRISM to the REDPOINT owner.
import gc
import time
from threading import Event

import pytest

from redpoint.engineering.integrated.model import new_project,save_project
from redpoint.engineering.mass_cases import set_budget
from legacy_fixtures import example_budget
from redpoint.engineering.performance_cases import set_aero_definition,draft_aero_definition
from redpoint.engineering.performance_comparison import PerformanceComparisonAdapter
from legacy_fixtures import example_operating_map
from redpoint.engineering.propulsion_operating import set_operating_map
from redpoint.engineering.workspace import ProjectWorkspace


@pytest.fixture
def source(tmp_path):
    p=new_project();b=example_budget(p)
    for case in b['cases']:case.update(speed_m_s=40.,load_factor=1.)
    p=set_budget(p,b);p=set_aero_definition(p,draft_aero_definition(p));p=set_operating_map(p,example_operating_map())
    w=ProjectWorkspace(tmp_path/'source-jobs')
    job=w.submit_performance_cases(p,confirm_inputs=True);assert job.wait(30).to_document()['status']=='succeeded'
    yield p,job.directory
    w.close()


def test_actual_comparison_panel_capture_run_retain_and_verify(source,tmp_path,monkeypatch):
    import tkinter as tk
    from tkinter import ttk
    from redpoint.engineering.performance_comparison_ui import PerformanceComparisonPanel
    from redpoint.engineering import mass_sizing_ui
    try:root=tk.Tk()
    except tk.TclError:pytest.skip('Tk display unavailable')
    p,directory=source;path=save_project(p,tmp_path/'desktop.prism');state={'project':p};errors=[]
    monkeypatch.setattr(mass_sizing_ui.messagebox,'showerror',lambda *a,**kw:errors.append(str(a)))
    workspace=ProjectWorkspace(tmp_path/'comparisons')
    try:
        root.geometry('1040x850');notebook=ttk.Notebook(root);notebook.pack(fill='both',expand=True)
        def set_project(project,**kwargs):state['project']=project
        panel=PerformanceComparisonPanel(notebook,workspace=workspace,get_project=lambda:state['project'],get_path=lambda:path,
            set_project=set_project,can_write=lambda:True)
        panel.refresh_saved();panel.run();assert errors;errors.clear()
        panel.set_source('left',directory);panel.set_source('right',directory);panel.run()
        deadline=time.monotonic()+30
        while panel.busy() and time.monotonic()<deadline:root.update();time.sleep(.01)
        panel._poll();assert not panel.busy() and len(panel.comparison_table.get_children())==2
        assert 'Captured comparison: same' in panel.summary.get('1.0','end')
        panel.retain();panel.open_saved();assert 'historical_capture' in panel.message.get()
        frozen=[panel.comparison_table.item(x,'values') for x in panel.comparison_table.get_children()]
        state['project']['wing']['area_m2']*=1.1;panel.compare()
        assert 'verified' in panel.message.get() and [panel.comparison_table.item(x,'values') for x in panel.comparison_table.get_children()]==frozen
        assert not errors
    finally:workspace.close();root.destroy();gc.collect()


def test_actual_workspace_comparison_selector_and_close_cancellation(source,tmp_path,monkeypatch):
    import tkinter as tk
    from ui_harness import EngineeringTestWindow as IntegratedWorkflowUI
    import ui_harness as workspace_ui
    from redpoint.engineering import mass_sizing_ui
    try:root=tk.Tk()
    except tk.TclError:pytest.skip('Tk display unavailable')
    root.withdraw();p,directory=source;errors=[];entered=Event();release=Event();app=None
    monkeypatch.setattr(workspace_ui,'APP_DATA_DIRECTORY',tmp_path/'desktop-data')
    monkeypatch.setattr(mass_sizing_ui.messagebox,'showerror',lambda *a,**kw:errors.append(str(a)))
    original=PerformanceComparisonAdapter.execute_job
    def controlled(self,request,directory,context):
        entered.set();assert release.wait(15)
        return original(self,request,directory,context)
    monkeypatch.setattr(PerformanceComparisonAdapter,'execute_job',controlled)
    try:
        app=IntegratedWorkflowUI(root);app.project=p;app.project_path=save_project(p,tmp_path/'app.prism');app.refresh()
        app.book.select(app.performance_comparison_panel)
        root.deiconify();root.geometry('1040x850');root.update()
        panel=app.performance_comparison_panel;assert app.notebook.select()==str(panel)
        panel.set_source('left',directory);panel.set_source('right',directory);panel.run();assert entered.wait(15)
        closed=[];app.request_close(lambda:closed.append(True));assert not closed
        release.set();deadline=time.monotonic()+30
        while not closed and time.monotonic()<deadline:root.update();time.sleep(.01)
        assert closed==[True] and panel.job.snapshot()['status']=='cancelled' and not errors
    finally:
        release.set()
        if app:app.close()
        root.destroy();gc.collect()
