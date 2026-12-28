"""Versioned geographic scenery, independent of the flight dynamics ground model."""
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import time
import uuid

from .scenario import PACKAGE, number

CESIUM_VERSION = '2.31.0'
TOKEN_ENV = 'SKYFALL_CESIUM_ION_TOKEN'
LEGACY_TOKEN_ENV = 'REDPOINT_CESIUM_ION_TOKEN'
DEG_M = 111319.5  # Same local-location convention as the pinned bridge/MAVLink missions.
MODES = {'local': 'Local demonstration scenery', 'cesium-ion': 'Cesium real-world scenery'}


def sites():
    return json.loads((PACKAGE / 'resources/world-sites.json').read_text())['sites']


def validate_world(world):
    if world is None: return {'schema_version': 1, 'mode': 'local'}
    if not isinstance(world, dict) or world.get('schema_version') != 1:
        raise ValueError('world requires schema_version 1')
    allowed = {'schema_version', 'mode', 'site_id', 'ion_asset_id', 'origin_height_ellipsoid_m', 'height_reference'}
    if set(world) - allowed: raise ValueError('Unknown world field (credentials belong in the local environment)')
    if world.get('mode') not in MODES: raise ValueError('Unknown scenery mode')
    if world['mode'] == 'cesium-ion':
        if type(world.get('ion_asset_id')) is not int or not 1 <= world['ion_asset_id'] <= 2**53-1:
            raise ValueError('Cesium ion asset ID must be a positive integer')
        number(world.get('origin_height_ellipsoid_m'), 'Visual home ellipsoid height', -1000, 10000)
        if not isinstance(world.get('height_reference'), str) or not 1 <= len(world['height_reference'].strip()) <= 240:
            raise ValueError('Describe the visual height reference (nominal or surveyed)')
        if world.get('site_id') not in {*sites(), 'custom'}: raise ValueError('Unknown world site')
    return deepcopy(world)


def apply_site(scenario, site_id):
    if site_id not in sites(): raise ValueError('Unknown simulation site')
    site = sites()[site_id]
    result = deepcopy(scenario)
    result['overrides'].setdefault('environment', {})['home'] = deepcopy(site['home'])
    result['world'] = dict(schema_version=1, mode='cesium-ion', site_id=site_id,
        ion_asset_id=2275207, origin_height_ellipsoid_m=site['origin_height_ellipsoid_m'],
        height_reference=site['height_reference'])
    return result


def pose_llh(home, ellipsoid_height, north, east, down):
    """Invert the bridge's local location convention, then apply the declared datum offset.

    This deliberately matches mission/MAVLink coordinates; it is not a geodesic
    integration of ground velocity or a replacement for JSBSim's internal position.
    """
    for value in (north, east, down, ellipsoid_height): number(value, 'World coordinate')
    return [home['lon'] + east / (DEG_M * math.cos(math.radians(home['lat']))),
            home['lat'] + north / DEG_M, ellipsoid_height - down]


def scene_document(scenario, model, *, replay=False, weather_visuals_version=3):
    world = validate_world(scenario.get('world'))
    if world['mode'] == 'local': return None
    home = deepcopy(model['environment']['home'])
    number(home['alt_m'], 'Simulation home altitude', -1000, 10000)
    from .flight_modes import flight_plan
    markers = []
    mode = scenario.get('flight_mode', 'mission')
    if mode != 'connectivity':
        items, _ = flight_plan(model, mode)
        for seq, item in enumerate(items):
            cmd, _, lat, lon, alt, *_ = item
            if cmd not in {16, 17, 18, 19, 21, 22}: continue
            markers.append({'sequence': seq, 'command': cmd, 'longitude': lon / 1e7,
                            'latitude': lat / 1e7, 'height_ellipsoid_m': world['origin_height_ellipsoid_m'] + alt})
    document = {'schema_version': 1, 'kind': 'redpoint-world', 'world': world, 'home': home,
            'coordinate_method': 'oxcart-location-111319.5',
            'datum_offset_m': world['origin_height_ellipsoid_m'] - home['alt_m'],
            'playback': 'replay' if replay else 'live', 'mission_markers': markers,
            'physics_ground': 'flat-at-simulation-home', 'visual_terrain_only': True,
            'cesium_version': CESIUM_VERSION}
    environment = scenario.get('flight_environment')
    if environment is not None:
        document['flight_environment'] = deepcopy(environment)
        if environment.get('historical_weather') is not None:
            from .historical_weather import conditions
            effective = conditions(environment['historical_weather'])
            for key in ('temperature_offset_c', 'pressure_sl_pa'):
                document['flight_environment'][key] = effective[key]
        if weather_visuals_version and environment.get('forecast_weather') is not None:
            from .forecast_weather import conditions
            effective = conditions(environment['forecast_weather'])
            for key in ('temperature_offset_c', 'pressure_sl_pa'):
                document['flight_environment'][key] = effective[key]
        document['physics_ground'] = 'bounded-elevation-grid' if environment['terrain'] else 'flat-at-simulation-home'
        document['terrain_overlay'] = 'green lines: dynamics surface; Cesium tiles remain visual'
    from .weather_visuals import weather_visuals
    visuals = weather_visuals(environment, version=weather_visuals_version or 1)
    if weather_visuals_version and visuals is not None:
        document['weather_visuals'] = visuals
    if scenario.get('aircraft_definition'):
        document['aircraft_sha256'] = model['_derived']['aircraft_sha256']
    return document


