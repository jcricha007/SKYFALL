"""Self-contained comparisons of verified Phase 6 captures; no live design reads."""
from copy import deepcopy
import csv
import hashlib
import io
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .analysis_contracts import AdapterCapabilities, AnalysisRequest, quantity, result_document, validate_result
from .analysis_history import _relative
from .mission_performance import read_mission_run
from .performance_cases import read_performance_run

FORMAT = 'prism-performance-comparison'
MAX_CAPTURE_BYTES = 32*1024*1024
READERS = {'prism.performance-cases': read_performance_run, 'prism.mission-performance': read_mission_run}


def _json(text):
    def unique(pairs):
        out = {}
        for key, value in pairs:
            if key in out: raise ValueError('Duplicate captured JSON key: '+key)
            out[key] = value
        return out
    return json.loads(text, object_pairs_hook=unique)


def _reader(request):
    if request.get('adapter_id') not in READERS:
        raise ValueError('Comparison requires a captured performance-cases or mission-performance run')
    return READERS[request['adapter_id']]


def capture_run(directory):
    """Copy bounded UTF-8 source bytes once, then verify that exact private copy."""
    root = Path(directory).expanduser().resolve()
    files, size = {}, 0
    def read(name):
        nonlocal size
        with _relative(root, name).open('rb') as stream:
            data = stream.read(MAX_CAPTURE_BYTES-size+1)
        size += len(data)
        if size > MAX_CAPTURE_BYTES: raise ValueError('Source capture exceeds 32 MiB')
        files[name] = data.decode('utf-8')
    read('request.json'); read('result.json')
    request, result = _json(files['request.json']), _json(files['result.json'])
    _reader(request)
    if not isinstance(result.get('artifacts'), list) or len(result['artifacts']) != 2:
        raise ValueError('Source requires its two canonical JSON/CSV artifacts')
    for artifact in result['artifacts']:
        name = artifact['path']
        if name in files: raise ValueError('Duplicate captured source path')
        read(name)
    capture = {'schema_version':1, 'files':files,
               'pins':{name:hashlib.sha256(text.encode('utf-8')).hexdigest() for name,text in files.items()}}
    verify_capture(capture)
    return capture


def verify_capture(capture):
    if (not isinstance(capture,dict) or set(capture)!={'schema_version','files','pins'} or
            type(capture['schema_version']) is not int or capture['schema_version']!=1 or
            not isinstance(capture['files'],dict) or not isinstance(capture['pins'],dict) or
            set(capture['files'])!=set(capture['pins']) or len(capture['files'])!=4 or
            not {'request.json','result.json'}<=set(capture['files'])):
        raise ValueError('Unsupported embedded source capture')
    size = 0
    with TemporaryDirectory(prefix='prism-performance-capture-') as folder:
        root = Path(folder)
        for name,text in capture['files'].items():
            if not isinstance(text,str): raise ValueError('Source capture must contain UTF-8 text')
            data = text.encode('utf-8'); size += len(data)
            if size>MAX_CAPTURE_BYTES: raise ValueError('Source capture exceeds 32 MiB')
            if hashlib.sha256(data).hexdigest()!=capture['pins'][name]: raise ValueError('Embedded source checksum mismatch')
            path = _relative(root,name)
            if path==root: raise ValueError('Invalid embedded source path')
            path.parent.mkdir(parents=True,exist_ok=True); path.write_bytes(data)
            if name.endswith('.json'): _json(text)
        request, result = _json(capture['files']['request.json']), _json(capture['files']['result.json'])
        reader = _reader(request)
        if (not isinstance(result.get('artifacts'),list) or len(result['artifacts'])!=2 or
                set(capture['files'])!={'request.json','result.json',*[x['path'] for x in result['artifacts']]}):
            raise ValueError('Embedded artifacts disagree with source capture')
        try: return reader(root)
        except ArithmeticError as exc: raise ValueError('Captured source arithmetic is not representable') from exc


def make_comparison_request(left, right):
    captures = [capture_run(x) if isinstance(x,(str,Path)) else deepcopy(x) for x in (left,right)]
    details = [verify_capture(x) for x in captures]
    source = deepcopy(details[0]['request'])
    source.update(request_id=str(uuid4()), adapter_id=PerformanceComparisonAdapter.capabilities.id,
        adapter_version=PerformanceComparisonAdapter.capabilities.version, operation='performance_comparison',
        settings={'left_capture':captures[0], 'right_capture':captures[1]})
    request = AnalysisRequest.from_document(source)
    assess_comparison(request)
    return request


