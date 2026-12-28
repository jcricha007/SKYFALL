"""Read-only captured Cayley recording inspection. Never execute or replay."""
from hashlib import sha256
import json
from .cayley_bridge import MAX_BYTES, validate

REFERENCE_INSPECTION_PROTOCOL = 1


def inspect_reference(resources, *, checkpoint=lambda: None):
    checkpoint()
    raw = resources.read_bytes('reference.json', scope='project')
    if type(raw) is not bytes or len(raw) > MAX_BYTES:
        raise ValueError('Reference recording exceeds byte budget')
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result: raise ValueError('Duplicate JSON key')
            result[key] = value
        return result
    def invalid(value): raise ValueError('Nonfinite JSON value')
    try:
        document = json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid)
        checkpoint()
        poses = validate(document)
    except (UnicodeError, RecursionError) as exc:
        raise ValueError('Invalid reference JSON') from exc
    checkpoint()
    if resources.read_bytes('reference.json', scope='project') != raw:
        raise ValueError('Reference recording changed during inspection')
    checkpoint()
    return dict(protocol=1, kind='redpoint-cayley-reference-inspection',
        source_sha256=sha256(raw).hexdigest(), source_commit=document['source_commit'],
        aircraft=document['origin']['aircraft'],
        physics_authority='cayley-reference-only', samples=len(poses),
        duration_s=poses[-1].t-poses[0].t, airspeed='TAS m/s',
        controls='unavailable; neutral placeholders',
        simulation_performed=False, playback_performed=False, native_run=False,
        physical='not_assessed', numerical='not_assessed', mission_success='not_assessed')
