"""Retain CPU frame/pose-age measurements without claiming GPU-present timing."""
import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path


def instrument(command,output):
    # Output belongs to this session; never reuse a saved run's log path.
    return [arg for arg in command if not arg.lower().startswith('-redpointmetrics=')]+['-RedpointMetrics='+str((Path(output)/'viewer-frames.csv').resolve())]


def viewer_manifest(command):
    # Cooked comparisons use the direct executable with a sibling manifest.
    if Path(command[0]).name.lower() == "uereferenceapp.exe":
        return Path(command[0]).parent / "redpoint-viewer.json"
    return Path(command[1]).parent / "redpoint-viewer.json"


def supports_shutdown(command):
    """Read the viewer overlay capability without assuming old projects support it."""
    if len(command) < 2:
        return False
    manifest = viewer_manifest(command)
    try:
        with manifest.open("rb") as stream:
            raw = stream.read(65537)
            if len(raw) > 65536:
                return False
            data = json.loads(raw)
    except (ValueError, OSError, RecursionError):
        return False
    return isinstance(data, dict) and type(data.get("shutdown_version")) is int and data["shutdown_version"] == 1


def verify_shutdown(frames, pid):
    """Check the EndPlay receipt against the PID and complete CSV sequence."""
    receipt = frames.with_suffix(".csv.closed")
    if receipt.is_symlink() or frames.is_symlink():
        raise ValueError("Viewer shutdown files must be local run files")
    with receipt.open("rb") as stream:
        raw = stream.read(513)
    if len(raw) > 512:
        raise ValueError("Oversized viewer shutdown receipt")
    data = json.loads(raw)
    if (not isinstance(data, dict) or type(data.get("pid")) is not int or data["pid"] != pid
            or type(data.get("frames")) is not int or not 0 < data["frames"] <= 2_000_000):
        raise ValueError("Invalid viewer shutdown receipt or process ID")
    with frames.open("rb") as stream:
        if stream.readline(512).rstrip(b"\r\n") != b"frame,frame_s,pose_age_s,buffer_lag_s,rendered_t,camera,width,height":
            raise ValueError("Missing viewer metrics header")
        for index in range(data["frames"]):
            line = stream.readline(512)
            if not line.startswith(f"{index},".encode()) or not line.endswith(b"\n") or line.count(b",") != 7:
                raise ValueError(f"Incomplete viewer frame {index}")
        if stream.read(1):
            raise ValueError("Viewer frame count differs from shutdown receipt")
    return data["frames"]


def clean_shutdown(outcome, process):
    """A reaped PID alone does not prove that the actor finished its frame log."""
    return (isinstance(outcome, dict) and isinstance(process, dict)
            and outcome.get("supported") is True and outcome.get("status") == "graceful"
            and type(outcome.get("frames")) is int and outcome["frames"] > 0
            and all(type(item.get("exit_code")) is int and item["exit_code"] == 0
                    and item.get("stop_requests") == ["stop-file"] for item in (outcome, process)))


