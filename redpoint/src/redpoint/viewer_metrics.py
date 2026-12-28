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


def summarize(path,*,p95_budget_ms=33.34,pose_age_budget_s=.25):
    if any(type(v) not in (int,float) or not math.isfinite(v) or v<=0 for v in (p95_budget_ms,pose_age_budget_s)):
        raise ValueError('Positive finite viewer budgets required')
    path=Path(path)
    with path.open('rb') as stream:raw=stream.read(128*1024*1024+1)
    if len(raw)>128*1024*1024:raise ValueError('Viewer metrics exceed 128 MiB')
    reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')), strict=True)
    expected=['frame','frame_s','pose_age_s','buffer_lag_s','rendered_t','camera','width','height']
    try:
        if reader.fieldnames!=expected:raise ValueError('Unsupported viewer metrics header')
        frames=[];age=[];lag=[];rendered=[];resolutions=set();cameras=set();count=0;previous_t=-1
        for row in reader:
            if count>=2_000_000 or None in row or any(row[k] is None for k in expected):raise ValueError('Malformed or oversized viewer metrics')
            values={k:float(row[k]) for k in expected}
            if not all(math.isfinite(v) for v in values.values()):raise ValueError('Nonfinite viewer metrics')
            if values['frame']!=count or values['frame_s']<0 or values['camera'] not in (0,1,2,3):raise ValueError('Invalid frame sequence/camera')
            if any(values[k]<0 or int(values[k])!=values[k] for k in ('width','height')):raise ValueError('Invalid viewport')
            if any(values[k]<0 and values[k]!=-1 for k in ('pose_age_s','buffer_lag_s','rendered_t')):raise ValueError('Invalid timing sentinel')
            if values['rendered_t']>=0:
                if values['rendered_t']<previous_t:raise ValueError('Rendered clock regressed')
                previous_t=values['rendered_t']
            count+=1;resolutions.add((int(values['width']),int(values['height'])));cameras.add(int(values['camera']))
            # Report active telemetry frames separately from loading/waiting frames.
            if (values['rendered_t']>=0 and values['pose_age_s']>=0 and values['buffer_lag_s']>=0
                    and values['width']>0 and values['height']>0):
                frame_ms = values['frame_s'] * 1000
                if not math.isfinite(frame_ms):
                    raise ValueError('Viewer frame milliseconds exceed the finite range')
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
    return dict(kind='redpoint-viewer-metrics',sha256=hashlib.sha256(raw).hexdigest(),frames=count,active_frames=len(frames),
        frame_ms=f,pose_age_s=a,buffer_lag_s=stats(lag),resolutions=sorted(resolutions),cameras=sorted(cameras),
        rendered_span_s=span,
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
