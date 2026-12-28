"""Project picker preserves draft text when the active selection does not change."""
from types import SimpleNamespace

import pytest

from redpoint.aircraft_project_ui import ProjectPanel


@pytest.mark.parametrize("document, active", [({}, "Default"), ({"active_scenario": "Fixture B"}, "Fixture B")])
def test_active_scenario_reselection_does_not_touch_editor(document, active):
    def unreachable(*args):
        pytest.fail("Redundant selection must not parse, install, or refresh the editor")

    panel = SimpleNamespace(
        document=document, modified=False, selected_scenario=SimpleNamespace(get=lambda: active),
        workbench=SimpleNamespace(scenario=unreachable), install=unreachable, update_summary=unreachable,
    )
    ProjectPanel.switch_scenario(panel)
    assert not panel.modified


def test_different_selection_retains_validation_and_installs(monkeypatch):
    from redpoint import aircraft_project

    current = {"draft": "kept"}
    document = {"active_scenario": "Fixture A"}
    candidate = {"active_scenario": "Fixture B"}
    events = []

    def select(saved, name, **kwargs):
        assert saved is document and name == "Fixture B" and kwargs == {"current": current}
        return candidate

    monkeypatch.setattr(aircraft_project, "select_scenario", select)
    panel = SimpleNamespace(
        document=document, modified=False, selected_scenario=SimpleNamespace(get=lambda: "Fixture B"),
        path="project-label", file_hash="pin", workbench=SimpleNamespace(scenario=lambda: current),
        install=lambda *args: events.append(args), update_summary=lambda: events.append("updated"),
    )
    ProjectPanel.switch_scenario(panel)
    assert events == [(candidate, "project-label", "pin"), "updated"]
    assert panel.modified
