from copy import deepcopy
import json
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from skyfall import heli_dynamics as h, rotary as r, flight_case as fc
from skyfall.heli_sitl import HelicopterObserver
from test_flight_workspace import rotor_model, mesh


def plant(m):
    def motor(rpm, spin):
        return dict(rpm=rpm, spin=spin, pitch_deg=4.5, inertia_kgm2=.02, efficiency=.82,
                    max_torque_Nm=5, max_A=100, governor_tau_s=.12, radius_m=.4)
    return dict(schema=h.SCHEMA, source="Synthetic actuator fixture", model_sha256=h.model_id(m),
                channels=[1,2,3,4,5,6], swash_azimuth_deg=0, cyclic_limit_deg=10,
                servo_tau_s=.05, flap_tau_s=.08, inflow_tau_s=.04, main=motor(500,-1),
                tail=motor(500,1), drag_area_m2=.05, wake_loss=.1, ground_gain=.2,
                pack=dict(open_V=16, resistance_ohm=.02, capacity_Ah=2, max_A=100, cutoff_V=12))


def model():
    m = rotor_model()
    m["plant"] = plant(m)
    return m


def test_ccpm_decoding_and_pwm():
    assert h.swash([.6,.6,.6],30) == pytest.approx([.6,0,0])
    assert h.swash([1,-.5,-.5],0) == pytest.approx([0,1,0])
    assert h.pwm_inputs([1000,2000,1500], [-2,1,3]).tolist() == [-1,-1,0]
    with pytest.raises(ValueError):
        h.pwm_inputs([0], [1])


def test_installation_and_feedback_require_real_inputs(tmp_path):
    m = rotor_model()
    d = fc.Draft(fc.ROTARY, "Test", mesh(), rotor=m)
    p = tmp_path/"plant.json"
    p.write_text(json.dumps(plant(m)))
    installed = d.with_input(p)
    case = fc.build(installed, tmp_path/"case", h.GOVERNED, .2)
    assert case.verify()["rotary"]["plant"] == installed.rotor["plant"]
    with pytest.raises(ValueError, match="requires a live"):
        fc.build(installed,tmp_path/"bad",h.FEEDBACK,.2)
    with pytest.raises(ValueError, match="another model"):
        m["mass_kg"] += .1
        d.with_input(p)
    with pytest.raises(ValueError, match="feedback link"):
        r.simulate(model(),h.FEEDBACK,.2,tmp_path/"missing",threading.Event(),print)


def test_driven_flight_has_no_ideal_support_or_hidden_trim():
    f = r.RotorFlight(model(), h.GOVERNED)
    f.plant.command = np.array([.6,-.3,-.3,.2,.5,-.1])
    for _ in range(12):
        f.step(.005)
    assert np.linalg.norm(f.support) == 0 and f.force[0] > 0 and f.force[1] > 0
    assert f.rpm[0] > 500 > f.rpm[1]
    assert f.plant.channels["bus_V"] < 16 and f.plant.channels["used_Wh"] > 0
    assert f.rates[1] != 0


def test_axial_maps_are_bounded_and_interpolate():
    m = model()
    cells = deepcopy(m["rotors"]["main"]["cells"])
    base = r.RotorMap.parse(cells)
    for c in cells:
        c["thrust_N"] *= .5
    maps = h.axial_tables([dict(mps=2,cells=cells)],base)
    assert h.sample(maps,500,4,1)[0] == pytest.approx(.75*base.sample(500,4)[0])
    with pytest.raises(ValueError, match="axial"):
        h.sample(maps,500,4,-1)


def test_live_feedback_guard_and_actual_pwm_changes_physics(tmp_path):
    observer = SimpleNamespace(feedback=True, last_heartbeat=time.monotonic(), rate=400,
                              frame=7, outputs=[1800,1350,1350,1500,1500,1500],
                              proc=SimpleNamespace(poll=lambda:None))
    from io import StringIO
    observer.receipts = StringIO()
    observer.prime = observer.update = lambda _:None
    observer.commands = lambda flight: HelicopterObserver.commands(observer,flight)
    path = tmp_path/"flight"
    path.mkdir()  # Opening a real SITL link already creates this directory.
    r.simulate(model(),h.FEEDBACK,.12,path,threading.Event(),lambda p:None,realtime=False,link=observer)
    loads = json.loads((path/"rotor-loads.jsonl").read_text().splitlines()[-1])
    assert loads["ideal_lateral_N"] == 0 and loads["ideal_support_Nm"] == [0,0,0]
    assert loads["cyclic_rad"][0] > 0 and loads["used_Ah"] > 0
    observer.last_heartbeat -= 5
    with pytest.raises(RuntimeError, match="stale"):
        observer.commands(None)


def test_pack_limits_stop_simulation():
    m = model()
    m["plant"]["pack"]["max_A"] = 1
    f = r.RotorFlight(m,h.GOVERNED)
    f.step(.005)
    assert "battery" in f.halted


@pytest.mark.parametrize("field,value", [("channels",[1,2,3,4,5,-5]),("wake_loss",1.2),("flap_tau_s",0)])
def test_invalid_calibration(field,value):
    m = model()
    m["plant"][field] = value
    with pytest.raises(ValueError):
        r.RotorFlight(m,h.GOVERNED)


@pytest.mark.parametrize("rate", [200, 333, 400, 1000])
def test_loopback_servo_clock_and_duplicate_frames(tmp_path,rate):
    """Exercise the real UDP parser and response path with a synthetic local peer."""
    import socket
    import struct
    from io import StringIO

    observed = []
    stop = threading.Event()
    panel = SimpleNamespace(observe=lambda k,v:observed.append(k))
    peer = HelicopterObserver(tmp_path,stop,panel,None,lambda line:None,tmp_path,feedback=True)
    peer.receipts = StringIO()
    peer.proc = SimpleNamespace(poll=lambda:None)
    peer._poll = lambda:peer._observe("HEARTBEAT",dict(type=4,autopilot=3))
    states = []
    duration = .1
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as client, socket.socket(
            socket.AF_INET,socket.SOCK_DGRAM) as server:
        for sock in (server,client):
            sock.bind(("127.0.0.1",0))
            sock.settimeout(.5)
        peer.sock = server
        addr = server.getsockname()
        def send(i):
            pwm = [1700,1400,1400]+[1500]*13
            client.sendto(struct.pack("<HHI16H",18458,rate,i,*pwm),addr)
        # Queue one packet per exchange on the same thread. Frame zero is
        # retransmitted once. Its reply must be byte-identical.
        send(0)
        original = peer.update
        def update(flight):
            last = client.recv(4096)
            states.append(json.loads(last))
            if peer.frame == 0:
                send(0)
            send(peer.frame+1)
            original(flight)
            if peer.frame == 1:
                assert client.recv(4096)==last
        peer.update = update
        poses = []
        r.simulate(model(),h.FEEDBACK,duration,tmp_path,stop,poses.append,realtime=False,link=peer)
        states.append(json.loads(client.recv(4096)))
    assert observed and len(states)==round(duration*rate)+1
    assert len(peer.receipts.getvalue().splitlines())>=len(states)-1
    assert all(b["timestamp"]-a["timestamp"]==pytest.approx(1/rate)
               and b["position"]!=a["position"] for a,b in zip(states,states[1:]))
    assert poses[-1].t==pytest.approx(round(duration*rate)/rate)
    assert json.loads((tmp_path/"run.json").read_bytes())["integration_hz"]==rate
