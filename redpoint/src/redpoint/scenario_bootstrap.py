"""Fixed isolated owned-scenario child. Rendered with one embedded gate digest.

No public CLI, arbitrary module loading, site processing or caller-selected paths.
The CPython installation and OS loader are explicit trusted platform boundaries.
"""
import sys
import os
import json
import hashlib
from pathlib import Path

GATE_SHA256 = '__REDPOINT_SCENARIO_GATE_SHA256__'


def _digest(path):
    if path.stat().st_size > 256 * 1024**2: raise ValueError('Bootstrap input size exceeded')
    h = hashlib.sha256(); size = 0
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            size += len(block)
            if size > 256 * 1024**2: raise ValueError('Bootstrap input size exceeded')
            h.update(block)
    return h.hexdigest()


def _record(path, limit):
    if path.stat().st_size > limit: raise ValueError('Bootstrap metadata limit exceeded')
    with path.open('rb') as stream: raw = stream.read(limit + 1)
    if len(raw) > limit: raise ValueError('Bootstrap metadata limit exceeded')
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result: raise ValueError('Duplicate bootstrap metadata key')
            result[key] = value
        return result
    def constant(value): raise ValueError('Nonfinite bootstrap metadata')
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def _safe_model_xml(path):
    """Reject XML mechanisms that could add external input/output or code."""
    import re
    import xml.etree.ElementTree as ET
    if path.stat().st_size>1024**2:raise ValueError('Generated XML bound exceeded')
    with path.open('rb') as stream:raw=stream.read(1024**2+1)
    if len(raw)>1024**2 or re.search(br'<!\s*(DOCTYPE|ENTITY)',raw,re.I) or re.search(br'<\?(?!xml\s)',raw,re.I):
        raise ValueError('Generated XML declarations are not admitted')
    root=ET.fromstring(raw)
    if root.tag!='fdm_config':raise ValueError('Fixed aircraft XML root required')
    prohibited={'output','script','run','initialize','include','socket','simulation','system'}
    for element in root.iter():
        if not isinstance(element.tag,str) or '}' in element.tag or element.tag.casefold() in prohibited:
            raise ValueError('Generated XML contains external execution or I/O')
        if any('}' in key or key.casefold() in {'file','filename','path','href','url','port','protocol'} for key in element.attrib):
            raise ValueError('Generated XML external reference is not admitted')
        for child in element:
            if child.tag=='input' and (element.tag not in {'actuator','aerosurface_scale','lag_filter','pure_gain','summer','kinematic','switch','sensor'}
                or child.attrib or list(child) or not re.fullmatch(r'[A-Za-z0-9_./+\-]{1,256}',(child.text or '').strip())):
                raise ValueError('Only internal FCS property inputs are admitted')
    return True


