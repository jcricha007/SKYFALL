"""The real desktop inspector callback is testable without starting a runtime."""
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from redpoint import desktop


@pytest.mark.parametrize("when_busy", ["before", "during", "never"])
def test_inspect_saved_run_respects_task_at_folder_boundary(monkeypatch, tmp_path, when_busy):
    root = object()
    events = Mock()
    workbench = SimpleNamespace(root=root, task_active=when_busy == "before", stop=object(),
                                events=events, log_event=Mock(), task=Mock())

    def choose(**kwargs):
        assert kwargs["parent"] is root
        if when_busy == "during":
            workbench.task_active = True
        return str(tmp_path)

    ask = Mock(side_effect=choose)
    inspect = Mock(return_value={"consistent": True, "issues": []})
    monkeypatch.setattr(desktop.filedialog, "askdirectory", ask)
    monkeypatch.setattr(desktop, "inspect_run", inspect)
    desktop.Workbench.inspect_saved_run(workbench)

    if when_busy == "before":
        ask.assert_not_called()
    else:
        ask.assert_called_once()
    if when_busy == "never":
        fn, = workbench.task.call_args.args
        assert not inspect.called
        assert "not aircraft-model validation" in fn()
        inspect.assert_called_once_with(str(tmp_path), stop_event=workbench.stop)
        channel, message = events.put.call_args.args[0]
        assert channel == "log" and json.loads(message)["consistent"]
    else:
        workbench.task.assert_not_called()
        workbench.log_event.assert_called_once()
        inspect.assert_not_called()
