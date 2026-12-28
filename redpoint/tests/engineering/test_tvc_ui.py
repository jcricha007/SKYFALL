# UI regression moved from PRISM to the REDPOINT owner.
import gc
import json
import time
from threading import Event

import pytest

from test_tvc_assessment import source,definition
from redpoint.engineering.integrated.model import save_project
from redpoint.engineering.tvc_assessment import TVCAdapter,read_tvc_run


@pytest.fixture(autouse=True)
def collect_widgets():
 yield
 gc.collect()


def test_actual_tvc_tab_run_review_retain_history_cache_and_close(source,tmp_path,monkeypatch):
 import tkinter as tk
 from ui_harness import EngineeringTestWindow as IntegratedWorkflowUI
 import ui_harness as workspace_ui
 from redpoint.engineering import mass_sizing_ui
 try:root=tk.Tk()
 except tk.TclError:pytest.skip('Tk display unavailable')
 root.withdraw();app=None;errors=[];release=Event();entered=Event()
 monkeypatch.setattr(workspace_ui,'APP_DATA_DIRECTORY',tmp_path/'app')
 monkeypatch.setattr(mass_sizing_ui.messagebox,'showerror',lambda *a,**kw:errors.append(str(a)))
 try:
  app=IntegratedWorkflowUI(root);app.project=source[0];app.project_path=save_project(app.project,tmp_path/'desktop.prism')
  panel=app.tvc_panel
  assert panel.tab_name=='TVC Screening' and not panel.allow_feedback
  panel.set_source(source[1]);panel.definition_editor.delete('1.0','end');panel.definition_editor.insert('1.0',json.dumps(definition()))
  panel.run();assert errors and not panel.job;errors.clear()
  panel.confirm.set(True);panel.run()
  def finish():
   deadline=time.monotonic()+30
   while panel.busy() and time.monotonic()<deadline:root.update();time.sleep(.01)
   panel._poll();assert not panel.busy()
  finish();assert panel.directory is not None and not errors
  assert 'roll X / pitch Y / yaw Z' in panel.summary.get('1.0','end')
  panel.retain();assert len(panel._choices)==1
  panel.open_saved();assert 'historical_capture' in panel.message.get()
  source[2].unlink();app.project['wing']['area_m2']+=.01;panel.compare()
  assert 'Historical evidence' in panel.message.get()
  panel.run();finish();assert panel.job.snapshot()['cache_hit']
  expected=read_tvc_run(panel.directory)['report'];assert expected['source_mass']['mass_properties']['total_mass_kg']==4
  original=TVCAdapter.execute_job
  def controlled(self,request,directory,context):
   entered.set();assert release.wait(15);return original(self,request,directory,context)
  monkeypatch.setattr(TVCAdapter,'execute_job',controlled)
  panel.reuse.set(False);panel.run();assert entered.wait(15)
  closed=[];app.request_close(lambda:closed.append(True));assert not closed
  release.set();deadline=time.monotonic()+30
  while not closed and time.monotonic()<deadline:root.update();time.sleep(.01)
  assert closed==[True] and panel.job.snapshot()['status']=='cancelled' and not panel.busy()
  assert not errors
 finally:
  release.set()
  if app:app.close()
  root.destroy()
