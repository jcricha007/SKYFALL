# UI regression moved from PRISM to the REDPOINT owner.
from copy import deepcopy
import gc
import json
import tkinter as tk

import pytest

from redpoint.engineering import six_dof_ui as ui
import ui_harness as workspace_ui
from ui_harness import EngineeringTestWindow as IntegratedWorkflowUI
from redpoint.engineering.aircraft_forces import draft_aircraft_trajectory_definition


@pytest.fixture
def panel(tmp_path, monkeypatch):
    try: root = tk.Tk()
    except tk.TclError: pytest.skip('Tk display unavailable')
    root.withdraw(); app = None
    monkeypatch.setattr(workspace_ui, 'APP_DATA_DIRECTORY', tmp_path/'jobs')
    try:
        app = IntegratedWorkflowUI(root)
        p = app.six_dof_panel
        p.aircraft_draft(); errors = []
        monkeypatch.setattr(p, '_error', lambda exc: errors.append(str(exc)))
        yield app, p, errors
    finally:
        if app: app.close()
        root.destroy(); gc.collect()


def test_import_export_invalid_and_cancel_preserve_design_camera_and_draft(panel, tmp_path, monkeypatch):
    app, p, errors = panel
    aircraft = deepcopy(app.project)
    source = tmp_path/'polar.csv'; source.write_text('alpha_deg,cl,cd\n-20,-.4,.1\n0,.1,.05\n20,.6,.12\n')
    monkeypatch.setattr(ui.filedialog, 'askopenfilename', lambda **kw: str(source))
    p.confirm.set(True); p.import_polar_csv()
    assert not errors and not p.confirm.get() and p.job is None
    d = json.loads(p.definition_editor.get('1.0', 'end'))
    assert d['force_providers'][0]['cl'] == [-.4, .1, .6]
    assert 'sha256' in d['force_providers'][0]['source']
    before = p.definition_editor.get('1.0', 'end'); p.confirm.set(True)
    source.write_text('bad'); p.import_polar_csv()
    assert errors and p.definition_editor.get('1.0', 'end') == before and p.confirm.get()
    errors.clear(); monkeypatch.setattr(ui.filedialog, 'askopenfilename', lambda **kw: '')
    p.import_polar_csv(); assert p.definition_editor.get('1.0', 'end') == before and p.confirm.get()
    output = tmp_path/'export.csv'
    monkeypatch.setattr(ui.filedialog, 'asksaveasfilename', lambda **kw: str(output))
    p.export_polar_csv(); assert not errors and output.read_text().startswith('alpha_deg,cl,cd\n')
    original = output.read_bytes(); p.export_polar_csv()
    assert errors and output.read_bytes() == original and p.confirm.get()
    assert app.project == aircraft


def test_multiple_provider_selection_cancel_and_busy_guard(panel, tmp_path, monkeypatch):
    app, p, errors = panel
    d = draft_aircraft_trajectory_definition(); other = deepcopy(d['force_providers'][0]); other['id'] = 'tail'
    d['force_providers'].append(other)
    p.definition_editor.delete('1.0', 'end'); p.definition_editor.insert('1.0', json.dumps(d))
    before = p.definition_editor.get('1.0', 'end'); p.confirm.set(True)
    monkeypatch.setattr(ui.simpledialog, 'askstring', lambda *a, **kw: None)
    p.import_polar_csv(); assert p.definition_editor.get('1.0', 'end') == before and p.confirm.get()
    source = tmp_path/'tail.csv'; source.write_text('alpha_deg,cl,cd\n-20,0,.1\n20,0,.1\n')
    monkeypatch.setattr(ui.simpledialog, 'askstring', lambda *a, **kw: 'tail')
    monkeypatch.setattr(ui.filedialog, 'askopenfilename', lambda **kw: str(source))
    p.import_polar_csv(); assert not errors
    updated = json.loads(p.definition_editor.get('1.0', 'end'))
    assert updated['force_providers'][0] == d['force_providers'][0]
    assert updated['force_providers'][2]['cl'] == [0, 0]
    before = p.definition_editor.get('1.0', 'end'); monkeypatch.setattr(p, 'busy', lambda: True)
    monkeypatch.setattr(ui.filedialog, 'askopenfilename', lambda **kw: pytest.fail('Busy panel must not open a dialog'))
    p.import_polar_csv(); p.export_polar_csv()
    assert p.definition_editor.get('1.0', 'end') == before


