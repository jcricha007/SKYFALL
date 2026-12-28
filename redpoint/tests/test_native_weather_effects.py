"""Behavioral source contract plus portable native math, not UE visual acceptance."""
from copy import deepcopy
import shutil
import subprocess
import re

import pytest

from redpoint.aircraft_definition import digest
from redpoint.forecast_weather import conditions
from redpoint.scenario import PACKAGE
from redpoint.weather_visuals import weather_visuals
from test_forecast_weather import snapshot


def test_json_forward_declaration_matches_unreal_class_key(tmp_path):
    """UE 5.7/MSVC treats a class/struct mismatch here as build error C4099."""
    header = (PACKAGE / 'resources/RedpointWorld.h').read_text()
    declaration = re.findall(r'^(?:class|struct) FJsonObject;$', header, re.MULTILINE)
    assert declaration == ['class FJsonObject;']
    compiler = shutil.which('g++') or shutil.which('clang++')
    if not compiler:
        return  # Source contract checked; actual Unreal compile is separate.
    source = tmp_path / 'json-class.cpp'
    source.write_text('class FJsonObject {};\n' + declaration[0] + '\nint main() {}\n')
    subprocess.run([compiler, '-std=c++17', '-Wmismatched-tags', '-Werror',
                    '-fsyntax-only', str(source)], check=True)


def test_native_forecast_intent_is_frozen_and_does_not_mutate_physics():
    item = snapshot()
    original = deepcopy(item)
    before = conditions(item)
    visual = weather_visuals({'forecast_weather': item})
    assert visual['schema_version'] == 2
    assert visual['renderer']['rain'] == 'bounded-native-mesh-approximation'
    assert visual['renderer']['fog'] == 'bounded-native-height-fog'
    assert visual['renderer']['wind_gust_animation'] == 'metadata-only'
    assert visual['renderer']['radiation_brightness'] == 'metadata-only'
    assert conditions(item) == before
    assert item == original
    assert visual == weather_visuals({'forecast_weather': item})


@pytest.mark.parametrize('field', ['rain', 'snowfall', 'visibility', 'cloud_cover', 'cloud_cover_low'])
@pytest.mark.parametrize('bad', [-1, float('nan'), float('inf'), True, '1', 1000001])
def test_bad_forecast_values_rejected_before_native_launch(field, bad):
    item = snapshot()
    item['response']['hourly'][field][12] = bad
    try:
        item['response_sha256'] = digest(item['response'])
    except ValueError:
        pass  # Nonfinite JSON must also be rejected by conditions(), not only digest().
    with pytest.raises(ValueError):
        weather_visuals({'forecast_weather': item})


def test_null_and_zero_have_different_renderer_availability():
    item = snapshot()
    for field in ('rain', 'snowfall', 'visibility', 'cloud_cover', 'cloud_cover_low', 'cloud_cover_mid', 'cloud_cover_high'):
        item['response']['hourly'][field][12] = None
    item['response_sha256'] = digest(item['response'])
    visual = weather_visuals({'forecast_weather': item})
    assert all(visual['renderer'][key] == 'unavailable' for key in ('rain', 'snow', 'fog', 'clouds'))
    item['response']['hourly']['rain'][12] = 0
    item['response_sha256'] = digest(item['response'])
    assert weather_visuals({'forecast_weather': item})['renderer']['rain'] == 'bounded-native-mesh-approximation'


def test_native_source_contract_budget_ownership_and_legacy_boundary():
    source = (PACKAGE / 'resources/RedpointWorld.cpp').read_text()
    for required in ('if (WeatherSchema >= 2)', 'Kind == TEXT("forecast-model")',
                     '(*Value)->Type == EJson::Number', 'FTimespan::FromHours(1)',
                     'SetCollisionEnabled(ECollisionEnabled::NoCollision)',
                     'SetGenerateOverlapEvents(false)', 'SetCanEverAffectNavigation(false)',
                     'GetCameraLocation()', 'RedpointWeatherMath::RainCount(Rain)',
                     'RedpointWeatherMath::SnowCount(Snow)', 'RedpointWeatherMath::CloudCount(Covers[Layer])',
                     'WeatherFog->DestroyComponent()', 'RainMeshes->DestroyComponent()',
                     'SnowMeshes->DestroyComponent()', 'CloudMeshes->DestroyComponent()'):
        assert required in source
    tick = source.split('void URedpointWorld::TickWeatherEffects(float Dt)', 1)[1]
    assert 'NewObject' not in tick
    assert 'SpawnActor' not in tick
    assert 'Sky->' not in tick


