"""Explicitly aligned reference-trace comparisons with retained unmatched samples."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from pathlib import Path

import numpy as np

from .aircraft_definition import _object
from .inspection import inspect_run
from .model import write_json
from .scenario import number

CHANNELS = {'N':'m','E':'m','D':'m','airspeed':'m/s','vN':'m/s','vE':'m/s','vD':'m/s',
            'roll':'rad','pitch':'rad','yaw':'rad','p':'rad/s','q':'rad/s','r':'rad/s',
            'ax':'m/s^2','ay':'m/s^2','az':'m/s^2'}


def default_profile():
    return dict(schema_version=1,kind='redpoint-correlation',reference_kind='synthetic',
        reference_source='Replace with the source, aircraft/configuration and measurement uncertainty',
        frame='NED at simulation home; attitude radians; body forward/right/down',
        measurement_time_column='t',measurement_time_offset_s=0.,max_interpolation_gap_s=.2,
        min_samples=20,max_unmatched_fraction=0.,channels={
            'airspeed':dict(measurement_column='airspeed',scale_to_si=1.,offset_si=0.,
                            max_abs_limit=1.,rms_limit=.5)})


def validate_profile(p):
    _object(p,'correlation profile',default_profile().keys(),('coverage','aircraft_sha256'))
    if 'aircraft_sha256' in p:
        pin=p['aircraft_sha256']
        if not isinstance(pin,str) or len(pin)!=64 or any(c not in '0123456789abcdef' for c in pin):
            raise ValueError('Declare the exact frozen aircraft SHA-256 for correlation')
    if type(p['schema_version']) is not int or p['schema_version']!=1 or p['kind']!='redpoint-correlation':raise ValueError('Unsupported correlation profile')
    if p['reference_kind'] not in ('measured','synthetic','simulation'):raise ValueError('Declare the reference kind')
    for key in ('reference_source','measurement_time_column'):
        if not isinstance(p[key],str) or not p[key].strip():raise ValueError(f'{key} is required')
    if p['frame']!=default_profile()['frame']:raise ValueError('Convert reference coordinates to the declared NED/body convention')
    number(p['measurement_time_offset_s'],'Measured clock offset',-1e9,1e9)
    number(p['max_interpolation_gap_s'],'Interpolation gap',1e-6,10)
    number(p['max_unmatched_fraction'],'Unmatched fraction',0,.5)
    if type(p['min_samples']) is not int or not 2<=p['min_samples']<=1_000_000:raise ValueError('Invalid minimum sample count')
    if not isinstance(p['channels'],dict) or not p['channels'] or p['channels'].keys()-CHANNELS.keys():
        raise ValueError('Choose supported truth channels')
    for name,c in p['channels'].items():
        _object(c,name,('measurement_column','scale_to_si','offset_si','max_abs_limit','rms_limit'),('uncertainty',))
        if 'uncertainty' in c:
            u=c['uncertainty'];_object(u,'measurement uncertainty',('standard_uncertainty_si','coverage_factor','source'))
            number(u['standard_uncertainty_si'],'Standard uncertainty',0)
            number(u['coverage_factor'],'Coverage factor',1,10)
            if not isinstance(u['source'],str) or not u['source'].strip() or len(u['source'])>4000:
                raise ValueError('Measurement uncertainty source is required')
        if not isinstance(c['measurement_column'],str) or not c['measurement_column'].strip():raise ValueError('Measurement column is required')
        number(c['scale_to_si'],'Conversion scale')
        if c['scale_to_si']==0:raise ValueError('Conversion scale cannot be zero')
        number(c['offset_si'],'Conversion offset')
        number(c['max_abs_limit'],'Peak error budget',0)
        number(c['rms_limit'],'RMS error budget',0)
    if 'coverage' in p:
        coverage=p['coverage']
        _object(coverage,'correlation coverage',('minimum_duration_s','reference_ranges_si'))
        number(coverage['minimum_duration_s'],'Minimum covered duration',1e-6,86400)
        ranges=coverage['reference_ranges_si']
        if not isinstance(ranges,dict) or set(ranges)-set(p['channels']):
            raise ValueError('Coverage ranges require selected channels')
        for name,bounds in ranges.items():
            if not isinstance(bounds,list) or len(bounds)!=2:raise ValueError('Coverage requires [lower, upper] SI bounds')
            for bound in bounds:number(bound,'Coverage bound')
            if bounds[0]>=bounds[1]:raise ValueError('Coverage lower bound must precede upper bound')
    return p


def _trace(path,time_column,columns):
    path=Path(path)
    if path.stat().st_size>100_000_000:raise ValueError('Trace exceeds 100 MB')
    raw=path.read_bytes()
    reader=csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    if len(set(reader.fieldnames or []))!=len(reader.fieldnames or []):raise ValueError('Duplicate CSV columns')
    if not {time_column,*columns}.issubset(reader.fieldnames or []):raise ValueError('Trace lacks selected columns')
    rows=[]
    for row in reader:
        if len(rows)>=1_000_000:raise ValueError('Trace exceeds one million samples')
        values=[float(row[key]) for key in (time_column,*columns)]
        if not all(math.isfinite(x) for x in values):raise ValueError('Trace contains nonfinite values')
        if rows and values[0]<=rows[-1][0]:raise ValueError('Trace time must increase strictly in seconds')
        rows.append(values)
    if len(rows)<2:raise ValueError('Trace needs at least two samples')
    return raw,np.array(rows)


def engineering_review(profile,manifest,report):
    """Review prerequisites, not a certificate of measurement or aircraft accuracy."""
    reasons=[]
    pin=profile.get('aircraft_sha256')
    if not pin or pin!=manifest.get('aircraft_sha256'):
        reasons.append('Bind the predeclared comparison to the exact frozen aircraft SHA-256.')
    if profile['reference_kind']!='measured':
        reasons.append('Provide measured aircraft data; synthetic/simulation agreement is not flight validation.')
    if report.get('status')!='passed':reasons.append('The declared trace comparison has not passed.')
    missing=[name for name,spec in profile['channels'].items() if 'uncertainty' not in spec]
    if missing:reasons.append('Declare measurement uncertainty for: '+', '.join(sorted(missing)))
    coverage=profile.get('coverage',{})
    missing=sorted(set(profile['channels'])-set(coverage.get('reference_ranges_si',{})))
    if missing or report.get('coverage',{}).get('status')!='passed':
        reasons.append('Pass predeclared duration and range coverage for every compared channel.')
    return dict(status='blocked' if reasons else 'ready-for-engineering-review',
        blockers=reasons,aircraft_sha256=manifest.get('aircraft_sha256'),
        aircraft_accuracy='unvalidated',scope='Only the named channels and declared measured ranges; '
        'human review of measurement authenticity, configuration, calibration and full-envelope coverage remains required.')


def compare_run(run,measurement,profile,output):
    validate_profile(profile)
    run,measurement,output=Path(run),Path(measurement),Path(output)
    inspection=inspect_run(run)
    if not inspection['consistent'] or inspection['state'] in ('prepared','failed'):
        raise ValueError('Choose a consistent, completed/stopped REDPOINT recording')
    manifest=(run/'run.json').read_bytes()
    manifest_data=json.loads(manifest)
    if 'aircraft_sha256' in profile and profile['aircraft_sha256']!=manifest_data.get('aircraft_sha256'):
        raise ValueError('Correlation aircraft identity differs from the frozen run')
    channels=list(profile['channels'])
    truth_raw,truth=_trace(run/'truth.csv','t',channels)
    reference_raw,reference=_trace(measurement,profile['measurement_time_column'],
                                  [profile['channels'][key]['measurement_column'] for key in channels])
    target=reference[:,0]-profile['measurement_time_offset_s']
    times=truth[:,0]
    right=np.searchsorted(times,target,side='left')
    index=np.clip(right,1,len(times)-1)
    # Subtracting a clock offset can round an endpoint by a few ulps. One ns
    # only handles that numeric boundary; it is not a fitted alignment tolerance.
    exact=np.minimum(np.abs(times[np.minimum(right,len(times)-1)]-target),
                     np.abs(times[np.maximum(right-1,0)]-target))<=1e-9
    match=(target>=times[0]-1e-9) & (target<=times[-1]+1e-9) & (
        exact | ((times[index]-times[index-1])<=profile['max_interpolation_gap_s']))
    count=int(np.sum(match));unmatched=int(len(match)-count)
    report=dict(schema_version=1,kind='redpoint-correlation-result',status='inconclusive',
        aircraft_accuracy='unvalidated',profile=profile,matched_samples=count,unmatched_samples=unmatched,
        source_run=str(run.resolve()),reference_file=str(measurement.resolve()),channels={},
        input_sha256={name:hashlib.sha256(raw).hexdigest() for name,raw in
            (('run.json',manifest),('truth.csv',truth_raw),('reference.csv',reference_raw))},
        limitations=['Reference kind is user-declared; authenticity is not verified.',
                     'A passing trace comparison does not qualify the full aircraft envelope.',
                     'Clock alignment and error budgets are declared, never fitted to minimize errors.'])
    output.mkdir(parents=True,exist_ok=False)
    (output/'reference.csv').write_bytes(reference_raw)
    (output/'simulation-truth.csv').write_bytes(truth_raw)
    (output/'source-run.json').write_bytes(manifest)
    write_json(output/'correlation.json',report)
    try:
        residual_rows=[]
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        fig=Figure(figsize=(10,max(3,2.6*len(channels))));FigureCanvasAgg(fig)
        results=[]
        for col,name in enumerate(channels,1):
            spec=profile['channels'][name]
            simulated=truth[:,col]
            if name in ('roll','pitch','yaw'):simulated=np.unwrap(simulated)
            predicted=np.interp(target,times,simulated)
            observed=reference[:,col]*spec['scale_to_si']+spec['offset_si']
            residual=predicted-observed
            if name in ('roll','pitch','yaw'):residual=(residual+math.pi)%(2*math.pi)-math.pi
            if not np.all(np.isfinite(observed)) or not np.all(np.isfinite(residual)):
                raise ValueError('Conversion or residual overflow')
            valid=residual[match]
            rms=float(np.sqrt(np.mean(valid**2))) if count else None
            peak=float(np.max(np.abs(valid))) if count else None
            uncertainty=spec.get('uncertainty')
            expanded=0 if uncertainty is None else uncertainty['standard_uncertainty_si']*uncertainty['coverage_factor']
            if not math.isfinite(expanded):raise ValueError('Expanded uncertainty overflow')
            passed=count>0 and peak+expanded<=spec['max_abs_limit'] and rms+expanded<=spec['rms_limit']
            report['channels'][name]=dict(unit=CHANNELS[name],rms_error=rms,max_abs_error=peak,
                                         uncertainty=uncertainty,expanded_uncertainty_si=expanded if uncertainty else None,
                                         acceptance_rule='absolute residual plus expanded uncertainty within declared budget' if uncertainty else 'residual only; uncertainty not assessed',
                                         observed_reference_range_si=[float(np.min(observed[match])),float(np.max(observed[match]))] if count else None,
                                         status='passed' if passed else 'failed' if count else 'inconclusive')
            results.append(passed)
            for i,t in enumerate(target):
                residual_rows.append([reference[i,0],t,name,'matched' if match[i] else 'unmatched',
                                      observed[i],predicted[i] if match[i] else '',residual[i] if match[i] else ''])
            ax=fig.add_subplot(len(channels),1,col)
            ax.plot(times,truth[:,col],label='simulation truth')
            ax.plot(target[match],observed[match],'.',markersize=2,label='reference (aligned)')
            ax.set(xlabel='Simulation time (s)',ylabel=f'{name} ({CHANNELS[name]})');ax.grid(True);ax.legend(fontsize=8)
        with (output/'residuals.csv').open('x',newline='') as stream:
            writer=csv.writer(stream);writer.writerow(['reference_t','simulation_t','channel','status','reference_si','predicted_si','residual_si'])
            writer.writerows(residual_rows)
        fig.tight_layout();fig.savefig(output/'correlation.png',dpi=120)
        span=float(target[match][-1]-target[match][0]) if count else 0.
        coverage=profile.get('coverage')
        report['coverage']=dict(status='not_declared',matched_duration_s=span,reference_ranges_si={})
        coverage_pass=True
        if coverage is not None:
            coverage_pass=span>=coverage['minimum_duration_s']
            for name,bounds in coverage['reference_ranges_si'].items():
                observed=report['channels'][name]['observed_reference_range_si']
                covered=observed is not None and observed[0]<=bounds[0] and observed[1]>=bounds[1]
                report['coverage']['reference_ranges_si'][name]=dict(required=bounds,observed=observed,covered=covered)
                coverage_pass=coverage_pass and covered
            report['coverage']['status']='passed' if coverage_pass else 'inconclusive'
        if coverage_pass and count>=profile['min_samples'] and unmatched/len(match)<=profile['max_unmatched_fraction']:
            report['status']='passed' if all(results) else 'failed'
        # Detect changes during comparison; source inputs themselves are never rewritten.
        for path,raw in ((run/'run.json',manifest),(run/'truth.csv',truth_raw),(measurement,reference_raw)):
            if path.read_bytes()!=raw:raise ValueError('Input changed during correlation')
        report['engineering_review']=engineering_review(profile,manifest_data,report)
        return report
    except Exception as exc:
        report.update(status='failed',error=str(exc));raise
    finally:write_json(output/'correlation.json',report)