def quantity_delta(left, right, *, blocked=None):
    if blocked: return {'status':'not_comparable','reason':blocked}
    if left is None or right is None: return {'status':'not_comparable','reason':'quantity_missing'}
    if left.get('unit')!=right.get('unit') or left.get('frame')!=right.get('frame'):
        return {'status':'not_comparable','reason':'unit_or_frame_mismatch'}
    a,b = left['value'], right['value']
    if isinstance(a,list)!=isinstance(b,list) or isinstance(a,list) and len(a)!=len(b):
        return {'status':'not_comparable','reason':'shape_mismatch'}
    delta = [y-x for x,y in zip(a,b)] if isinstance(a,list) else b-a
    if not all(math.isfinite(x) for x in (delta if isinstance(delta,list) else [delta])):
        return {'status':'not_comparable','reason':'numeric_overflow'}
    return {'status':'compared','quantity':{**deepcopy(left),'value':delta}}


def _source(details, capture):
    request, report = details['request'], details['report']
    return {'request_id':request['request_id'], 'project_id':request['project_id'],
        'configuration':deepcopy(report['configuration']), 'adapter_id':request['adapter_id'],
        'adapter_version':request['adapter_version'], 'operation':request['operation'],
        'input_fingerprint':AnalysisRequest.from_document(request).input_fingerprint,
        'screening_status':report['screening_status'], 'completion':report.get('completion'),
        'source_file_pins':deepcopy(capture['pins']), 'reference_geometry':deepcopy(report['reference_geometry']),
        'aerodynamic_model':deepcopy(report['aerodynamic_model']), 'operating_map':deepcopy(report['operating_map']),
        'quantities':deepcopy(report['quantities']), 'warnings':deepcopy(report['warnings'])}


def _rows(report):
    if 'segments' in report:
        return {row['id']:{'id':row['id'],'name':row['name'],'status':row['status'],
            'conditions':{key:row[key] for key in ('duration_s','altitude_m','speed_m_s')},
            'quantities':deepcopy(row['quantities']), 'checks':deepcopy(row['checks']),
            'completion':row['status'], 'stop_reason':row['stop_reason']} for row in report['segments']}
    return {row['id']:{'id':row['id'],'name':row['name'],'status':row['performance']['status'],
        'conditions':deepcopy(row['conditions']), 'quantities':{**deepcopy(row['quantities']),**deepcopy(row['performance']['quantities'])},
        'checks':deepcopy(row['performance']['checks']),
        'aerodynamic_status':row['performance']['aerodynamic_status'],
        'propulsion_status':row['performance']['propulsion_status']} for row in report['cases']}


def _coefficient_basis(model, geometry, *, source=False):
    return (model['reference_area_m2'],model['force_basis']) if source and model['model']=='tabulated_total_drag' else (geometry['area_m2'],'whole_aircraft_wind_axes')


def _deltas(a,b,left,right,*,blocked=None,required=()):
    deltas = {}
    for name in sorted(set(a)|set(b)|set(required)):
        reason = blocked
        if reason is None and 'coefficient' in name:
            is_source = name.startswith('source_')
            if _coefficient_basis(left['aerodynamic_model'],left['reference_geometry'],source=is_source)!=_coefficient_basis(right['aerodynamic_model'],right['reference_geometry'],source=is_source):
                reason = 'reference_basis_changed'
        deltas[name] = quantity_delta(a.get(name),b.get(name),blocked=reason)
    return deltas