def _check_editor_build(command):
    """Compare the configured Win64 editor and project when both publish module IDs."""
    if len(command) < 2 or Path(command[0]).name.lower() != 'unrealeditor.exe':
        return
    editor = Path(command[0]).with_name('UnrealEditor.modules')
    viewer = Path(command[1]).parent / 'Binaries/Win64/UnrealEditor.modules'
    if not (editor.is_file() and viewer.is_file()):
        return

    def build_id(path):
        manifest = json.loads(path.read_bytes())
        value = manifest.get('BuildId') if isinstance(manifest, dict) else None
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f'Missing Unreal BuildId in {path}')
        return value

    if build_id(editor) != build_id(viewer):
        raise ValueError('Unreal editor and viewer build IDs differ. Rebuild the viewer with the selected editor.')


def ion_token(environ=None):
    env = os.environ if environ is None else environ
    return env.get(TOKEN_ENV, env.get(LEGACY_TOKEN_ENV, '')).strip()


def viewer_environment():
    """Pass the same session credential to either generation of the local viewer."""
    env = os.environ.copy()
    token = ion_token(env)
    if token:
        env[TOKEN_ENV] = env[LEGACY_TOKEN_ENV] = token
    else:
        env.pop(TOKEN_ENV, None)
        env.pop(LEGACY_TOKEN_ENV, None)
    return env


def validate_viewer(scenario, *, environ=None, require_weather_visuals=True, weather_visuals_version=3):
    command = scenario.get('viewer_command', [])
    _check_editor_build(command)

    def capabilities(path):
        if not path.is_file():
            return {}
        data = json.loads(path.read_bytes())
        if not isinstance(data, dict):
            raise ValueError('Invalid native viewer capability manifest')
        return data

    features = None
    if any(scenario.get(key) is not None for key in ('aircraft_definition','flight_environment')):
        if len(command) < 2: raise ValueError('Configure a native viewer before requesting native fidelity visualization')
        features = capabilities(Path(command[1]).parent / 'redpoint-viewer.json')
        if features.get('fidelity_version') != 1:
            raise ValueError('Rebuild the native viewer for flight fidelity (CG, playback delay and physical terrain overlay).')
    if validate_world(scenario.get('world'))['mode'] == 'local': return
    if not scenario.get('require_viewer') or len(command) < 2:
        raise ValueError('Cesium needs a configured native viewer. Run Configure-Cesium.ps1 first.')
    if features is None:
        features = capabilities(Path(command[1]).parent / 'redpoint-viewer.json')
    if features.get('cesium_version') != CESIUM_VERSION:
        raise ValueError('Rebuild the native viewer with Configure-Cesium.ps1 for Cesium 2.31.0.')
    from .weather_visuals import weather_visuals
    supported={1,2,3} if weather_visuals_version == 1 else {2,3} if weather_visuals_version == 2 else {3}
    if require_weather_visuals and weather_visuals(scenario.get('flight_environment')) is not None and features.get('weather_visuals_version') not in supported:
        raise ValueError('Rebuild the Cesium viewer for frozen weather sunlight and native weather effects.')
    if not ion_token(environ):
        raise ValueError('Set the Cesium ion token using Mission setup > Environment > Set token for this session.')


