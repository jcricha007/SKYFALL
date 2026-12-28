"""Exercise one real Tk app across flight, configuration and Engineering."""
import json
import time
import tkinter as tk
from types import SimpleNamespace

import pytest

from redpoint import desktop, engineering_ui
from redpoint.engineering.integrated.model import new_project, save_project
from redpoint.flight_modes import MODES
from test_desktop import workbench, pump_until, pose


def test_embedded_engineering_keeps_flight_and_project_state_in_one_window(workbench, tmp_path, monkeypatch):
    app = workbench
    project = new_project()
    path = save_project(project, tmp_path / "working.prism")
    monkeypatch.setattr(engineering_ui, "open_workspace", lambda _: (path, project, {"configuration": {"name": "baseline"}}))
    app.receive(pose(10)); pump_until(app, lambda: len(app.samples) == 1)
    for _ in range(2): app.open_engineering(); app.root.update()
    panel = app.engineering
    assert panel.root.winfo_toplevel() == app.root and panel.embedded
    panel.load(tmp_path)
    app.root.geometry("1120x760")
    assert len(panel.panels) == 13
    for study in panel.panels:
        panel.book.select(study); app.root.update()
        assert study.winfo_ismapped()
        assert panel.book.host.winfo_width() >= study.winfo_reqwidth()
        assert panel.book.viewport.xview()[1] < 1  # Wide editors can be panned at this window size.
        panel.book.viewport.xview_moveto(1)
        assert panel.book.viewport.xview()[1] == 1
    for page in ("flight", "scenario", "review", "engineering"):
        app.show_page(page); app.root.update()
        assert app.pages[page].winfo_ismapped()
    assert app.engineering is panel and panel.project_path == path
    assert len(app.samples) == 1 and app.display_pose.t == pose(10).t
    assert not any(isinstance(widget, tk.Toplevel) for widget in app.root.winfo_children())
    panel.close(); assert panel.closed


def test_guided_edits_and_json_conflicts_are_explicit(workbench):
    form = workbench.configuration
    form.vars["wind_N"].set("4")
    form.vars["mass"].set("1.1")
    scenario = workbench.scenario()
    assert scenario["overrides"]["mass"]["mass_kg"] == 1.1
    assert scenario["overrides"]["environment"]["wind_mps"] == [4, 0, 0]
    raw = json.loads(form.editor.get("1.0", "end"))
    raw["name"] = "JSON edit"
    form.editor.delete("1.0", "end"); form.editor.insert("1.0", json.dumps(raw))
    with pytest.raises(ValueError, match="Both the form and JSON"): workbench.scenario()
    form.load_json()
    assert workbench.scenario() == raw


def test_pilot_pad_requires_focus_and_releases_on_navigation(workbench):
    app = workbench
    app.session_mode = "manual-assist"
    app.task_active = True
    app.take_controls(); app.control_pad.focus_force(); app.root.update()
    app.key_down(SimpleNamespace(keysym="Right"))
    # Activation can precede the next 100 ms input refresh; wait for the key's
    # applied value rather than accepting an earlier neutral active sample.
    pump_until(app, lambda: app.pilot.snapshot()[1] and app.pilot.snapshot()[0][0] == .65)
    assert app.pilot.snapshot()[0][0] == .65
    app.show_page("scenario"); app.root.update()
    assert not app.pilot.snapshot()[1] and not app.control_active and not app.pressed_keys
    app.task_active = False


def test_mode_selection_updates_the_same_saved_scenario(workbench):
    app = workbench
    app.flight_mode.set(MODES["demo"]); app.choose_mode()
    assert app.scenario()["flight_mode"] == "demo"
    assert app.scenario()["duration_s"] == 900
    app.show_page("scenario")
    assert app.configuration.vars["mode"].get() == MODES["demo"]


def test_close_waits_for_flight_and_embedded_engineering_work(workbench):
    app = workbench
    app.open_engineering()
    panel = app.engineering
    panel.start_task(lambda: time.sleep(.2), lambda _: pytest.fail("Closing must not apply task results"))
    app.task(lambda: app.stop.wait(3))
    app.close()
    deadline = time.monotonic() + 5
    while not panel.closed:
        assert time.monotonic() < deadline
        try: app.root.update()
        except tk.TclError: break
        time.sleep(.01)
    assert panel.closed
    app.thread.join(timeout=2)
    assert not app.thread.is_alive()

