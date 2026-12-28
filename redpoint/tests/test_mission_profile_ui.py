"""Exercise REDPOINT ownership through the actual editor and disk save."""
from copy import deepcopy

import pytest

from redpoint import engineering_ui
from redpoint.engineering.aircraft import add_configuration
from redpoint.engineering.integrated.model import new_project, save_project, load_project
from redpoint.engineering.mission_profile import get_profile
from test_desktop import workbench


@pytest.fixture
def profile_editor(workbench, tmp_path, monkeypatch):
    project = add_configuration(new_project(), 'Cruise', {'flight_condition.mach': .8})
    path = save_project(project, tmp_path / 'working.prism')
    monkeypatch.setattr(engineering_ui, 'open_workspace', lambda _: (path, load_project(path), {'configuration': {'name': 'Cruise'}}))
    workbench.open_engineering()
    owner = workbench.engineering
    owner.load(tmp_path); workbench.root.update()
    yield owner, owner.panels[0], path
    owner.close()


def test_profile_save_reload_and_native_scenario_isolation(profile_editor, workbench):
    owner, panel, path = profile_editor
    scenario = deepcopy(workbench.scenario())
    assert panel.configuration.get() == 'Cruise'
    assert owner.book.select() == str(panel)
    panel.variables['mission.hold_duration_s'].set('45.1256789012345')
    panel.save_button.invoke()
    assert 'saved in REDPOINT' in panel.message.get()
    assert get_profile(load_project(path), 'Cruise')['mission.hold_duration_s'] == 45.1256789012345
    assert get_profile(load_project(path))['mission.hold_duration_s'] == 20.
    assert workbench.scenario() == scenario
    panel.variables['mission.hold_duration_s'].set('999')
    panel.refresh_saved()
    assert panel.variables['mission.hold_duration_s'].get() == '45.1256789012345'
    owner.load(path.parent)
    assert owner.panels[0].variables['mission.hold_duration_s'].get() == '45.1256789012345'


def test_invalid_busy_stale_and_failed_save_leave_disk_and_state_intact(profile_editor, monkeypatch):
    owner, panel, path = profile_editor
    before, state = path.read_bytes(), deepcopy(owner.project)
    panel.variables['mission.dwell_time_s'].set('nan')
    assert not panel.apply()
    assert 'finite number' in panel.message.get()
    panel.variables['mission.dwell_time_s'].set('7')
    monkeypatch.setattr(panel.workspace, 'ready_to_close', lambda: False)
    assert not panel.apply()
    monkeypatch.setattr(panel.workspace, 'ready_to_close', lambda: True)
    original_save = engineering_ui.save_project
    monkeypatch.setattr(engineering_ui, 'save_project', lambda *a: (_ for _ in ()).throw(OSError('disk full')))
    assert not panel.apply()
    assert owner.project == state and path.read_bytes() == before
    assert panel.variables['mission.dwell_time_s'].get() == '7'
    monkeypatch.setattr(engineering_ui, 'save_project', original_save)
    owner.project['mission']['dwell_time_s'] = 8.
    assert not panel.apply()
    assert 'changed; reload' in panel.message.get()
    assert path.read_bytes() == before


def test_configuration_switch_does_not_discard_draft(profile_editor):
    owner, panel, path = profile_editor
    before = path.read_bytes()
    panel.variables['mission.hold_duration_s'].set('77')
    panel.configuration.set('baseline'); panel.choose_configuration()
    assert panel.configuration.get() == 'Cruise'
    assert panel.variables['mission.hold_duration_s'].get() == '77'
    assert path.read_bytes() == before
    panel.refresh_saved()
    panel.configuration.set('baseline'); panel.choose_configuration()
    assert panel.configuration.get() == 'baseline'


def test_short_window_can_scroll_to_save_and_explanations(profile_editor, workbench):
    owner, panel, path = profile_editor
    workbench.root.geometry('1120x760'); workbench.root.update()
    assert owner.book.viewport.yview()[1] < 1
    owner.book.viewport.yview_moveto(1); workbench.root.update()
    assert owner.book.viewport.yview()[1] == 1
    viewport = owner.book.viewport
    top, bottom = viewport.winfo_rooty(), viewport.winfo_rooty() + viewport.winfo_height()
    assert top <= panel.save_button.winfo_rooty() < bottom
    assert panel.save_button.winfo_rooty() + panel.save_button.winfo_height() <= bottom
