# UI regression moved from PRISM to the REDPOINT owner.
"""Real Tk table authoring, review reset and frozen report behavior."""
from copy import deepcopy
import gc
import json
import time

import pytest

from legacy_fixtures import example_drag_table
from redpoint.engineering.integrated.model import new_project, save_project
from redpoint.engineering.mass_cases import set_budget
from legacy_fixtures import example_budget
from redpoint.engineering.performance_cases import get_aero_definition, set_aero_definition
from redpoint.engineering.workspace import ProjectWorkspace


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    import tkinter as tk
    from tkinter import ttk
    from redpoint.engineering.performance_cases_ui import PerformanceCasesPanel
    from redpoint.engineering import mass_sizing_ui
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip('Tk display unavailable')
    root.geometry('1040x820')
    workspace = ProjectWorkspace(tmp_path / 'jobs')
    p = new_project()
    budget = example_budget(p)
    for case in budget['cases']:
        case.update(speed_m_s=240., load_factor=1.)
    state = {'project': set_budget(p, budget)}
    path = save_project(state['project'], tmp_path / 'desktop.prism')
    errors = []
    monkeypatch.setattr(mass_sizing_ui.messagebox, 'showerror', lambda *a, **kw: errors.append(str(a)))
    notebook = ttk.Notebook(root)
    notebook.pack(fill='both', expand=True)
    def set_project(project, **kwargs):
        state['project'] = project
    panel = PerformanceCasesPanel(notebook, workspace=workspace, get_project=lambda: state['project'],
        get_path=lambda: path, set_project=set_project, can_write=lambda: True)
    panel.refresh_saved()
    root.update()
    yield root, panel, state, errors, path
    workspace.close()
    root.destroy()
    gc.collect()


def _apply(dialog):
    from tkinter import ttk
    for row in dialog.winfo_children():
        for child in row.winfo_children():
            if isinstance(child, ttk.Button) and child.cget('text') == 'Apply to draft project':
                child.invoke()
                return
    raise AssertionError('Apply button missing')


def _replace(editor, data):
    editor.delete('1.0', 'end')
    editor.insert('1.0', json.dumps(data))


def test_desktop_table_template_validation_run_retain_and_frozen_stale_display(desktop):
    root, panel, state, errors, path = desktop
    dialog = panel.edit_table_definition()
    _apply(dialog)
    assert errors and get_aero_definition(state['project']) is None and dialog.winfo_exists()
    errors.clear()
    panel.confirm.set(True)
    model = example_drag_table()
    model.update(source='Synthetic test source; '*60, applicability='Synthetic applicability; '*60)
    _replace(panel.table_json_editor, model)
    _apply(dialog)
    root.update()
    assert not dialog.winfo_exists() and not panel.confirm.get()
    assert 'source CL/CD area 1.5 m2' in panel.aero_summary.get()
    assert 'Applicability:' in panel.aero_summary.get()
    assert len(panel.aero_summary.get()) < 700
    assert get_aero_definition(state['project'])['source'] == model['source']
    panel.confirm.set(True)
    panel.run()
    deadline = time.monotonic() + 30
    while panel.busy() and time.monotonic() < deadline:
        root.update()
        time.sleep(.01)
    panel._poll()
    assert not panel.busy() and len(panel.case_table.get_children()) == 2
    assert 'tabulated aerodynamic performance' in panel.summary.get('1.0', 'end')
    panel.retain()
    panel.open_saved()
    assert 'current' in panel.message.get()
    frozen = [panel.case_table.item(x, 'values') for x in panel.case_table.get_children()]
    before = path.read_bytes()
    previous = get_aero_definition(state['project'])
    revised = {**previous, 'applicability': 'Revised declared applicability'}
    panel._commit_definition(revised, previous, 'baseline', panel._owner('baseline'))
    panel.compare()
    assert 'stale' in panel.message.get() and not panel.confirm.get()
    assert [panel.case_table.item(x, 'values') for x in panel.case_table.get_children()] == frozen
    assert path.read_bytes() == before and not errors
    panel.confirm.set(True)
    state['project']['aircraft']['maximum_takeoff_mass_kg'] += 1
    panel._refresh_editor()
    assert not panel.confirm.get()


def test_desktop_table_editor_rejects_duplicate_keys_and_concurrent_replacement(desktop):
    root, panel, state, errors, path = desktop
    dialog = panel.edit_table_definition()
    editor = panel.table_json_editor
    editor.delete('1.0', 'end')
    editor.insert('1.0', '{"model":1,"model":2}')
    _apply(dialog)
    assert 'Duplicate' in errors[-1] and get_aero_definition(state['project']) is None
    errors.clear()
    state['project'] = set_aero_definition(state['project'], example_drag_table())
    _replace(editor, {**example_drag_table(), 'name': 'Stale editor'})
    _apply(dialog)
    assert 'changed while editing' in errors[-1]
    assert get_aero_definition(state['project'])['name'] != 'Stale editor'
    dialog.destroy()
    # Switching model is an explicit draft action; opening/cancelling never changes it.
    before = deepcopy(state['project'])
    polar = panel.edit_definition()
    polar.destroy()
    assert state['project'] == before
