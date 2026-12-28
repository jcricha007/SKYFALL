"""Fixed Windows runtime capture for contained REDPOINT model operations.

No numerical dependency import or process launch. The selected current interpreter and OS
loader remain trusted platform components, not a hostile-filesystem sandbox.
"""
from hashlib import sha256
import ast
import json
import os
from pathlib import Path
import re
import stat
import struct
import sys

SCENARIO_RUNTIME_PROTOCOL = 1
MAX_FILES = 4093
MAX_FILE = 256 * 1024**2
MAX_TOTAL = 2 * 1024**3
MAX_ROOT_BYTES = 1024**3



def _bytes(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()


def _local(path):
    path = Path(path).absolute()
    if str(path).startswith(('\\\\', '//')):
        raise ValueError('Network runtime paths are unsupported')
    if os.name == 'nt' and any(':' in part for part in path.parts[1:]):
        raise ValueError('Alternate data streams are unsupported')
    for part in (path, *path.parents):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
            raise ValueError('Runtime links/reparse points are unsupported')
    return path


def _hash(path, checkpoint=lambda: None):
    path = _local(path)
    before = path.stat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > MAX_FILE:
        raise ValueError('Unsupported runtime file or byte limit')
    h = sha256(); size = 0
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024**2), b''):
            checkpoint(); size += len(block)
            if size > MAX_FILE: raise ValueError('Runtime file limit exceeded')
            h.update(block)
    after = path.stat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError('Runtime source changed during capture')
    return h.hexdigest()


