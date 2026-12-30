"""Exercise the desktop's manual flight path without a physical radio or Unreal process."""
from contextlib import nullcontext
from itertools import count
import json
from types import SimpleNamespace

import pytest

from skyfall import flight_case as fc, joystick
from skyfall.deployment import deploy
from skyfall.freeflight import KEYBOARD, USB, PilotLink, Sticks
from skyfall.freeflight_input import Radio, Keyboard
from test_desktop import workbench, pump_until
from test_flight_workspace import mesh
from test_freeflight import REST, calibrate


@pytest.fixture
def radio(monkeypatch):
    caps = dict(device_id=3, manufacturer=9, product=1, name="Test transmitter",
                driver="test", registry_key="", axes=list(REST))
    tx = SimpleNamespace(caps=caps, raw=REST, connected=True)

    def read():
        if not tx.connected:
            raise OSError("unplugged")
        return tx.raw

    def connect(slot):
        assert slot == 3
        return SimpleNamespace(capabilities=lambda:tx.caps, read=read)

    def discover():
        return {"devices": [{"capabilities":tx.caps}] if tx.connected else []}

    monkeypatch.setattr(joystick, "discover_devices", discover)
    monkeypatch.setattr(joystick, "WinMM", connect)
    return tx


def test_foreground_follows_child_but_excludes_other_apps_and_minimize(monkeypatch):
    from skyfall import freeflight_ui as ui
    root = SimpleNamespace(winfo_viewable=lambda:True, winfo_id=lambda:7)
    windows = SimpleNamespace(active=10, iconic=False)
    api = SimpleNamespace(GetForegroundWindow=lambda:windows.active,
                          GetAncestor=lambda w, level:10 if w in (7, 10, 11) else w,
                          IsWindowVisible=lambda w:True, IsIconic=lambda w:windows.iconic)
    monkeypatch.setattr(ui, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(ui, "_window_api", lambda:api)
    assert ui.foreground(root)
    windows.active = 11
    assert ui.foreground(root)
    windows.iconic = True
    assert not ui.foreground(root)
    windows.iconic = False
    for other in (None, 99):
        windows.active = other
        assert not ui.foreground(root)


def test_profile_and_slot_change(radio, tmp_path):
    path = tmp_path/"radio.json"
    reader = Radio()
    reader.connect(radio.caps)
    assert reader.raw and reader.sample() is None
    joystick.save_calibration(path, 0, calibrate())
    with pytest.raises(ValueError, match="different joystick slot"):
        reader.load(path)
    reader.bindings = calibrate()
    reader.save(tmp_path/"new.json")
    reader.load(tmp_path/"new.json")
    assert reader.sample() == Sticks(0, 0, 0, 0)
    radio.caps = dict(radio.caps, product=7)
    reader.next_check = 0.
    assert reader.sample() is None and reader.reader is None
    reader.connect(radio.caps)
    assert not reader.bindings
    reader.connect(dict(radio.caps, axes=["x","y"]))
    assert not reader.reader and "Four" in reader.error


def test_keyboard_returns_to_center_and_holds_throttle(monkeypatch):
    now = [0.]
    monkeypatch.setattr("skyfall.freeflight_input.time", SimpleNamespace(monotonic=lambda:now[0]))
    keys = Keyboard()
    keys.reset(.5)
    keys.keys.update(("right", "down", "a", "w"))
    now[0] = .05
    sticks = keys.sample()
    assert sticks.roll > 0 and sticks.pitch < 0 and sticks.yaw < 0 and sticks.throttle > .5
    keys.keys.clear()
    now[0] += .05
    assert keys.sample() == Sticks(0, 0, 0, sticks.throttle)


def test_panel_and_case_lifecycle(workbench, radio):
    desk = workbench.flight_workspace(start_viewer=False)
    desk.switch(fc.ROTARY)
    desk.free_button.invoke()
    assert desk.freeflight is None and desk.kind.get() == fc.ROTARY
    desk.switch(fc.FIXED)
    desk.install(fc.Draft(fc.FIXED, mesh=mesh()))
    desk.flight.set(fc.TRIM)
    desk.free_button.invoke()
    workbench.root.update()
    panel = desk.freeflight
    assert panel.visible and desk.flight.get() == fc.FREEFLIGHT and not desk.autopilot()
    assert desk.duration.get() == "600" and panel.fly.instate(["disabled"])
    assert panel.source == USB and panel.display.winfo_ismapped()
    panel.cal.invoke()
    panel.poll()
    assert panel.radio.guide
    panel.load.invoke()
    assert panel.radio.guide is None
    panel.key_button.invoke()
    assert panel.source == KEYBOARD and not panel.radio.reader
    desk.page_button.invoke()
    assert desk.advanced and not panel.visible and panel.timer is None
    desk.free_button.invoke()
    assert not desk.advanced and panel.visible
    desk.free_button.invoke()
    assert not panel.visible
    desk.fly.invoke()
    assert panel.visible and not workbench.task_active
    desk.free_button.invoke()
    desk.flight.set(fc.TRIM)
    assert desk.duration.get() == "20"
    desk.close()


def test_portable_case_keeps_profile_without_radio_authority(tmp_path):
    from skyfall import aircraft_project as project, flight_assets, valinor_bundle
    from skyfall.scenario import default_scenario

    aircraft = fc.Draft(fc.FIXED, "Test", mesh())
    case = fc.build(aircraft, tmp_path/"case", fc.FREEFLIGHT, 60, allow_estimates=True)
    doc = project.create("Freeflight", default_scenario())
    pinned = flight_assets.attach(doc, tmp_path, case, aircraft)
    path = tmp_path/"manual.skyflight"
    meta = valinor_bundle.pack(pinned, tmp_path, path)
    target = tmp_path/"restored"
    restored, _ = valinor_bundle.unpack(path, target, expected=meta["sha256"])
    draft, profile, duration = flight_assets.restore(restored, target, fc.FIXED)
    assert draft.mesh == mesh() and profile == fc.FREEFLIGHT and duration == 60
    assert "bindings" not in json.dumps(pinned) and "device_id" not in json.dumps(pinned)


def test_deploy_never_substitutes_an_autopilot(tmp_path):
    draft = fc.Draft(fc.FIXED, mesh=mesh())
    case = fc.build(draft, tmp_path/"case", fc.FREEFLIGHT, 10, allow_estimates=True)
    trim = fc.build(draft, tmp_path/"other", fc.TRIM, 10, allow_estimates=True)
    link = PilotLink(USB, "Gentle", .5)
    for selected, options in ((case, {}), (trim, dict(pilot=link)), (case, dict(pilot=link, planner=True)),
                              (case, dict(pilot=link, heli="heli")), (case, dict(pilot=link))):
        with pytest.raises(ValueError, match="Freeflight|paused"):
            deploy(selected, tmp_path/"flight", None, None, None, None, None, **options)
    assert not (tmp_path/"flight").exists()


def test_radio_to_simulation_pause_recover_and_replay(workbench, radio, tmp_path, monkeypatch):
    app = workbench
    focused = [True]
    monkeypatch.setattr("skyfall.freeflight_ui.foreground", lambda root:focused[0])
    ids = count()
    monkeypatch.setattr("skyfall.flight_workspace.run_path", lambda:tmp_path/f"run{next(ids)}")
    desk = app.flight_workspace(start_viewer=False)
    desk.install(fc.Draft(fc.FIXED, "Test", mesh()))
    packets = []
    viewer = SimpleNamespace(ready=True, selection=desk.draft.selection(), generation=3, parts=None,
        directory=tmp_path, process=SimpleNamespace(pid=77), updates=desk.viewer.updates,
        sender=lambda:nullcontext(SimpleNamespace(send=packets.append)),
        finish=lambda *args:None, close=lambda:True)
    monkeypatch.setattr(desk, "viewer", viewer)
    desk.free_button.invoke()
    app.root.update()
    panel = desk.freeflight
    panel.cal.invoke()
    for move in ({}, dict(y=100), dict(y=61000), dict(x=65000), dict(x=10),
                 dict(u=60000), dict(u=100), dict(z=1000)):
        radio.raw = dict(REST, **move)
        panel.cal.invoke()
        panel.poll()
    assert not panel.radio.guide and panel.radio.bindings == calibrate()
    desk.accept.set(True)
    desk.duration.set("10")
    panel.poll()
    panel.prepare.invoke()
    pump_until(app, lambda:not desk.working, 20)
    assert desk.built, desk.notice.get()
    panel.poll()
    assert panel.fly.instate(["disabled"]) and "throttle" in panel.message.cget("text")
    power = dict(REST, z=62000-round(desk.manual_point["throttle_norm"]*61000))
    radio.raw = power
    panel.poll()
    assert panel.fly.instate(["!disabled"])
    panel.fly.invoke()
    pump_until(app, lambda:app.display_pose is not None and app.display_pose.t > .04, 15)
    assert app.task_active and panel.link and packets
    radio.raw = dict(power, y=22000)
    panel.poll()
    pump_until(app, lambda:app.display_pose.t > .16)
    focused[0] = False
    panel.poll()
    assert "focus" in panel.link.status()[0]
    focused[0] = True
    panel.poll()
    assert panel.fly.instate(["disabled"])
    radio.raw = power
    panel.poll()
    assert panel.link.status()[0] and panel.fly.cget("text") == "Resume"
    panel.fly.invoke()
    assert not panel.link.status()[0]
    radio.connected = False
    panel.poll()
    assert "disconnected" in panel.link.status()[0]
    panel.scan_button.invoke()
    assert not panel.radio.reader
    radio.connected = True
    original = radio.caps
    radio.caps = dict(original, product=8)
    panel.scan_button.invoke()
    assert not panel.radio.reader
    radio.caps = original
    panel.scan_button.invoke()
    panel.poll()
    assert panel.radio.reader and panel.link.status()[0]
    panel.fly.invoke()
    pump_until(app, lambda:app.display_pose.t > .3)
    panel.pause_button.invoke()
    assert panel.link.status()[0]
    panel.stop_button.invoke()
    pump_until(app, lambda:not app.task_active, 15)
    panel.poll()
    assert not panel.link
    meta = json.loads((desk.run/"run.json").read_bytes())
    assert meta["mode"] == "freeflight" and meta["input_source"] == USB
    assert meta["autopilot"] == "offline" and meta["pauses"] == 3 and meta["state"] == "stopped"
    samples = [json.loads(line) for line in (desk.run/"controls.jsonl").read_text().splitlines()]
    assert any(s["aileron_cmd"] > 0 for s in samples)
    assert "controls.jsonl" in json.loads((desk.run/"workspace.json").read_bytes())["recordings"]
    before = len(packets)
    panel.replay.invoke()
    assert app.task_active and not panel.link
    pump_until(app, lambda:not app.task_active, 15)
    assert len(packets) > before and app.status.get() == "COMPLETE", app.director_text.get()
    desk.close()
