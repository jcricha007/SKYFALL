"""Flight-plan wire values, input ownership and bounded pilot behavior."""
from copy import deepcopy
from collections import deque
import json
import math
import threading
from types import SimpleNamespace

import pytest

from redpoint import cli, desktop, mission, session
from redpoint.flight_modes import MODES, PilotCommands, flight_plan, apply_aircraft_preset
from redpoint.model import resolve, prepare
from redpoint.pilot import PilotDirector, RedirectFlight
from redpoint.scenario import default_scenario, validate_scenario
from redpoint.scenario_ui import form_values, apply_values
from test_redpoint import FakeMav, Message


@pytest.mark.parametrize("mode", ["show", "manual-assist", "manual-raw", "acro", "demo"])
@pytest.mark.parametrize("wire", ["MISSION_REQUEST", "MISSION_REQUEST_INT"])
def test_each_plan_transfers_commands_coordinates_and_parameters(mode, wire):
    model, _ = resolve(default_scenario())
    items, bounds = flight_plan(model, mode)
    mav = FakeMav([*[Message(wire, seq=i) for i in range(len(items))],
                   Message("MISSION_ACK", type=0), Message("MISSION_COUNT", count=len(items))])
    mission.transfer(mav, items, timeout=1)
    calls = [args for name, args in mav.calls if name in {"mission_item_send", "mission_item_int_send"}]
    assert [a[4] for a in calls] == [item[0] for item in items]
    assert items[1][0] == 22 and items[-1][0] == 21
    assert items[bounds["landing"]][0] == 16
    for item, sent in zip(items, calls):
        assert sent[7:10] == (item[1], item[5], item[6])
        assert sent[-1] == item[4]
        assert sent[-3:-1] == ((item[2], item[3]) if wire.endswith("_INT") else (item[2] / 1e7, item[3] / 1e7))
    if mode in {"show", "demo"}:
        speed = [item for item in items if item[0] == 178]
        assert speed and all(item[6] == -1 for item in speed)
    if mode != "show": assert items[bounds["hold"]][0] == 17


def test_original_box_and_generated_defaults_remain_separate(tmp_path):
    original = default_scenario()
    model, xml = resolve(original)
    assert flight_plan(model, "mission")[0] == mission.mission_items(model)
    scenario = {**original, "flight_mode": "acro"}
    run = prepare(scenario, tmp_path / "acro")
    recorded = json.loads((run / "scenario.json").read_text())
    assert recorded == scenario and "flight_mode" not in original
    values = json.loads((run / "sim/model_resolved.json").read_text())
    assert values["autopilot"]["params"]["SYSID_MYGCS"] == 255
    assert values["autopilot"]["params"]["RC_OVERRIDE_TIME"] == 1
    assert resolve(original) == (model, xml)


@pytest.mark.parametrize("value", [None, [], {}, "missing"])
def test_unknown_mode_refused_before_run_creation(tmp_path, value):
    with pytest.raises(ValueError, match="flight_mode"):
        prepare({**default_scenario(), "flight_mode": value}, tmp_path / "bad")
    assert not (tmp_path / "bad").exists()


@pytest.mark.parametrize("sequence", [[], ["unknown"], [True], "roll_right", ["loop"] * 33])
def test_invalid_maneuver_list_is_rejected(sequence):
    with pytest.raises(ValueError, match="maneuvers"):
        validate_scenario({**default_scenario(), "maneuvers": sequence})


def test_forms_and_aircraft_preset_preserve_native_paths_and_other_overrides():
    scenario = default_scenario()
    scenario.update(sitl_executable="C:/SITL/ArduPlane.exe", viewer_command=["C:/UE/UnrealEditor.exe", "viewer.uproject"])
    scenario["overrides"] = {"mass": {"mass_kg": 1.2}, "propulsion": {"battery": {"capacity_mah": 2500}}}
    before = deepcopy(scenario)
    values, points = form_values(scenario)
    values.update(wind_N="3", wind_E="-2", wind_D="0", mode=MODES["show"], duration="900")
    points[0] = [5, 300, 45]
    changed = apply_values(scenario, values, points)
    model, _ = resolve(changed)
    assert model["environment"]["wind_mps"] == [3, -2, 0]
    assert model["test_mission"]["waypoints"][0] == [5, 300, 45]
    assert model["propulsion"]["battery"]["capacity_mah"] == 2500
    assert changed["viewer_command"] == scenario["viewer_command"]
    assert scenario == before
    preset = apply_aircraft_preset(changed, "EDF 1.1 kg")
    assert resolve(preset)[0]["mass"]["mass_kg"] == 1.1
    assert preset["sitl_executable"] == before["sitl_executable"]