def test_pitch_moment_draft_resets_confirmation_without_changing_design(panel):
    app, p, errors = panel
    original = deepcopy(app.project)
    p.confirm.set(True); p.pitch_moment_draft()
    d = json.loads(p.definition_editor.get('1.0', 'end'))
    assert not errors and not p.confirm.get()
    assert d['schema_version'] == 7
    assert d['force_providers'][0]['model'] == 'body_point_lift_drag_pitch_moment_table'
    assert d['force_providers'][0]['cm'] == [-.05, 0., .05]
    assert app.project == original and p.job is None


def test_pitch_moment_csv_import_export_keeps_chord_and_clears_confirmation(panel, tmp_path, monkeypatch):
    app, p, errors = panel
    p.pitch_moment_draft(); initial = json.loads(p.definition_editor.get('1.0', 'end'))
    source = tmp_path/'pitch.csv'
    source.write_text('alpha_deg,cl,cd,cm\n-20,-.4,.1,-.2\n0,.1,.05,.01\n20,.6,.12,.3\n')
    monkeypatch.setattr(ui.filedialog, 'askopenfilename', lambda **kw: str(source))
    p.confirm.set(True); p.import_polar_csv()
    updated = json.loads(p.definition_editor.get('1.0', 'end'))
    assert not errors and not p.confirm.get() and p.job is None
    assert updated['force_providers'][0]['cm'] == [-.2, .01, .3]
    assert updated['force_providers'][0]['reference_chord_m'] == initial['force_providers'][0]['reference_chord_m']
    output = tmp_path/'export.csv'
    monkeypatch.setattr(ui.filedialog, 'asksaveasfilename', lambda **kw: str(output))
    p.export_polar_csv()
    assert not errors and output.read_text() == ('alpha_deg,cl,cd,cm\n'
        '-20.0,-0.4,0.1,-0.2\n0.0,0.1,0.05,0.01\n20.0,0.6,0.12,0.3\n')
    before = p.definition_editor.get('1.0', 'end'); p.confirm.set(True)
    source.write_text('alpha_deg,cl,cd\n-20,0,.1\n20,0,.1\n')
    p.import_polar_csv()
    assert errors and p.confirm.get() and p.definition_editor.get('1.0', 'end') == before


def test_three_axis_draft_and_csv_preserve_design_and_reconfirm(panel, tmp_path, monkeypatch):
    app, p, errors = panel
    original = deepcopy(app.project)
    p.confirm.set(True); p.three_axis_moment_draft()
    before = json.loads(p.definition_editor.get('1.0', 'end'))
    assert before['schema_version'] == 8 and not p.confirm.get()
    source = tmp_path/'three-axis.csv'
    source.write_text('alpha_deg,cl,cd,cl_roll,cm,cn_yaw\n-20,0,.1,.1,.2,-.3\n0,0,.1,.1,.2,-.3\n20,0,.1,.1,.2,-.3\n')
    monkeypatch.setattr(ui.filedialog, 'askopenfilename', lambda **kw: str(source))
    p.confirm.set(True); p.import_polar_csv()
    updated = json.loads(p.definition_editor.get('1.0', 'end'))
    assert not errors and not p.confirm.get() and updated['force_providers'][0]['cn_yaw'] == [-.3]*3
    assert updated['force_providers'][0]['reference_span_m'] == before['force_providers'][0]['reference_span_m']
    assert app.project == original and p.job is None
