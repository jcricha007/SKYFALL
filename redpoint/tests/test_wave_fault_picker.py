from types import SimpleNamespace
from unittest.mock import Mock

from redpoint import fault_replay_ui as ui


def test_fault_review_rechecks_workbench_after_modal_dialog(monkeypatch):
    workbench = SimpleNamespace(root=object(), task_active=False, task=Mock())
    info = Mock()
    monkeypatch.setattr(ui.messagebox, "showinfo", info)
    def chooser(**opts):
        assert opts["parent"] is workbench.root
        assert opts["mustexist"] is True
        workbench.task_active = True
        return "/example"
    monkeypatch.setattr(ui.filedialog, "askdirectory", chooser)
    ui.open_fault_review(workbench)
    workbench.task.assert_not_called()
    info.assert_called_once()
    assert info.call_args.kwargs["parent"] is workbench.root


def test_cancel_does_not_start_fault_review(monkeypatch):
    workbench = SimpleNamespace(root=object(), task_active=False, task=Mock())
    monkeypatch.setattr(ui.filedialog, "askdirectory", lambda **_: "")
    ui.open_fault_review(workbench)
    workbench.task.assert_not_called()
