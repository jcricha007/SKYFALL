"""Exercise common flight controls with the real source FDM and embedded cockpit."""
import json
import threading
import tkinter as tk

import pytest

from redpoint import desktop, cayley_headless, reference_flight_ui
from redpoint.live_navigation import PoseFeed, LiveReceiver
from redpoint.reference_flight_ui import CONFIGURED_AIRCRAFT
from test_desktop import workbench, pump_until, pose
from test_live_navigation import profile


def select_reference(app, name="Cessna 172S"):
    app.aircraft_choice.set(name)
    app.aircraft_combo.event_generate("<<ComboboxSelected>>")
    app.root.update()


def test_start_runs_real_reference_in_main_window_and_saves(workbench, tmp_path, monkeypatch):
    app = workbench
    original = app.scenario()
    monkeypatch.setattr(desktop, "run_path", lambda: tmp_path / "flight")
    select_reference(app)
    app.reference_setup.fields["duration_s"].set("0.2")
    app.start_button.invoke()
    assert str(app.aircraft_combo.cget("state")) == "disabled"
    pump_until(app, lambda: not app.task_active, timeout=20)
    assert app.status.get() == "COMPLETE", app.log.get("1.0", "end")
    recording = tmp_path / "reference-flight" / "reference.json"
    result = json.loads(recording.read_text())
    assert result["origin"]["aircraft"] == "c172s"
    assert len(app.samples) == len(result["samples"])
    assert app.metric_values[-1].get() == "REFERENCE"
    assert app.pose_source == "cayley-reference" and app.last_run is None
    assert app.scenario() == original
    assert not list(tmp_path.rglob("run.json"))
    assert not any(isinstance(widget, tk.Toplevel) for widget in app.root.winfo_children())
    assert str(app.connect_button.cget("state")) == "disabled"
    app.aircraft_choice.set(CONFIGURED_AIRCRAFT)
    app.select_aircraft()
    assert str(app.connect_button.cget("state")) == "normal"


def test_stop_cancels_reference_worker_and_allows_retry(workbench, tmp_path, monkeypatch):
    app = workbench
    entered = threading.Event()
    def waiting(request, *, cancel):
        entered.set()
        assert cancel.wait(5)
        raise RuntimeError("Reference canceled")
    monkeypatch.setattr(cayley_headless, "run", waiting)
    monkeypatch.setattr(desktop, "run_path", lambda: tmp_path / "flight")
    select_reference(app)
    app.start_button.invoke()
    assert entered.wait(2)
    app.stop_button.invoke()
    pump_until(app, lambda: not app.task_active)
    assert app.status.get() == "STOPPED"
    assert not app.thread.is_alive()
    assert not list(tmp_path.iterdir())
    assert str(app.start_button.cget("state")) == "normal"


def test_reference_failure_clears_stale_run_and_recovers(workbench, monkeypatch):
    app = workbench
    app.receive(pose(2))
    pump_until(app, lambda: bool(app.samples))
    def fail(*args, **kwargs):
        raise RuntimeError("Node.js unavailable")
    monkeypatch.setattr(cayley_headless, "run", fail)
    select_reference(app)
    app.start_button.invoke()
    pump_until(app, lambda: not app.task_active)
    assert app.status.get() == "FAILED"
    assert not app.samples and app.last_run is None
    assert "Node.js unavailable" in app.log.get("1.0", "end")


def test_request_loading_keeps_origin_events_and_validates_edits(workbench, tmp_path, monkeypatch):
    app = workbench
    request = cayley_headless.default_request("ask21")
    request["origin"]["latitude"] = 35
    request["events"] = [{"time_s": 1, "controls": {"roll": .2}}]
    path = tmp_path / "request.json"
    path.write_text(json.dumps(request))
    monkeypatch.setattr(desktop.filedialog, "askopenfilename", lambda **kwargs: str(path))
    app.load_reference_request()
    assert app.aircraft_choice.get() == "Schleicher ASK 21"
    assert app.reference_setup.get() == request
    app.reference_setup.fields["throttle"].set("1")
    with pytest.raises(ValueError, match="no engine"):
        app.reference_setup.get()


def test_reference_cockpit_is_embedded_and_preserves_source_flags(workbench, tmp_path, monkeypatch):
    app = workbench
    path = tmp_path / "navigation.json"
    path.write_text(json.dumps(profile()))
    monkeypatch.setattr(desktop.filedialog, "askopenfilename", lambda **kwargs: str(path))
    app.show_page("cockpit")
    app.live_navigation.open()
    panel = app.live_navigation.window
    assert panel.embedded and panel.window.winfo_toplevel() == app.root
    feed = PoseFeed(clock=lambda: 10)
    feed.begin("cayley-reference")
    feed.publish(pose(1))
    panel.refresh(feed.drain(), 10, active=True, stopped=False, autopilot=None)
    assert panel.status.get() == "REFERENCE-PLAYBACK · cayley-reference"
    assert "TAS" in panel.readouts["AIRSPEED CHANNEL"].get()
    assert "NO LIVE HEARTBEAT" == panel.readouts["AUTOPILOT OBSERVED"].get()
    monkeypatch.setattr(desktop.filedialog, "askopenfilename", lambda **kwargs: "")
    app.live_navigation.open()
    assert app.live_navigation.window is panel
    panel.close()
    assert app.live_navigation.window is None


def test_reference_never_becomes_native_from_a_heartbeat():
    feed = PoseFeed(clock=lambda: 10)
    feed.begin("cayley-reference")
    feed.publish(pose(1))
    receiver = LiveReceiver(profile())
    receiver.accept(feed.drain())
    snapshot = receiver.snapshot(10, active=True, autopilot={"confirmed_live": True})
    assert snapshot["telemetry_state"] == "reference-playback"
    assert snapshot["physics_authority"] == "cayley-reference-only"
    assert snapshot["control_authority"] == "none"


def test_close_stops_reference_before_destroying_workbench(workbench, monkeypatch):
    app = workbench
    entered = threading.Event()
    def waiting(request, *, cancel):
        entered.set()
        cancel.wait(5)
        raise RuntimeError("Canceled")
    monkeypatch.setattr(cayley_headless, "run", waiting)
    select_reference(app)
    app.start_button.invoke()
    assert entered.wait(2)
    app.close()
    app.thread.join(3)
    assert not app.thread.is_alive()


def test_reference_playback_stop_keeps_saved_recording(workbench, tmp_path, monkeypatch):
    request = cayley_headless.default_request()
    request["duration_s"] = .1
    result = cayley_headless.run(request)
    result["samples"][-1]["t"] = 30
    path = tmp_path / "reference.json"
    path.write_text(json.dumps(result))
    before = path.read_bytes()
    monkeypatch.setattr(desktop.filedialog, "askopenfilename", lambda **kwargs: str(path))
    workbench.replay_reference()
    pump_until(workbench, lambda: bool(workbench.samples))
    workbench.stop_button.invoke()
    pump_until(workbench, lambda: not workbench.task_active)
    assert workbench.status.get() == "STOPPED"
    assert path.read_bytes() == before
    assert workbench.last_run is None
