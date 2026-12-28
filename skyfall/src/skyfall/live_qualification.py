"""Repeatable timestep refinement and live-control timing, independent of rendering."""
import argparse
import json
import math
from pathlib import Path
from .live_session import run
from .cayley_bridge import load
from .cayley_headless import default_request,load_request,validate_request


def percentile(values,fraction):
    values=sorted(values)
    if not values:return None
    x=(len(values)-1)*fraction;lo=math.floor(x);hi=math.ceil(x)
    return values[lo]+(values[hi]-values[lo])*(x-lo)


def timing(document,*,input_budget_s=.15,response_budget_s=.05):
    commands=document['accepted_commands'];latency=[];responses=[];seen=set()
    for c in commands:
        if c['seq']==0:continue # startup is separately supervised, not a control response
        responses.append(c['response_latency_s'])
        revision=c['input_revision']
        if revision not in seen and c['controls'] is not None:
            latency.append(c['input_age_at_send_s']+c['response_latency_s']);seen.add(revision)
    summary=lambda values:dict(count=len(values),median_s=percentile(values,.5),p95_s=percentile(values,.95),max_s=max(values,default=None))
    return dict(kind='redpoint-live-timing',input_budget_s=input_budget_s,response_budget_s=response_budget_s,
        input_to_acceptance=summary(latency),backend_response=summary(responses),
        status='inconclusive' if not latency or not responses else 'passed' if max(latency)<=input_budget_s and max(responses)<=response_budget_s else 'failed',
        scope='host input submission to backend reply; excludes OS device/UI-event delivery and rendered frame latency')


def refinement(request,output,*,position_budget_m=.5,angle_budget_rad=.01,speed_budget_mps=.05):
    request=validate_request(request,max_duration_s=600)
    budgets=dict(position_m=position_budget_m,angle_rad=angle_budget_rad,speed_mps=speed_budget_mps)
    if any(type(v) not in (int,float) or not math.isfinite(v) or v<=0 for v in budgets.values()):raise ValueError('Positive finite predeclared budgets required')
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    declaration=dict(request=request,step_hz=[120,240,480],budgets=budgets,physical_qualification='not_assessed')
    (output/'declaration.json').write_text(json.dumps(declaration,indent=2)+'\n',encoding='utf-8')
    result=dict(**declaration,status='inconclusive',comparisons=[])
    try:
        docs=[]
        for hz in (120,240,480):
            run(request,output/str(hz),step_hz=hz,paced=False)
            _,doc,_=load(output/str(hz)/'reference.json');docs.append(doc)
        for coarse,fine in zip(docs,docs[1:]):
            # Compare at shared observation times, never fit trajectory alignment.
            errors=[];compared_until=0.
            pairs=list(zip(coarse['samples'],fine['samples']));unmatched=abs(len(coarse['samples'])-len(fine['samples']))
            for index,(a,b) in enumerate(pairs):
                if abs(a['t']-b['t'])>1e-8:
                    if index==len(pairs)-1:unmatched+=2;continue # duration can end between common 20 Hz samples
                    raise ValueError('Integration samples do not share a clock')
                errors.append(dict(position_m=math.sqrt(sum((a[k]-b[k])**2 for k in ('north','east','altitude_msl'))),
                    angle_rad=max(abs((a[k]-b[k]+math.pi)%(2*math.pi)-math.pi) for k in ('roll','pitch','heading_true')),
                    speed_mps=abs(a['tas']-b['tas'])))
                compared_until=a['t']
            result['comparisons'].append(dict(step_hz=[coarse['execution']['step_hz'],fine['execution']['step_hz']],
                peak={k:max(e[k] for e in errors) for k in budgets},samples=len(errors),compared_until_s=compared_until,unmatched_terminal_samples=unmatched))
        complete=all(d['stop_reason']=='duration-complete' and request['duration_s']-d['samples'][-1]['t']<=1/d['execution']['step_hz']+1e-8 for d in docs)
        if complete and all(c['samples']>=3 and c['compared_until_s']>=.9*request['duration_s'] for c in result['comparisons']):
            peaks=[c['peak'] for c in result['comparisons']]
            result['status']='passed' if all(peaks[1][k]<=budgets[k] and peaks[1][k]<=peaks[0][k]*1.1+1e-9 for k in budgets) else 'failed'
        result['scope']='timestep convergence of one reference implementation; no aircraft accuracy qualification'
    except Exception as exc:result['error']=str(exc);raise
    finally:(output/'refinement.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    return result


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--request',type=Path);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args(argv);result=refinement(load_request(a.request) if a.request else default_request(),a.output)
    print(json.dumps(result,indent=2));return 0 if result['status']=='passed' else 1


if __name__=='__main__':raise SystemExit(main())
