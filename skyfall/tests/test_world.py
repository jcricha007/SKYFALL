"""Geographic contracts are tested independently of streamed imagery and Unreal."""
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess

import pytest
from skyfall import world, native
from skyfall.model import resolve
from skyfall.scenario import default_scenario, PACKAGE, VENDOR
from skyfall.scenario_ui import form_values, apply_values
from test_native import installation, put
from test_native_toolchain import msvc_installation, put_toolset


@pytest.mark.parametrize('site_id', ['china-lake', 'dix-park'])
def test_sites_share_home_with_mission_and_preserve_flight_math(site_id):
    original = default_scenario()
    scenario = world.apply_site(original, site_id)
    model, _ = resolve(scenario)
    baseline, _ = resolve(original)
    assert 'world' not in original
    assert model['environment']['home'] == world.sites()[site_id]['home']
    for group in ('mass', 'propulsion', 'aero', 'launch', 'test_mission'):
        assert model[group] == baseline[group]
    scene = world.scene_document(scenario, model)
    home = model['environment']['home']
    height = scenario['world']['origin_height_ellipsoid_m']
    assert scene['visual_terrain_only'] and scene['physics_ground'] == 'flat-at-simulation-home'
    assert scene['datum_offset_m'] == height - home['alt_m']
    # Uploaded waypoint #2 and a pose at its N/E/altitude must have the same LLH.
    n, e, alt = model['test_mission']['waypoints'][0]
    actual = world.pose_llh(home, height, n, e, -alt)
    marker = scene['mission_markers'][2]
    assert actual == pytest.approx([marker['longitude'], marker['latitude'], marker['height_ellipsoid_m']], abs=1e-7)
    values, points = form_values(scenario)
    roundtrip = apply_values(scenario, values, points)
    assert roundtrip['world'] == scenario['world']
    assert resolve(roundtrip)[0] == model
    values['home_lat'] = '36.0'
    assert apply_values(scenario, values, points)['world']['site_id'] == 'custom'


@pytest.mark.parametrize('field,value', [('ion_asset_id', True), ('ion_asset_id', 1.5),
    ('origin_height_ellipsoid_m', float('nan')), ('site_id', 'unknown'), ('height_reference', ''),
    ('ion_token', 'secret')])
def test_invalid_scene_cannot_be_saved(field, value):
    scenario = world.apply_site(default_scenario(), 'dix-park')
    scenario['world'][field] = value
    with pytest.raises(ValueError): resolve(scenario)


def test_cpp_position_and_attitude_axes_match_known_geographic_displacements(tmp_path):
    compiler = shutil.which('g++') or shutil.which('clang++')
    if not compiler: pytest.skip('Portable C++ compiler unavailable; Unreal build remains the Windows gate')
    source = tmp_path / 'geo.cpp'
    source.write_text('''#include "RedpointGeoMath.h"
#include <iomanip>
#include <iostream>
int main() {
    double lat, lon, h, n, e, d, heading;
    while (std::cin >> lat >> lon >> h >> n >> e >> d >> heading) {
        const auto p = RedpointGeoMath::Position(lat,lon,h,n,e,d);
        const auto yaw = RedpointGeoMath::EastSouthUpYaw(heading) * std::acos(-1.0) / 180.0;
        std::cout << std::setprecision(17) << p.Longitude << " " << p.Latitude << " " << p.Height
                  << " " << std::cos(yaw) << " " << std::sin(yaw) << "\\n";
    }
}''')
    exe = tmp_path / 'geo-test'
    subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', str(PACKAGE / 'resources'), str(source), '-o', str(exe)], check=True, capture_output=True)
    vectors = []
    for site in world.sites().values():
        lat, lon = site['home']['lat'], site['home']['lon']
        for heading, direction in [(0, (0,-1)), (90, (1,0)), (180, (0,1)), (270, (-1,0))]:
            vectors.append((lat, lon, site['origin_height_ellipsoid_m'], 111.3195, 111.3195*math.cos(math.radians(lat)), -35, heading, direction))
    output = subprocess.run([str(exe)], input='\n'.join(' '.join(map(str, row[:7])) for row in vectors), text=True, capture_output=True, check=True)
    for row, line in zip(vectors, output.stdout.splitlines(), strict=True):
        lon, lat, height, x, y = map(float, line.split())
        assert [lon, lat, height] == pytest.approx([row[1]+.001, row[0]+.001, row[2]+35], abs=1e-10)
        assert [x,y] == pytest.approx(row[7], abs=1e-12)


