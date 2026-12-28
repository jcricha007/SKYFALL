"""Bounded offline flights using the unchanged Cayley plant, not JSBSim.

No aircraft coefficients are invented and no native run manifest is emitted.
"""
from __future__ import annotations
import argparse
import json
import math
from pathlib import Path
import shutil
import subprocess
import threading

from .cayley_lab import COMMIT, SOURCE, RESOURCES, verify_snapshot

AIRCRAFT = ('c172s', 'c152', 'pa28', 'dr400', 'c182t', 'sr22', 'j3', 'extra300', 'ask21')
CONTROLS = {'pitch': (-1, 1), 'roll': (-1, 1), 'yaw': (-1, 1), 'trim': (-1, 1),
            'throttle': (0, 1), 'mixture': (0, 1), 'prop': (0, 1),
            'flaps': (0, 1), 'spoiler': (0, 1)}
LIMITATIONS = [
    'Cayley alone owns flight dynamics; this is not a native JSBSim aircraft conversion.',
    'No ArduPlane, SITL, hardware, Unreal physics, or native engineering qualification.',
    'Still-air ISA with flat ground at origin; no network, streamed terrain or live weather.',
    'Airborne-only experiment stops above ground; takeoff and landing acceptance unavailable.',
    'No Systems module, random failures, electrical, tank-selector or instrument-error simulation.',
    'Control events are commanded normalized values; exported poses do not claim measured surfaces.',
    'Upstream aircraft estimates and known handbook misses remain; no real-aircraft validity claim.',
]


def default_request(aircraft='c172s'):
    return dict(schema_version=1, aircraft=aircraft, duration_s=10.0,
                origin=dict(airport='TEST', latitude=0.0, longitude=0.0, elevation_m=0.0),
                altitude_msl=1000.0, speed_mps=30.0, heading_true=0.0, pitch=0.0,
                controls=dict(pitch=0.0, roll=0.0, yaw=0.0, trim=0.0,
                              throttle=0.0 if aircraft == 'ask21' else 0.6,
                              mixture=1.0, prop=1.0, flaps=0.0, spoiler=0.0), events=[])


def _number(v, low, high, label):
    if type(v) not in (int, float) or not low <= v <= high or not math.isfinite(v):
        raise ValueError(f'{label} must be finite in [{low}, {high}]')
    return float(v)


def _controls(value):
    if not isinstance(value, dict) or not value or set(value) - CONTROLS.keys():
        raise ValueError('Unknown or empty control mapping')
    return {k: _number(v, *CONTROLS[k], k) for k, v in value.items()}


def validate_request(value, *, max_duration_s=120):
    if not isinstance(value, dict) or set(value) != set(default_request()):
        raise ValueError('Unexpected or missing headless request fields')
    if type(value['schema_version']) is not int or value['schema_version'] != 1 or value['aircraft'] not in AIRCRAFT:
        raise ValueError('Unsupported schema or aircraft')
    out = dict(value)
    out['duration_s'] = _number(value['duration_s'], .05, max_duration_s, 'duration_s')
    o = value['origin']
    if not isinstance(o, dict) or set(o) != {'airport', 'latitude', 'longitude', 'elevation_m'}:
        raise ValueError('Invalid origin')
    if not isinstance(o['airport'], str) or not o['airport'].isascii() or not o['airport'].isalnum() or not 3 <= len(o['airport']) <= 8:
        raise ValueError('Invalid airport label')
    out['origin'] = dict(airport=o['airport'], latitude=_number(o['latitude'], -85, 85, 'latitude'),
                         longitude=_number(o['longitude'], -180, 180, 'longitude'),
                         elevation_m=_number(o['elevation_m'], -500, 5000, 'elevation_m'))
    out['altitude_msl'] = _number(value['altitude_msl'], max(0, o['elevation_m'] + 100), 10000, 'altitude_msl')
    out['speed_mps'] = _number(value['speed_mps'], 15, 120, 'speed_mps')
    out['heading_true'] = _number(value['heading_true'], 0, 2 * math.pi, 'heading_true')
    out['pitch'] = _number(value['pitch'], -.3, .3, 'pitch')
    out['controls'] = _controls(value['controls'])
    if set(out['controls']) != set(CONTROLS):
        raise ValueError('Initial controls must be complete')
    events = value['events']
    if not isinstance(events, list) or len(events) > 64:
        raise ValueError('At most 64 control events')
    out['events'] = []
    previous = -1
    for event in events:
        if not isinstance(event, dict) or set(event) != {'time_s', 'controls'}:
            raise ValueError('Invalid control event')
        last_step_start = .0001 + (math.floor((out['duration_s'] - .0001) * 240) - 1) / 240
        time = _number(event['time_s'], 0, last_step_start, 'event time')
        if time <= previous:
            raise ValueError('Control event times must increase')
        previous = time
        out['events'].append(dict(time_s=time, controls=_controls(event['controls'])))
    if out['aircraft'] == 'ask21' and (out['controls']['throttle'] or any(e['controls'].get('throttle', 0) for e in out['events'])):
        raise ValueError('ASK 21 has no engine')
    return out


