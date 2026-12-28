"""Import reference telemetry without granting native-run or engineering authority."""
from __future__ import annotations
import argparse
import hashlib
import json
import math
from pathlib import Path

from .cayley_lab import COMMIT
from .protocol import Pose
from .telemetry import replay

AIRCRAFT = {'c172s', 'c152', 'pa28', 'dr400', 'c182t', 'sr22', 'j3', 'extra300', 'ask21'}
FIELDS = {'t', 'north', 'east', 'altitude_msl', 'roll', 'pitch', 'heading_true', 'ias', 'tas'}
MAX_BYTES = 16 * 1024 * 1024


def number(value, low, high):
    if type(value) not in (int, float) or not low <= value <= high or not math.isfinite(value):
        raise ValueError('Reference value is nonnumeric, nonfinite or outside bounds')
    return value


def validate(document):
    """One recording is one aircraft/origin/reset epoch. No controls are inferred."""
    if (not isinstance(document, dict) or type(document.get('schema_version')) is not int
            or document['schema_version'] != 1 or document.get('kind') != 'redpoint-cayley-reference'
            or document.get('source_commit') != COMMIT
            or document.get('physics_authority') != 'cayley-reference-only'
            or document.get('units') != 'SI-radians-NED-MSL'):
        raise ValueError('Unsupported reference recording contract')
    origin = document.get('origin')
    if (not isinstance(origin, dict) or not isinstance(origin.get('aircraft'), str)
            or origin['aircraft'] not in AIRCRAFT):
        raise ValueError('Unknown reference aircraft')
    airport = origin.get('airport')
    if not isinstance(airport, str) or not airport.isascii() or not airport.isalnum() or not 3 <= len(airport) <= 8:
        raise ValueError('Invalid airport identity')
    number(origin.get('latitude'), -90, 90)
    number(origin.get('longitude'), -180, 180)
    elevation = number(origin.get('elevation_m'), -500, 9000)
    rows = document.get('samples')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 36000:
        raise ValueError('Expected 1 to 36000 reference samples')
    poses, previous = [], -1
    for row in rows:
        if not isinstance(row, dict) or set(row) != FIELDS:
            raise ValueError('Invalid telemetry fields')
        t = number(row['t'], 0, 86400)
        if t <= previous:
            raise ValueError('Clock must strictly increase within one epoch')
        previous = t
        for key in ('north', 'east'): number(row[key], -500000, 500000)
        number(row['altitude_msl'], -500, 50000)
        for key in ('roll', 'pitch', 'heading_true'): number(row[key], -2 * math.pi, 2 * math.pi)
        for key in ('ias', 'tas'): number(row[key], 0, 1500)
        # Native visual channels represent actual surface positions. Cayley
        # control demands are NOT equivalent, so leave all channels neutral.
        poses.append(Pose(t, row['north'], row['east'], elevation - row['altitude_msl'],
                          row['roll'], row['pitch'], row['heading_true'], row['tas'], 0, 0, 0, 0, 2))
    return poses


def load(path):
    with Path(path).open('rb') as file:
        raw = file.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES: raise ValueError('Reference recording exceeds 16 MiB')
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result: raise ValueError('Duplicate JSON key')
            result[key] = value
        return result
    document = json.loads(raw, object_pairs_hook=pairs)
    return raw, document, validate(document)


def import_recording(source, destination):
    raw, document, poses = load(source)
    output = Path(destination)
    output.mkdir(parents=True, exist_ok=False)
    (output / 'reference.json').write_bytes(raw)
    (output / 'poses.jsonl').write_text(''.join(json.dumps(p.dict(), allow_nan=False) + '\n' for p in poses))
    receipt = {'schema_version': 1, 'kind': 'cayley-reference-import',
               'physics_authority': 'cayley-reference-only', 'source_sha256': hashlib.sha256(raw).hexdigest(),
               'source_commit': COMMIT, 'origin': document['origin'], 'samples': len(poses),
               'duration_s': poses[-1].t - poses[0].t, 'airspeed': 'TAS m/s',
               'controls': 'unavailable; neutral placeholders', 'phase': 'reference-only placeholder',
               'native_run': False, 'engineering_evidence': False}
    (output / 'reference-import.json').write_text(json.dumps(receipt, indent=2))
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('recording', help='Browser-downloaded reference JSON')
    parser.add_argument('--output', help='Create a new reference import directory (never a native run)')
    parser.add_argument('--replay', action='store_true', help='Timed console replay only; no native process or UDP')
    parser.add_argument('--speed', type=float, default=1.)
    args = parser.parse_args(argv)
    if args.replay and not args.output: parser.error('--replay requires --output')
    if not math.isfinite(args.speed) or args.speed <= 0: parser.error('--speed must be positive and finite')
    if args.output:
        receipt = import_recording(args.recording, args.output)
        print(json.dumps(receipt))
        if args.replay:
            replay(Path(args.output) / 'poses.jsonl', speed=args.speed, viewer_port=None,
                   callback=lambda p: print(json.dumps(p.dict())))
    else:
        _, document, poses = load(args.recording)
        print(json.dumps({'physics_authority': 'cayley-reference-only', 'origin': document['origin'],
                          'samples': len(poses), 'duration_s': poses[-1].t - poses[0].t}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