def viewer_command(scenario, run, model, *, replay=False, scene=None):
    """Freeze the geographic context before launch; secrets never enter argv/JSON."""
    require_weather_visuals = scene is None or 'weather_visuals' in scene
    weather_visuals_version = scene.get('weather_visuals', {}).get('schema_version', 1) if scene is not None else 3
    command = list(scenario.get('viewer_command', []))
    if not command: return command, None
    from .viewer_metrics import instrument
    command=instrument(command,run)
    if any(scenario.get(key) is not None for key in ('aircraft_definition','flight_environment')):
        validate_viewer(scenario, require_weather_visuals=require_weather_visuals, weather_visuals_version=weather_visuals_version)
        from .visual_identity import resolved_cg_flags
        expected = resolved_cg_flags(model)
        # Linked meshes already freeze these exact values for replay. Never
        # accept partial, conflicting or duplicate registration parameters.
        supplied = [x for x in command[2:] if x.lower().startswith('-redpointcg')]
        linked = any(x.lower().startswith('-oxcartstl=') for x in command[2:])
        if ((supplied and (not linked or supplied != expected)) or
                any(x.lower().startswith('-redpointplaybackdelay') for x in command[2:])):
            raise ValueError('Remove manually supplied SKYFALL CG/playback arguments')
        if not supplied:
            command += expected
        command.append('-RedpointPlaybackDelay=' + str(scenario.get('viewer_playback_delay_s',.05)))
    document = deepcopy(scene) if scene is not None else scene_document(scenario, model, replay=replay)
    if document is None: return command, None
    validate_viewer(scenario, require_weather_visuals=require_weather_visuals, weather_visuals_version=weather_visuals_version)
    if any(a.startswith('-RedpointWorld=') for a in command): raise ValueError('Remove manually supplied RedpointWorld argument')
    document['playback'] = 'replay' if replay else 'live'
    document['session'] = uuid.uuid4().hex
    run = Path(run)
    path = run / 'viewer-world.json'
    from .model import write_json
    write_json(path, document)
    # The empty engine map avoids the reference level's independently located scenery.
    command = [a for a in command if not a.startswith('/Game/') and not a.startswith('/Engine/')]
    command.insert(2, '/Engine/Maps/Entry?game=/Script/UEReferenceApp.OxcartGameMode')
    command.append('-RedpointWorld=' + str(path))
    return command, {'file': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                     'session': document['session'], 'world': document['world'], 'home': document['home']}


class WorldStatus:
    """Read only atomic, session-specific viewer observations; no control channel."""
    def __init__(self, run, context, *, clock=time.monotonic):
        self.path, self.context, self.clock = Path(run) / 'viewer-state.json', context, clock
        self.last_sequence, self.last_at, self.last_key = -1, clock(), None
        self.last = {'state': 'starting', 'progress': 0.0}

    def poll(self):
        try:
            data = json.loads(self.path.read_text())
            if data.get('session') == self.context['session'] and data.get('schema_version') == 1:
                seq, progress, state = data.get('sequence'), data.get('progress'), data.get('state')
                if (type(seq) is int and seq > self.last_sequence and state in {'streaming', 'view-loaded', 'load-error'}
                        and type(progress) in (int, float) and math.isfinite(progress) and 0 <= progress <= 100):
                    self.last_sequence, self.last_at = seq, self.clock()
                    self.last = {'state': state, 'progress': float(progress)}
        except (OSError, ValueError, AttributeError): pass
        result = dict(self.last)
        if self.clock() - self.last_at > 5: result['state'] = 'status-stale'
        key = (result['state'], int(result['progress'] // 10))
        if key == self.last_key: return None
        self.last_key = key
        return result


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('sites')
    select = sub.add_parser('configure')
    select.add_argument('--root', required=True, type=Path)
    select.add_argument('--site', required=True, choices=tuple(sites()))
    args = parser.parse_args(argv)
    if args.command == 'sites': print(json.dumps(sites(), indent=2)); return 0
    from .native import owned
    from .model import resolve, write_json
    pointer = json.loads(owned(args.root, args.root / '.runtime/native.json').read_text())
    path = owned(args.root, pointer['scenario'])
    scenario = apply_site(json.loads(path.read_text()), args.site)
    resolve(scenario)
    temporary = path.with_name('world-' + uuid.uuid4().hex + '.tmp')
    write_json(temporary, scenario)
    temporary.replace(path)
    print(path)
    return 0


if __name__ == '__main__': raise SystemExit(main())
