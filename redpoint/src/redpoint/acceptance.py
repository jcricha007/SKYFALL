"""Current-build evidence capture and explicit-clock route diagnostics (read only)."""
import argparse
import bisect
import csv
import hashlib
import importlib.metadata
import importlib.util
import json
import math
import os
import tempfile
from pathlib import Path
import platform
import subprocess
import sys


def file_hash(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''): h.update(block)
    return h.hexdigest()


def capture_build(source):
    root=Path(source).resolve()
    def git(*args):
        try:
            p=subprocess.run(['git','-C',str(root),*args],capture_output=True,text=True,timeout=10)
            return p.stdout.strip() if p.returncode==0 else None
        except (OSError,subprocess.TimeoutExpired): return None
    head=git('rev-parse','HEAD'); status=git('status','--porcelain')
    files={p.relative_to(root).as_posix():file_hash(p) for p in sorted((root/'src/redpoint').rglob('*'))
           if p.is_file() and '__pycache__' not in p.parts and p.suffix!='.pyc'}
    packages={}
    for name,module in [('oxcart-redpoint','redpoint'),('numpy','numpy'),('jsbsim','jsbsim'),('pymavlink','pymavlink'),('psutil','psutil')]:
        try: version=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError: version=None
        spec=importlib.util.find_spec(module)
        packages[name]=dict(version=version,origin=None if spec is None else spec.origin)
    module_origin=packages['oxcart-redpoint']['origin']
    origin=None if module_origin is None else Path(module_origin).resolve()
    return dict(schema_version=1,python=sys.executable,python_version=platform.python_version(),platform=platform.platform(),
        source_root=str(root),git_head=head,git_status=status,source_sha256=files,packages=packages,
        exact_clean_source=head is not None and status=='' and origin is not None and origin.is_relative_to(root/'src'),
        physical_qualification='not_assessed')


def align_events(poses,events,*,clock_offset_s,max_gap_s):
    """event time = simulation time + declared offset; no fitted or inferred clocks."""
    if not math.isfinite(clock_offset_s) or not math.isfinite(max_gap_s) or max_gap_s<=0: raise ValueError('Invalid clock alignment')
    times=[p.t for p in poses]
    if not times or not all(math.isfinite(t) for t in times) or any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError('Pose clocks must be finite and strictly increase')
    result=[]; previous=-math.inf
    for event in events:
        t=float(event['time_s'])
        if not math.isfinite(t) or t<previous: raise ValueError('Invalid event clock')
        previous=t; sim=t-clock_offset_s; index=bisect.bisect_left(times,sim)
        candidates=[i for i in [index-1,index] if 0<=i<len(times)]
        best=min(candidates,key=lambda i:abs(times[i]-sim))
        matched=times[0]<=sim<=times[-1] and abs(times[best]-sim)<=max_gap_s
        result.append(dict(event=event,simulation_time_s=sim,matched=matched,
            pose=poses[best].dict() if matched else None,
            residual_s=times[best]-sim if matched else None))
    return result


def export_dataflash(source,destination):
    """Publish a complete export exclusively; failed exports leave no partial CSV."""
    from pymavlink import DFReader
    source=Path(source); destination=Path(destination)
    if destination.exists():raise FileExistsError(destination)
    if source.stat().st_size>256*1024*1024:raise ValueError('DataFlash input exceeds 256 MiB')
    before=file_hash(source);count=0;reader=None
    fd,temp=tempfile.mkstemp(prefix='.redpoint-dataflash-',dir=destination.parent)
    try:
        with os.fdopen(fd,'w',newline='',encoding='utf-8') as stream:
            try:
                reader=DFReader.DFReader_binary(str(source),zero_time_base=False)
                writer=csv.DictWriter(stream,fieldnames=['time_s','message_type','payload']);writer.writeheader()
                for index in range(1_000_001):
                    msg=reader.recv_msg()
                    if msg is None:break
                    if index==1_000_000:raise ValueError('DataFlash message budget exceeded')
                    if msg.get_type() not in {'ATT','POS','GPS','CMD','MODE','XKF1','XKF4','IMU','CTUN','NTUN','TECS'}:continue
                    data=msg.to_dict()
                    if 'TimeUS' in data:t=float(data['TimeUS'])/1e6
                    elif 'TimeMS' in data:t=float(data['TimeMS'])/1e3
                    else:continue
                    if not math.isfinite(t):raise ValueError('Nonfinite DataFlash clock')
                    writer.writerow(dict(time_s=t,message_type=msg.get_type(),payload=json.dumps(data,allow_nan=False)))
                    count+=1
                stream.flush();os.fsync(stream.fileno())
            finally:
                close=getattr(reader,'close',None)
                if close:close()
        if file_hash(source)!=before:raise ValueError('DataFlash file changed during export')
        if os.name=='nt':os.rename(temp,destination)
        else:os.link(temp,destination)
    finally:
        if os.path.exists(temp):os.unlink(temp)
    return dict(source_sha256=before,rows=count,clock='logged TimeUS/TimeMS; alignment not inferred')


