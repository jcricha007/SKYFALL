# UI regression moved from PRISM to the REDPOINT owner.
from copy import deepcopy
import gc
import json
import math
import time
from threading import Event

import numpy as np
import pytest

from test_tvc_assessment import source
from redpoint.engineering.integrated.model import save_project
from redpoint.engineering.six_dof import SixDOFAdapter,draft_six_dof_definition,read_six_dof_run
from redpoint.engineering.prescribed_loads import draft_point_load_definition
from redpoint.engineering.six_dof_replay import pose_curves,ned_to_enu


@pytest.fixture(autouse=True)
def collect_widgets():
 yield
 gc.collect()


def test_captured_pose_rotates_about_cg_and_uses_right_handed_enu():
 s=math.sqrt(.5)
 details={'request':{'geometry':{'frame':'geometry_aru','curves':[{'points':[[-1,0,0],[-2,0,0]]}]}},
  'report':{'source_mass':{'mass_properties':{'center_of_mass_m':[.2,0,0]}},
   'samples':[{'orientation_wxyz':[s,0,0,s],'cg_position_ned_m':[10,20,-30]}]}}
 result=pose_curves(details,0)[0]
 np.testing.assert_allclose(result,[[20.8,10,30],[21.8,10,30]],atol=1e-12)
 np.testing.assert_allclose(ned_to_enu(np.eye(3)).T@ned_to_enu(np.eye(3)),np.eye(3),atol=1e-15)
 assert np.linalg.det(ned_to_enu(np.eye(3)))==pytest.approx(1)
 with pytest.raises(ValueError):pose_curves(details,-1)


@pytest.mark.parametrize('controlled',[False,True,'drag','propulsion','aircraft','allocated','physical'])
def test_actual_trajectory_tab_3d_replay_history_camera_and_close(source,tmp_path,monkeypatch,controlled):
 import tkinter as tk
 from ui_harness import EngineeringTestWindow as IntegratedWorkflowUI
 import ui_harness as workspace_ui
 from redpoint.engineering import mass_sizing_ui
 try:root=tk.Tk()
 except tk.TclError:pytest.skip('Tk display unavailable')
 root.withdraw();app=None;errors=[];entered=Event();release=Event()
 monkeypatch.setattr(workspace_ui,'APP_DATA_DIRECTORY',tmp_path/'app')
 monkeypatch.setattr(mass_sizing_ui.messagebox,'showerror',lambda *a,**kw:errors.append(str(a)))
 try:
  app=IntegratedWorkflowUI(root);app.project=source[0];app.project_path=save_project(app.project,tmp_path/'desktop.prism')
  panel=app.six_dof_panel;assert panel.tab_name=='6-DOF Trajectory' and not panel.allow_feedback
  assert json.loads(panel.definition_editor.get('1.0','end'))['schema_version']==2
  panel.set_source(source[1])
  if controlled:
   panel.confirm.set(True)
   if controlled=='physical':panel.physical_draft()
   elif controlled=='allocated':panel.force_actuated_draft()
   elif controlled=='aircraft':panel.aircraft_draft()
   elif controlled=='propulsion':panel.propulsion_draft()
   elif controlled=='drag':panel.drag_draft()
   else:panel.controlled_draft()
   assert not panel.confirm.get()
   d=json.loads(panel.definition_editor.get('1.0','end'));assert d['schema_version']==(10 if controlled=='physical' else 9 if controlled=='allocated' else 6 if controlled=='aircraft' else 5 if controlled=='propulsion' else 4 if controlled=='drag' else 3)
  else:d=draft_point_load_definition()
  d['segments'][0]['duration_s']=.1
  d['segments'][0]['loads']=[{'id':'engine','force_body_n':[0,1,0],'point_body_m':[1,0,0]}]
  panel.definition_editor.delete('1.0','end');panel.definition_editor.insert('1.0',json.dumps(d))
  panel.run();assert errors and not panel.job;errors.clear();panel.confirm.set(True);panel.run()
  def finish():
   deadline=time.monotonic()+30
   while panel.busy() and time.monotonic()<deadline:root.update();time.sleep(.01)
   panel._poll();assert not panel.busy()
  finish();assert panel.directory and not errors
  assert 'Final CG position' in panel.summary.get('1.0','end')
  if controlled:assert 'Terminal attitude tracking' in panel.summary.get('1.0','end')
  if controlled in ('allocated','physical'):assert 'Unmet limited torque demand' in panel.summary.get('1.0','end')
  if controlled=='drag':assert 'Final provider force' in panel.summary.get('1.0','end')
  panel.retain();assert len(panel._choices)==1;panel.open_saved();assert 'historical_capture' in panel.message.get()
  source[2].unlink();app.project['wing']['area_m2']+=.01;panel.compare();assert 'Historical evidence' in panel.message.get()
  panel.run();finish();assert panel.job.snapshot()['cache_hit']
  def forbidden(*a,**kw):pytest.fail('Replay must not regenerate live aircraft geometry')
  monkeypatch.setattr('redpoint.engineering.integrated.geometry.build_aircraft_geometry',forbidden)
  panel.replay();assert len(panel.replay_windows)==1 and not errors
  replay=panel.replay_windows[0]
  assert not replay.axes.axison and all(not axis.pane.fill for axis in (replay.axes.xaxis,replay.axes.yaxis,replay.axes.zaxis))
  replay.axes.view_init(elev=13,azim=27);replay.axes.set_xlim(-2,3)
  limits=(replay.axes.get_xlim(),replay.axes.get_ylim(),replay.axes.get_zlim());before=deepcopy(replay.details)
  replay.show_sample(len(replay.details['report']['samples'])-1);root.update()
  assert replay.axes.elev==13 and replay.axes.azim==27
  assert limits==(replay.axes.get_xlim(),replay.axes.get_ylim(),replay.axes.get_zlim()) and replay.details==before
  np.testing.assert_allclose(np.array(replay.lines[0].get_data_3d()).T,pose_curves(replay.details,len(replay.details['report']['samples'])-1)[0])
  original=SixDOFAdapter.execute_job
  def controlled(self,request,directory,context):
   entered.set();assert release.wait(15);return original(self,request,directory,context)
  monkeypatch.setattr(SixDOFAdapter,'execute_job',controlled)
  panel.reuse.set(False);panel.run();assert entered.wait(15)
  closed=[];app.request_close(lambda:closed.append(True));assert not closed
  release.set();deadline=time.monotonic()+30
  while not closed and time.monotonic()<deadline:root.update();time.sleep(.01)
  assert closed==[True] and panel.job.snapshot()['status']=='cancelled' and not panel.busy() and not errors
  assert not replay.winfo_exists()
 finally:
  release.set()
  if app:app.close()
  root.destroy()
