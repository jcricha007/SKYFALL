"""Bounded read-only device observations; no flight authority or synthetic pass."""
import argparse
import json
from pathlib import Path
import threading
import time
from .joystick import WinMM, DeviceError, discover_devices


def observe(device_id,output,*,duration_s=10.,stop_event=None,reader=None):
    if type(duration_s) not in (int,float) or not .1<=duration_s<=60:
        raise ValueError('Controller observation must last 0.1 to 60 seconds')
    stop=stop_event or threading.Event();output=Path(output)
    # Claim a new evidence path before acquiring any hardware observations.
    with output.open('x',encoding='utf-8') as stream:
        result=dict(schema_version=1,kind='redpoint-controller-observation',state='starting',
            device_id=device_id,physical_acceptance='not_assessed',flight_authority='none',samples=[],errors=[])
        started=time.monotonic();previous=None
        try:
            device=reader or WinMM(device_id);result['capabilities']=device.capabilities()
            while time.monotonic()-started<duration_s and not stop.is_set():
                now=time.monotonic()
                try:
                    values=device.read()
                    result['samples'].append(dict(elapsed_s=now-started,values=values))
                except DeviceError as exc:
                    result['errors'].append(dict(elapsed_s=now-started,code=exc.code,error=str(exc)))
                if previous is not None:result['max_poll_gap_s']=max(result.get('max_poll_gap_s',0),now-previous)
                previous=now
                stop.wait(.02)
            result['state']='stopped' if stop.is_set() else 'observed'
            if result['samples']:
                axes=result['capabilities']['axes']
                result['observed_ranges']={axis:[min(row['values'][axis] for row in result['samples']),
                    max(row['values'][axis] for row in result['samples'])] for axis in axes}
            elif not stop.is_set():result['state']='unavailable'
            result['limitations']=['Observed OS values do not verify physical axis direction, calibration, disconnect/focus behavior or input-to-render latency.']
        except Exception as exc:
            result.update(state='failed',error=str(exc));raise
        finally:
            result['elapsed_s']=time.monotonic()-started
            json.dump(result,stream,indent=2,allow_nan=False)
    return result


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device',type=int);parser.add_argument('--duration',type=float,default=10)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(argv)
    if args.device is None:
        result=discover_devices()
        with args.output.open('x',encoding='utf-8') as stream:json.dump(result,stream,indent=2)
        return 0 if result['devices'] else 1
    result=observe(args.device,args.output,duration_s=args.duration)
    return 0 if result['state']=='observed' and not result['errors'] else 1


if __name__=='__main__':raise SystemExit(main())
