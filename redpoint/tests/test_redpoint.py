import hashlib
import json
import socket
import struct
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest
from redpoint.model import prepare, resolve
from redpoint.protocol import Pose, POSE, servo_packet
from redpoint.scenario import VENDOR, default_scenario, validate_scenario
from redpoint.session import run_session, ports_available, stop_process
from redpoint.telemetry import Recorder, read_poses, replay
from redpoint.mission import mission_items, transfer
from redpoint.snapshot import verify_snapshot


def test_snapshot_matches_original_git_blobs():
    verify_snapshot()


def test_prepare_is_isolated_and_exclusive(tmp_path):
    s=default_scenario()
    s['overrides']={'mass':{'mass_kg':1.1},'environment':{'wind_mps':[2,0,0]}}
    run=prepare(s,tmp_path/'case')
    p=json.loads((run/'sim/model_resolved.json').read_text())
    assert p['mass']['mass_kg']==1.1
    assert p['environment']['wind_mps']==[2,0,0]
    assert (run/'jsbsim_root/aircraft/edf_demo/edf_demo.xml').is_file()
    assert json.loads((run/'run.json').read_text())['model_status']=='estimated-unvalidated'
    with pytest.raises(FileExistsError): prepare(s,run)
    assert sorted(x.name for x in tmp_path.iterdir())==['case']


@pytest.mark.parametrize('overrides',[
    {'mass':{'mass_kg':0}}, {'mass':{'mass_kg':float('nan')}},
    {'environment':{'wind_mps':[1,2]}}, {'environment':{'turbulence':1}},
    {'controls':{'aileron':{'max_deg':0}}}, {'misspelled':{}},
    {'tables':{'CL':[0,1]}}, {'name':'../escape'},
])
def test_invalid_physical_inputs_are_rejected(overrides):
    s=default_scenario();s['overrides']=overrides
    with pytest.raises(ValueError): resolve(s)


@pytest.mark.parametrize('field,value',[('schema_version',2),('speedup',0),('duration_s',float('inf')),('viewer_command','shell command')])
def test_invalid_scenarios(field,value):
    s=default_scenario();s[field]=value
    with pytest.raises(ValueError): validate_scenario(s)


def test_pose_wire_matches_unreal_ned_and_roundtrip():
    packet=struct.pack('<12fi',1,10,20,-30,.1,.2,.3,14,-1,0,1,.5,2)
    pose=Pose.decode(packet)
    assert len(packet)==52
    assert pose.down==-30 and pose.phase==2
    assert pose.encode()==packet


@pytest.mark.parametrize('packet',[b'bad',POSE.pack(*([0]*12),7),POSE.pack(float('nan'),*([0]*11),0)])
def test_corrupt_pose_rejected(packet):
    with pytest.raises(ValueError): Pose.decode(packet)


def test_servo_validation_and_32_channels():
    for magic,count in [(18458,16),(29569,32)]:
        packet=struct.pack(f'<HHI{count}H',magic,400,123,*([1500]*count))
        assert servo_packet(packet)==(400,123,[1500]*count)
        with pytest.raises(ValueError): servo_packet(packet[:-1])
    with pytest.raises(ValueError): servo_packet(struct.pack('<HHI16H',18458,0,1,*([1500]*16)))


def test_native_jsbsim_engine_smoke_and_evidence(tmp_path):
    run=run_session(default_scenario(),tmp_path/'native',smoke=True,emit=lambda _:None)
    metadata=json.loads((run/'run.json').read_text())
    assert metadata['state']=='engine-smoke-completed'
    assert metadata['report']['phases']==[0,1,2]
    assert metadata['report']['samples']>200
    assert metadata['report']['max_airspeed_mps']>20
    assert 'ramp exit' in (run/'bridge.log').read_text()
    poses=list(read_poses(run/'poses.jsonl'))
    assert len(poses)>200 and poses[-1].t>=5
    assert (run/'truth.csv').read_text().count('\n')>90
    assert all(v['pid']>0 for v in metadata['processes'].values())
    ports_available()  # all owned sockets were released


def test_missing_sitl_fails_before_workspace_creation(tmp_path):
    with pytest.raises(FileNotFoundError): run_session(default_scenario(),tmp_path/'bad')
    assert not (tmp_path/'bad').exists()


def test_busy_port_fails_before_any_process(tmp_path):
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
        sock.bind(('127.0.0.1',19003))
        with pytest.raises(OSError): run_session(default_scenario(),tmp_path/'bad',smoke=True)
    assert not (tmp_path/'bad').exists()


def test_process_cleanup_reaps_child():
    proc=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])
    stop_process(proc)
    assert proc.poll() is not None


