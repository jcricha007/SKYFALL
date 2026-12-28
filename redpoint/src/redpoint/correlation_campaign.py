"""Predeclared reference comparisons with pinned inputs and explicit incomplete results."""
import argparse
import hashlib
import json
from pathlib import Path, PureWindowsPath
from .correlation import compare_run, validate_profile
from .producer_inputs import read, decode


def _pin(path,limit):
    path=Path(path)
    if not path.is_file() or path.stat().st_size>limit:raise ValueError('Missing or oversized campaign input: '+str(path))
    h=hashlib.sha256();size=0
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            size+=len(block)
            if size>limit:raise ValueError('Campaign input exceeds byte budget')
            h.update(block)
    return h.hexdigest(),size


def run_campaign(plan_path,output):
    plan_path=Path(plan_path).resolve();raw=read(plan_path,1024*1024);plan=decode(raw)
    if not isinstance(plan,dict) or set(plan)!={'schema_version','cases'} or type(plan['schema_version']) is not int or plan['schema_version']!=1:
        raise ValueError('Invalid correlation campaign')
    cases=plan['cases']
    if not isinstance(cases,list) or not 1<=len(cases)<=100:raise ValueError('Expected 1-100 comparison cases')
    # Case directories share the output root with the retained profiles.
    prepared=[];names={'declared-profiles'};total=0
    for case in cases:
        if not isinstance(case,dict) or set(case)!={'id','run','reference','profile'}:raise ValueError('Invalid comparison case')
        name=case['id']
        if (not isinstance(name,str) or not name.isascii() or not name.replace('-','').isalnum() or
                len(name)>80 or name.casefold() in names or PureWindowsPath(name).is_reserved()):
            raise ValueError('Unique simple nonreserved case IDs required')
        names.add(name.casefold())
        if any(not isinstance(case[k],str) or not case[k] for k in ('run','reference','profile')):raise ValueError('Case paths must be nonempty strings')
        paths={key:(plan_path.parent/case[key]).resolve() for key in ('run','reference','profile')}
        profile_raw=read(paths['profile'],1024*1024);profile=validate_profile(decode(profile_raw))
        sources={'run.json':paths['run']/'run.json','truth.csv':paths['run']/'truth.csv','reference.csv':paths['reference']}
        pins={}
        for key,path in sources.items():
            pin,size=_pin(path,4*1024*1024 if key=='run.json' else 100_000_000)
            pins[key]=pin;total+=size
        if total>512*1024*1024:raise ValueError('Campaign inputs exceed 512 MiB')
        prepared.append(dict(id=name,paths=paths,sources=sources,pins=pins,profile=profile,profile_raw=profile_raw))
    output=Path(output).resolve()
    for item in prepared:
        if output.is_relative_to(item['paths']['run']):raise ValueError('Campaign output cannot modify a source run')
    output.mkdir(parents=True,exist_ok=False)
    (output/'plan.json').write_bytes(raw)
    summary=dict(schema_version=1,kind='redpoint-correlation-campaign',plan_sha256=hashlib.sha256(raw).hexdigest(),
        physical_qualification='not_assessed',status='inconclusive',cases=[],expected_cases=len(prepared))
    declared=[dict(id=item['id'],input_sha256=item['pins'],profile_sha256=hashlib.sha256(item['profile_raw']).hexdigest()) for item in prepared]
    (output/'declared-inputs.json').write_text(json.dumps(declared,indent=2)+'\n',encoding='utf-8')
    profiles=output/'declared-profiles';profiles.mkdir()
    for item in prepared:(profiles/(item['id']+'.json')).write_bytes(item['profile_raw'])

    def unchanged(item):
        if read(item['paths']['profile'],1024*1024)!=item['profile_raw']:raise ValueError('Declared profile changed before comparison')
        for key,path in item['sources'].items():
            if _pin(path,4*1024*1024 if key=='run.json' else 100_000_000)[0]!=item['pins'][key]:
                raise ValueError('Declared campaign input changed: '+item['id']+'/'+key)

    try:
        for item in prepared:
            unchanged(item)
            result=compare_run(item['paths']['run'],item['paths']['reference'],decode(item['profile_raw']),output/item['id'])
            if result['input_sha256']!=item['pins']:raise ValueError('Comparison did not use the predeclared inputs')
            if result['status'] not in ('passed','failed','inconclusive'):raise ValueError('Unexpected comparison status')
            summary['cases'].append(dict(id=item['id'],status=result['status'],input_sha256=item['pins'],
                profile_sha256=hashlib.sha256(item['profile_raw']).hexdigest(),reference_kind=item['profile']['reference_kind'],
                matched_samples=result['matched_samples'],unmatched_samples=result['unmatched_samples'],channels=result['channels'],
                coverage=result.get('coverage',{'status':'not_declared'})))
        if read(plan_path,1024*1024)!=raw:raise ValueError('Campaign plan changed')
        for item in prepared:unchanged(item)
        statuses=[case['status'] for case in summary['cases']]
        summary['status']='failed' if 'failed' in statuses else 'inconclusive' if 'inconclusive' in statuses else 'passed'
    except Exception as exc:
        summary['status']='inconclusive';summary['error']=str(exc);raise
    finally:
        summary['completed_cases']=len(summary['cases'])
        (output/'campaign.json').write_text(json.dumps(summary,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    return summary


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('plan',type=Path);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args(argv);result=run_campaign(a.plan,a.output);return 0 if result['status']=='passed' else 1


if __name__=='__main__':raise SystemExit(main())