def assess_comparison(request, *, checkpoint=None):
    document = request.to_document()
    if (document['adapter_id']!=PerformanceComparisonAdapter.capabilities.id or
            document['adapter_version']!=PerformanceComparisonAdapter.capabilities.version or
            document['operation']!='performance_comparison' or
            set(document['settings'])!={'left_capture','right_capture'}):
        raise ValueError('Incompatible performance comparison request')
    sources = []
    for index,side in enumerate(('left','right')):
        if checkpoint: checkpoint(.1+.25*index,'Verifying embedded '+side+' source')
        sources.append(verify_capture(document['settings'][side+'_capture']))
    a,b = sources
    for field in ('project_id','adapter_id','adapter_version','operation'):
        if a['request'][field]!=b['request'][field]: raise ValueError('Comparison sources require the same '+field)
    # The outer contract is anchored to the frozen left capture, never live state.
    for field in ('project_id','configuration_id','source_revision','aircraft','geometry','operating_conditions','parameter_convention'):
        if document.get(field)!=a['request'].get(field): raise ValueError('Comparison context disagrees with left capture: '+field)
    left,right = [x['report'] for x in sources]
    mission = a['request']['adapter_id']=='prism.mission-performance'
    first,second = _rows(left),_rows(right)
    rows = []
    keys = list(dict.fromkeys([*first,*second]))
    for index,identifier in enumerate(keys):
        if checkpoint: checkpoint(.6+.2*index/max(1,len(keys)),'Comparing captured row')
        x,y = first.get(identifier),second.get(identifier)
        row = {'id':identifier,'left':deepcopy(x),'right':deepcopy(y),'conditions_match':None,
               'delta_basis':None,'quantity_deltas':{}}
        if x is None or y is None:
            row['comparison'] = 'right_only' if x is None else 'left_only'
        else:
            row['conditions_match'] = x['conditions']==y['conditions']
            row['delta_basis'] = 'matched_conditions' if row['conditions_match'] else 'captured_scenario_difference'
            blocked = 'segment_not_completed' if mission and (x['completion']!='completed' or y['completion']!='completed') else None
            required = () if mission else ('allowed_drag','lower_thrust_margin')
            row['quantity_deltas'] = _deltas(x['quantities'],y['quantities'],left,right,blocked=blocked,required=required)
            row['comparison'] = ('incomplete' if blocked or any(d['status']!='compared' for d in row['quantity_deltas'].values()) else
                'same' if x==y else 'different')
        rows.append(row)
    complete = (left['completion']==right['completion']=='completed') if mission else all(
        report['coverage']['joint_cases']==report['coverage']['total_cases'] for report in (left,right))
    aligned = set(first)==set(second)
    summary = _deltas(left['quantities'],right['quantities'],left,right,
        blocked='partial_source_coverage' if not complete else 'row_alignment_changed' if not aligned else None)
    inputs_match = AnalysisRequest.from_document(a['request']).input_fingerprint==AnalysisRequest.from_document(b['request']).input_fingerprint
    counts = {state:sum(x['comparison']==state for x in rows) for state in ('same','different','incomplete','left_only','right_only')}
    outcome = ('incomplete' if not complete or any(counts[x] for x in ('incomplete','left_only','right_only')) else
               'same' if inputs_match and counts['same']==len(rows) and left['quantities']==right['quantities'] else 'different')
    report = {'format':FORMAT,'format_version':1,'input_fingerprint':request.input_fingerprint,
        'project_id':document['project_id'],'configuration':deepcopy(left['configuration']),
        'comparison_scope':'captured_missions' if mission else 'captured_performance_cases',
        'alignment':'stable_segment_id' if mission else 'stable_case_id','delta_direction':'right_minus_left',
        'comparison':outcome,'inputs_match':inputs_match,'source_coverage_complete':complete,
        'row_alignment_complete':aligned,
        'left':_source(a,document['settings']['left_capture']),'right':_source(b,document['settings']['right_capture']),
        'rows':rows,'counts':counts,'summary_deltas':summary,
        'quantities':{'matched_row_count':quantity(sum(x['left'] is not None and x['right'] is not None for x in rows),'1'),
                      'unmatched_row_count':quantity(counts['left_only']+counts['right_only'],'1')},
        'engineering_validity':'not_assessed','warnings':[
            'Deltas mean right minus left. Stable IDs align rows; names and row order do not define identity. Different configurations within the same project may be compared.',
            'Changed conditions are labelled captured scenario differences. Source inputs, aerodynamic/propulsion assumptions and both reference geometries remain explicit; no normalized design ranking is inferred.',
            'Missing quantities remain unavailable. Changed coefficient reference areas/bases suppress coefficient deltas. Partial missions suppress aggregate/unfinished-segment deltas; incomplete case coverage or unmatched row IDs suppress aggregate deltas.',
            'Embedded original source files are checksum-pinned and semantically recomputed. Verification does not need live geometry or original folders and does not qualify physical source data.',
            'Comparison equality/differences and completed jobs are separate from captured screening margins, mission feasibility, engineering qualification and current design freshness. No design parameters are applied.']}
    json.dumps(report,allow_nan=False)
    return report


def comparison_csv(report):
    stream=io.StringIO(newline='');writer=csv.writer(stream)
    writer.writerow(['scope','row_id','left_name','right_name','comparison','conditions_match','delta_basis','quantity','status','reason',
        'unit','frame','left_unit','right_unit','left_frame','right_frame','left','right','right_minus_left'])
    entries=[('summary','',report['left'],report['right'],report['comparison'],None,'captured_scenario_totals',report['summary_deltas'])]
    entries += [('row',row['id'],row['left'],row['right'],row['comparison'],row['conditions_match'],row['delta_basis'],row['quantity_deltas']) for row in report['rows']]
    for scope,identifier,a,b,status,conditions,basis,deltas in entries:
        for name in sorted(deltas) or ['']:
            d=deltas.get(name,{'status':'not_comparable','reason':'row_unmatched'});q=d.get('quantity',{})
            def value(side):
                v=(side or {}).get('quantities',{}).get(name,{}).get('value','')
                return json.dumps(v) if isinstance(v,list) else v
            delta=q.get('value','');delta=json.dumps(delta) if isinstance(delta,list) else delta
            lq=(a or {}).get('quantities',{}).get(name,{})
            rq=(b or {}).get('quantities',{}).get(name,{})
            writer.writerow([scope,identifier,(a or {}).get('name',''),(b or {}).get('name',''),status,
                '' if conditions is None else conditions,basis or '',name,d['status'],d.get('reason',''),q.get('unit',''),q.get('frame',''),
                lq.get('unit',''),rq.get('unit',''),lq.get('frame',''),rq.get('frame',''),value(a),value(b),delta])
    return stream.getvalue()


