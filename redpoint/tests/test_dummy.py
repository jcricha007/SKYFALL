import json
import math
import socket
import threading
from types import SimpleNamespace
import pytest
from redpoint.dummy import HOME, acceptance, position_pose, route, run
from redpoint.fetch_sitl import fetch


def successful():
    return dict(armed_auto=True,max_altitude_m=60,last_mission_seq=len(route())-1,
                touchdown_sink_mps=.5,visited_items=list(range(1,len(route()))),
                disarmed_after_flight=True,final_altitude_m=.1,final_groundspeed_mps=.2,final_distance_m=10)


def test_full_flight_requires_all_acceptance_evidence():
    assert acceptance(successful())['passed']
    for key,value in dict(armed_auto=False,max_altitude_m=1,last_mission_seq=2,
                          touchdown_sink_mps=None,visited_items=[7],disarmed_after_flight=False,
                          final_altitude_m=10,final_groundspeed_mps=10,final_distance_m=150).items():
        assert not acceptance({**successful(),key:value})['passed'],key
    for value in (float('nan'),float('inf'),-1,2.1):
        assert not acceptance({**successful(),'touchdown_sink_mps':value})['passed']


def test_mission_takeoff_waypoints_and_northbound_landing():
    items=route()
    assert items[1][0]==22 and items[-1][0]==21
    assert all(x[0]==16 for x in items[2:-1])
    assert items[-2][2]<items[-1][2] and items[-2][3]==items[-1][3]
    assert items[-2][4]>items[-1][4]


def test_mavlink_to_existing_pose_protocol():
    attitude=SimpleNamespace(roll=.1,pitch=.2,yaw=.3)
    position=SimpleNamespace(lat=round(HOME[0]*1e7),lon=round(HOME[1]*1e7),relative_alt=60000,time_boot_ms=12000)
    p=position_pose(attitude,position,22,.5)
    assert abs(p.north)<.02 and abs(p.east)<.02
    assert p.down==-60 and p.t==12 and p.phase==2 and len(p.encode())==52
    attitude.pitch=float('nan')
    with pytest.raises(ValueError):position_pose(attitude,position,22,.5)


def test_input_failure_before_output_creation(tmp_path):
    out=tmp_path/'run'
    with pytest.raises(FileNotFoundError):run(tmp_path/'missing',tmp_path/'defaults',out)
    assert not out.exists()


def test_fetch_does_not_overwrite_wrong_cached_binary(tmp_path,monkeypatch):
    monkeypatch.setattr('redpoint.fetch_sitl.platform.system',lambda:'Linux')
    monkeypatch.setattr('redpoint.fetch_sitl.platform.machine',lambda:'x86_64')
    binary=tmp_path/'arduplane';binary.write_bytes(b'wrong')
    with pytest.raises(ValueError,match='Hash mismatch'):fetch(tmp_path)
    assert binary.read_bytes()==b'wrong'


def test_owned_process_failure_records_evidence(tmp_path):
    import os
    if os.name=='nt':pytest.skip('POSIX executable fixture')
    binary=tmp_path/'exit';binary.write_text('#!/bin/sh\nexit 7\n');binary.chmod(0o755)
    defaults=tmp_path/'defaults';defaults.write_text('')
    out=tmp_path/'run'
    with pytest.raises(RuntimeError,match='startup failed'):run(binary,defaults,out)
    meta=json.loads((out/'run.json').read_text())
    assert meta['state']=='failed' and not meta['mission']['passed']
    assert meta['report']['samples']==0


def test_recorded_packet_reaches_udp_listener(tmp_path):
    from redpoint.network import DatagramSender
    from redpoint.telemetry import replay
    attitude=SimpleNamespace(roll=0,pitch=.1,yaw=0)
    position=SimpleNamespace(lat=round(HOME[0]*1e7),lon=round(HOME[1]*1e7),relative_alt=20000,time_boot_ms=1000)
    pose=position_pose(attitude,position,22,.6)
    path=tmp_path/'poses.jsonl';path.write_text(json.dumps(pose.dict())+'\n')
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as listener:
        listener.bind(('127.0.0.1',0));listener.settimeout(1)
        replay(path,viewer_port=listener.getsockname()[1])
        assert listener.recv(100)==pose.encode()
