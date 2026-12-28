"""Versioned, read-capability-only saved-run inspection for independent hosts.

No native runtime is loaded. Consistency is not authenticity, successful flight,
numerical verification or physical qualification. Active runs are refused.
"""
from hashlib import sha256
import json
import io
import math
import re
import struct

from .protocol import Pose

RUN_INSPECTION_PROTOCOL = 1
MAX_METADATA_BYTES = 1024 * 1024
MAX_POSE_BYTES = 16 * 1024 * 1024
MAX_POSES = 50000
MAX_LINE_BYTES = 4096
TERMINAL = frozenset({'prepared', 'stopped', 'failed', 'mission-ended',
    'checks-completed', 'engine-smoke-completed', 'duration-reached'})


def _object(raw, limit=MAX_METADATA_BYTES):
    if type(raw) is not bytes or len(raw) > limit:
        raise ValueError('Captured JSON exceeds byte budget')
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result: raise ValueError('Duplicate JSON key')
            result[key] = value
        return result
    def invalid(_): raise ValueError('Nonfinite JSON')
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=pairs, parse_constant=invalid)
    except (UnicodeError, RecursionError) as exc:
        raise ValueError('Invalid captured JSON') from exc
    remaining = 65536
    def visit(item, depth=0):
        nonlocal remaining
        remaining -= 1
        if remaining < 0 or depth > 32: raise ValueError('JSON structure exceeds budget')
        if type(item) is float and not math.isfinite(item): raise ValueError('Nonfinite JSON')
        if isinstance(item, dict):
            for key, child in item.items():
                if len(key) > 4096: raise ValueError('JSON key exceeds budget')
                visit(child, depth+1)
        elif isinstance(item, list):
            for child in item: visit(child, depth+1)
    visit(value)
    if type(value) is not dict: raise ValueError('Expected captured object')
    return value