def test_pilot_controls_expire_and_queue_is_bounded():
    now = [10.]
    bus = PilotCommands(clock=lambda: now[0])
    bus.controls(.2, -.3, .1, .6)
    assert bus.snapshot() == ((.2, -.3, .1, .6), True)
    now[0] += .8
    assert bus.snapshot()[1] is False
    bus.controls(active=True); bus.release()
    assert not bus.snapshot()[1]
    for _ in range(32): bus.send("maneuver", "loop")
    with pytest.raises(ValueError, match="queue"): bus.send("maneuver", "loop")
    assert len(bus.drain()) == 32 and bus.drain() == []
    for _ in range(32): bus.send("maneuver", "loop")
    bus.send("land")
    assert bus.drain() == [("land", None)]
    with pytest.raises(ValueError): bus.controls(throttle=float("nan"))
    with pytest.raises(ValueError): bus.controls(aileron=2)
    with pytest.raises(ValueError): bus.send("arm")


class Clock:
    def __init__(self): self.now, self.stopped = 0., False
    def __call__(self): return self.now
    def is_set(self): return self.stopped
    def wait(self, seconds): self.now += seconds; return self.stopped


def director_fixture(mode="acro"):
    clock = Clock()
    director = PilotDirector({"flight_mode": mode}, clock=clock)
    calls, events = [], []
    mav = SimpleNamespace(target_system=1, target_component=1, recv_match=lambda **_: None,
        mode_mapping=lambda: {"AUTO": 10, "FBWA": 5, "ACRO": 4, "MANUAL": 0},
        set_mode_apm=lambda mode: calls.append(("mode", mode)))
    mav.mav = SimpleNamespace(rc_channels_override_send=lambda *a: calls.append(("rc", a)),
                             heartbeat_send=lambda *a: None,
                             mission_set_current_send=lambda *a: calls.append(("current", a)))
    director.attach(mav, resolve(default_scenario())[0], clock, lambda _: None, lambda k, d: events.append((k, d)))
    director.observe("HEARTBEAT", {"base_mode": 128, "custom_mode": 10})
    return director, clock, calls, events


def test_mode_change_requires_observed_confirmation_and_stop_interrupts():
    director, clock, calls, _ = director_fixture()
    with pytest.raises(TimeoutError, match="confirm FBWA"): director.set_mode("FBWA")
    assert calls == [("mode", "FBWA")]
    assert 8 <= clock.now < 8.2
    clock.stopped = True
    with pytest.raises(InterruptedError): director.pump()


def test_mission_jump_accepts_executed_speed_command_but_not_cached_state(monkeypatch):
    director, clock, _, _ = director_fixture("demo")
    items, bounds = flight_plan(director.model, "demo")
    seq = bounds["finale"]
    assert items[seq][0] == 178 and items[seq + 1][0] == 16
    director.observe("MISSION_CURRENT", {"seq": seq + 1})
    with pytest.raises(TimeoutError, match="mission item"):
        director.set_current(seq)
    monkeypatch.setattr(director, "pump", lambda **_: (clock.wait(.05), director.observe("MISSION_CURRENT", {"seq": seq + 1})))
    director.set_current(seq)


def test_land_requested_during_mode_confirmation_interrupts_finale(monkeypatch):
    director, _, _, _ = director_fixture("demo")
    director.phase = "finale"
    director.commands.send("land")
    director.pump(redirects=False)
    with pytest.raises(RedirectFlight) as redirect: director.pump()
    assert redirect.value.destination == "land"
    director.boundaries = flight_plan(director.model, "demo")[1]
    monkeypatch.setattr(director, "set_mode", lambda *_, **__: None)
    monkeypatch.setattr(director, "set_current", lambda *_, **__: None)
    phases = []
    def monitor():
        phases.append(director.phase)
        if director.phase == "finale": raise RedirectFlight("land")
        return "disarmed"
    monkeypatch.setattr(director, "monitor", monitor)
    assert director.finish("finale") == "disarmed"
    assert phases == ["finale", "landing"]


