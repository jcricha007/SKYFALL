"""Captured actuator study jobs, verified caching and project-owned history."""
import argparse
import json
from pathlib import Path
from uuid import uuid4

from .analysis_contracts import AdapterCapabilities, AnalysisRequest, quantity, result_document, validate_result
from .analysis_history import _hash
from .actuation_study import run_study, inspect_study, validate_plan
from .force_actuation import validate_force_actuated_definition
from .six_dof import captured_six_dof_request
from .phase5_cli import read_json

WARNING='Captured model candidate comparison; engineering validity not assessed; no Design feedback.'


def captured_study_request(source,definition,plan,*,confirmed=False):
    if confirmed is not True:raise ValueError('Confirm actuator study inputs and constraints')
    base=captured_six_dof_request(source,definition,confirmed=True).to_document()
    base.update(request_id=str(uuid4()),adapter_id=ActuationStudyAdapter.capabilities.id,
        adapter_version=ActuationStudyAdapter.capabilities.version,operation='actuation_study',
        settings={'source_mass':base['settings']['source_mass'],'definition':validate_force_actuated_definition(definition),
                  'plan':validate_plan(plan),'review_confirmed':True})
    return AnalysisRequest.from_document(base)


def inputs(request):
    doc=request.to_document();s=doc['settings']
    if (doc['adapter_id']!=ActuationStudyAdapter.capabilities.id or doc['adapter_version']!='1.0.0' or
        doc['operation']!='actuation_study' or set(s)!={'source_mass','definition','plan','review_confirmed'} or s['review_confirmed'] is not True):
        raise ValueError('Unsupported captured study request')
    expected=captured_study_request(s['source_mass'],s['definition'],s['plan'],confirmed=True).to_document()
    if any(doc[k]!=expected[k] for k in doc if k not in ('request_id','created_at')):
        raise ValueError('Study context differs from frozen source')
    return s


class ActuationStudyAdapter:
    capabilities=AdapterCapabilities('prism.actuation-study','1.0.0',('actuation_study',),
        setting_types=(('source_mass','object'),('definition','object'),('plan','object'),('review_confirmed','boolean')),
        required_settings=('source_mass','definition','plan','review_confirmed'))
    def availability(self):return {'available':True,'reason':'Bounded captured actuator candidate study'}
    def execute(self,request,directory):return self.execute_job(request,directory,None)
    def execute_job(self,request,directory,context):
        s=inputs(request);root=Path(directory)
        study=run_study(s['source_mass'],s['definition'],s['plan'],root/'study',confirmed=True,context=context)
        if context is not None:context.checkpoint()
        artifacts=[{'id':str(uuid4()),'path':p.relative_to(root).as_posix(),'media_type':'text/csv' if p.suffix=='.csv' else 'application/json','sha256':_hash(p)}
                   for p in sorted((root/'study').rglob('*')) if p.is_file()]
        return result_document(request,'succeeded',quantities=summary_quantities(study),artifacts=artifacts,
            warnings=[WARNING])
    def verify_cached_run(self,directory):return read_study_run(directory)


def summary_quantities(study):
    return {'case_count':quantity(len(study['cases']),'1'),
            'feasible_count':quantity(len(study['ranking']),'1'),
            'failed_count':quantity(sum(c['status']=='failed' for c in study['cases']),'1')}


def read_study_run(directory):
    root=Path(directory).resolve();request=AnalysisRequest.from_document(read_json(root/'request.json'));s=inputs(request)
    result=read_json(root/'result.json');validate_result(result,request,root)
    if result['status']!='succeeded':raise ValueError('Study job did not succeed')
    summaries=[root/a['path'] for a in result['artifacts'] if Path(a['path']).name=='study.json']
    if len(summaries)!=1:raise ValueError('Missing or ambiguous study summary')
    study=inspect_study(summaries[0].parent)
    if (study['source_mass']!=s['source_mass'] or study['definition']!=s['definition'] or study['plan']!=s['plan'] or
        result['quantities']!=summary_quantities(study) or result['warnings']!=[WARNING]):
        raise ValueError('Study job differs from captured input semantics')
    tracked={str((root/a['path']).resolve()) for a in result['artifacts']}
    actual={str(p.resolve()) for p in summaries[0].parent.rglob('*') if p.is_file()}
    if tracked!=actual:raise ValueError('Study job contains untracked or missing evidence')
    return {'status':'verified','directory':str(root),'request':request.to_document(),'result':result,'study':study}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('source','definition','plan','output','inspect','retain','project'):p.add_argument('--'+name,type=Path)
    p.add_argument('--confirm-inputs',action='store_true');a=p.parse_args(argv)
    if a.inspect:
        if any((a.source,a.definition,a.plan,a.output,a.retain,a.project,a.confirm_inputs)):p.error('Inspect accepts only a run folder')
    elif a.retain:
        if not a.project or any((a.source,a.definition,a.plan,a.output,a.confirm_inputs)):p.error('Retain requires a run and project only')
    elif not all((a.source,a.definition,a.plan,a.output,a.confirm_inputs)) or a.project:p.error('Run requires source, definition, plan, output and confirmation')
    try:
        if a.inspect:doc=read_study_run(a.inspect);out={'status':doc['status']}
        elif a.retain:
            from .analysis_history import archive_analysis
            from .integrated.model import load_project
            read_study_run(a.retain);_,identifier=archive_analysis(load_project(a.project),a.project,a.retain)
            out={'status':'retained','reference_id':identifier}
        else:
            from .workspace import ProjectWorkspace
            from .transaction_paths import require_new_paths
            require_new_paths(a.output)
            workspace=ProjectWorkspace(a.output)
            try:
                job=workspace.submit_actuation_study(a.source,read_json(a.definition),read_json(a.plan),confirmed=True)
                result=job.wait().to_document();out={'status':result['status'],'directory':str(job.directory)}
            finally:workspace.close()
        print(json.dumps(out));return 0 if out['status'] in ('verified','retained','succeeded') else 1
    except (OSError,ValueError,ArithmeticError,RuntimeError,KeyError,TypeError) as e:
        print(json.dumps({'status':'failed','error':str(e)}));return 1


if __name__=='__main__':raise SystemExit(main())
