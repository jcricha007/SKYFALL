"""Bounded supplied actuator studies with verified case replay and explicit constraints."""
from copy import deepcopy
import argparse
import csv
import itertools
import io
import json
import math
from pathlib import Path

from .analysis_adapters import execute_adapter
from .force_actuation import validate_force_actuated_definition
from .six_dof import SixDOFAdapter, captured_six_dof_request, read_six_dof_run, assess_six_dof
from .phase5_cli import read_json, write_new_json
from .transaction_paths import require_new_paths


def validate_plan(plan):
    keys={'force_limit_factors','slew_factors','maximum_attitude_error_rad','maximum_rate_rad_s','maximum_torque_residual_nm'}
    if not isinstance(plan,dict) or set(plan)!=keys:
        raise ValueError('Declare both study axes and all three constraints')
    for key in keys:
        values=plan[key] if key.endswith('factors') else [plan[key]]
        if not isinstance(values,list) or not 1<=len(values)<=8:
            raise ValueError('Study axes require 1–8 values')
        if any(type(v) not in (int,float) or not math.isfinite(v) or v<=0 for v in values):
            raise ValueError('Study values must be finite positive numbers')
        if key.endswith('factors') and (len(set(values))!=len(values) or any(not .1<=v<=10 for v in values)):
            raise ValueError('Unique study factors must be .1 through 10')
    if len(plan['force_limit_factors'])*len(plan['slew_factors'])>16:
        raise ValueError('Study budget is at most 16 cases')
    return deepcopy(plan)


def case_definitions(definition,plan):
    definition=validate_force_actuated_definition(definition);plan=validate_plan(plan)
    for i,(force,slew) in enumerate(itertools.product(plan['force_limit_factors'],plan['slew_factors'])):
        d=deepcopy(definition)
        for c in d['force_actuation']['channels']:
            c['minimum_force_n']*=force;c['maximum_force_n']*=force;c['slew_limit_n_s']*=slew
        yield f'case-{i:03d}',force,slew,d


def metrics(report,plan):
    s=report['samples'][-1]
    values={'attitude_error_rad':s['attitude_error_rad'],'rate_rad_s':math.hypot(*s['body_rate_rad_s']),
            'torque_residual_nm':math.hypot(*s['torque_demand_residual_nm'])}
    feasible=(report['numerics']['status']=='resolved' and
        all(values[k]<=plan['maximum_'+k] for k in values))
    return dict(values,feasible=feasible,numerical_status=report['numerics']['status'])


def ranking(cases):
    return [c['id'] for c in sorted((c for c in cases if c['status']=='succeeded' and c['metrics']['feasible']),
        key=lambda c:(c['metrics']['attitude_error_rad'],c['id']))]


def run_study(source,definition,plan,output,*,confirmed=False,context=None):
    if confirmed is not True:raise ValueError("Confirm reviewed source, allocation, study axes and constraints")
    plan=validate_plan(plan);definition=validate_force_actuated_definition(definition)
    capture=captured_six_dof_request(source,definition,confirmed=True).to_document()['settings']['source_mass']
    root=Path(output).expanduser().resolve();require_new_paths(root);root.mkdir(parents=True)
    cases=[]
    definitions=list(case_definitions(definition,plan))
    for index,(name,force,slew,d) in enumerate(definitions):
        if context is not None:context.checkpoint()
        class CaseContext:
            def checkpoint(self):context.checkpoint()
            def progress(self,fraction,message=''):
                context.progress(.05+.8*(index+fraction)/len(definitions),message)
        class CaseAdapter(SixDOFAdapter):
            def execute(self,request,directory):
                if context is None:return super().execute(request,directory)
                return super().execute_job(request,directory,CaseContext())
        row={'id':name,'force_limit_factor':force,'slew_factor':slew}
        try:
            request=captured_six_dof_request(capture,d,confirmed=True)
            result=execute_adapter(CaseAdapter(),request,root/name).to_document()
            if context is not None:context.checkpoint()
            if result['status']!='succeeded':
                row.update(status='failed',error=result['error']['message'])
            else:
                report=read_six_dof_run(root/name)['report']
                row.update(status='succeeded',metrics=metrics(report,plan))
        except (ValueError,ArithmeticError) as exc:
            row.update(status='failed',error=f'{type(exc).__name__}: {exc}')
        cases.append(row)
        if context is not None:context.progress(.05+.8*(index+1)/len(definitions),name)
    document={'format':'prism-actuation-study','format_version':1,'source_mass':capture,
        'definition':definition,'plan':plan,'cases':cases,'ranking':ranking(cases),
        'objective':'minimum_terminal_attitude_error_among_feasible_cases',
        'engineering_validity':'not_assessed','design_feedback':'not_applied'}
    write_new_json(root/'study.json',document)
    (root/'cases.csv').write_text(study_csv(document),encoding='utf-8',newline='')
    return document



