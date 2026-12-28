"""Owned ArduPlane built-in dynamics baseline; no external vehicle endpoint accepted."""
import argparse
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import math
import re
from pathlib import Path
import socket
import signal
import subprocess
import threading
import time
from .mission import transfer
from .model import write_json
from .network import DatagramSender
from .protocol import Pose
from .session import report, stop_process

HOME = (-35.362938, 149.165085, 585., 0.)
PORT = 5860


def route():
    def item(cmd,n,e,alt,pitch=0):
        lat=HOME[0]+n/111319.5
        lon=HOME[1]+e/(111319.5*math.cos(math.radians(HOME[0])))
        return (cmd,pitch,round(lat*1e7),round(lon*1e7),alt)
    return [item(16,0,0,0),item(22,400,0,60,15),item(16,650,0,60),
            item(16,650,500,60),item(16,-650,500,60),
            item(16,-650,0,60),item(16,-350,0,30),item(21,0,0,0)]


def position_pose(attitude,position,airspeed,throttle):
    n=(position.lat/1e7-HOME[0])*111319.5
    e=(position.lon/1e7-HOME[1])*111319.5*math.cos(math.radians(HOME[0]))
    p=Pose(position.time_boot_ms/1000.,n,e,-position.relative_alt/1000.,
           attitude.roll,attitude.pitch,attitude.yaw,airspeed,0,0,0,throttle,
           2 if position.relative_alt>2000 else 0)
    return Pose.decode(p.encode())


def acceptance(e):
    checks={'armed_auto':e['armed_auto'],'airborne':e['max_altitude_m']>=20,
            'landing_item_active':e['last_mission_seq']==len(route())-1,
            'touchdown_reported':e['touchdown_sink_mps'] is not None,
            'gentle_touchdown':e['touchdown_sink_mps'] is not None and 0<=e['touchdown_sink_mps']<=2,
            'mission_progress':set(range(1,len(route())))<=set(e['visited_items']),
            'disarmed_after_flight':e['disarmed_after_flight'],
            'near_ground':abs(e['final_altitude_m'])<3,'stopped':e['final_groundspeed_mps']<3,
            'near_landing_point':e['final_distance_m']<100}
    return {'passed':all(checks.values()),'checks':checks}


