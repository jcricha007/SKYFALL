import json
from queue import Queue
from threading import Event
from types import SimpleNamespace

import pytest

from redpoint import fault_replay_ui as ui
from test_fault_replay import saved_fault


def test_review_action_routes_through_task_and_keeps_unobserved(monkeypatch, saved_fault):
    workbench = SimpleNamespace(task_active=False, stop=Event(), events=Queue())
    callbacks = []
    workbench.task = callbacks.append
    monkeypatch.setattr(ui.filedialog, "askdirectory", lambda **_: str(saved_fault))
    ui.open_fault_review(workbench)
    assert workbench.events.empty() and len(callbacks) == 1
    assert "not a controller" in callbacks[0]()
    kind, value = workbench.events.get_nowait()
    assert kind == "log"
    result = json.loads(value)
    assert result["events"][1]["observation_status"] == "not_observed"


@pytest.mark.parametrize("busy", [False, True])
def test_busy_or_dialog_cancellation_submits_nothing(monkeypatch, busy):
    def not_called(*args, **kwargs):
        pytest.fail("Unexpected call")

    workbench = SimpleNamespace(task_active=busy, task=not_called)
    monkeypatch.setattr(ui.messagebox, "showinfo", lambda *_: None)
    monkeypatch.setattr(ui.filedialog, "askdirectory", not_called if busy else lambda **_: "")
    ui.open_fault_review(workbench)


def test_worker_cancellation_suppresses_report(monkeypatch, saved_fault):
    stop = Event()
    stop.set()
    workbench = SimpleNamespace(task_active=False, stop=stop, events=Queue())
    callbacks = []
    workbench.task = callbacks.append
    monkeypatch.setattr(ui.filedialog, "askdirectory", lambda **_: str(saved_fault))
    ui.open_fault_review(workbench)
    assert callbacks[0]() == "Fault evidence review cancelled."
    assert workbench.events.empty()