def _read(path, limit):
    path = _local(path)
    before = path.stat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > limit:
        raise ValueError('Runtime metadata bound exceeded')
    with path.open('rb') as stream: raw = stream.read(limit + 1)
    after = path.stat()
    if len(raw) > limit or (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError('Runtime metadata changed or exceeded bound')
    return raw


def _json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result: raise ValueError('Duplicate runtime metadata key')
            result[key] = value
        return result
    def constant(value): raise ValueError('Nonfinite runtime metadata')
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def _tree(root, *, source_only=False, exclude_site=False, exclude_test_suites=False):
    root = _local(root)
    result = []; entries = 0
    for folder, dirs, files in os.walk(root, followlinks=False):
        if len(Path(folder).relative_to(root).parts) > 16:
            raise ValueError('Runtime inventory depth limit exceeded')
        entries += len(dirs) + len(files)
        if entries > 8192: raise ValueError('Runtime inventory entry limit exceeded')
        dirs[:] = sorted(d for d in dirs if not (source_only and d == '__pycache__')
                         and not (exclude_site and Path(folder) == root and d == 'site-packages')
                         and not (exclude_test_suites and d == 'tests'))
        for name in dirs: _local(Path(folder) / name)
        for name in sorted(files):
            path = _local(Path(folder) / name)
            if source_only and path.suffix.lower() in ('.pyc', '.pyo', '.pth'): continue
            result.append(path)
            if len(result) > MAX_FILES: raise ValueError('Runtime inventory entry limit exceeded')
    return result


def _layout():
    if sys.implementation.name != 'cpython' or os.name != 'nt' or sys.version_info[:2] != (3,12) or struct.calcsize('P') != 8 or getattr(sys,'frozen',False):
        raise ValueError('Owned REDPOINT requires non-frozen Windows x64 CPython 3.12')
    executable=_local(sys.executable)
    if executable.name.casefold()!='python.exe':raise ValueError('Use console python.exe for owned READY/GO pipes')
    prefix,base=_local(sys.prefix),_local(sys.base_prefix)
    for root in {executable.parent,prefix,base}:
        if list(root.glob('*._pth')):raise ValueError('Python path overrides unsupported')
    return dict(executable=executable,prefix=prefix,base=base,site=prefix/'Lib'/'site-packages',redpoint=_local(Path(__file__).parent))


def _platform_files(layout):
    base, prefix = layout['base'], layout['prefix']
    files = _tree(base / 'Lib', exclude_site=True) + _tree(base / 'DLLs')
    files += [p for p in layout['executable'].parent.iterdir() if p.is_file() and p.suffix.lower() == '.dll']
    files += [p for p in base.iterdir() if p.is_file() and p.suffix.lower() in ('.exe', '.dll', '.zip', '._pth')]
    # CPython's startup archive candidates are at interpreter/prefix roots.
    # Nested stdlib ZIP fixtures are data, still inventoried and hashed above.
    startup_roots = {base, prefix, layout['executable'].parent}
    archive_name = f'python{sys.version_info[0]}{sys.version_info[1]}.zip'
    for startup_root in startup_roots:
        if any(p.name.casefold() == archive_name or p.name.casefold().endswith('._pth')
               for p in startup_root.iterdir()):
            raise ValueError('Alternate Python startup search files are unsupported')
    if prefix != base:
        config = prefix / 'pyvenv.cfg'
        content = _read(config, 16384).decode('utf-8').lower()
        if 'include-system-site-packages = false' not in content:
            raise ValueError('Venv must disable system site-packages')
        files.append(config)
    return sorted(set(files), key=str)


VERSIONS={'numpy':'2.3.5','PyYAML':'6.0.3','jsbsim':'1.3.3'}


def _package_files(layout):
    site=layout['site'];files=[]
    for distribution,version in VERSIONS.items():
        candidates=[p for p in site.glob('*.dist-info/METADATA') if p.parent.name.lower().startswith(distribution.lower()+'-')]
        if len(candidates)!=1:raise ValueError('Expected one reviewed distribution: '+distribution)
        raw=_read(candidates[0],1024**2).decode('utf-8')
        if re.findall(r'^Name: ([^\r\n]+)\r?$',raw,re.M)!=[distribution] or re.findall(r'^Version: ([^\r\n]+)\r?$',raw,re.M)!=[version]:
            raise ValueError('Install reviewed runtime '+distribution+' '+version+'; no packages changed')
        files.append(candidates[0])
    for name in ('numpy','numpy.libs','yaml','jsbsim'):
        # NumPy 2.3.5 ships large test suites that this fixed operation never uses.
        # Omit them physically from the isolated copy, never merely from pins.
        # numpy.testing and all other runtime modules/resources remain admitted.
        files.extend(_tree(site/name,source_only=True,exclude_test_suites=name=='numpy'))
    for name in ('jsbsim.libs','_yaml'):
        if (site/name).exists():files.extend(_tree(site/name,source_only=True))
    if list((site/'numpy').glob('_distributor_init_local*')):raise ValueError('NumPy local overrides unsupported')
    return files


def prepare_scenario_runtime(root,*,checkpoint=lambda:None):
    from oxcart_owned_process import require_mesh_compatible
    require_mesh_compatible()
    from oxcart_owned_process import mesh_process
    import ctypes.wintypes
    if os.name=='nt':import msvcrt
    from .scenario_capsule import read
    root=_local(root)
    if {p.name for p in root.iterdir()}!={'inputs','outputs','request.json','admission.json'} or list((root/'outputs').iterdir()):
        raise ValueError('Fresh scenario capsule required')
    layout=_layout();site=root/'_payload'/'Lib'/'site-packages'
    copies=[(p,site/p.relative_to(layout['site'])) for p in _package_files(layout)]
    copies += [(p,site/'redpoint'/p.relative_to(layout['redpoint'])) for p in _tree(layout['redpoint'],source_only=True)]
    platform=[p for p in _platform_files(layout) if p!=layout['executable']]
    if len(platform)+len(copies)+4>MAX_FILES:raise ValueError('Runtime file inventory limit')
    pins=[];sources=[];total=0;root_bytes=sum(p.stat().st_size for p in _tree(root))
    executable_hash=_hash(layout['executable'],checkpoint)
    for path in platform:
        digest=_hash(path,checkpoint);total+=path.stat().st_size
        if total>MAX_TOTAL:raise ValueError('Runtime total byte limit')
        pins.append(dict(path=str(path),sha256=digest))
    for source,destination in copies:
        checkpoint();digest=_hash(source,checkpoint);size=source.stat().st_size;copied=0
        destination.parent.mkdir(parents=True,exist_ok=True)
        with source.open('rb') as inp,destination.open('xb') as out:
            for block in iter(lambda:inp.read(1024**2),b''):
                checkpoint();copied+=len(block)
                if copied>min(size,MAX_FILE) or root_bytes+len(block)>MAX_ROOT_BYTES or total+copied>MAX_TOTAL:
                    raise ValueError('Runtime copy byte limit')
                out.write(block);root_bytes+=len(block)
        if _hash(destination,checkpoint)!=digest or _hash(source,checkpoint)!=digest:raise ValueError('Runtime changed while copied')
        total+=copied;sources.append(dict(path=str(source),sha256=digest));pins.append(dict(path=str(destination),sha256=digest))
    runtime=dict(protocol=1,kind='redpoint-owned-scenario-runtime',python_version='.'.join(map(str,sys.version_info[:3])),
        executable=str(layout['executable']),executable_sha256=executable_hash,versions=VERSIONS,files=pins,source_files=sources,
        import_roots=dict(stdlib=str(layout['base']/'Lib'),stdlib_dlls=str(layout['base']/'DLLs'),site=str(site),redpoint=str(site/'redpoint')))
    raw=_bytes(runtime)
    if len(raw)>4*1024**2:raise ValueError('Runtime receipt size exceeded')
    inputs={name:_hash(root/name,checkpoint) for name in ('request.json','admission.json','inputs/scenario.json')}
    gate=_bytes(dict(protocol=1,runtime_sha256=sha256(raw).hexdigest(),inputs=inputs));gate_hash=sha256(gate).hexdigest()
    template=_read(Path(__file__).with_name('scenario_bootstrap.py'),1024**2).decode()
    if template.count('__REDPOINT_SCENARIO_GATE_SHA256__')!=1:raise ValueError('Fixed bootstrap template differs')
    bootstrap=template.replace('__REDPOINT_SCENARIO_GATE_SHA256__',gate_hash).encode()
    for name,data in [('runtime.json',raw),('gate.json',gate),('bootstrap.py',bootstrap)]:
        checkpoint()
        with (root/name).open('xb') as stream:stream.write(data)
    members=_tree(root)
    if any(p.stat().st_size>MAX_FILE for p in members) or sum(p.stat().st_size for p in members)>MAX_ROOT_BYTES:raise ValueError('Capsule bound exceeded')
    from oxcart_owned_process.mesh_process import MeshLaunchPlan,MeshRuntimeFile
    extra=pins+[dict(path=str(root/name),sha256=digest) for name,digest in inputs.items()]+[dict(path=str(root/'runtime.json'),sha256=sha256(raw).hexdigest())]
    return MeshLaunchPlan(str(root),str(layout['executable']),executable_hash,gate_hash,sha256(bootstrap).hexdigest(),tuple(MeshRuntimeFile(**p) for p in extra),threads=1)


def verify_scenario_runtime(root,*,checkpoint=lambda:None):
    root=_local(root);raw=_read(root/'runtime.json',4*1024**2);runtime=_json(raw);layout=_layout()
    if runtime['executable']!=str(layout['executable']) or _hash(layout['executable'],checkpoint)!=runtime['executable_sha256']:raise ValueError('Selected interpreter changed')
    expected={p['path']:p['sha256'] for p in runtime['files']}
    actual={str(p) for p in _platform_files(layout) if p!=layout['executable']}
    actual.update(str(p) for p in _tree(root/'_payload'))
    if actual!=set(expected):raise ValueError('Runtime inventory changed')
    for path,digest in expected.items():
        if _hash(Path(path),checkpoint)!=digest:raise ValueError('Runtime pin changed')
    gate=_json(_read(root/'gate.json',1024**2))
    if set(gate['inputs'])!={'request.json','admission.json','inputs/scenario.json'} or sha256(raw).hexdigest()!=gate['runtime_sha256']:raise ValueError('Runtime gate changed')
    for name,digest in gate['inputs'].items():
        if _hash(root/name,checkpoint)!=digest:raise ValueError('Input changed')
    return True
