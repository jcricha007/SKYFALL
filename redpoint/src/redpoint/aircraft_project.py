"""Versioned aircraft projects. Saved scenarios are data, never launch commands here."""
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import tempfile
import uuid
import shutil

PROTOCOL = 1
MAX_BYTES = 8 * 1024 * 1024


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result: raise ValueError('Duplicate project key: ' + key)
        result[key] = value
    return result


def read_raw(path):
    with Path(path).open('rb') as stream: raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES: raise ValueError('Project exceeds 8 MiB')
    return raw


def _decode_json(raw):
    if type(raw) is not bytes or len(raw) > MAX_BYTES:
        raise ValueError('Project capture must be bytes within 8 MiB')
    try:
        return json.loads(raw, object_pairs_hook=_pairs,
                          parse_constant=lambda x: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))
    except RecursionError as exc: raise ValueError('Project nesting too deep') from exc


def read_json(path):
    return _decode_json(read_raw(path))


def _identity(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 200:
        raise ValueError('Identity must be nonempty text, at most 200 characters')


def validate(project):
    keys = {'schema_version','kind','id','name','revision','design','scenario','assets','history','compiled_binding'}
    if isinstance(project,dict) and project.get('schema_version')==2:keys|={'scenarios','active_scenario'}
    if not isinstance(project, dict) or set(project) != keys: raise ValueError('Invalid aircraft project fields')
    if type(project['schema_version']) is not int or project['schema_version'] not in (1,2) or project['kind'] != 'redpoint-aircraft-project':
        raise ValueError('Unsupported aircraft project')
    for key in ('id','name'): _identity(project[key])
    if type(project['revision']) is not int or project['revision'] < 1: raise ValueError('Invalid project revision')
    design = project['design']
    if not isinstance(design,dict) or set(design) != {'id','revision','sha256'}: raise ValueError('Invalid design binding')
    for key in ('id','revision'): _identity(design[key])
    for value in [design['sha256'], project['compiled_binding']]:
        if value is not None and (not isinstance(value,str) or len(value)!=64 or any(c not in '0123456789abcdef' for c in value)):
            raise ValueError('Invalid SHA-256 binding')
    from .scenario import validate_scenario
    validate_scenario(project['scenario'])
    if project['schema_version']==2:
        scenarios=project['scenarios']
        if not isinstance(scenarios,dict) or not 1<=len(scenarios)<=32:raise ValueError('Expected 1-32 project scenarios')
        names=set()
        for name,scenario in scenarios.items():
            _identity(name)
            if name.casefold() in names:raise ValueError('Duplicate scenario name')
            names.add(name.casefold());validate_scenario(scenario)
        if project['active_scenario'] not in scenarios or scenarios[project['active_scenario']]!=project['scenario']:
            raise ValueError('Active scenario differs from its saved project scenario')
    if not isinstance(project['assets'],list) or len(project['assets'])>128: raise ValueError('Invalid asset list')
    seen=set()
    for asset in project['assets']:
        if not isinstance(asset,dict) or set(asset)!={'path','sha256','role'}: raise ValueError('Invalid asset')
        path=asset['path']
        if not isinstance(path,str) or not path or '\\' in path or ':' in path or PurePosixPath(path).is_absolute() or '..' in PurePosixPath(path).parts:
            raise ValueError('Assets require project-relative paths')
        if any(PureWindowsPath(part).is_reserved() or part.endswith((' ','.')) for part in PurePosixPath(path).parts):
            raise ValueError('Reserved or ambiguous asset path')
        if path.casefold() in seen: raise ValueError('Duplicate asset path')
        seen.add(path.casefold()); _identity(asset['role'])
        h=asset['sha256']
        if not isinstance(h,str) or len(h)!=64 or any(c not in '0123456789abcdef' for c in h): raise ValueError('Invalid asset digest')
    if not isinstance(project['history'],list) or len(project['history'])>1000: raise ValueError('Invalid project history')
    for entry in project['history']:
        if not isinstance(entry,dict) or set(entry)!={'project_revision','design','scenario_sha256'}: raise ValueError('Invalid history entry')
    if len(json.dumps(project,allow_nan=False).encode())>MAX_BYTES: raise ValueError('Project exceeds 8 MiB')
    return deepcopy(project)


def binding(project):
    value={k:project[k] for k in ('design','scenario','assets')}
    if project['schema_version']==2:value['active_scenario']=project['active_scenario']
    return digest(value)


def configuration_id(project):
    """Exact producer identity, including design name, revision and artifact bytes."""
    project=validate(project)
    if project['design']['sha256'] is None:raise ValueError('Bind a hashed design before importing project engineering inputs')
    return 'redpoint-design:'+digest(project['design'])


def create(name, scenario, *, design_id='unbound', design_revision='unbound', design_sha256=None):
    return validate(dict(schema_version=1,kind='redpoint-aircraft-project',id=str(uuid.uuid4()),
        name=name,revision=1,design=dict(id=design_id,revision=design_revision,sha256=design_sha256),
        scenario=deepcopy(scenario),assets=[],history=[],compiled_binding=None))


def verify_assets(project, directory):
    root=Path(directory).resolve()
    for asset in project['assets']:
        path=root/asset['path']
        if not path.resolve().is_relative_to(root): raise ValueError('Asset escapes project directory')
        if not path.is_file(): raise ValueError('Asset must be a regular file')
        if any(p.is_symlink() or (hasattr(p,'is_junction') and p.is_junction()) for p in [path,*path.parents] if p!=root and p.is_relative_to(root)):
            raise ValueError('Linked assets are not supported')
        h=hashlib.sha256()
        with path.open('rb') as stream:
            for block in iter(lambda:stream.read(1024*1024),b''): h.update(block)
        if h.hexdigest()!=asset['sha256']: raise ValueError('Asset changed: '+asset['path'])


def load_captured(raw, directory):
    """Validate the same bytes that the workbench identified for its save baseline."""
    project = validate(_decode_json(raw))
    verify_assets(project, directory)
    return project


def load(path):
    return load_captured(read_raw(path), Path(path).parent)


@contextmanager
def _directory_write(directory):
    # Leave the lock file in place. Closing the descriptor releases ownership
    # even on process exit, and all cooperating writers keep locking one inode.
    lock_path = Path(directory) / '.redpoint.lock'
    if lock_path.is_symlink():
        raise ValueError('Project lock may not be a symlink')
    with lock_path.open('a+b') as lock:
        lock.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise OSError('Cannot acquire REDPOINT directory write lock: ' + str(directory)) from exc
        yield


def save(path, project, *, expected_sha256=None):
    """Publish one project revision while its directory is locked."""
    path = Path(path)
    with _directory_write(path.parent):
        return _save(path, project, expected_sha256=expected_sha256)


def _save(path, project, *, expected_sha256=None):
    if path.name.casefold() == '.redpoint.lock':
        raise ValueError('Choose a project file other than the directory lock')
    path=Path(path); project=validate(project); verify_assets(project,path.parent)
    if any(path.resolve()==(path.parent/a['path']).resolve() for a in project['assets']):
        raise ValueError('Project file cannot replace one of its assets')
    raw=(json.dumps(project,indent=2,allow_nan=False)+'\n').encode()
    if len(raw) > MAX_BYTES:
        raise ValueError('Project exceeds 8 MiB')
    if path.is_symlink(): raise ValueError('Project may not be a symlink')
    fd,temp=tempfile.mkstemp(prefix='.redpoint-',suffix='.tmp',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream: stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        if expected_sha256 is None:
            if os.name == 'nt': os.rename(temp,path)  # Windows rename refuses an existing target
            else: os.link(temp,path)  # POSIX exclusive publication
        else:
            if hashlib.sha256(read_raw(path)).hexdigest()!=expected_sha256: raise ValueError('Project changed on disk; reopen before saving')
            os.replace(temp,path)
    finally:
        if os.path.exists(temp): os.unlink(temp)
    return hashlib.sha256(raw).hexdigest()


def revise(project, *, scenario=None, design=None):
    out=validate(project)
    out['history'].append(dict(project_revision=out['revision'],design=deepcopy(out['design']),scenario_sha256=digest(out['scenario'])))
    out['revision']+=1
    if scenario is not None: out['scenario']=deepcopy(scenario)
    if design is not None and design!=out['design']:
        out['design']=deepcopy(design)
        # Inputs belong to the previous geometry until explicitly reimported.
        out['scenario'].pop('engineering_inputs',None)
        out['scenario'].pop('aircraft_definition',None)
        from .aircraft_definition import NATIVE_GROUPS
        for group in (*NATIVE_GROUPS, 'mass', 'mass_properties', 'aero', 'tables',
                      'derivatives_per_rad', 'control_derivatives_per_rad'):
            out['scenario']['overrides'].pop(group, None)
        if out['schema_version']==2:
            for name,saved in out['scenarios'].items():
                saved.pop('engineering_inputs',None);saved.pop('aircraft_definition',None)
                for group in (*NATIVE_GROUPS,'mass','mass_properties','aero','tables','derivatives_per_rad','control_derivatives_per_rad'):
                    saved['overrides'].pop(group,None)
    if out['schema_version']==2:out['scenarios'][out['active_scenario']]=deepcopy(out['scenario'])
    out['compiled_binding']=None
    return validate(out)


def readiness(project):
    project=validate(project)
    definition=project['scenario'].get('aircraft_definition')
    return dict(project_id=project['id'],revision=project['revision'],design=project['design'],
        geometry_bound=project['design']['sha256'] is not None,
        aircraft_definition_present=definition is not None,
        sources={} if definition is None else deepcopy(definition['sources']),
        compiled_current=project['compiled_binding']==binding(project),
        physical_qualification='not_assessed', missing=['native aircraft definition'] if definition is None else [])


def compile_project(project):
    from .model import resolve
    out=validate(project)
    bundle=out['scenario'].get('engineering_inputs',{}).get('bundle')
    if bundle is not None and bundle['configuration_id']!=configuration_id(out):
        raise ValueError('Engineering inputs do not match the active project design revision; reimport for this design')
    resolve(out['scenario'])
    out['compiled_binding']=binding(out)
    return out


def scenario_names(project):
    validate(project)
    return list(project['scenarios']) if project['schema_version']==2 else ['Default']


def select_scenario(project,name,*,current=None):
    out=revise(project,scenario=current)
    if out['schema_version']==1:
        out.update(schema_version=2,scenarios={'Default':deepcopy(out['scenario'])},active_scenario='Default')
    if name not in out['scenarios']:raise ValueError('Unknown project scenario')
    out['active_scenario']=name;out['scenario']=deepcopy(out['scenarios'][name])
    return validate(out)


def add_scenario(project,name,*,scenario=None):
    _identity(name);out=revise(project)
    if out['schema_version']==1:
        out.update(schema_version=2,scenarios={'Default':deepcopy(out['scenario'])},active_scenario='Default')
    if name.casefold() in {key.casefold() for key in out['scenarios']}:raise ValueError('Scenario name already exists')
    out['scenarios'][name]=deepcopy(out['scenario'] if scenario is None else scenario)
    out['active_scenario']=name;out['scenario']=deepcopy(out['scenarios'][name])
    return validate(out)


def remove_scenario(project,name):
    out=revise(project)
    if out['schema_version']!=2 or name not in out['scenarios']:raise ValueError('Unknown project scenario')
    if len(out['scenarios'])==1:raise ValueError('Keep at least one scenario')
    del out['scenarios'][name]
    if out['active_scenario']==name:
        out['active_scenario']=next(iter(out['scenarios']));out['scenario']=deepcopy(out['scenarios'][out['active_scenario']])
    return validate(out)


def _asset_destination(root,name):
    root=Path(root).resolve(); destination=root/name
    if not destination.resolve().is_relative_to(root): raise ValueError('Asset escapes project directory')
    for part in [destination,*destination.parents]:
        if part==root: break
        if part.is_symlink() or (hasattr(part,'is_junction') and part.is_junction()):
            raise ValueError('Linked asset destinations are not supported')
    return destination


def _copy_asset(source,destination,expected):
    """Publish a verified copy exclusively; return whether this call created it."""
    source=Path(source); destination=Path(destination)
    if destination.exists():
        if not destination.is_file() or _file_hash(destination)!=expected:
            raise ValueError('Asset destination contains different content: '+str(destination))
        return False
    destination.parent.mkdir(parents=True,exist_ok=True)
    fd,temp=tempfile.mkstemp(prefix='.redpoint-asset-',dir=destination.parent)
    try:
        with os.fdopen(fd,'wb') as target,source.open('rb') as original:
            shutil.copyfileobj(original,target,1024*1024); target.flush(); os.fsync(target.fileno())
        if _file_hash(temp)!=expected or _file_hash(source)!=expected:
            raise ValueError('Source asset changed while copying')
        if os.name=='nt': os.rename(temp,destination)
        else: os.link(temp,destination)
        return True
    finally:
        if os.path.exists(temp):os.unlink(temp)


def _file_hash(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def attach_asset(project,source,directory,*,role='reference'):
    """Copy a selected source into content-addressed storage; never infer its physics."""
    project=validate(project); source=Path(source)
    if source.is_symlink() or not source.is_file():raise ValueError('Choose a regular asset file')
    if source.stat().st_size>256*1024*1024:raise ValueError('Project asset exceeds 256 MiB')
    pin=_file_hash(source)
    asset=dict(path='assets/'+pin+'/'+source.name,sha256=pin,role=role)
    if asset in project['assets']:
        verify_assets(project,directory);return project
    candidate=revise(project);candidate['assets'].append(asset);validate(candidate)
    destination=_asset_destination(directory,asset['path'])
    Path(directory).mkdir(parents=True, exist_ok=True)
    with _directory_write(directory):
        created = _copy_asset(source, destination, pin)
        try:
            verify_assets(candidate, directory)
        except BaseException:
            if created:
                destination.unlink()
            raise
    return candidate


def save_portable(path,project,source_directory,*,expected_sha256=None):
    """Copy pinned assets before publishing Save as; roll back only newly created files."""
    path = Path(path)
    project = validate(project)
    verify_assets(project, source_directory)
    if project['assets']:
        path.parent.mkdir(parents=True, exist_ok=True)
    with _directory_write(path.parent):
        return _save_portable(path, project, source_directory, expected_sha256)


def _save_portable(path, project, source_directory, expected_sha256):
    created=[]
    try:
        for asset in project['assets']:
            target=_asset_destination(path.parent,asset['path'])
            if _copy_asset(Path(source_directory)/asset['path'],target,asset['sha256']):created.append((target,asset['sha256']))
        verify_assets(project,source_directory)
        return _save(path,project,expected_sha256=expected_sha256)
    except BaseException:
        for target,pin in reversed(created):
            # Do not remove a file changed by another writer after publication.
            if target.is_file() and _file_hash(target)==pin:
                target.unlink()
        raise