def audit_run(run, *, events_csv=None,clock_offset_s=None,max_gap_s=.1):
    from .assessment import assess_run
    from .inspection import inspect_run
    from .flight_events import bridge_shutdown, inspect_flight_events
    from .telemetry import read_poses
    run=Path(run).resolve()
    result=dict(schema_version=1,run=str(run),integrity=inspect_run(run),mission=assess_run(run),
        events=inspect_flight_events(run),physical_qualification='not_assessed')
    result['bridge_shutdown'] = bridge_shutdown(run, result['events'])
    result['waypoint_diagnostics']=diagnose_waypoints(result['mission'])
    if events_csv:
        if clock_offset_s is None: raise ValueError('Declare clock_offset_s for event alignment')
        path=Path(events_csv); before=file_hash(path)
        if path.stat().st_size>16*1024*1024: raise ValueError('Events CSV exceeds 16 MiB')
        with path.open(newline='',encoding='utf-8-sig') as stream:
            rows=[]
            for row in csv.DictReader(stream):
                if len(rows)>=100000: raise ValueError('Too many events')
                rows.append(row)
        poses=list(read_poses(run/'poses.jsonl'))
        result['alignment']=align_events(poses,rows,clock_offset_s=clock_offset_s,max_gap_s=max_gap_s)
        if file_hash(path)!=before: raise ValueError('Events changed during review')
        result['event_source']=dict(path=str(path),sha256=before,clock_offset_s=clock_offset_s,max_gap_s=max_gap_s)
    return result


def diagnose_waypoints(assessment):
    """Explain recorded gate constraints, without claiming a controller root cause."""
    profile=assessment['profile']; result=[]
    radius=profile['waypoint_radius_m']; tolerance=profile['waypoint_altitude_tolerance_m']
    for gate in assessment.get('waypoints',[]):
        reason=gate['status']
        distance=gate['closest_horizontal_m']; error=gate['altitude_error_at_closest_m']
        eligible=gate['closest_eligible_horizontal_m']
        if reason=='blocked': reason='prior-gate-not-passed'
        elif reason=='missed':
            if distance is None:reason='no-active-gate-samples'
            elif distance<=radius and gate['phase_at_closest']!=2:reason='not-airborne-at-closest-approach'
            elif distance<=radius and error>tolerance:reason='altitude-miss-at-closest-approach'
            elif eligible is None:reason='no-airborne-altitude-eligible-sample'
            else:reason='horizontal-miss-within-altitude-band'
        result.append(dict(**gate,diagnosis=reason,
            horizontal_margin_at_closest_m=None if distance is None else radius-distance,
            altitude_margin_at_closest_m=None if error is None else tolerance-error,
            eligible_horizontal_margin_m=None if eligible is None else radius-eligible,
            controller_cause='not_determined'))
    return result