@pytest.mark.parametrize("mode", ["manual-assist", "manual-raw", "acro", "demo"])
def test_virtual_pilot_refuses_accelerated_clock(mode):
    with pytest.raises(ValueError, match="real time"):
        resolve({**default_scenario(), "flight_mode": mode, "speedup": 2})


def test_manual_control_loss_releases_overrides_before_auto_hold(monkeypatch):
    director, clock, calls, _ = director_fixture("manual-assist")
    director.commands = PilotCommands(clock=clock)
    director.commands.controls(.2, .3, 0., .7)
    director.boundaries = {"hold": 2, "landing": 3}
    monkeypatch.setattr(director, "set_mode", lambda mode, **_: calls.append(("mode", mode)))
    monkeypatch.setattr(director, "set_current", lambda seq, **_: calls.append(("current", seq)))
    real_pump = director.pump
    def pump():
        real_pump()
        if clock.now > 1.1: director.state["HEARTBEAT"]["base_mode"] = 0
    monkeypatch.setattr(director, "pump", pump)
    assert director.manual() == "disarmed"
    auto = calls.index(("mode", "AUTO"))
    assert calls[auto - 1] == ("rc", (1, 1, 0, 0, 0, 0, 0, 0, 0, 0))
    assert calls[auto + 1] == ("current", 2)
    assert calls[0] == ("mode", "FBWA")


def test_maneuver_rotation_uses_sim_clock_and_checks_altitude(monkeypatch):
    director, clock, _, _ = director_fixture()
    def observe(altitude=100):
        director.observe("ATTITUDE", {"time_boot_ms": clock.now * 1000, "rollspeed": math.pi})
        director.observe("GLOBAL_POSITION_INT", {"relative_alt": altitude * 1000})
    observe()
    monkeypatch.setattr(director, "pump", lambda: (clock.wait(.05), observe()))
    result = director.integrate("rollspeed", 180, 2)
    assert 180 <= result <= 190
    monkeypatch.setattr(director, "pump", lambda: (clock.wait(.05), observe(20)))
    with pytest.raises(RuntimeError, match="altitude guard"): director.integrate("rollspeed", 360, 2)
    clock.now += 3
    with pytest.raises(TimeoutError, match="stale"): director.value("ATTITUDE", "rollspeed")


def test_land_command_interrupts_maneuver_and_release_is_explicit():
    director, _, calls, events = director_fixture()
    director.phase = "maneuver"
    director.commands.send("land")
    with pytest.raises(RedirectFlight) as redirect: director.pump()
    assert redirect.value.destination == "land"
    assert events[-1][0] == "pilot.command"
    director.stick = (.3, .4, 0., .9)
    director.release()
    assert director.stick is None and calls[-1] == ("rc", (1, 1, 0, 0, 0, 0, 0, 0, 0, 0))


def test_entry_points_route_to_the_same_app(monkeypatch):
    opened = []
    monkeypatch.setattr(desktop, "main", lambda *a, **kw: opened.append((a, kw)))
    assert cli.main([]) == 0
    assert cli.main(["desktop"]) == 0
    assert cli.main(["engineering"]) == 0
    assert len(opened) == 3 and opened[-1][1] == {"workspace": None, "page": "engineering"}