def _execute(request, *, cancel=None, timeout=180):
    verify_snapshot()
    node = shutil.which('node')
    if node is None:
        raise RuntimeError('Node.js is required for the unchanged Cayley source backend')
    process = subprocess.Popen([node, str(RESOURCES / 'headless.mjs'), str(SOURCE)],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, encoding='utf-8')
    # communicate drains pipes; a watcher supports cancellation without Tk calls in workers.
    finished = threading.Event()
    def watch():
        while not finished.wait(.05):
            if cancel is not None and cancel.is_set():
                process.terminate()
                return
    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    try:
        stdout, stderr = process.communicate(json.dumps(request, allow_nan=False), timeout=timeout)
        if cancel is not None and cancel.is_set():
            raise RuntimeError('Headless flight canceled; no result saved')
        if process.returncode:
            raise RuntimeError('Cayley source backend failed: ' + stderr[-2000:])
        verify_snapshot()
        return json.loads(stdout)
    except subprocess.TimeoutExpired as exc:
        process.kill()
        process.communicate()
        raise RuntimeError('Cayley source backend timed out; no result saved') from exc
    finally:
        finished.set()
        if process.poll() is None:
            process.kill()
            process.communicate()
        thread.join(timeout=1)


def run(request, *, cancel=None):
    request = validate_request(request)
    result = _execute(request, cancel=cancel)
    rows = result['samples']
    if not isinstance(rows, list) or not 1 <= len(rows) <= 2402:
        raise ValueError('Invalid source sample count')
    previous = -1
    for row in rows:
        if not isinstance(row, dict) or set(row) != {'t','north','east','altitude_msl','roll','pitch','heading_true','ias','tas'}:
            raise ValueError('Unexpected source sample fields')
        _number(row['t'], 0, request['duration_s'], 'sample time')
        if row['t'] <= previous:
            raise ValueError('Unordered source samples')
        for key in ('north', 'east'):
            _number(row[key], -500000, 500000, key)
        _number(row['altitude_msl'], -500, 50000, 'recorded altitude')
        for key in ('roll', 'pitch', 'heading_true'):
            _number(row[key], -2 * math.pi, 2 * math.pi, key)
        for key in ('ias', 'tas'):
            _number(row[key], 0, 1500, key)
        previous = row['t']
    return dict(schema_version=1, kind='redpoint-cayley-reference', source_commit=COMMIT,
                physics_authority='cayley-reference-only', units='SI-radians-NED-MSL',
                origin={**request['origin'], 'aircraft':request['aircraft']}, samples=rows,
                stop_reason=result['stop_reason'], request=request, limitations=LIMITATIONS,
                source_final=result['source_final'], execution=dict(step_hz=240, sample_hz=20,
                systems_enabled=False, environment='stillAir-ISA-flat-ground', network=False))


def conversion_report():
    catalog = _execute({'action':'catalog'})
    return dict(schema_version=1, source_commit=COMMIT, status='native-conversion-blocked',
                transferable=['source geometry', 'mass and payload', 'estimated inertia', 'control travel', 'contact geometry'],
                missing=['validated whole-airframe JSBSim aerodynamic tables and cross-couplings',
                         'JSBSim piston/propeller/governor maps equivalent to source blade-element plant',
                         'native system, gear/contact and aircraft-specific controller validation'],
                limitations=LIMITATIONS, aircraft=catalog)


def save(path, value):
    # Never replace a user's recording or write a native run manifest.
    with Path(path).open('x', encoding='utf-8') as f:
        json.dump(value, f, indent=2, allow_nan=False)
        f.write('\n')


MAX_REQUEST_BYTES = 64 * 1024


def load_request(path):
    with Path(path).open('rb') as file:
        raw = file.read(MAX_REQUEST_BYTES + 1)
    if len(raw) > MAX_REQUEST_BYTES:
        raise ValueError('Headless request exceeds 64 KiB')
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError('Duplicate request JSON key')
            result[key] = value
        return result
    return validate_request(json.loads(raw, object_pairs_hook=pairs))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--aircraft', choices=AIRCRAFT, default='c172s')
    p.add_argument('--duration', type=float, default=10)
    p.add_argument('--request', type=Path, help='Strict JSON request, replaces aircraft/duration options')
    p.add_argument('--output', type=Path, required=True, help='New JSON file; never overwritten')
    p.add_argument('--conversion-report', action='store_true')
    args = p.parse_args(argv)
    if args.output.exists():
        p.error('Output already exists')
    if args.conversion_report:
        value = conversion_report()
    else:
        request = load_request(args.request) if args.request else default_request(args.aircraft)
        if not args.request:
            request['duration_s'] = args.duration
        value = run(request)
    save(args.output, value)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
