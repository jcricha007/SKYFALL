# UI regression moved from PRISM to the REDPOINT owner.
from copy import deepcopy
import gc
import json
import time
from threading import Event
from uuid import uuid4

import pytest
from test_tvc_assessment import source
from redpoint.engineering.force_actuation import draft_force_actuated_trajectory_definition
from redpoint.engineering.actuation_study_jobs import ActuationStudyAdapter


@pytest.fixture
def desktop(source, tmp_path, monkeypatch):
    import tkinter as tk
    from ui_harness import EngineeringTestWindow as IntegratedWorkflowUI
    from redpoint.engineering.integrated.model import save_project
    import ui_harness as workspace_ui
    from redpoint.engineering import mass_sizing_ui
    try: root = tk.Tk()
    except tk.TclError: pytest.skip('Tk display unavailable')
    root.withdraw(); errors = []; app = None
    monkeypatch.setattr(workspace_ui, 'APP_DATA_DIRECTORY', tmp_path/'app')
    monkeypatch.setattr(mass_sizing_ui.messagebox, 'showerror', lambda *a, **k: errors.append(str(a)))
    try:
        app = IntegratedWorkflowUI(root); app.project = source[0]
        app.project_path = save_project(app.project, tmp_path/'desktop.prism')
        panel = app.actuation_study_panel
        panel.set_source(source[1])
        d = draft_force_actuated_trajectory_definition(); d['segments'][0]['duration_s'] = .02
        d['force_actuation']['channels'][0]['initial_force_n'] = 1.
        panel._replace_definition(d)
        for key, value in dict(force_limit_factors='.1, 1', slew_factors='.5, 1',
                               maximum_attitude_error_rad='1', maximum_rate_rad_s='10', maximum_torque_residual_nm='100').items():
            panel.fields[key].set(value)
        yield root, app, panel, errors
    finally:
        if app:
            app.workspace.cancel_all()
            app.close()
            app.actuation_study_panel.close()
        root.destroy(); gc.collect()


def finish(root, panel):
    deadline = time.monotonic()+60
    while panel.busy() and time.monotonic()<deadline: root.update(); time.sleep(.01)
    assert not panel.busy()


def test_preview_confirmation_bounds_import_and_project_identity(desktop, tmp_path, monkeypatch):
    from redpoint.engineering import actuation_study_ui as ui
    root, app, panel, errors = desktop
    original = deepcopy(app.project)
    panel.preview()
    assert len(panel.cases.get_children()) == 4 and panel.job is None
    assert panel.cases.item('case-000')['values'][3] == 'invalid input'
    assert panel.cases.item('case-002')['values'][3] == 'not run'
    panel.run(); assert errors and panel.job is None; errors.clear()
    panel.confirm.set(True); panel.fields['slew_factors'].set('1'); assert not panel.confirm.get()
    panel.confirm.set(True)
    # Edit and run without processing Tk's modified event: stale confirmation must fail.
    definition = json.loads(panel.definition_editor.get('1.0', 'end'))
    definition['segments'][0]['duration_s'] = .04
    panel.definition_editor.delete('1.0', 'end'); panel.definition_editor.insert('1.0', json.dumps(definition))
    panel.run(); assert errors and panel.job is None and not panel.confirm.get(); errors.clear()
    panel.fields['force_limit_factors'].set('1,2,3,4,5'); panel.fields['slew_factors'].set('1,2,3,4')
    panel.preview(); assert errors and panel.job is None; errors.clear()
    panel.fields['force_limit_factors'].set('1'); panel.fields['slew_factors'].set('1')
    before = panel.definition_editor.get('1.0', 'end'); panel.confirm.set(True)
    path = tmp_path/'bad.json'; path.write_text('{}')
    monkeypatch.setattr(ui.filedialog, 'askopenfilename', lambda **k: str(path))
    panel.import_definition(); assert errors and panel.definition_editor.get('1.0', 'end') == before; errors.clear()
    monkeypatch.setattr(ui.filedialog, 'askopenfilename', lambda **k: '')
    panel.import_definition(); assert panel.definition_editor.get('1.0', 'end') == before
    assert app.project == original
    app.project['engineering']['project_id'] = str(uuid4())
    panel.run(); assert errors and panel.job is None and 'different project' in errors[-1]


def test_actual_study_results_history_replay_export_cache_and_close(desktop, source, tmp_path, monkeypatch):
    from redpoint.engineering import actuation_study_ui as ui
    from redpoint.engineering.actuation_study import study_csv
    root, app, panel, errors = desktop
    original = deepcopy(app.project)
    panel.confirm.set(True); panel.run(); finish(root, panel)
    assert not errors and panel.directory and panel.details
    assert app.project == original
    assert len(panel.cases.get_children()) == 4
    assert panel.cases.item('case-000')['values'][3] == 'failed'
    assert panel.cases.item('case-002')['values'][3] == 'feasible'
    assert 'engineering validity is not assessed' in panel.message.get()
    panel.cases.selection_set('case-000'); panel.replay(); assert errors and not panel.replay_windows; errors.clear()
    panel.cases.selection_set('case-002'); panel.replay(); assert len(panel.replay_windows) == 1 and not errors
    replay = panel.replay_windows[0]
    path = tmp_path/'cases.csv'
    monkeypatch.setattr(ui.filedialog, 'asksaveasfilename', lambda **k: str(path))
    panel.export_csv(); expected = study_csv(panel.details['study']); assert path.read_text() == expected
    panel.export_csv(); assert errors and path.read_text() == expected; errors.clear()
    panel.retain(); assert len(panel._choices) == 1; panel.open_saved()
    assert 'historical_capture' in panel.message.get()
    source[2].unlink(); panel.load_displayed_inputs(); assert not panel.confirm.get()
    panel.confirm.set(True); panel.run(); finish(root, panel)
    assert panel.job.snapshot()['cache_hit'] and not errors
    # Preview must clear result ownership, including replay and CSV export.
    panel.preview(); assert panel.directory is None and panel.details is None
    panel.export_csv(); assert not errors
    entered = Event(); release = Event(); original_execute = ActuationStudyAdapter.execute_job
    def controlled(self, request, directory, context):
        entered.set(); assert release.wait(15)
        return original_execute(self, request, directory, context)
    monkeypatch.setattr(ActuationStudyAdapter, 'execute_job', controlled)
    panel.reuse.set(False); panel.confirm.set(True); panel.run(); assert entered.wait(15)
    try:
        closed = []; app.request_close(lambda: closed.append(True)); assert not closed
        release.set(); deadline = time.monotonic()+30
        while not closed and time.monotonic()<deadline: root.update(); time.sleep(.01)
        assert closed == [True] and panel.job.snapshot()['status'] == 'cancelled'
        assert not panel.busy() and not replay.winfo_exists() and not errors
    finally: release.set()