class PerformanceComparisonAdapter:
    capabilities=AdapterCapabilities('prism.performance-comparison','1.0.0',('performance_comparison',),
        setting_types=(('left_capture','object'),('right_capture','object')),required_settings=('left_capture','right_capture'),
        output_quantities=(('matched_row_count','1'),('unmatched_row_count','1')))

    def availability(self): return {'available':True,'reason':'Built-in verified historical Phase 6 comparison'}
    def execute(self,request,directory): return self._write(request,directory)
    def execute_job(self,request,directory,context): return self._write(request,directory,checkpoint=context.progress)
    @staticmethod
    def verify_cached_run(directory): read_comparison_run(directory)
    @staticmethod
    def _write(request,directory,*,checkpoint=None):
        report=assess_comparison(request,checkpoint=checkpoint);root=Path(directory)
        (root/'performance-comparison.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        (root/'performance-comparison.csv').write_bytes(comparison_csv(report).encode('utf-8'))
        artifacts=[{'id':str(uuid4()),'path':name,'media_type':media,'sha256':hashlib.sha256((root/name).read_bytes()).hexdigest()}
            for name,media in [('performance-comparison.json','application/json'),('performance-comparison.csv','text/csv')]]
        if checkpoint: checkpoint(.9,'Captured comparison and CSV written')
        return result_document(request,'succeeded',quantities=report['quantities'],artifacts=artifacts,warnings=report['warnings'])


def read_comparison_run(directory):
    root=Path(directory).expanduser().resolve()
    request=AnalysisRequest.from_document(_json((root/'request.json').read_text(encoding='utf-8')))
    result=_json((root/'result.json').read_text(encoding='utf-8'));validate_result(result,request,root)
    if result['status']!='succeeded': raise ValueError('Performance comparison did not succeed: '+result['status'])
    paths={}
    for name in ('performance-comparison.json','performance-comparison.csv'):
        matches=[x['path'] for x in result['artifacts'] if Path(x['path']).name==name]
        if len(matches)!=1: raise ValueError('Missing or ambiguous comparison artifact: '+name)
        paths[name]=_relative(root,matches[0])
    report=_json(paths['performance-comparison.json'].read_text(encoding='utf-8'))
    if (report!=assess_comparison(request) or result['quantities']!=report['quantities'] or result['warnings']!=report['warnings'] or
            paths['performance-comparison.csv'].read_bytes()!=comparison_csv(report).encode('utf-8')):
        raise ValueError('Performance comparison disagrees with captured inputs')
    return {'status':'verified','directory':str(root),'request':request.to_document(),'result':result,'report':report}


def format_comparison(report):
    lines=[f"Captured comparison: {report['comparison']} | {report['comparison_scope']}",
        f"Alignment: {report['alignment']} | right minus left | inputs match: {report['inputs_match']}"]
    for side in ('left','right'):
        s=report[side]
        lines += [f"{side.title()}: {s['configuration']['name']} [{s['configuration']['id']}] | screening {s['screening_status']} | completion {s['completion']}",
                  f"  Aerodynamic definition: {json.dumps(s['aerodynamic_model'],ensure_ascii=False)}",
                  f"  Reference geometry: {s['reference_geometry']}",f"  Source pins: {s['source_file_pins']}"]
    def describe(name,d,a,b):
        first=a.get('quantities',{}).get(name);second=b.get('quantities',{}).get(name);delta=d.get('quantity')
        return f"  {name}: A={first}; B={second}; delta="+(str(delta) if delta else d['reason'])
    lines += ['','Captured scenario totals']+[describe(name,d,report['left'],report['right']) for name,d in report['summary_deltas'].items()]
    for row in report['rows']:
        lines += ['',f"{(row['left'] or row['right'])['name']} [{row['id']}]: {row['comparison']} | {row['delta_basis']}"]
        lines += [f"  Conditions A: {(row['left'] or {}).get('conditions')}",f"  Conditions B: {(row['right'] or {}).get('conditions')}"]
        for name,d in row['quantity_deltas'].items():
            lines.append(describe(name,d,row['left'] or {},row['right'] or {}))
    return '\n'.join(lines+['','Review notes']+report['warnings'])
