"""Pure bounded admission for explicit prepared-model operations, not flight."""
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from .scoped_inspection import _object

SCENARIO_OPERATION_PROTOCOL = 1
MAX_SCENARIO_BYTES = 1024**2
OPERATIONS = frozenset({'prepare', 'engine-check'})


def encoded(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)+'\n').encode()


@dataclass(frozen=True)
class ScenarioAdmission:
    source: bytes
    request: bytes
    admission: bytes


def admit_scenario(raw, *, operation='prepare'):
    data = _object(raw, MAX_SCENARIO_BYTES)
    if operation not in OPERATIONS: raise ValueError('Unsupported scenario operation')
    if type(data.get('schema_version')) is not int or data['schema_version'] != 1:
        raise ValueError('Scenario schema 1 required')
    if type(data.get('name')) is not str or not 1 <= len(data['name']) <= 128:
        raise ValueError('Scenario name must be 1–128 characters')
    if type(data.get('overrides')) is not dict: raise ValueError('Scenario overrides required')
    for key, empty in [('sitl_executable', ''), ('viewer_command', []), ('mission_planner_command', [])]:
        if key in data and (type(data[key]) is not type(empty) or data[key] != empty):
            raise ValueError('Runtime commands are not admitted: '+key)
    for key in ('require_viewer', 'viewer_status'):
        if key in data and data[key] is not False: raise ValueError('Viewer execution is not admitted')
    world = data.get('world')
    if world is not None and (type(world) is not dict or world.get('mode', 'local') != 'local'):
        raise ValueError('Only local world metadata is admitted')
    # The inherited XML generator interpolates selected strings, including
    # contact names. Do not let document text create XML structure or includes.
    def safe_override(value):
        if type(value) is str:
            if not re.fullmatch('[A-Za-z0-9_]{1,128}',value):raise ValueError('Override strings require bounded ASCII identifiers')
        elif type(value) is dict:
            for key,child in value.items():
                if not re.fullmatch('[A-Za-z0-9_]{1,128}',key):raise ValueError('Override keys require bounded ASCII identifiers')
                safe_override(child)
        elif type(value) is list:
            if len(value)>4096:raise ValueError('Override list bound exceeded')
            for child in value:safe_override(child)
    safe_override(data['overrides'])
    contacts=data['overrides'].get('ground_contacts',{})
    if type(contacts) is dict and 'points' in contacts:
        points=contacts['points']
        if type(points) is not list or not 1<=len(points)<=256:raise ValueError('Bounded contact point list required')
        for point in points:
            if type(point) is not dict or set(point)!={'name','pos'} or type(point['name']) is not str:
                raise ValueError('Contact name and position required')
            if type(point['pos']) is not list or len(point['pos'])!=3 or any(type(v) not in (int,float) for v in point['pos']):
                raise ValueError('Contact position requires three finite numbers')
    name = data['overrides'].get('name')
    if name is not None and (type(name) is not str or not re.fullmatch('[A-Za-z0-9_]{1,128}', name)):
        raise ValueError('Bounded ASCII model basename required')
    if operation == 'engine-check' and any(data.get(key) is not None for key in ('aircraft_definition','flight_environment','fault_schedule')):
        raise ValueError('Engine check does not implement aircraft envelope/environment/fault adapters; prepare only')
    request = encoded(dict(protocol=1, kind='redpoint-owned-scenario-request', operation=operation,
        source_sha256=sha256(raw).hexdigest(), policy='fixed-model-preparation-v1',
        engine_steps=10 if operation=='engine-check' else 0, dt_seconds=.004 if operation=='engine-check' else None))
    admission = encoded(dict(protocol=1, kind='redpoint-scenario-admission',
        source_sha256=sha256(raw).hexdigest(), request_sha256=sha256(request).hexdigest(),
        operation=operation, document_commands_allowed=False, physical='not_assessed', numerical='not_assessed'))
    return ScenarioAdmission(raw, request, admission)