def test_portable_native_weather_math(tmp_path):
    compiler = shutil.which('g++') or shutil.which('clang++')
    if not compiler:
        pytest.skip('C++ compiler unavailable; Unreal compile is separate acceptance')
    source = tmp_path / 'weather.cpp'
    source.write_text(r'''
#include "RedpointWeatherMath.h"
#include <cassert>
#include <limits>
using namespace RedpointWeatherMath;
int main() {
    for (double T = 0; T < 120; T += .03125) {
        const double Speed = GustSpeed(T, 12);
        assert(Speed >= 0 && Speed <= 12);
        const double Derivative = (GustDistance(T + 1e-5, 12) - GustDistance(T - 1e-5, 12)) / 2e-5;
        assert(std::abs(Derivative - Speed) < 1e-6);
        for (double X : {-1e8, -1800., 0., 1800., 1e8}) {
            const double P = Wrap(X + T * 15000, 3600);
            assert(P >= -1800 && P < 1800);
        }
    }
    assert(GustDistance(8, 12) == 48);
    assert(GustDistance(120, 0) == 0);

    for (double Bad : {-1.0, 1000001.0, std::numeric_limits<double>::quiet_NaN(), std::numeric_limits<double>::infinity()}) {
        assert(!Valid(Bad, 1000000));
        assert(RainCount(Bad) == 0 && SnowCount(Bad) == 0 && CloudCount(Bad) == 0);
        assert(FogDensity(Bad) == 0);
    }
    assert(RainCount(0) == 0 && SnowCount(0) == 0 && CloudCount(0) == 0);
    assert(RainCount(.001) == 1 && SnowCount(.001) == 1 && CloudCount(.001) == 1);
    assert(RainCount(1000) == 256 && SnowCount(1000) == 128 && CloudCount(100) == 12);
    assert(FogDensity(0) == .2 && FogDensity(50) == .2);
    double Previous = 1;
    for (int V = 0; V <= 1000000; V += 10) {
        double Density = FogDensity(V);
        assert(Density >= 0 && Density <= .2 && Density <= Previous);
        Previous = Density;
    }
    for (int V = 0; V <= 1000; ++V) {
        assert(RainCount(V) <= 256 && SnowCount(V) <= 128 && CloudCount(V) <= 12);
    }
}
''')
    executable = tmp_path / 'weather'
    subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', str(PACKAGE / 'resources'), str(source), '-o', str(executable)], check=True)
    subprocess.run([str(executable)], check=True)


def test_explicit_sun_only_contract_does_not_acquire_native_effects():
    visual = weather_visuals({'forecast_weather': snapshot()}, version=1)
    assert visual['schema_version'] == 1
    assert all(visual['renderer'][key] == 'metadata-only' for key in ('rain', 'snow', 'fog', 'clouds'))
    with pytest.raises(ValueError, match='version'):
        weather_visuals({}, version=4)


def test_capability_migration_accepts_v1_only_for_legacy_scenes(tmp_path):
    import json
    from redpoint.forecast_weather import attach
    from redpoint.scenario import default_scenario
    from redpoint.world import validate_viewer
    scenario = attach(default_scenario(), snapshot())
    scenario['world'] = dict(schema_version=1, mode='cesium-ion', site_id='custom', ion_asset_id=2275207,
                             origin_height_ellipsoid_m=0, height_reference='synthetic test')
    project = tmp_path / 'viewer.uproject'
    project.write_text('{}')
    scenario.update(viewer_command=['UnrealEditor.exe', str(project)], require_viewer=True)
    capability = dict(schema_version=1, cesium_version='2.31.0', fidelity_version=1, weather_visuals_version=1)
    path = tmp_path / 'redpoint-viewer.json'
    path.write_text(json.dumps(capability))
    with pytest.raises(ValueError, match='native weather effects'):
        validate_viewer(scenario, environ={'REDPOINT_CESIUM_ION_TOKEN': 'synthetic'})
    validate_viewer(scenario, environ={'REDPOINT_CESIUM_ION_TOKEN': 'synthetic'}, weather_visuals_version=1)
    capability['weather_visuals_version'] = 3
    path.write_text(json.dumps(capability))
    validate_viewer(scenario, environ={'REDPOINT_CESIUM_ION_TOKEN': 'synthetic'}, weather_visuals_version=1)
    validate_viewer(scenario, environ={'REDPOINT_CESIUM_ION_TOKEN': 'synthetic'})