def test_ground_probe_runs_before_upload_or_arming(monkeypatch):
    from pymavlink import mavutil
    events = []
    class Link:
        target_system = target_component = 1
        def __init__(self):
            self.mav = self
            self.messages = iter([("HEARTBEAT", {"base_mode": 0, "type": 1}), ("EKF_STATUS_REPORT", {"flags": 55})])
        def heartbeat_send(self, *_): pass
        def request_data_stream_send(self, *_): pass
        def close(self): events.append("closed")
        def recv_match(self, **_):
            kind, fields = next(self.messages)
            return SimpleNamespace(**fields, autopilot=3, get_type=lambda: kind,
                get_srcSystem=lambda: 1, get_srcComponent=lambda: 1, get_fieldnames=lambda: [*fields, "autopilot"])
    monkeypatch.setattr(mavutil, "mavlink_connection", lambda *_, **__: Link())
    monkeypatch.setattr(mission, "transfer", lambda *_, **__: pytest.fail("Ground checks must not upload or arm"))
    director = PilotDirector({"flight_mode": "connectivity"})
    monkeypatch.setattr(director, "probe", lambda *args: events.append("probe") or "connectivity-passed")
    assert mission.fly(resolve(default_scenario())[0], threading.Event(), director=director) == "connectivity-passed"
    assert events == ["probe", "closed"]


@pytest.mark.parametrize("mode,result,expected", [
    ("connectivity", "connectivity-passed", "checks-completed"),
    ("show", "disarmed", "mission-ended"),
    ("demo", "disarmed-with-incomplete-show", "failed"),
    ("manual-assist", "cancelled", "stopped"),
])
def test_supervisor_records_director_result_and_reaps_owned_stack(tmp_path, monkeypatch, mode, result, expected):
    """Actual supervisor, JSONL recorder/inspectors; stand-ins only for native processes and controller."""
    import sys
    from redpoint.flight_events import inspect_flight_events
    from redpoint.inspection import inspect_run
    from redpoint.protocol import Pose
    processes, captions = [], []
    class Process:
        def __init__(self, argv, stdout, **_):
            self.pid, self.returncode = 100 + len(processes), None
            processes.append(self)
            if "redpoint.worker" in argv: stdout.write("BRIDGE_READY\n"); stdout.flush()
        def poll(self): return self.returncode
        def terminate(self): self.returncode = 0
        def wait(self, **_): self.returncode = 0; return 0
    class Recording:
        error = None
        def __init__(self, run, callback, *, viewer_port):
            assert viewer_port is None
            self.run, self.callback = run, callback
        def start(self):
            poses = [Pose(t, 0, 0, -.3, 0, 0, 0, 0, 0, 0, 0, 0, 0) for t in (0., 1.)]
            (self.run / "poses.jsonl").write_text("".join(json.dumps(p.dict()) + "\n" for p in poses))
            for p in poses: self.callback(p)
        def close(self): pass  # Supervisor writes the final report from poses.jsonl.
    def fly(model, stop, emit, *, director, on_event, **_):
        director.summary["checks"] = [{"name": "Fixture observation", "passed": True}]
        on_event("pilot.phase", {"mode": mode, "phase": "checking", "text": "Controller started"})
        on_event("connectivity.check", director.summary["checks"][0])
        on_event("pilot.maneuver", {"status": "incomplete" if expected == "failed" else "executed"})
        if expected == "stopped": stop.set()
        return result
    monkeypatch.setattr(session.subprocess, "Popen", Process)
    monkeypatch.setattr(session, "Recorder", Recording)
    monkeypatch.setattr(mission, "fly", fly)
    monkeypatch.setattr(session.socket, "create_connection", lambda *_, **__: SimpleNamespace(
        settimeout=lambda _: None, recv=lambda _: b"", shutdown=lambda _: None, close=lambda: None))
    scenario = {**default_scenario(), "flight_mode": mode, "sitl_executable": sys.executable}
    run = tmp_path / mode
    kwargs = dict(fly_mission=True, emit=lambda _: None, on_director_event=lambda k, d: captions.append((k, d)))
    if expected == "failed":
        with pytest.raises(RuntimeError, match="sequence was incomplete"): session.run_session(scenario, run, **kwargs)
    else: session.run_session(scenario, run, **kwargs)
    meta = json.loads((run / "run.json").read_text())
    assert meta["state"] == expected and meta["mode"] == "sitl-" + mode
    assert meta["mission"]["status"] == result
    assert meta["mission"]["pilot"]["mode"] == mode
    assert all(p.returncode == 0 for p in processes)
    assert inspect_flight_events(run)["consistent"]
    assert inspect_run(run)["consistent"]
    assert captions[0][0] == "pilot.phase" and len(captions) == 2
