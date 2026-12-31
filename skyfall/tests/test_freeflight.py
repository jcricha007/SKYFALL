"""Freeflight through the same calibrated controls, model and pose path as the desktop."""
import json
import threading

import pytest

from skyfall import flight_case as fc, fixed_screen as screen, joystick
from skyfall.freeflight import (Calibration, KEYBOARD, MAX_AGE, PilotLink, Sticks,
                                USB, check_bindings, normalize)
from test_flight_workspace import mesh

REST = dict(x=32768, y=30000, z=62000, r=33000, u=20000, v=50000)


def calibrate():
    wizard = Calibration(REST)
    for move in ({}, dict(y=100), dict(y=61000), dict(x=65000), dict(x=10),
                 dict(u=60000), dict(u=100), dict(z=1000)):
        bindings = wizard.capture({**REST, **move})
    return bindings


def test_learn_arbitrary_channel_order_and_polarity(tmp_path):
    bindings = calibrate()
    check_bindings(3, REST, bindings)
    assert normalize(REST, bindings) == Sticks(0, 0, 0, 0)
    assert normalize(dict(REST, y=100, x=65000, u=60000, z=1000), bindings) == Sticks(1, 1, 1, 1)
    assert normalize(dict(REST, y=62000, x=10, u=100, z=31500), bindings) == Sticks(-1, -1, -1, .5)
    file = tmp_path/"radio.json"
    joystick.save_calibration(file, 3, bindings)
    assert joystick.load_calibration(file) == (3, bindings)


def test_reject_conflicting_sticks_without_advancing():
    guide = Calibration(REST)
    guide.capture(REST)
    for bad in [REST, dict(REST, x=50, y=65535), dict(REST, u=-1), {}]:
        with pytest.raises(ValueError):
            guide.capture(bad)
    assert guide.index == 1
    guide.capture(dict(REST, x=0))
    for bad in [dict(REST, y=65000), dict(REST, x=100)]:
        with pytest.raises(ValueError, match="opposite"):
            guide.capture(bad)
    guide.capture(dict(REST, x=65535))
    with pytest.raises(ValueError, match="already"):
        guide.capture(dict(REST, x=0))
    assert guide.index == 3


def test_reject_partial_and_wrong_calibrations():
    bindings = calibrate()
    with pytest.raises(ValueError):
        check_bindings(0, ("x","y","z","r"), bindings)
    with pytest.raises(ValueError):
        check_bindings(0, REST, {"roll": bindings["roll"]})
    bindings["roll"] = joystick.Axis("y", 0, 2, 30000)
    with pytest.raises(ValueError, match="travel"):
        check_bindings(0, REST, bindings)
    with pytest.raises(ValueError):
        normalize(dict(REST, z=65536), bindings)


def test_link_expires_even_if_ui_stalls_and_cannot_resume_unattended():
    clock = [0.]
    link = PilotLink(USB, "Gentle", .4, clock=lambda:clock[0])
    center = Sticks(0, 0, 0, .4)
    with pytest.raises(ValueError, match="throttle"):
        link.resume(Sticks(0, 0, 0, 1))
    with pytest.raises(ValueError, match="Center"):
        link.resume(Sticks(.8, 0, 0, .4))
    link.resume(center)
    assert link.read() == center
    clock[0] += MAX_AGE + .001
    link.update(center)
    assert link.read() is None and link.status()[2] == 1
    link.resume(center)
    link.pause("Disconnected")
    link.update(center)
    assert link.read() is None and link.status()[0] == "Disconnected"
    link.resume(center)
    clock[0] += 1
    assert link.read() is None
    link.close()
    with pytest.raises(ValueError):
        link.resume(center)


def test_bounded_surface_mixing_and_absolute_throttle():
    assert Sticks(1, 1, -1, .6).commands(.45, 1.) == (1., 1., -1., .6)
    assert Sticks(0, 0, 0, 0).commands(.45, .25) == (0, .45, 0, 0)
    with pytest.raises(ValueError):
        Sticks(float("nan"), 0, 0, 0)


@pytest.fixture(scope="module")
def airborne(tmp_path_factory):
    pytest.importorskip("jsbsim")
    return fc.build(fc.Draft(fc.FIXED, mesh=mesh()), tmp_path_factory.mktemp("ff")/"case",
                    fc.TRIM, 1, allow_estimates=True).verify()


@pytest.mark.parametrize("key,field", [("roll","roll"), ("pitch","pitch"), ("yaw","yaw"),
                                        ("throttle","throttle")])
def test_jsbsim_responds_to_each_input(airborne, tmp_path, key, field):
    point = airborne["trim"]
    neutral = Sticks(0, 0, 0, point["throttle_norm"])
    link = PilotLink(USB, "Gentle", neutral.throttle, clock=lambda:0.)
    link.resume(neutral)
    poses = []
    def receive(pose):
        poses.append(pose)
        values = dict(vars(neutral))
        if len(poses) == 1:
            values[key] = .8 if key == "throttle" else .25
            link.update(Sticks(**values))
        if len(poses) == 11:
            link.update(neutral)

    folder = screen.fly(airborne["scenario"], point, tmp_path/"run", threading.Event(),
                        receive, pilot=link, realtime=False)
    assert len(poses) == 50 and link.read() is None
    assert getattr(poses[10], field) > getattr(poses[0], field) + .0001
    meta = json.loads((folder/"run.json").read_text())
    assert (meta["mode"], meta["state"], meta["autopilot"]) == ("freeflight", "completed", "offline")
    records = [json.loads(s) for s in (folder/"controls.jsonl").read_text().splitlines()]
    assert [r["t"] for r in records] == [p.t for p in poses]
    assert records[0]["elevator_cmd"] == point["elevator_norm"]


def test_stopping_a_paused_flight(airborne, tmp_path):
    point = airborne["trim"]
    link = PilotLink(KEYBOARD, "Normal", point["throttle_norm"], clock=lambda:0.)
    link.resume(Sticks(0, 0, 0, point["throttle_norm"]))
    stop = threading.Event()
    def pause(_):
        link.pause("Lost focus")
        threading.Timer(.08, stop.set).start()
    path = screen.fly(airborne["scenario"], point, tmp_path/"run", stop,
                      pause, realtime=False, pilot=link)
    assert json.loads((path/"run.json").read_text())["state"] == "stopped"
    assert json.loads((path/"report.json").read_text())["samples"] == 1


def test_finish_once_before_validation_even_when_report_fails(airborne, tmp_path, monkeypatch):
    events = []
    def fail(run):
        events.append("report")
        raise ValueError("bad recording")
    monkeypatch.setattr(screen, "report", fail)
    with pytest.raises(ValueError, match="bad recording"):
        screen.fly(airborne["scenario"], airborne["trim"], tmp_path/"run", threading.Event(),
                   lambda p:events.append("pose"), finish=lambda:events.append("finish"), realtime=False)
    assert events == ["pose"]*50 + ["finish", "report"]