def test_native_cesium_copy_preserves_source_plugin_and_vendor(installation, msvc_installation):
    root, source, env = installation
    compiler = put_toolset(msvc_installation[0], '14.44.35207')
    engine = Path(env['ProgramFiles']) / 'Epic Games/UE_5.7'
    put(engine / 'Engine/Build/Build.version', b'{"MajorVersion":5,"MinorVersion":7}')
    plugin = root / '.runtime/plugin'
    put(plugin / 'CesiumForUnreal.uplugin', b'{"VersionName":"2.31.0"}')
    put(plugin / 'Binaries/Win64/UnrealEditor-CesiumRuntime.dll')
    put(plugin / 'Intermediate/Build/Win64/UnrealGame/CesiumRuntime.precompiled')
    before = {p: p.read_bytes() for directory in (source.parent, plugin, VENDOR) for p in directory.rglob('*') if p.is_file()}
    setup = native.prepare_native(root, native.discover(root, environ=env), cesium_plugin=plugin)
    meta = json.loads(setup.read_text())
    assert meta['build']['toolchain']['directory'] == str(compiler)
    assert meta['build']['arguments'][-2:] == ['-Compiler=VisualStudio2022', '-CompilerVersion=14.44.35207']
    copied = Path(meta['project']).parent
    assert json.loads((copied / 'redpoint-viewer.json').read_text())['cesium_version'] == world.CESIUM_VERSION
    assert (copied / 'Plugins/CesiumForUnreal/Binaries/Win64/UnrealEditor-CesiumRuntime.dll').is_file()
    assert (copied / 'Plugins/CesiumForUnreal/Intermediate/Build/Win64/UnrealGame/CesiumRuntime.precompiled').is_file()
    assert (copied / 'Source/UEReferenceApp/RedpointWorld.cpp').read_bytes() == (PACKAGE / 'resources/RedpointWorld.cpp').read_bytes()
    assert all(p.read_bytes() == content for p, content in before.items())
    with pytest.raises(FileNotFoundError, match='build has not produced'): native.activate(root, setup)
    put(copied / 'Binaries/Win64/UnrealEditor-UEReferenceApp.dll')
    native.activate(root, setup)
    # Refresh repeats discovery rather than pinning a removed installation.
    shutil.rmtree(compiler)
    replacement = put_toolset(msvc_installation[1], '14.44.35210')
    refreshed = json.loads(native.prepare_refresh(root).read_text())
    assert refreshed['cesium_plugin'] == str(plugin)
    assert refreshed['project'] != meta['project']
    assert refreshed['build']['toolchain']['directory'] == str(replacement)
    assert refreshed['build']['arguments'][-2:] == ['-Compiler=VisualStudio2022', '-CompilerVersion=14.44.35210']


def test_missing_token_or_adapter_fails_before_launch(tmp_path, monkeypatch):
    scenario = world.apply_site(default_scenario(), 'china-lake')
    with pytest.raises(ValueError, match='Configure-Cesium'): world.validate_viewer(scenario, environ={})
    project = put(tmp_path / 'viewer/UEReferenceApp.uproject')
    scenario.update(require_viewer=True, viewer_command=['UnrealEditor.exe', str(project)])
    with pytest.raises(ValueError, match='Rebuild'): world.validate_viewer(scenario, environ={})
    put(project.parent / 'redpoint-viewer.json', b'{"cesium_version":"2.31.0"}')
    with pytest.raises(ValueError, match='token'): world.validate_viewer(scenario, environ={})
    monkeypatch.setenv(world.TOKEN_ENV, 'private-fixture-token')
    model, _ = resolve(scenario)
    command, meta = world.viewer_command(scenario, tmp_path, model)
    assert '/Engine/Maps/Entry?' in command[2]
    doc = json.loads((tmp_path / 'viewer-world.json').read_text())
    assert meta['sha256'] == hashlib.sha256((tmp_path / 'viewer-world.json').read_bytes()).hexdigest()
    assert 'private-fixture-token' not in json.dumps([command, meta, doc])


def test_viewer_observations_ignore_foreign_stale_and_malformed_status(tmp_path):
    clock = [0.]
    status = world.WorldStatus(tmp_path, {'session': 'this-run'}, clock=lambda: clock[0])
    def put_status(session='this-run', seq=1, progress=45., state='streaming'):
        (tmp_path / 'viewer-state.json').write_text(json.dumps(dict(schema_version=1, session=session, sequence=seq, progress=progress, state=state)))
    assert status.poll()['state'] == 'starting'
    put_status(session='another-run'); assert status.poll() is None
    put_status(); assert status.poll() == {'state':'streaming', 'progress':45.}
    put_status(seq=1, progress=100, state='view-loaded'); assert status.poll() is None
    clock[0] = 6; assert status.poll()['state'] == 'status-stale'
    put_status(seq=2, progress=float('nan')); assert status.poll() is None
    put_status(seq=3, progress=100, state='view-loaded'); assert status.poll()['state'] == 'view-loaded'
    put_status(seq=4, state='load-error'); assert status.poll()['state'] == 'load-error'


def test_session_credential_aliases_for_existing_and_rebuilt_viewers(monkeypatch):
    monkeypatch.delenv(world.TOKEN_ENV, raising=False)
    monkeypatch.setenv(world.LEGACY_TOKEN_ENV, 'prior-fixture')
    assert world.viewer_environment()[world.TOKEN_ENV] == 'prior-fixture'
    monkeypatch.setenv(world.TOKEN_ENV, 'session-fixture')
    assert world.viewer_environment()[world.LEGACY_TOKEN_ENV] == 'session-fixture'
    monkeypatch.setenv(world.TOKEN_ENV, '')
    assert world.LEGACY_TOKEN_ENV not in world.viewer_environment()
