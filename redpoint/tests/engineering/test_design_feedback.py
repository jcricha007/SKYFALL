from copy import deepcopy

import gc

import json

from pathlib import Path

import shutil

import time

import pytest

from redpoint.engineering.aircraft import add_configuration, resolve_configuration

from redpoint.engineering.analysis_history import compare_request


from redpoint.engineering.com_layout import Component, layout_document

from redpoint.engineering.design_feedback import preview_feedback, apply_feedback

from redpoint.engineering.integrated.model import new_project, save_project, load_project, validate_project

from redpoint.engineering.lineage import digest

from redpoint.engineering.mass_cases import set_budget, get_budget

from legacy_fixtures import example_budget

from legacy_fixtures import example_operating_map

from redpoint.engineering.propulsion_operating import set_operating_map, get_operating_map, read_propulsion_run

from redpoint.engineering.workspace import ProjectWorkspace

@pytest.fixture
def captured(tmp_path):
    project = new_project()
    project = set_budget(project, example_budget(project))
    project = set_operating_map(project, example_operating_map())
    workspace = ProjectWorkspace(tmp_path / 'jobs')
    try:
        job = workspace.submit_propulsion_cases(project, confirm_budget=True, use_cache=False)
        job.wait(30)
        yield project, job
    finally:
        workspace.close()




def test_actual_tk_map_editor_and_feedback_review(captured, tmp_path, monkeypatch):
    import tkinter as tk
    from tkinter import ttk
    from redpoint.engineering.propulsion_operating_ui import PropulsionCasesPanel
    project, job = captured
    try: root = tk.Tk()
    except tk.TclError: pytest.skip('Tk display unavailable')
    root.withdraw()
    state = [project]
    workspace = ProjectWorkspace(tmp_path / 'desktop-jobs')
    notebook = ttk.Notebook(root)
    closed = [False]
    panel = PropulsionCasesPanel(notebook, workspace=workspace, get_project=lambda: state[0], get_path=lambda: None,
        set_project=lambda p, **kw: state.__setitem__(0, p), can_write=lambda: not closed[0])
    errors = []
    monkeypatch.setattr(panel, '_error', lambda exc: errors.append(str(exc)))
    try:
        panel.refresh_saved()
        panel._display(job.directory)
        dialog = panel.review_feedback()
        assert dialog is not None and str(dialog.feedback_apply.cget('state')) == 'disabled'
        dialog.feedback_reviewed.set(True)
        dialog.feedback_apply.invoke()
        assert state[0]['aircraft']['design_mass_kg'] == 24
        panel.refresh_saved()
        assert not panel.confirm.get()
        editor = panel.edit_map()
        editor.map_fields['source'].set('Revised declared fixture source')
        editor.map_apply()
        assert get_operating_map(state[0])['source'] == 'Revised declared fixture source'
        assert not panel.confirm.get() and not errors
        # Run actual shared jobs from the updated editor state and inspect frozen output.
        panel.confirm.set(True)
        panel.run()
        deadline = time.monotonic() + 30
        while panel.busy() and time.monotonic() < deadline:
            root.update()
            time.sleep(.01)
        panel._poll()
        assert not panel.busy() and panel.directory is not None and 'Operating map:' in panel.summary.get('1.0', 'end')
        # First case now matches current design mass; the other captured case is still selectable.
        dialog = panel.review_feedback()
        assert dialog is not None and 'already matches' in dialog.feedback_status.get()
        last = get_budget(state[0])['cases'][-1]
        dialog.feedback_cases.set(f"{last['name']} [{last['id']}]")
        dialog.feedback_refresh()
        dialog.feedback_reviewed.set(True)
        closed[0] = True
        dialog.feedback_apply.invoke()
        assert state[0]['aircraft']['design_mass_kg'] == 24  # Closing blocks writes.
    finally:
        panel.close()
        workspace.close()
        root.destroy()