def summarize(path,*,p95_budget_ms=33.34,pose_age_budget_s=.25,frame_range=None,_holds=()):
    if any(type(v) not in (int,float) or not math.isfinite(v) or v<=0 for v in (p95_budget_ms,pose_age_budget_s)):
        raise ValueError('Positive finite viewer budgets required')
    path=Path(path)
    if frame_range is not None:
        # Bound allocations by this flight rather than the lifetime of the dock.
        first, end = frame_range
        if type(first) is not int or type(end) is not int or not 0 <= first < end <= 2_000_000:
            raise ValueError("Invalid viewport frame interval")
        with path.open('rb') as stream:
            data = bytearray(stream.readline(512))
            for index in range(end):
                line = stream.readline(512)
                if not line.endswith(b'\n'):
                    raise ValueError("Incomplete viewport frame interval")
                if index >= first:
                    data.extend(line)
                    if len(data) > 128*1024*1024:
                        raise ValueError('Viewer metrics exceed 128 MiB')
            raw = data
    else:
        first = 0
        with path.open('rb') as stream:raw=stream.read(128*1024*1024+1)
        if len(raw)>128*1024*1024:raise ValueError('Viewer metrics exceed 128 MiB')
    reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')), strict=True)
    expected=['frame','frame_s','pose_age_s','buffer_lag_s','rendered_t','camera','width','height']
    try:
        if reader.fieldnames!=expected:raise ValueError('Unsupported viewer metrics header')
        hold_index = held = 0
        worst_frame = None
        worst_interval = -1.
        frames=[];age=[];lag=[];rendered=[];resolutions=set();cameras=set();count=0;previous_t=-1
        for row in reader:
            if count>=2_000_000 or None in row or any(row[k] is None for k in expected):raise ValueError('Malformed or oversized viewer metrics')
            values={k:float(row[k]) for k in expected}
            if not all(math.isfinite(v) for v in values.values()):raise ValueError('Nonfinite viewer metrics')
            if values['frame']!=first+count or values['frame_s']<0 or values['camera'] not in (0,1,2,3):raise ValueError('Invalid frame sequence/camera')
            if any(values[k]<0 or int(values[k])!=values[k] for k in ('width','height')):raise ValueError('Invalid viewport')
            if any(values[k]<0 and values[k]!=-1 for k in ('pose_age_s','buffer_lag_s','rendered_t')):raise ValueError('Invalid timing sentinel')
            if values['rendered_t']>=0:
                if values['rendered_t']<previous_t:raise ValueError('Rendered clock regressed')
                previous_t=values['rendered_t']
            count+=1;resolutions.add((int(values['width']),int(values['height'])));cameras.add(int(values['camera']))
            while hold_index < len(_holds) and first+count-1 >= _holds[hold_index][1]:
                hold_index += 1
            if hold_index < len(_holds) and first+count-1 >= _holds[hold_index][0]:
                if not math.isclose(values['rendered_t'], _holds[hold_index][2], abs_tol=1.e-6, rel_tol=0.):
                    raise ValueError('Aircraft moved during explicit pause')
                held += 1
                continue
            # Report active telemetry frames separately from loading/waiting frames.
            if (values['rendered_t']>=0 and values['pose_age_s']>=0 and values['buffer_lag_s']>=0
                    and values['width']>0 and values['height']>0):
                frame_ms = values['frame_s'] * 1000
                if not math.isfinite(frame_ms):
                    raise ValueError('Viewer frame milliseconds exceed the finite range')
                if frame_ms > worst_interval:
                    worst_frame = dict(frame=first+count-1, rendered_s=values['rendered_t'],
                                       pose_age_s=values['pose_age_s'], ms=frame_ms)
                    worst_interval = frame_ms
                frames.append(frame_ms);age.append(values['pose_age_s'])
                rendered.append(values['rendered_t'])
                if values['buffer_lag_s']>=0:lag.append(values['buffer_lag_s'])
    except csv.Error as exc:
        raise ValueError('Malformed viewer metrics CSV') from exc
    def stats(values):
        values=sorted(values)
        def q(f):
            x=(len(values)-1)*f;lo=math.floor(x);hi=math.ceil(x)
            return values[lo]+(values[hi]-values[lo])*(x-lo) if values else None
        return dict(median=q(.5),p95=q(.95),p99=q(.99),max=max(values,default=None))
    f=stats(frames);a=stats(age);span=rendered[-1]-rendered[0] if rendered else 0
    # Describe a stale final pose separately, but enforce the same maximum
    # against every active frame, including the tail of the recording.
    stale = sum(value > pose_age_budget_s for value in age)
    tail = sum(value > pose_age_budget_s and t == rendered[-1] for value, t in zip(age, rendered))
    worst = rendered[age.index(a['max'])] if age else None
    return dict(kind='redpoint-viewer-metrics',sha256=hashlib.sha256(raw).hexdigest(),frames=count,active_frames=len(frames),
        frame_ms=f,pose_age_s=a,buffer_lag_s=stats(lag),resolutions=sorted(resolutions),cameras=sorted(cameras),
        pose_age_diagnostics=dict(over_budget_frames=stale, at_final_pose=tail,
                                  before_final_pose=stale-tail, worst_at_rendered_s=worst),
        hitches=dict(over_33_34_ms=sum(v > 33.34 for v in frames),
                     over_50_ms=sum(v > 50 for v in frames),
                     over_100_ms=sum(v > 100 for v in frames),
                     investigate=worst_interval > 100, worst=worst_frame),
        held_frames=held, last_rendered_s=previous_t, rendered_span_s=span,
        budgets=dict(p95_frame_ms=p95_budget_ms,max_pose_age_s=pose_age_budget_s,min_active_frames=120,min_rendered_span_s=1.),
        status='inconclusive' if len(frames)<120 or span<1. else 'passed' if f['p95']<=p95_budget_ms and a['max']<=pose_age_budget_s else 'failed',
        scope='Unreal actor tick intervals and receive-buffer age; excludes GPU-present and end-to-end input latency')


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('csv',type=Path);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args(argv)
    try:
        report = summarize(a.csv)
        encoded = json.dumps(report, indent=2, allow_nan=False)
        with a.output.open('x', encoding='utf-8') as stream:
            stream.write(encoded)
    except (OSError, ValueError) as exc:
        p.exit(2, f"Viewer metrics not retained: {exc}\n")


if __name__=='__main__':main()