def test_replay_and_bad_clock(tmp_path):
    pose=Pose(0,0,0,-3,0,0,0,10,0,0,0,.5,2)
    path=tmp_path/'poses.jsonl'
    path.write_text(json.dumps(pose.dict())+'\n')
    seen=[]
    replay(path,callback=seen.append,viewer_port=0)
    assert seen==[pose]
    with pytest.raises(ValueError): replay(path,speed=0)
    path.write_text(json.dumps({**pose.dict(),'t':2})+'\n'+json.dumps(pose.dict())+'\n')
    with pytest.raises(ValueError): list(read_poses(path))


class Message:
    def __init__(self,kind,**attrs): self.kind=kind;self.__dict__.update(attrs)
    def get_type(self): return self.kind
    def get_srcSystem(self): return 1
    def get_srcComponent(self): return 1


class FakeMav:
    target_system=1;target_component=1
    def __init__(self,messages):
        self.messages=iter(messages);self.calls=[];self.mav=self
    def __getattr__(self,name):
        if name.endswith('_send'): return lambda *args:self.calls.append((name,args))
        raise AttributeError(name)
    def recv_match(self,**kwargs): return next(self.messages,None)


def test_mission_transfer_requests_ack_and_count():
    p,_=resolve(default_scenario());items=mission_items(p)
    messages=[Message('MISSION_REQUEST_INT',seq=i) for i in range(len(items))]
    messages += [Message('MISSION_ACK',type=0),Message('MISSION_COUNT',count=len(items))]
    mav=FakeMav(messages);transfer(mav,items,timeout=1)
    assert len([name for name,_ in mav.calls if name=='mission_item_int_send'])==len(items)
    assert items[0][0]==16 and items[1][0]==22 and items[-1][0]==21
    assert items[-2][0]==16 and all(item[0] != 189 for item in items)


@pytest.mark.parametrize('messages',[
    [Message('MISSION_ACK',type=1)],
    [Message('MISSION_ACK',type=0)],
    [Message('MISSION_REQUEST_INT',seq=999)],
])
def test_mission_rejection_and_bad_sequence(messages):
    mav=FakeMav(messages)
    with pytest.raises(RuntimeError): transfer(mav,[(16,0,0,0,0)],timeout=.1)


def test_mission_float_request_supported():
    mav=FakeMav([Message('MISSION_REQUEST',seq=0),Message('MISSION_ACK',type=0),Message('MISSION_COUNT',count=1)])
    transfer(mav,[(16,0,370000000,-1210000000,35)],timeout=1)
    name,args=next(call for call in mav.calls if call[0]=='mission_item_send')
    assert args[-3:]==(37,-121,35)


def test_mission_upload_cancellable():
    import threading
    stop=threading.Event();stop.set()
    with pytest.raises(InterruptedError): transfer(FakeMav([]),[(16,0,0,0,0)],stop_event=stop)


def test_nonfinite_replay_speed_rejected(tmp_path):
    with pytest.raises(ValueError): replay(tmp_path/'unused',speed=float('nan'))


def test_early_sitl_exit_records_failure_and_releases_ports(tmp_path):
    if sys.platform=='win32': pytest.skip('POSIX test executable')
    executable=tmp_path/'exit-sitl'
    executable.write_text('#!/bin/sh\nexit 7\n');executable.chmod(0o755)
    scenario=default_scenario();scenario['sitl_executable']=str(executable)
    with pytest.raises(RuntimeError,match='ArduPlane exited'):
        run_session(scenario,tmp_path/'failed',emit=lambda _:None)
    meta=json.loads((tmp_path/'failed/run.json').read_text())
    assert meta['state']=='failed' and 'ArduPlane exited' in meta['error']
    ports_available()


def test_worker_real_udp_lockstep_and_duplicate_frames(tmp_path):
    import os,time
    run=prepare(default_scenario(),tmp_path/'udp')
    env=os.environ.copy();env['PYTHONPATH']=str(Path(__file__).resolve().parents[1]/'src')
    with (run/'test-worker.log').open('w') as log:
        proc=subprocess.Popen([sys.executable,'-m','redpoint.worker',str(run)],env=env,stdout=log,stderr=subprocess.STDOUT)
        try:
            deadline=time.monotonic()+10
            while 'BRIDGE_READY' not in (run/'test-worker.log').read_text():
                assert proc.poll() is None
                assert time.monotonic()<deadline
                time.sleep(.05)
            with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
                sock.settimeout(1)
                def send(frame):
                    packet=struct.pack('<HHI16H',18458,400,frame,*([1500,1500,1100,1500]+[1500]*12))
                    sock.sendto(packet,('127.0.0.1',9002))
                    return json.loads(sock.recv(4096))
                first=send(0xffffffff)
                duplicate=send(0xffffffff)
                wrapped=send(0)
                assert duplicate['timestamp']==first['timestamp']
                assert wrapped['timestamp']==pytest.approx(first['timestamp']+.0025)
                assert len(wrapped['imu']['accel_body'])==3
        finally: stop_process(proc, stop_file=run/'stop.request')
    assert proc.returncode == 0
    assert json.loads((run/'bridge-result.json').read_text())['status'] == 'stopped'
    ports_available()