def export_waypoint_windows(run,output,*,before_s=5.,after_s=5.):
    """Export native truth near ordered-gate observations; never relax flight limits."""
    from .assessment import assess_run,INPUTS
    run=Path(run).resolve();output=Path(output).resolve()
    if output.is_relative_to(run):raise ValueError('Save diagnostics outside the source run')
    if any(type(x) not in (int,float) or not math.isfinite(x) or not 0<=x<=60 for x in (before_s,after_s)):
        raise ValueError('Waypoint windows must be between 0 and 60 seconds')
    paths=[*INPUTS,'truth.csv'];pins={name:file_hash(run/name) for name in paths}
    assessment=assess_run(run)
    if not assessment.get('inspection',{}).get('consistent') or assessment.get('issues'):
        raise ValueError('Choose a consistent stopped native recording')
    gates=diagnose_waypoints(assessment)
    windows=[]
    for gate in gates:
        anchor=gate['first_entry_time_s'] if gate['status']=='passed' else gate['closest_time_s']
        if anchor is not None:windows.append((gate['index'],anchor-before_s,anchor+after_s))
    output.mkdir(parents=True,exist_ok=False)
    receipt=dict(schema_version=1,kind='redpoint-waypoint-diagnostics',status='inconclusive',
        source_run=str(run),input_sha256=pins,profile=assessment['profile'],
        gates=gates,before_s=before_s,after_s=after_s,rows=0,controller_cause='not_determined')
    try:
        with (run/'truth.csv').open(newline='',encoding='utf-8-sig') as stream,(output/'gate-truth.csv').open('x',newline='',encoding='utf-8') as target:
            reader=csv.DictReader(stream);fields=reader.fieldnames
            if not fields or 't' not in fields or len(fields)!=len(set(fields)) or 'gate_index' in fields:
                raise ValueError('Invalid truth columns')
            writer=csv.DictWriter(target,fieldnames=['gate_index',*fields]);writer.writeheader();previous=-math.inf
            for row in reader:
                t=float(row['t'])
                if not math.isfinite(t) or t<=previous:raise ValueError('Truth clock must strictly increase')
                previous=t
                for index,low,high in windows:
                    if low<=t<=high:
                        if receipt['rows']>=100000:raise ValueError('Waypoint export exceeds 100000 rows')
                        writer.writerow(dict(gate_index=index,**row));receipt['rows']+=1
        if pins!={name:file_hash(run/name) for name in paths}:raise ValueError('Source changed during diagnosis')
        receipt['status']='exported' # This is an evidence export, not an acceptance pass.
    except Exception as exc:
        receipt['error']=str(exc);raise
    finally:
        (output/'waypoints.json').write_text(json.dumps(receipt,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    return receipt


def acceptance_verdict(build,runs):
    checks=dict(current_clean_source=build.get('exact_clean_source') is True,
        recorded_runs_present=bool(runs),
        run_integrity=bool(runs) and all(r['integrity']['consistent'] for r in runs),
        pose_digests_verified=bool(runs) and all(r['integrity'].get('poses_hash_matches') is True for r in runs),
        journals_available=bool(runs) and all(r.get('events', {}).get('available') is True for r in runs),
        journals_consistent=bool(runs) and all(r.get('events', {}).get('consistent') is True for r in runs),
        bridges_stopped=bool(runs) and all(r.get('bridge_shutdown', {}).get('passed') is True for r in runs),
        missions_passed=bool(runs) and all(r['mission']['passed'] for r in runs))
    return dict(status='passed' if all(checks.values()) else 'incomplete',checks=checks,
        scope='Reviewing source identity and saved-run checks only. Run producer and fresh native acceptance are unverified.',
        physical_qualification='not_assessed')


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',type=Path,default=Path(__file__).resolve().parents[2])
    p.add_argument('--run',type=Path,action='append',default=[])
    p.add_argument('--events-csv',type=Path); p.add_argument('--clock-offset',type=float)
    p.add_argument('--dataflash',type=Path,help='Export selected logged boot-clock observations to --output')
    p.add_argument('--waypoint-windows',action='store_true',help='Export gate diagnostics and truth windows to a new --output directory')
    p.add_argument('--max-gap',type=float,default=.1); p.add_argument('--output',type=Path,required=True)
    args=p.parse_args(argv)
    if args.waypoint_windows:
        if len(args.run)!=1 or args.dataflash or args.events_csv:p.error('Waypoint windows require exactly one run and no other export mode')
        print(json.dumps(export_waypoint_windows(args.run[0],args.output),indent=2));return 0
    if args.dataflash:
        print(json.dumps(export_dataflash(args.dataflash,args.output),indent=2)); return 0
    if args.events_csv and len(args.run)!=1: p.error('Event alignment requires exactly one run')
    target=args.output.resolve()
    if any(target.is_relative_to(r.resolve()) for r in args.run): p.error('Save the audit outside source runs')
    result=dict(build=capture_build(args.source),runs=[audit_run(r,events_csv=args.events_csv,
        clock_offset_s=args.clock_offset,max_gap_s=args.max_gap) for r in args.run])
    result['acceptance']=acceptance_verdict(result['build'],result['runs'])
    with target.open('x',encoding='utf-8') as stream: json.dump(result,stream,indent=2,allow_nan=False)
    return 0 if result['acceptance']['status']=='passed' else 1


if __name__=='__main__': raise SystemExit(main())
