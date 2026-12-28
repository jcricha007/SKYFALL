from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from redpoint import aircraft_project_ui as ui


def test_cancelled_or_invalid_open_does_not_prompt_to_discard(monkeypatch):
    panel = SimpleNamespace(can_replace=Mock(return_value=True), install=Mock())
    chooser = Mock(return_value="")
    project = SimpleNamespace(read_raw=Mock(return_value=b"synthetic"),
                              load_captured=Mock(side_effect=ValueError("invalid file")))
    monkeypatch.setattr(ui.filedialog, "askopenfilename", chooser)
    monkeypatch.setattr(ui, "project", project)
    ui.ProjectPanel.open(panel)
    project.read_raw.assert_not_called()
    panel.can_replace.assert_not_called()
    chooser.return_value = "invalid.redpoint.json"
    with pytest.raises(ValueError, match="invalid file"):
        ui.ProjectPanel.open(panel)
    panel.can_replace.assert_not_called()
    panel.install.assert_not_called()


def test_open_rechecks_file_after_replace_confirmation(monkeypatch):
    panel = SimpleNamespace(can_replace=Mock(return_value=True), install=Mock())
    monkeypatch.setattr(ui.filedialog, "askopenfilename", lambda **kw: "changing.redpoint.json")
    project = SimpleNamespace(read_raw=Mock(side_effect=[b"old", b"changed"]), load_captured=Mock(return_value={}))
    monkeypatch.setattr(ui, "project", project)
    with pytest.raises(ValueError, match="changed while opening"):
        ui.ProjectPanel.open(panel)
    panel.can_replace.assert_called_once()
    panel.install.assert_not_called()
