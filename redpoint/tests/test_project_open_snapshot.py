"""Bind an editor installation to the exact captured document bytes."""
import hashlib
from types import SimpleNamespace
from unittest.mock import Mock
import json
import pytest

from redpoint import aircraft_project as project
from redpoint import aircraft_project_ui as ui
from redpoint.scenario import default_scenario


def test_open_reuses_first_read_as_the_validation_and_pin_source(tmp_path, monkeypatch):
    path = tmp_path / "fixture.redpoint.json"
    synthetic = project.create("Saved fixture", default_scenario())
    project.save(path, synthetic)
    raw = path.read_bytes()
    capture = Mock(return_value=raw)
    monkeypatch.setattr(project, "read_raw", capture)
    monkeypatch.setattr(ui.filedialog, "askopenfilename", lambda **_: str(path))
    installed = Mock()
    pane = SimpleNamespace(can_replace=lambda: True, install=installed)
    ui.ProjectPanel.open(pane)
    assert capture.call_count == 2  # Capture + after-dialog check, no extra parse read.
    installed.assert_called_once_with(synthetic, path, hashlib.sha256(raw).hexdigest())


@pytest.mark.parametrize("hosted", [True, False])
@pytest.mark.parametrize("changed", [True, False])
def test_host_parses_only_the_revision_it_identified(tmp_path, monkeypatch, hosted, changed):
    from redpoint.hosted_project import HostedProject
    from redpoint.project_contract import ProjectAdapter
    path = tmp_path / "fixture.redpoint.json"
    a, b = [json.dumps(project.create(name, default_scenario())).encode() for name in ("A", "B")]
    capture = Mock(side_effect=[a, b if changed else a, a])
    monkeypatch.setattr(project, "read_raw", capture)
    panel = SimpleNamespace(document=None, path=None, asset_root=None, modified=False,
                            changed=lambda: False, file_hash=None, install=Mock())
    workbench = SimpleNamespace(task_active=False, scenario=default_scenario, aircraft_project=panel)
    adapter = HostedProject(workbench, Mock()) if hosted else ProjectAdapter()
    pin = hashlib.sha256(a).hexdigest()
    def open_project():
        if hosted:
            adapter.open("fixture", path, "sha256:" + pin)
        else:
            adapter.load(path)
    if changed:
        with pytest.raises(ValueError, match="changed"):
            open_project()
        panel.install.assert_not_called()
        assert (adapter.binding if hosted else adapter.document) is None
    else:
        open_project()
        if hosted:
            panel.install.assert_called_once_with(json.loads(a), path, pin)
        else:
            assert adapter.document == json.loads(a) and adapter.sha256 == pin
    assert capture.call_count == 2