def run(executable,defaults,output,viewer_host='127.0.0.1',speedup=1.,timeout=300.,stop_event=None):
    from pymavlink import mavutil
    executable,defaults=Path(executable).resolve(),Path(defaults).resolve()
    if not executable.is_file() or not defaults.is_file():raise FileNotFoundError('ArduPlane and defaults required')
    ipaddress.IPv4Address(viewer_host)
    if not math.isfinite(speedup) or not 1<=speedup<=20:raise ValueError('speedup must be 1..20')
    if not math.isfinite(timeout) or timeout<=0:raise ValueError('timeout must be positive')
    for kind,port in [(socket.SOCK_STREAM,PORT),(socket.SOCK_DGRAM,5601)]:
        with socket.socket(socket.AF_INET,kind) as s:s.bind(('0.0.0.0',port))
    stop=stop_event or threading.Event()
    out=Path(output).resolve();out.mkdir(parents=True,exist_ok=False);(out/'sim').mkdir()
    write_json(out/'sim/model_resolved.json',{'dynamics':'ArduPilot built-in plane-elevrev','home':HOME,
               'mission':route(),'telemetry':'MAVLink estimated state, not JSBSim truth','speedup':speedup})
    meta={'schema_version':1,'state':'starting','mode':'dummy-sitl-mission','model_status':'estimated-unvalidated',
          'created_utc':datetime.now(timezone.utc).isoformat(),'viewer_host':viewer_host,'viewer_verified':False}
    for key,path in [('model_sha256',out/'sim/model_resolved.json'),('sitl_sha256',executable),('defaults_sha256',defaults)]:
        meta[key]=hashlib.sha256(path.read_bytes()).hexdigest()
    write_json(out/'run.json',meta)
    e={'armed_auto':False,'max_altitude_m':0.,'last_mission_seq':-1,'touchdown_sink_mps':None,'visited_items':[],
       'disarmed_after_flight':False,'final_altitude_m':0.,'final_groundspeed_mps':0.,'final_distance_m':0.}
    cmd=[str(executable),'-w','--model','plane-elevrev','--speedup',str(speedup),'--defaults',str(defaults),
         '--home',','.join(map(str,HOME)),'--base-port',str(PORT),'--rc-in-port','5601',
         '--serial0',f'tcp:{PORT}:wait','--serial1','none','--serial2','none','--sysid','1']
    proc=mav=None
    with (out/'sitl.log').open('w') as log,(out/'events.jsonl').open('w',buffering=1) as events, \
         (out/'poses.jsonl').open('w',buffering=1) as poses,DatagramSender() as udp:
        def event(text):
            print(text,flush=True);events.write(json.dumps({'utc':datetime.now(timezone.utc).isoformat(),'message':text})+'\n')
        def receive(types=None):
            if stop.is_set():raise InterruptedError('Dummy flight stopped')
            if proc.poll() is not None:raise RuntimeError('Owned ArduPlane exited; see sitl.log')
            return mav.recv_match(type=types,blocking=True,timeout=.2)
        def keepalive():
            mav.mav.heartbeat_send(6,8,0,0,0)
            mav.mav.rc_channels_override_send(1,1,1500,1500,1000,1500,1500,1500,1500,1800)
        try:
            proc=subprocess.Popen(cmd,cwd=out,stdout=log,stderr=subprocess.STDOUT)
            meta['processes']={'sitl':{'pid':proc.pid,'argv':cmd}};write_json(out/'run.json',meta)
            end=time.monotonic()+20
            while mav is None:
                if proc.poll() is not None:raise RuntimeError('ArduPlane startup failed; see sitl.log')
                if stop.is_set():raise InterruptedError('Dummy flight stopped')
                try:mav=mavutil.mavlink_connection(f'tcp:127.0.0.1:{PORT}',source_system=255)
                except OSError:
                    if time.monotonic()>end:raise TimeoutError('SITL connection timed out')
                    time.sleep(.1)
            hb=mav.wait_heartbeat(timeout=15)
            if hb is None or hb.type!=1 or hb.autopilot!=3 or hb.get_srcSystem()!=1:raise RuntimeError('Expected owned ArduPlane heartbeat')
            mav.mav.request_data_stream_send(1,1,0,20,1)
            event('Owned SITL connected; waiting for EKF readiness')
            end=time.monotonic()+90;ready=False
            while time.monotonic()<end:
                keepalive();msg=receive(['EKF_STATUS_REPORT','STATUSTEXT'])
                if msg and msg.get_srcSystem()==1:
                    if msg.get_type()=='STATUSTEXT':event(str(msg.text))
                    elif msg.flags&55==55:ready=True;break
            if not ready:raise TimeoutError('EKF not ready')
            transfer(mav,route(),stop_event=stop);mav.mav.mission_set_current_send(1,1,1)
            event('Mission uploaded; requesting normal arm')
            mav.mav.command_long_send(1,1,400,0,1,0,0,0,0,0,0)
            end=time.monotonic()+30;armed=False;next_arm=time.monotonic()+2
            while time.monotonic()<end:
                keepalive()
                if time.monotonic()>=next_arm:
                    mav.mav.command_long_send(1,1,400,0,1,0,0,0,0,0,0)
                    next_arm=time.monotonic()+2
                msg=receive(['COMMAND_ACK','HEARTBEAT','STATUSTEXT'])
                if msg is None or msg.get_srcSystem()!=1:continue
                if msg.get_type()=='STATUSTEXT':event(str(msg.text))
                if msg.get_type()=='COMMAND_ACK' and msg.command==400 and msg.result!=0:event(f'Normal arm ACK={msg.result}; waiting for prearm readiness')
                if msg.get_type()=='HEARTBEAT' and msg.base_mode&128:armed=True;break
            if not armed:raise TimeoutError('Normal arming did not complete')
            mav.set_mode_apm('AUTO');meta['state']='running';write_json(out/'run.json',meta)
            attitude=position=None;airspeed=throttle=0.;last_pose=-1;last_keep=0.;last_rx=time.monotonic()
            end=time.monotonic()+timeout
            while time.monotonic()<end:
                if time.monotonic()-last_keep>.5:keepalive();last_keep=time.monotonic()
                msg=receive()
                if msg is None:
                    if time.monotonic()-last_rx>10:raise TimeoutError('SITL telemetry stalled')
                    continue
                if msg.get_srcSystem()!=1:continue
                last_rx=time.monotonic();kind=msg.get_type()
                if kind=='ATTITUDE':attitude=msg
                elif kind=='GLOBAL_POSITION_INT':position=msg
                elif kind=='VFR_HUD':airspeed,throttle=msg.airspeed,msg.throttle/100.
                elif kind=='MISSION_CURRENT':
                    if msg.seq!=e['last_mission_seq']:event(f'Mission item {msg.seq}')
                    e['last_mission_seq']=msg.seq
                    if msg.seq not in e['visited_items']:e['visited_items'].append(msg.seq)
                elif kind=='STATUSTEXT':
                    event(str(msg.text))
                    hit=re.fullmatch(r'SIM Hit ground at ([0-9.]+) m/s',str(msg.text))
                    if hit and e['max_altitude_m']>=20 and e['last_mission_seq']==len(route())-1:
                        e['touchdown_sink_mps']=float(hit.group(1))
                elif kind=='HEARTBEAT':
                    if msg.custom_mode==10 and msg.base_mode&128:e['armed_auto']=True
                    if e['armed_auto'] and not msg.base_mode&128:
                        e['disarmed_after_flight']=True;result=acceptance(e)
                        if not result['passed']:raise RuntimeError(f'Disarmed without full flight acceptance: {result}')
                        meta['state']='mission-ended';event('Dummy takeoff/route/landing/disarm accepted');break
                if position and attitude and position.time_boot_ms>last_pose and abs(position.time_boot_ms-attitude.time_boot_ms)<500:
                    p=position_pose(attitude,position,airspeed,throttle);last_pose=position.time_boot_ms
                    poses.write(json.dumps(p.dict(),allow_nan=False)+'\n');udp.sendto(p.encode(),(viewer_host,9003))
                    e['max_altitude_m']=max(e['max_altitude_m'],-p.down);e['final_altitude_m']=-p.down
                    e['final_groundspeed_mps']=math.hypot(position.vx,position.vy)/100.
                    e['final_distance_m']=math.hypot(p.north,p.east)
            else:raise TimeoutError('Dummy mission did not complete before deadline')
        except InterruptedError as exc:meta['state']='stopped';meta['error']=str(exc);event(str(exc))
        except BaseException as exc:
            meta['state']='failed';meta['error']=str(exc);event(str(exc));raise
        finally:
            if mav:mav.close()
            if proc:stop_process(proc)
            poses.flush();meta['mission']={**e,**acceptance(e)}
            meta['finished_utc']=datetime.now(timezone.utc).isoformat()
            try:meta['report']=report(out)
            finally:write_json(out/'run.json',meta)
    return out


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('executable','defaults','output'):p.add_argument('--'+name,required=True)
    p.add_argument('--viewer-host',default='127.0.0.1');p.add_argument('--speedup',type=float,default=1)
    p.add_argument('--timeout',type=float,default=300)
    args=p.parse_args(argv)
    stop=threading.Event()
    for sig in (signal.SIGINT,signal.SIGTERM):signal.signal(sig,lambda *_:stop.set())
    result=run(**vars(args),stop_event=stop)
    meta=json.loads((result/'run.json').read_text())
    return 0 if meta['mission']['passed'] else 130

if __name__=='__main__':raise SystemExit(main())
