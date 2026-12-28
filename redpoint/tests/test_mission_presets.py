from copy import deepcopy
import json
from unittest.mock import Mock

import pytest

from redpoint.model import resolve
from redpoint.scenario import default_scenario
from redpoint.scenario_ui import ScenarioEditor, apply_mission_preset


@pytest.mark.parametrize("key,points", [
    ("survey", [[0,250,50], [0,750,50], [80,750,50], [80,250,50],
                [160,250,50], [160,750,50], [160,-200,50], [0,-120,35]]),
    ("extended", [[0,250,40], [0,900,40], [260,900,40], [260,-200,40], [0,-120,35]]),
])
def test_recovered_route_roundtrip(key, points):
    source = default_scenario()
    source.update(duration_s=90, sitl_executable="custom.exe")
    source["overrides"]["environment"] = {"wind_mps": [2, 0, 0]}
    before = deepcopy(source)
    result = apply_mission_preset(source, key)
    assert source == before
    assert result["duration_s"] == 660 and result["flight_mode"] == "mission"
    assert result["sitl_executable"] == "custom.exe"
    model, _ = resolve(json.loads(json.dumps(result)))
    mission = model["test_mission"]
    assert model["environment"]["wind_mps"] == [2, 0, 0]
    assert mission["waypoints"] == points
    assert mission["takeoff_alt_m"] == points[0][2] and mission["timeout_s"] == 600
    result["overrides"]["test_mission"]["waypoints"].clear()
    assert apply_mission_preset(source, key)["overrides"]["test_mission"]["waypoints"] == points


def test_pattern_restores_baseline_and_preserves_long_runs():
    source = default_scenario()
    source["duration_s"] = 2000
    preset = apply_mission_preset(apply_mission_preset(source, "extended"), "pattern")
    assert preset["duration_s"] == 2000
    assert resolve(preset)[0]["test_mission"] == resolve(source)[0]["test_mission"]
    with pytest.raises(ValueError, match="Unknown mission"):
        apply_mission_preset(source, "other")


def test_busy_or_cancelled_presets_leave_edits_untouched(monkeypatch):
    ask = Mock(return_value=False)
    monkeypatch.setattr("redpoint.scenario_ui.messagebox.askokcancel", ask)
    editor = Mock()
    editor.is_busy.return_value = True
    ScenarioEditor.choose_mission(editor, "extended")
    ask.assert_not_called()
    editor.is_busy.return_value = False
    ScenarioEditor.choose_mission(editor, "survey")
    ask.assert_called_once()
    editor.get.assert_not_called()
    editor.set.assert_not_called()
    editor.on_change.assert_not_called()