def main():
    root = Path(__file__).absolute().parent
    if Path.cwd() != root or sys.flags.isolated != 1 or not sys.flags.no_site or not sys.dont_write_bytecode:
        raise ValueError('Isolated fixed bootstrap required')
    if _digest(root / 'gate.json') != GATE_SHA256:
        raise ValueError('Gate changed')
    gate = _record(root / 'gate.json', 1024**2)
    if set(gate) != {'protocol', 'runtime_sha256', 'inputs'} or type(gate['protocol']) is not int or gate['protocol'] != 1:
        raise ValueError('Unsupported gate')
    if set(gate['inputs']) != {'request.json', 'admission.json', 'inputs/scenario.json'}:
        raise ValueError('Unsupported captured input set')
    if _digest(root / 'runtime.json') != gate['runtime_sha256']:
        raise ValueError('Runtime receipt changed')
    for relative, digest in gate['inputs'].items():
        if _digest(root / relative) != digest:
            raise ValueError('Captured input changed')
    runtime = _record(root / 'runtime.json', 4 * 1024**2)
    # This is the first stdout line. Owner checks actual process/Job membership,
    # all admitted pins and its original source guard before authorizing imports.
    print(json.dumps({'protocol': 1, 'pid': os.getpid(), 'gate_sha256': GATE_SHA256}, separators=(',', ':')), flush=True)
    if sys.stdin.buffer.readline(4) != b'GO\n':
        raise ValueError('Import authorization not received')
    # No selected third-party code was imported before the explicit GO barrier.
    for item in runtime['files']:
        if _digest(Path(item['path'])) != item['sha256']:
            raise ValueError('Admitted runtime changed')
    for relative, digest in gate['inputs'].items():
        if _digest(root / relative) != digest:
            raise ValueError('Captured input changed before import')
    roots = runtime['import_roots']
    sys.path[:] = [roots['stdlib'], roots['stdlib_dlls'], roots['site']]
    private = root / '_runtime'
    if not (private / 'home').is_dir() or not (private / 'temp').is_dir():
        raise ValueError('Owner-private home/temp missing')
    os.environ.update(HOME=str(private / 'home'), USERPROFILE=str(private / 'home'),
                      TEMP=str(private / 'temp'), TMP=str(private / 'temp'))
    import importlib
    for module,name,version in [('numpy','numpy','2.3.5'),('yaml','yaml','6.0.3'),('jsbsim','jsbsim','1.3.3')]:
        loaded=importlib.import_module(module)
        if Path(loaded.__file__).absolute()!=Path(roots['site'])/name/'__init__.py' or str(getattr(loaded,'__version__',''))!=version:
            raise ValueError('Captured numerical package identity differs')
    from redpoint.scenario_admission import admit_scenario
    from redpoint.model import prepare
    request=_record(root/'request.json',1024**2)
    source=(root/'inputs/scenario.json').read_bytes()
    admission=admit_scenario(source,operation=request['operation'])
    if admission.request!=(root/'request.json').read_bytes() or admission.admission!=(root/'admission.json').read_bytes():
        raise ValueError('Native scenario admission changed')
    output=root/'outputs'
    result=dict(protocol=1,operation=request['operation'],source_sha256=gate['inputs']['inputs/scenario.json'],
        request_sha256=gate['inputs']['request.json'],status='failed',run_manifest_sha256=None,
        physical='not_assessed',numerical='not_assessed',mission_success='not_assessed')
    try:
        scenario=json.loads(source)
        run=prepare(scenario,output/'run')
        model=json.loads((run/'sim/model_resolved.json').read_text())
        _safe_model_xml(run/'jsbsim_root/aircraft'/model['name']/(model['name']+'.xml'))
        if request['operation']=='engine-check':
            # A deliberately small engine/protocol check, not a flight/mission.
            import jsbsim,math
            model=json.loads((run/'sim/model_resolved.json').read_text())
            f=jsbsim.FGFDMExec(str(run/'jsbsim_root'));f.set_debug_level(0);f.set_dt(.004)
            if not f.load_model(model['name']):raise RuntimeError('Generated model load failed')
            home=model['environment']['home']
            for key,value in {'lat-geod-deg':home['lat'],'long-gc-deg':home['lon'],
                'terrain-elevation-ft':home['alt_m']/.3048,'h-sl-ft':(home['alt_m']+1000)/.3048,
                'vt-fps':25/.3048,'alpha-deg':0.,'gamma-deg':0.,'psi-true-deg':0.,'phi-deg':0.,'beta-deg':0.}.items():f['ic/'+key]=value
            f['edf/throttle-cmd-norm']=0.;f['fcs/elevator-cmd-norm']=0.
            if not f.run_ic():raise RuntimeError('Fixed initial condition failed')
            for _ in range(10):
                if not f.run():raise RuntimeError('Engine failed to advance')
            values={key:f[key] for key in ('velocities/vt-fps','position/h-sl-meters','attitude/phi-rad','attitude/theta-rad')}
            if not all(math.isfinite(v) for v in values.values()) or not math.isclose(f.get_sim_time(),.04,abs_tol=1e-9):
                raise RuntimeError('Engine output is nonfinite or clock differs')
            with (output/'engine-check.json').open('x',encoding='utf-8') as stream:
                json.dump(dict(protocol=1,status='completed',steps=10,dt_seconds=.004,sim_time_s=f.get_sim_time(),
                    values=values,physical='not_assessed',numerical='not_assessed',mission_success='not_assessed'),stream,allow_nan=False,sort_keys=True)
        result.update(status='completed',run_manifest_sha256=_digest(run/'run.json'))
    except Exception:
        import traceback
        traceback.print_exc(file=sys.stderr)
    with (output/'result.json').open('x',encoding='utf-8') as stream:
        stream.write(json.dumps(result,allow_nan=False,sort_keys=True)+'\n')
    return 0 if result['status']=='completed' else 1


if __name__=='__main__':raise SystemExit(main())
