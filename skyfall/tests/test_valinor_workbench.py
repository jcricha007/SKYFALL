"""Drive VALINOR's actual request order against Tk and an optional staged launcher."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import threading

import pytest

from skyfall import aircraft_project as aircraft, valinor_bundle as bundle
from skyfall.valinor_live import Editor
from test_desktop import workbench
from test_valinor_exchange import original, shared


def invoke(fn, *args):
    return fn(*args)


def test_native_editor_tracks_pending_and_subsequent_edits(workbench, tmp_path):
    app = workbench
    session = Editor(app, tmp_path, tmp_path)
    def request(action, **kwargs):
        return session.handle(dict(id=session.request + 1, action=action, **kwargs), invoke)
    request("open", name="Test flight")
    assert app.aircraft_project.valinor is session
    info = request("sync")
    assert info["dirty"] and info["summary"]["assets"] == 0
    digest = info["summary"]["sha256"]
    with pytest.raises(ValueError, match="acknowledgement"):
        request("ack", sha256="a" * 64)
    with pytest.raises(ValueError, match="acknowledgement"):
        request("poll")
    edited = app.scenario()
    edited["duration_s"] = 333
    app.configuration.set(edited)
    request("ack", sha256=digest)
    assert request("poll")["dirty"]
    app.aircraft_project.save()
    second = request("poll")
    assert second["save"] and second["summary"]["duration_s"] == 333
    request("ack", sha256=second["summary"]["sha256"])
    assert not request("sync")["dirty"]
    assert aircraft.load(app.aircraft_project.path)["scenario"]["duration_s"] == 333
    session.request_close()
    assert request("freeze")["close"]
    with pytest.raises(ValueError, match="Resume"):
        request("sync")
    request("resume")
    assert not request("poll")["close"]
    assert not request("freeze")["dirty"]
    assert request("quit")["quit"]


def test_only_unchanged_idle_polls_reuse_acknowledged_content(workbench, tmp_path, monkeypatch):
    from skyfall import scenario_ui
    editor = Editor(workbench, tmp_path, tmp_path)

    def request(action, **kw):
        return editor.handle(dict(id=editor.request + 1, action=action, **kw), invoke)

    request("open", name="Polling")
    request("ack", sha256=request("sync")["summary"]["sha256"])
    validate = bundle.validate
    calls = []

    def checked(doc):
        calls.append(doc["name"])
        return validate(doc)

    monkeypatch.setattr(bundle, "validate", checked)
    resolutions = []
    resolve = scenario_ui.resolve

    def resolved(scenario):
        resolutions.append(scenario["duration_s"])
        return resolve(scenario)

    monkeypatch.setattr(scenario_ui, "resolve", resolved)
    assert not request("poll")["dirty"] and not calls and not resolutions
    assert not request("sync")["dirty"] and calls == ["Polling"]
    assert len(resolutions) == 1
    config = workbench.configuration
    config.editor.insert("1.0", "invalid")
    with pytest.raises(ValueError):
        request("poll")
    config.set(editor.panel.document["scenario"])
    config.dirty = True
    resolutions.clear()
    request("poll")
    assert resolutions
    config.set(editor.panel.document["scenario"])
    editor.panel.document["name"] = "Updated"
    assert request("poll")["dirty"] and calls[-1] == "Updated"
    editor.panel.document["name"] = "Polling"
    assert not request("poll")["dirty"]
    edited = workbench.scenario()
    edited["duration_s"] = 180
    workbench.configuration.set(edited)
    assert request("poll")["dirty"] and calls[-1] == "Polling"
    assert request("sync")["summary"]["duration_s"] == 180


def test_active_flight_defers_poll_requests_until_idle(workbench, tmp_path):
    editor = Editor(workbench, tmp_path, tmp_path)

    def request(action, **kw):
        return editor.handle(dict(id=editor.request + 1, action=action, **kw), invoke)

    request("open", name="Active")
    digest = request("sync")["summary"]["sha256"]
    request("ack", sha256=digest)
    workbench.task_active = True
    try:
        editor.request_save()
        editor.request_close()
        assert request("poll") == dict(dirty=True, save=False, close=False)
        assert editor.pending is None
        assert not (tmp_path / "update-4.redpoint").exists()
        with pytest.raises(ValueError, match="active flight"):
            request("freeze")
        with pytest.raises(ValueError, match="active flight"):
            request("sync")
    finally:
        workbench.task_active = False
    assert request("poll") == dict(dirty=False, save=True, close=True)


def test_hosted_engine_smoke_returns_to_unchanged_document(workbench, tmp_path, monkeypatch):
    from test_desktop import pump_until
    pytest.importorskip("jsbsim")
    monkeypatch.setenv("SKYFALL_RUNS", str(tmp_path / "runs"))
    editor = Editor(workbench, tmp_path, tmp_path)

    def request(action, **kw):
        return editor.handle(dict(id=editor.request + 1, action=action, **kw), invoke)

    request("open", name="Flight check")
    request("ack", sha256=request("sync")["summary"]["sha256"])
    before = workbench.aircraft_project.path.read_bytes()
    workbench.smoke()
    assert workbench.task_active
    assert request("poll")["dirty"]
    pump_until(workbench, lambda: not workbench.task_active, timeout=60)
    run, = (tmp_path / "runs").iterdir()
    assert json.loads((run / "run.json").read_bytes())["state"] == "engine-smoke-completed"
    assert len((run / "poses.jsonl").read_bytes().splitlines()) > 200
    assert not request("poll")["dirty"]
    assert workbench.aircraft_project.path.read_bytes() == before
    assert not request("freeze")["dirty"]
    assert request("quit")["quit"]


def test_held_file_revision_disconnect_and_order(workbench, tmp_path):
    summary = bundle.pack_native(original(tmp_path), tmp_path / "input.redpoint")
    editor = Editor(workbench, tmp_path, tmp_path)
    with pytest.raises(ValueError, match="order"):
        editor.handle(dict(id=2, action="open", name="Skipped"), invoke)
    response = editor.handle(dict(id=1, action="open", name="Aircraft", sha256=summary["sha256"]), invoke)
    assert response["summary"] == summary
    assert workbench.airframe_link.document["snapshot"] == summary["design"]
    assert not editor.handle(dict(id=2, action="poll"), invoke)["dirty"]
    workbench.task_active = True
    with pytest.raises(ValueError, match="active flight"):
        editor.handle(dict(id=3, action="freeze"), invoke)
    workbench.task_active = False
    editor.disconnected()
    panel = workbench.aircraft_project
    assert panel.path is None and panel.valinor is None and panel.modified
    assert panel.asset_root and panel.document["assets"]


def test_design_handoff_honors_overrides_and_pins(workbench, tmp_path):
    editor = Editor(workbench, tmp_path, tmp_path)
    def request(action, **kwargs):
        return editor.handle(dict(id=editor.request + 1, action=action, **kwargs), invoke)
    def send(doc, bad=False):
        folder = tmp_path / f"transfer-{editor.request + 1}"
        folder.mkdir()
        raw = json.dumps(dict(mode="--conditions", source="a" * 64, design=doc, files={})).encode()
        (folder / "design.json").write_bytes(raw)
        return request("design", sha256="b" * 64 if bad else sha256(raw).hexdigest())
    request("open", name="Linked")
    request("ack", sha256=request("sync")["summary"]["sha256"])
    initial = editor.snapshot()
    with pytest.raises(ValueError, match="changed"):
        send(shared(), True)
    assert editor.snapshot() == initial
    assert send(shared())["revision"] == shared()["revision"]
    assert workbench.current_page == "airframe"
    assert workbench.scenario()["overrides"]["mass"]["mass_kg"] == 2.5
    request("ack", sha256=request("sync")["summary"]["sha256"])
    flight = workbench.scenario()
    flight["overrides"]["mass"]["mass_kg"] = 7.5
    workbench.configuration.set(flight)
    from skyfall.helix_revision import design_document
    doc = shared()
    doc["project"]["aircraft"]["design_mass_kg"] = 3
    doc["project"]["flight_condition"]["launch_speed_m_s"] = 19
    new = design_document(doc["project"], doc["references"])
    assert send(new)["revision"] == new["revision"]
    assert workbench.scenario()["overrides"]["mass"]["mass_kg"] == 7.5
    assert workbench.scenario()["overrides"]["launch"]["exit_speed_mps"] == 19
    assert request("sync")["summary"]["design"] == new["snapshot"]


@pytest.mark.parametrize("existing", [False, True])
def test_staged_windows_launcher(tmp_path, existing):
    if not os.getenv("SKYFALL_VALINOR_STAGE"):
        pytest.skip("Set SKYFALL_VALINOR_STAGE to exercise the complete staged Windows launcher")
    binary = Path(os.environ["SKYFALL_VALINOR_STAGE"]) / "SkyfallBridge.exe"
    from skyfall.branding import LOGO
    assert (binary.parent / "view/skyfall.png").read_bytes() == LOGO.read_bytes()
    assert (binary.parent / "skyfall/src/skyfall/resources/branding/skyfall.png").read_bytes() == LOGO.read_bytes()
    folder = tmp_path / "session"
    folder.mkdir()
    if existing:
        info = bundle.pack_native(original(tmp_path), folder / "input.redpoint")
    actions = ([("open", info["sha256"]), ("poll", None)] if existing else [("open", None), ("sync", None)])
    actions += [("focus", None), ("freeze", None), ("resume", None), ("freeze", None), ("quit", None)]
    with subprocess.Popen([str(binary), "--workbench"], cwd=folder, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True, encoding="utf8") as child:
        timer = threading.Timer(90, child.terminate)
        timer.start()
        try:
            def request(action, pin):
                nonlocal index
                index += 1
                line = dict(id=index, action=action, name="Valinor flight", sha256=pin)
                child.stdin.write(json.dumps(line) + "\n")
                child.stdin.flush()
                reply = json.loads(child.stdout.readline())
                assert "error" not in reply and reply["id"] == index, reply
                return reply
            index = 0
            for action, pin in actions:
                reply = request(action, pin)
                if action == "open" and existing:
                    assert reply["summary"] == info
                    (folder / "input.redpoint").unlink()
                if action == "sync":
                    saved = folder / f"update-{index}.redpoint"
                    digest = sha256(saved.read_bytes()).hexdigest()
                    assert digest == reply["summary"]["sha256"]
                    request("ack", digest)
                    saved.unlink()
                if action in ("poll", "freeze"):
                    assert not reply["dirty"]
            assert reply["quit"] and child.wait(timeout=20) == 0
        finally:
            timer.cancel()
            if child.poll() is None:
                child.terminate()