def inspect_run(resources, *, checkpoint=lambda: None):
    """Read fixed saved evidence through a host-owned bounded capability.

The provider must refuse links/devices/escapes and enforce cumulative budgets.
This API additionally bounds every read/result, only requests fixed paths (or
one tightly checked model XML basename), and checks all read bytes again before
return. This optimistic check does not lock out concurrent external writers.
"""
    captured = {}
    def read(name, limit=MAX_METADATA_BYTES, optional=False):
        checkpoint()
        try: raw = resources.read_bytes(name, scope='project')
        except FileNotFoundError:
            if optional:
                captured[name] = None
                return None
            raise
        if type(raw) is not bytes or len(raw) > limit: raise ValueError('Captured file exceeds budget')
        captured[name] = sha256(raw).hexdigest()
        checkpoint()
        return raw
    meta = _object(read('run.json'))
    if type(meta.get('schema_version')) is not int or meta['schema_version'] != 1:
        raise ValueError('Unsupported REDPOINT run schema')
    state = meta.get('state')
    if type(state) is not str or state not in TERMINAL:
        raise ValueError('Inspect only a stopped run with a supported terminal state')
    if meta.get('model_status') != 'estimated-unvalidated':
        raise ValueError('Unsupported recorded model status; fidelity cannot be promoted')
    mode = meta.get('mode')
    if mode is not None and (type(mode) is not str or len(mode) > 128):
        raise ValueError('Invalid recorded mode')
    issues = []
    def mismatch(key, raw):
        expected = meta.get(key)
        if type(expected) is not str or not re.fullmatch('[0-9a-f]{64}', expected):
            issues.append(key + ': missing or malformed digest')
        elif sha256(raw).hexdigest() != expected:
            issues.append(key + ': bytes differ from recorded digest')
    model_raw = read('sim/model_resolved.json')
    model = _object(model_raw)
    mismatch('model_sha256', model_raw)
    if 'scenario_sha256' in meta:
        mismatch('scenario_sha256', read('scenario.json'))
    if meta.get('model_xml_sha256') is not None:
        name = model.get('name')
        if type(name) is not str or not re.fullmatch('[A-Za-z0-9_]{1,128}', name):
            raise ValueError('Invalid model XML basename')
        mismatch('model_xml_sha256', read('jsbsim_root/aircraft/'+name+'/'+name+'.xml'))
    if meta.get('aircraft_sha256') is not None:
        definition = _object(read('aircraft-definition.json'))
        # Match the existing native canonical definition digest without importing runtimes.
        digest = sha256(json.dumps(definition, sort_keys=True, separators=(',', ':'),
            allow_nan=False).encode()).hexdigest()
        if digest != meta['aircraft_sha256']:
            issues.append('aircraft_sha256: definition differs from recorded digest')
    poses = read('poses.jsonl', MAX_POSE_BYTES, optional=state=='prepared')
    if 'poses_sha256' in meta:
        if poses is None:
            issues.append('poses_sha256: recording is missing')
        else:
            mismatch('poses_sha256', poses)
    saved_raw = read('report.json', optional=state=='prepared')
    summary = None
    if poses is None:
        if saved_raw is not None or 'report' in meta:
            issues.append('prepared: report exists without trajectory')
    else:
        count = 0; first = last = maximum_alt = maximum_speed = None; gap = 0.; phases = set()
        stream = io.BytesIO(poses)
        while True:
            line = stream.readline(MAX_LINE_BYTES+1)
            if not line: break
            checkpoint()
            count += 1
            if count > MAX_POSES: raise ValueError('Trajectory sample budget exceeded')
            fields = _object(line, MAX_LINE_BYTES)
            if (set(fields) != set(Pose.__dataclass_fields__) or
                    any(type(v) not in (int, float) for v in fields.values()) or type(fields['phase']) is not int):
                raise ValueError('Invalid trajectory field types')
            try: pose = Pose.decode(Pose(**fields).encode())
            except (TypeError, ValueError, OverflowError, struct.error) as exc:
                raise ValueError('Invalid recorded pose') from exc
            if last is not None:
                if pose.t < last: raise ValueError('Trajectory clock moved backwards')
                gap = max(gap, pose.t-last)
            if first is None: first = pose.t
            last = pose.t
            maximum_alt = max(-pose.down, maximum_alt if maximum_alt is not None else -pose.down)
            maximum_speed = max(pose.airspeed, maximum_speed if maximum_speed is not None else pose.airspeed)
            phases.add(pose.phase)
        summary = dict(samples=count, first_time_s=first, last_time_s=last,
            elapsed_s=last-first if count else 0., max_sample_gap_s=gap,
            max_altitude_agl_m=maximum_alt, max_airspeed_mps=maximum_speed, phases=sorted(phases))
        if not count: issues.append('recording: empty')
        expected = dict(schema_version=1, samples=count, sim_time_s=last or 0,
            max_altitude_agl_m=maximum_alt, max_airspeed_mps=maximum_speed,
            phases=sorted(phases), model_status='estimated-unvalidated')
        for label, saved in [('report.json', _object(saved_raw)), ('run.json report', meta.get('report'))]:
            if type(saved) is not dict:
                issues.append(label+': absent'); continue
            for key, value in expected.items():
                actual = saved.get(key)
                bad = isinstance(actual, bool)
                if key in ('samples', 'schema_version'): bad = type(actual) is not int
                if key == 'phases': bad = type(actual) is not list or any(type(p) is not int for p in actual)
                if bad or key not in saved or actual != value: issues.append(label+': '+key+' mismatch')
    # Re-admit each selected resource and include absence in optimistic snapshot.
    for name, expected_digest in tuple(captured.items()):
        checkpoint()
        try: raw = resources.read_bytes(name, scope='project')
        except FileNotFoundError:
            if expected_digest is None: continue
            raise ValueError('Captured evidence disappeared')
        if type(raw) is not bytes or len(raw) > (MAX_POSE_BYTES if name == 'poses.jsonl' else MAX_METADATA_BYTES):
            raise ValueError('Captured file exceeds reread budget')
        if expected_digest is None or sha256(raw).hexdigest() != expected_digest:
            raise ValueError('Captured evidence changed during inspection')
    checkpoint()
    return dict(protocol=RUN_INSPECTION_PROTOCOL, kind='redpoint-saved-run-inspection',
        source_sha256=captured['run.json'], state=state, mode=mode,
        consistent=not issues, model_status='estimated-unvalidated',
        simulation_performed=False, numerical='not_assessed', physical='not_assessed',
        mission_success='not_assessed', recording=summary, issues=issues,
        captured_sha256=captured, limitations=[
            'Saved internal consistency is not authenticity, mission success or physics validation.',
            'No runtime, replay, socket, viewer, autopilot or dynamics is started.',
            'Inputs are bounded and checked again, not locked against concurrent external writers.',
            'Historical manifests may omit scenario, XML, aircraft or pose pins; absence is not verification.'])
