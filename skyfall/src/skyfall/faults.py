"""Deterministic native fault schedules, not a second flight-dynamics engine."""
from copy import deepcopy
import csv
import json
import math
import xml.etree.ElementTree as ET

from .scenario import number

SURFACES = ('aileron', 'elevator', 'rudder')
KINDS = ('edf-power', 'control-jam', 'control-runaway')
LIMITATIONS = ('Synthetic EDF thrust availability and surface-position faults only; no piston, '
              'electrical-network, structural damage or reliability model. Battery draw remains nominal. '
              'Sensor noise, freeze and delay use flight_environment. Integration evidence is not accuracy validation.')


def default_faults():
    return {'schema_version': 1, 'events': []}


def validate_faults(data, duration=None):
    if data is None:
        return None
    if not isinstance(data, dict) or set(data) != {'schema_version', 'events'}:
        raise ValueError('fault_schedule requires schema_version and events only')
    if type(data['schema_version']) is not int or data['schema_version'] != 1:
        raise ValueError('Unsupported fault schedule version')
    events = data['events']
    if not isinstance(events, list) or len(events) > 100:
        raise ValueError('Fault schedule permits at most 100 events')
    ids, windows = set(), {}
    for event in events:
        if not isinstance(event, dict):
            raise ValueError('Fault event must be an object')
        kind = event.get('kind')
        if kind not in KINDS:
            raise ValueError('Unsupported fault kind; piston and electrical faults are not modeled')
        required = {'id', 'kind', 'start_s', 'duration_s', 'target'}
        if kind == 'edf-power': required |= {'fraction'}
        if kind == 'control-runaway': required |= {'position_norm', 'rate_norm_s'}
        if set(event) != required:
            raise ValueError(f'{kind} requires exactly {sorted(required)}')
        identity = event['id']
        if not isinstance(identity, str) or not identity.strip() or len(identity) > 80 or identity in ids:
            raise ValueError('Fault IDs must be unique nonempty strings of at most 80 characters')
        ids.add(identity)
        start = number(event['start_s'], 'Fault start', 0, 86400)
        length = number(event['duration_s'], 'Fault duration', .004, 86400)
        if duration is not None and start + length > duration:
            raise ValueError('Fault window must fit within scenario duration')
        target = event['target']
        if target not in (('edf',) if kind == 'edf-power' else SURFACES):
            raise ValueError('Fault target is not supported by this model')
        if kind == 'edf-power': number(event['fraction'], 'Available thrust fraction', 0, 1)
        if kind == 'control-runaway':
            number(event['position_norm'], 'Runaway endpoint', -1, 1)
            number(event['rate_norm_s'], 'Runaway rate', .001, 100)
        for a, b in windows.setdefault(target, []):
            if start < b and start + length > a:
                raise ValueError('Overlapping faults on the same target are ambiguous')
        windows[target].append((start, start + length))
    return data


def adapt_xml(xml, schedule):
    """Gate against actual generated components; never invent unavailable systems."""
    validate_faults(schedule)
    root = ET.fromstring(xml)
    fcs = root.find('flight_control')
    force = root.find(".//fcs_function[@name='external_reactions/edf/magnitude']/function/product")
    if fcs is None or force is None:
        raise ValueError('Fault adapter requires the native EDF force model')
    ET.SubElement(fcs, 'property', {'value': '1'}).text = 'fault/edf-availability'
    ET.SubElement(force, 'property').text = 'fault/edf-availability'
    for surface in SURFACES:
        name = f'fcs/{surface}-pos-rad'
        channel = next((c for c in fcs.findall('channel') if c.find(f"aerosurface_scale[@name='{name}']") is not None), None)
        if channel is None:
            raise ValueError(f'Fault adapter requires native {surface} actuator')
        channel.find(f"aerosurface_scale[@name='{name}']").set('name', name + '-nominal')
        for suffix in ('active', 'position-rad'):
            ET.SubElement(fcs, 'property', {'value': '0'}).text = f'fault/{surface}-{suffix}'
        switch = ET.SubElement(channel, 'switch', {'name': name})
        ET.SubElement(switch, 'default', {'value': name + '-nominal'})
        ET.SubElement(switch, 'test', {'value': f'fault/{surface}-position-rad'}).text = f'fault/{surface}-active EQ 1'
    return ET.tostring(root, encoding='unicode')


class FaultRuntime:
    """Apply before each JSBSim step; record actual engine outputs after it."""
    def __init__(self, schedule, model, run):
        validate_faults(schedule)
        self.events = deepcopy(schedule['events'])
        self.model, self.run_dir = model, run
        self.records = {e['id']: dict(requested=e, status='not-applied', samples=0) for e in self.events}
        self.current, self.positions = {}, {}
        self.log = (run / 'fault-output.csv').open('x', newline='', buffering=1)
        self.writer = csv.writer(self.log)
        self.writer.writerow(['t', 'id', 'kind', 'target', 'command_norm', 'applied_value', 'actual_output', 'output_unit'])
        self.last_time = None

    def before_step(self, engine, t, dt):
        number(t, 'Fault clock', 0)
        if self.last_time is not None and t < self.last_time - 1e-9:
            raise RuntimeError('Fault clock moved backwards')
        self.last_time = t
        self.current = {}
        engine['fault/edf-availability'] = 1
        for surface in SURFACES: engine[f'fault/{surface}-active'] = 0
        for event in self.events:
            if not event['start_s'] <= t < event['start_s'] + event['duration_s']:
                continue
            target, identity = event['target'], event['id']
            if target == 'edf':
                applied = event['fraction']
                engine['fault/edf-availability'] = applied
                command = engine['edf/throttle-cmd-norm']
            else:
                maximum = math.radians(self.model['controls'][target]['max_deg'])
                if identity not in self.positions:
                    self.positions[identity] = max(-1., min(1., engine[f'fcs/{target}-pos-rad'] / maximum))
                position = self.positions[identity]
                if event['kind'] == 'control-runaway':
                    distance = event['position_norm'] - position
                    position += math.copysign(min(abs(distance), event['rate_norm_s'] * dt), distance)
                self.positions[identity] = position
                applied = position
                engine[f'fault/{target}-active'] = 1
                engine[f'fault/{target}-position-rad'] = position * maximum
                command = engine[f'fcs/{target}-cmd-norm']
            self.current[identity] = (event, command, applied)

    def after_step(self, engine, t):
        for identity, (event, command, applied) in self.current.items():
            target = event['target']
            prop = 'external_reactions/edf/magnitude' if target == 'edf' else f'fcs/{target}-pos-rad'
            actual = engine[prop]
            number(actual, 'Applied fault output')
            record = self.records[identity]
            record.setdefault('first_applied_s', t)
            record.update(status='applied', last_applied_s=t, samples=record['samples'] + 1)
            self.writer.writerow([t, identity, event['kind'], target, command, applied, actual,
                                  'lbf' if target == 'edf' else 'rad'])

    def close(self):
        self.log.close()
        (self.run_dir / 'fault-result.json').write_text(json.dumps(dict(schema_version=1,
            events=list(self.records.values()), limitations=LIMITATIONS), indent=2) + '\n', encoding='utf-8')