def study_csv(document):
    stream=io.StringIO(newline='')
    writer=csv.writer(stream,lineterminator='\n');writer.writerow(['id','force_limit_factor','slew_factor','status','feasible','attitude_error_rad','rate_rad_s','torque_residual_nm','error'])
    for c in document['cases']:
        m=c.get('metrics',{});writer.writerow([c['id'],c['force_limit_factor'],c['slew_factor'],c['status'],*[m.get(k,'') for k in ('feasible','attitude_error_rad','rate_rad_s','torque_residual_nm')],c.get('error','')])
    return stream.getvalue()

def inspect_study(output):
    root=Path(output).expanduser().resolve();doc=read_json(root/'study.json')
    if (set(doc)!={'format','format_version','source_mass','definition','plan','cases','ranking','objective','engineering_validity','design_feedback'} or
        doc['format']!='prism-actuation-study' or type(doc['format_version']) is not int or doc['format_version']!=1 or
        doc['objective']!='minimum_terminal_attitude_error_among_feasible_cases' or
        doc['engineering_validity']!='not_assessed' or doc['design_feedback']!='not_applied'):
        raise ValueError('Unsupported study contract')
    expected=[]
    for name,force,slew,d in case_definitions(doc['definition'],doc['plan']):
        row={'id':name,'force_limit_factor':force,'slew_factor':slew}
        folder=root/name
        if folder.is_symlink():raise ValueError('Study cases must be owned directories')
        try:
            request=captured_six_dof_request(doc['source_mass'],d,confirmed=True)
            assess_six_dof(request)
        except (ValueError,ArithmeticError) as exc:
            row.update(status='failed',error=f'{type(exc).__name__}: {exc}')
        else:
            run=read_six_dof_run(folder)
            if run['request']['settings']['six_dof_definition']!=d or run['request']['settings']['source_mass']!=doc['source_mass']:
                raise ValueError('Study case differs from captured study inputs')
            row.update(status='succeeded',metrics=metrics(run['report'],doc['plan']))
        expected.append(row)
    if expected!=doc['cases'] or ranking(expected)!=doc['ranking'] or (root/'cases.csv').read_bytes()!=study_csv(doc).encode('utf-8'):
        raise ValueError('Study summary differs from verified case semantics')
    return doc


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path);parser.add_argument('--definition',type=Path)
    parser.add_argument('--plan',type=Path);parser.add_argument('--output',type=Path);parser.add_argument('--inspect',type=Path)
    parser.add_argument('--confirm-inputs',action='store_true')
    args=parser.parse_args(argv)
    if args.inspect and any((args.source,args.definition,args.plan,args.output,args.confirm_inputs)):parser.error('Inspection accepts one study directory')
    if not args.inspect and not all((args.source,args.definition,args.plan,args.output,args.confirm_inputs)):parser.error('Run requires source, definition, plan, output and --confirm-inputs')
    try:
        doc=inspect_study(args.inspect) if args.inspect else run_study(args.source,read_json(args.definition),read_json(args.plan),args.output,confirmed=args.confirm_inputs)
        print(json.dumps({'status':'verified' if args.inspect else 'completed','cases':len(doc['cases']),'ranking':doc['ranking'],'engineering_validity':'not_assessed'}));return 0
    except (OSError,ValueError,ArithmeticError) as exc:
        print(json.dumps({'status':'failed','error':str(exc)}));return 1


if __name__=='__main__':raise SystemExit(main())
