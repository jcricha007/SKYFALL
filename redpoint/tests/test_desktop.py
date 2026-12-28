"""Exercise real Tk controls; use xvfb-run on Linux without a desktop session."""
import gc
import json
import os
import sys
import time

import pytest

tk = pytest.importorskip("tkinter")
from redpoint import desktop
from redpoint.protocol import Pose
from test_assessment import recorded


def pump_until(app, predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, f"Desktop timed out: {app.status.get()}"
        app.root.update()
        time.sleep(.005)
    app.root.update_idletasks()


@pytest.fixture
def workbench():
    if sys.platform.startswith("linux") and not os.environ.get("DISPLAY"):
        pytest.skip("A Tk display is required; run with xvfb-run")
    # Release prior widget/interpreter cycles on the GUI thread, before a new
    # Tcl interpreter is initialized or another worker can trigger collection.
    gc.collect()
    root = tk.Tk()
    app = desktop.Workbench(root)
    root.update()
    try:
        yield app
    finally:
        # Stop an active worker/replay even when an assertion fails.
        app.stop.set()
        if app.thread:
            app.thread.join(timeout=10)
            assert not app.thread.is_alive(), "Desktop worker did not stop during teardown"
        for token in root.tk.call("after", "info"):
            root.after_cancel(token)
        try:
            if root.winfo_exists(): root.destroy()
        except tk.TclError:
            pass  # The close-window check already destroyed this root.
        del app, root
        gc.collect()


def pose(i):
    return Pose(i / 50, float(i), float(i) / 2, -float(i) / 5,
                0, .1, 0, 10 + i / 10, 0, 0, 0, .5, 2)


@pytest.mark.parametrize("fail", [False, True])
def test_saved_flight_assessment_uses_selected_profile(workbench, recorded, tmp_path, monkeypatch, fail):
    run, profile = recorded
    if fail: profile["min_peak_altitude_m"] = 100
    profile_path = tmp_path / "limits.json"
    profile_path.write_text(json.dumps(profile))
    monkeypatch.setattr(desktop.filedialog, "askdirectory", lambda **kwargs: str(run))
    monkeypatch.setattr(desktop.filedialog, "askopenfilename", lambda **kwargs: str(profile_path))
    workbench.assess_button.invoke()
    pump_until(workbench, lambda: not workbench.task_active)
    assert workbench.status.get() == ("FAILED" if fail else "COMPLETE")
    log = workbench.log.get("1.0", "end")
    assert '"ordered_waypoint_gates"' in log
    assert '"profile_sha256"' in log
    assert str(workbench.assess_button.cget("state")) == "normal"


def test_configured_native_scenario_loads_into_editor(workbench, tmp_path):
    from redpoint.scenario import default_scenario
    scenario = default_scenario()
    scenario['name'] = 'Native Windows scenario'
    scenario['sitl_executable'] = 'C:/installed SITL/ArduPlane.exe'
    path = tmp_path / 'native.json'
    path.write_text(json.dumps(scenario))
    workbench.load_scenario(path)
    assert workbench.scenario() == scenario
    assert workbench.scenario_path == path


def test_burst_keeps_full_history_and_redraws_after_resize(workbench):
    app = workbench
    for i in range(251): app.receive(pose(i))
    app.events.put(("done", "Burst completed"))
    pump_until(app, lambda: len(app.samples) == 251)
    assert app.status.get() == "COMPLETE"
    assert app.samples[0][0] == 0 and app.samples[-1][0] == 5
    assert len(app.track) == 251
    lines = app.chart.find_withtag("history-series")
    assert len(lines) == 2
    assert all(len(app.chart.coords(line)) == 502 for line in lines)
    track = app.map.find_withtag("ground-track")
    assert len(track) == 1 and len(app.map.coords(track[0])) == 502

    # A resize without a new telemetry packet must redraw the retained data.
    app.root.geometry("1120x760")
    app.root.update()
    app.root.update_idletasks()
    sky = app.attitude.find_withtag("attitude-sky")[0]
    assert app.attitude.coords(sky) == [0, 0, app.attitude.winfo_width(), app.attitude.winfo_height()]
    assert app.pilot_scroll.winfo_ismapped()
    assert len(app.samples) == 251
    assert len(app.chart.find_withtag("history-series")) == 2
    assert app.display_pose.t == 5


def test_failed_task_clears_previous_flight_data_and_report(workbench, tmp_path):
    app = workbench
    app.receive(pose(1))
    pump_until(app, lambda: bool(app.samples))
    old_run = tmp_path / "previous"
    old_run.mkdir()
    (old_run / "report.json").write_text('{"previous_run_marker": true}')
    app.last_run = old_run
    def fail():
        raise FileNotFoundError("Set sitl_executable to a local ArduPlane SITL binary")
    app.task(fail)
    assert app.samples == [] and app.track == [] and app.display_pose is None
    assert app.metrics.get() == desktop.EMPTY_METRICS
    assert not app.chart.find_withtag("history-series")
    pump_until(app, lambda: not app.task_active)
    assert app.status.get() == "FAILED"
    log = app.log.get("1.0", "end")
    assert "Set sitl_executable" in log
    assert "previous_run_marker" not in log
    assert app.last_run is None


def test_desktop_engine_smoke_plots_recorded_history(workbench, tmp_path, monkeypatch):
    app = workbench
    run = tmp_path / "native-desktop-smoke"
    monkeypatch.setattr(desktop, "run_path", lambda: run)
    app.smoke()
    pump_until(app, lambda: not app.task_active, timeout=15)
    report = json.loads((run / "report.json").read_text())
    assert app.status.get() == "COMPLETE"
    assert report["phases"] == [0, 1, 2]
    assert report["samples"] > 200
    assert len(app.samples) == report["samples"]
    assert app.samples[-1][0] >= 5
    assert len(app.chart.find_withtag("history-series")) == 2
    assert app.last_run == run


def write_recording(path, end):
    a, b = pose(0).dict(), {**pose(1).dict(), "t": end}
    path.write_text(json.dumps(a) + "\n" + json.dumps(b) + "\n")


def test_replay_stop_button_controls_the_current_task(workbench, tmp_path, monkeypatch):
    app = workbench
    path = tmp_path / "long-replay.jsonl"
    write_recording(path, 30)
    initial_stop = app.stop
    monkeypatch.setattr(desktop.filedialog, "askopenfilename", lambda **_: str(path))
    app.replay()
    assert app.stop is not initial_stop
    pump_until(app, lambda: len(app.samples) == 1)
    app.stop_button.invoke()  # Exercise the actual Tk command binding.
    assert app.stop.is_set()
    pump_until(app, lambda: not app.task_active, timeout=3)
    assert app.status.get() == "STOPPED"
    assert len(app.samples) == 1
    assert not app.thread.is_alive()
    assert str(app.buttons[0].cget("state")) == "normal"
    assert app.last_run is None


def test_replay_completes_and_window_close_cancels_a_new_replay(workbench, tmp_path, monkeypatch):
    app = workbench
    path = tmp_path / "replay.jsonl"
    write_recording(path, .15)
    monkeypatch.setattr(desktop.filedialog, "askopenfilename", lambda **_: str(path))
    app.replay()
    pump_until(app, lambda: not app.task_active)
    assert app.status.get() == "COMPLETE" and len(app.samples) == 2
    assert len(app.chart.find_withtag("history-series")) == 2

    write_recording(path, 30)
    app.replay()
    pump_until(app, lambda: len(app.samples) == 1)
    app.close()
    app.thread.join(timeout=3)
    assert not app.thread.is_alive()
    # Allow the close callback to destroy the window after worker cleanup.
    deadline = time.monotonic() + 3
    while True:
        try:
            if not app.root.winfo_exists(): break
            app.root.update()
        except tk.TclError:
            break
        assert time.monotonic() < deadline
        time.sleep(.005)


def test_saved_run_inspection_cancel_repeat_failure(workbench, tmp_path, monkeypatch):
    app = workbench
    app.receive(pose(1))
    pump_until(app, lambda: bool(app.samples))
    monkeypatch.setattr(desktop.filedialog, "askdirectory", lambda **_: "")
    app.inspect_button.invoke()
    assert len(app.samples) == 1 and not app.task_active
    run = desktop.prepare(desktop.default_scenario(), tmp_path / "prepared")
    before = {p: p.read_bytes() for p in run.rglob('*') if p.is_file()}
    monkeypatch.setattr(desktop.filedialog, "askdirectory", lambda **_: str(run))
    for _ in range(2):
        app.inspect_button.invoke()
        pump_until(app, lambda: not app.task_active)
        assert app.status.get() == "COMPLETE"
    assert '"recording": null' in app.log.get("1.0", "end")
    assert {p: p.read_bytes() for p in run.rglob('*') if p.is_file()} == before
    (run / 'run.json').write_text('[]')
    app.inspect_button.invoke()
    pump_until(app, lambda: not app.task_active)
    assert app.status.get() == "FAILED"
    assert 'expected a JSON object' in app.log.get("1.0", "end")
    assert str(app.inspect_button.cget("state")) == "normal"


def test_stop_during_inspection_is_stopped_not_failed(workbench, tmp_path, monkeypatch):
    import threading
    app = workbench
    started = threading.Event()
    monkeypatch.setattr(desktop.filedialog, "askdirectory", lambda **_: str(tmp_path))
    def inspection(path, stop_event):
        started.set()
        assert stop_event.wait(3)
        return {"consistent": False, "issues": [{"code": "cancelled", "message": "Inspection cancelled"}]}
    monkeypatch.setattr(desktop, "inspect_run", inspection)
    app.inspect_button.invoke()
    assert started.wait(2)
    app.stop_button.invoke()
    pump_until(app, lambda: not app.task_active)
    assert app.status.get() == "STOPPED"
    assert "saved evidence was not fully checked" in app.log.get("1.0", "end")
