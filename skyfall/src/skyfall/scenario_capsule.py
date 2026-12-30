"""Fresh scenario capsules and replayable bounded completion evidence."""
from hashlib import sha256
import json
import math
import os
from pathlib import Path, PurePosixPath
import stat
from .scenario_admission import ScenarioAdmission, admit_scenario, encoded
from .scoped_inspection import _object

MAX_FILE = 64*1024**2
MAX_TOTAL = 128*1024**2


def local(path):
    path=Path(path).absolute()
    if '..' in path.parts:raise ValueError('Parent traversal unsupported')
    if str(path).startswith(('\\\\','//')) or (os.name=='nt' and any(':' in p for p in path.parts[1:])):
        raise ValueError('Local ordinary paths required')
    for part in (path,*path.parents):
        # Inspect each component once without following it, including dangling links.
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400:
            raise ValueError('Links and reparse points are not admitted')
    return path


def read(path,limit=1024**2):
    path=local(path);before=path.stat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or before.st_size>limit:
        raise ValueError('Regular single-link bounded file required')
    # Output files often hold only a few bytes. Avoid reserving the full
    # inventory limit for each one during both receipt verification passes.
    with path.open('rb') as stream:raw=stream.read(before.st_size+1)
    after=path.stat()
    if len(raw)!=before.st_size or (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns)!=(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns):
        raise ValueError('Source changed or exceeded bound')
    return raw


def once(path,raw):
    path=local(path)
    if path.exists():
        if read(path,max(len(raw),1024**2)) != raw:raise ValueError('Existing evidence differs; no overwrite')
    else:
        with path.open('xb') as stream:stream.write(raw)


def stage(admission,destination,checkpoint=lambda:None):
    if type(admission) is not ScenarioAdmission:raise ValueError('Native admission required')
    request=_object(admission.request)
    if admit_scenario(admission.source,operation=request['operation']) != admission:
        raise ValueError('Admission content differs')
    root=local(destination);local(root.parent)
    checkpoint();root.mkdir(exist_ok=False)
    (root/'inputs').mkdir();(root/'outputs').mkdir()
    for name,raw in [('inputs/scenario.json',admission.source),('request.json',admission.request),('admission.json',admission.admission)]:
        checkpoint();once(root/name,raw)
    return {name:sha256(raw).hexdigest() for name,raw in [('inputs/scenario.json',admission.source),('request.json',admission.request),('admission.json',admission.admission)]}


def inventory(root,checkpoint=lambda:None):
    root=local(root);result={};total=0;entries=0
    for folder,dirs,files in os.walk(root,followlinks=False):
        local(folder)
        if len(Path(folder).relative_to(root).parts)>12:raise ValueError('Output depth bound exceeded')
        entries+=len(dirs)+len(files)
        if entries>1024:raise ValueError('Output inventory bound exceeded')
        for name in dirs:local(Path(folder)/name)
        for name in files:
            checkpoint();p=Path(folder)/name;raw=read(p,MAX_FILE);total+=len(raw)
            if total>MAX_TOTAL:raise ValueError('Output total bound exceeded')
            result[p.relative_to(root).as_posix()]=sha256(raw).hexdigest()
    return result


def build_receipt(root,terminal,*,expected_admission_sha256,expected_runtime_sha256,checkpoint=lambda:None):
    root=local(root)
    if sha256(read(root/'admission.json')).hexdigest()!=expected_admission_sha256 or sha256(read(root/'runtime.json',4*1024**2)).hexdigest()!=expected_runtime_sha256:
        raise ValueError('Captured admission/runtime changed')
    request=_object(read(root/'request.json'));source=read(root/'inputs/scenario.json')
    admitted=admit_scenario(source,operation=request['operation'])
    if admitted.request!=read(root/'request.json') or admitted.admission!=read(root/'admission.json'):
        raise ValueError('Captured request changed')
    if type(terminal) is not dict or terminal.get('cleanup_verified') is not True:
        raise ValueError('Owned cleanup proof required')
    status='canceled' if terminal.get('status') in ('canceled','cancelled') else 'failed';result=None;outputs=inventory(root/'outputs',checkpoint)
    if terminal.get('status')=='completed' and terminal.get('supervision_error') is None and type(terminal.get('return_code')) is int and terminal['return_code']==0 and terminal.get('root_exited') is True and terminal.get('executable_unchanged') is True and terminal.get('runtime_unchanged') is True and terminal.get('output_budget_exceeded') is False and terminal.get('timed_out') is False:
        result=_object(read(root/'outputs/result.json'))
        if (type(result.get('protocol')) is not int or result['protocol']!=1 or result.get('operation')!=request['operation']
            or result.get('source_sha256')!=sha256(source).hexdigest() or result.get('request_sha256')!=sha256(admitted.request).hexdigest()
            or result.get('status')!='completed' or result.get('mission_success')!='not_assessed' or result.get('physical')!='not_assessed' or result.get('numerical')!='not_assessed'
            or result.get('run_manifest_sha256')!=outputs.get('run/run.json')):
            raise ValueError('Child result does not bind completed prepared run')
        meta=_object(read(root/'outputs/run/run.json'))
        if meta.get('state')!='prepared' or meta.get('model_status')!='estimated-unvalidated':raise ValueError('Prepared model status changed')
        if _object(read(root/'outputs/run/scenario.json')) != _object(source):raise ValueError('Prepared scenario differs from captured source')
        from .scoped_inspection import inspect_run
        class CapturedRun:
            def read_bytes(self,relative,*,scope='project'):
                if scope!='project' or PurePosixPath(relative).is_absolute() or '..' in PurePosixPath(relative).parts:
                    raise ValueError('Invalid native output read')
                checkpoint();return read(root/'outputs/run'/relative)
        inspection=inspect_run(CapturedRun(),checkpoint=checkpoint)
        if not inspection['consistent'] or inspection['state']!='prepared':raise ValueError('Prepared model evidence is inconsistent')
        if request['operation']=='engine-check':
            check=_object(read(root/'outputs/engine-check.json'))
            fields={'protocol','status','steps','dt_seconds','sim_time_s','values','physical','numerical','mission_success'}
            value_keys={'velocities/vt-fps','position/h-sl-meters','attitude/phi-rad','attitude/theta-rad'}
            def finite_number(value):
                return type(value) in (int,float) and math.isfinite(value)
            if (set(check)!=fields or type(check.get('protocol')) is not int or check['protocol']!=1
                or check.get('status')!='completed' or type(check.get('steps')) is not int or check['steps']!=10
                or check.get('physical')!='not_assessed' or check.get('numerical')!='not_assessed' or check.get('mission_success')!='not_assessed'
                or not finite_number(check.get('dt_seconds')) or check['dt_seconds']!=.004
                or not finite_number(check.get('sim_time_s')) or abs(check['sim_time_s']-.04)>1e-9
                or type(check.get('values')) is not dict or set(check['values'])!=value_keys
                or not all(finite_number(value) for value in check['values'].values())):
                raise ValueError('Engine check completion absent or malformed')
        status='completed'
    receipt=dict(protocol=1,kind='redpoint-owned-scenario-receipt',operation=request['operation'],status=status,
        source_sha256=sha256(source).hexdigest(),admission_sha256=expected_admission_sha256,runtime_sha256=expected_runtime_sha256,
        terminal_sha256=sha256(encoded(terminal)).hexdigest(),output_sha256=outputs,
        run_manifest_sha256=outputs.get('run/run.json') if status=='completed' else None,
        cleanup_verified=True,engineering_qualified=False,physical='not_assessed',numerical='not_assessed',mission_success='not_assessed')
    if inventory(root/'outputs',checkpoint)!=outputs:raise ValueError('Outputs changed during receipt capture')
    return receipt


def inspect_scenario_capsule(directory,*,expected_receipt_sha256,checkpoint=lambda:None):
    root=local(directory);raw=read(root/'completion.json')
    if sha256(raw).hexdigest()!=expected_receipt_sha256:raise ValueError('Receipt changed')
    receipt=_object(raw);terminal=_object(read(root/'terminal.json'))
    current=build_receipt(root,terminal,expected_admission_sha256=receipt['admission_sha256'],expected_runtime_sha256=receipt['runtime_sha256'],checkpoint=checkpoint)
    if current!=receipt:raise ValueError('Retained evidence differs from receipt')
    return current
