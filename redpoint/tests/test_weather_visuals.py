import json
from copy import deepcopy
from pathlib import Path

import pytest

from redpoint.historical_weather import attach
from redpoint.model import resolve
from redpoint.scenario import default_scenario
from redpoint.weather_visuals import weather_visuals, VISUAL_FIELDS
from redpoint.world import scene_document, validate_viewer
from test_historical_weather import snapshot


def test_historical_visuals_preserve_unknown_conditions_and_source():
    item=snapshot(); environment={'historical_weather':item}; original=deepcopy(environment)
    data=weather_visuals(environment)
    assert data['sample_utc']=='2025-01-15T12:00:00Z'
    assert data['source']['response_sha256']==item['response_sha256']
    assert data['source']['retrieved_utc']==item['retrieved_utc']
    assert data['visual']==dict.fromkeys(VISUAL_FIELDS)
    assert data['upper_air_coverage'] is None
    assert data['time_policy']=='frozen-selected-hour'
    assert data['renderer']['rain']=='unavailable'
    assert environment==original
    data['surface_wind_ned_mps'][0]=999
    assert environment==original


def test_visuals_no_weather_and_conflicting_sources():
    assert weather_visuals(None) is None
    assert weather_visuals({}) is None
    with pytest.raises(ValueError,match='not both'):
        weather_visuals({'historical_weather':snapshot(),'forecast_weather':{}})


def test_scene_freezes_identical_weather_sun_for_live_and_replay():
    scenario=attach(default_scenario(),snapshot())
    scenario['world']=dict(schema_version=1,mode='cesium-ion',site_id='custom',ion_asset_id=2275207,
                           origin_height_ellipsoid_m=0,height_reference='synthetic test')
    model,_=resolve(scenario)
    a=scene_document(scenario,model);b=scene_document(scenario,model,replay=True)
    assert a['weather_visuals']==b['weather_visuals']
    assert a['playback']=='live' and b['playback']=='replay'
    assert a['weather_visuals']['source']['model']=='ERA5'
    scenario['flight_environment']['historical_weather']['selected_hour_utc']=0
    assert a['weather_visuals']['sample_utc']=='2025-01-15T12:00:00Z'


def test_old_viewer_rejected_for_weather_sun(tmp_path):
    scenario=attach(default_scenario(),snapshot())
    scenario['world']=dict(schema_version=1,mode='cesium-ion',site_id='custom',ion_asset_id=2275207,
                           origin_height_ellipsoid_m=0,height_reference='synthetic test')
    project=tmp_path/'viewer.uproject';project.write_text('{}')
    scenario['viewer_command']=['UnrealEditor.exe',str(project)];scenario['require_viewer']=True
    capability=tmp_path/'redpoint-viewer.json'
    data=dict(schema_version=1,cesium_version='2.31.0',fidelity_version=1)
    capability.write_text(json.dumps(data))
    with pytest.raises(ValueError,match='frozen weather sunlight'):
        validate_viewer(scenario,environ={'REDPOINT_CESIUM_ION_TOKEN':'synthetic'})
    data['weather_visuals_version']=3;capability.write_text(json.dumps(data))
    validate_viewer(scenario,environ={'REDPOINT_CESIUM_ION_TOKEN':'synthetic'})


def test_unreal_adapter_uses_frozen_utc_without_daylight_savings():
    from redpoint.scenario import PACKAGE
    source=(PACKAGE/'resources/RedpointWorld.cpp').read_text()
    for required in ('FDateTime::ParseIso8601','Sky->TimeZone = 0.0',
                     'Sky->UseDaylightSavingTime = false','Sky->UpdateSun()',
                     'weather effects: metadata only'):
        assert required in source


def test_forecast_scene_keeps_intervals_missing_values_and_upper_air():
    from test_forecast_weather import snapshot as forecast_snapshot
    from redpoint.forecast_weather import attach as attach_forecast, conditions
    from redpoint.aircraft_definition import digest
    item=forecast_snapshot();item['response']['hourly']['rain'][12]=None
    item['response']['hourly']['temperature_2m'][12]=20
    item['response_sha256']=digest(item['response'])
    scenario=attach_forecast(default_scenario(),item)
    scenario['world']=dict(schema_version=1,mode='cesium-ion',site_id='custom',ion_asset_id=2275207,
                           origin_height_ellipsoid_m=0,height_reference='synthetic test')
    model,_=resolve(scenario);data=scene_document(scenario,model);visual=data['weather_visuals']
    c=conditions(item)
    assert visual['source']['kind']=='forecast-model'
    assert visual['visual']['rain_mm'] is None
    assert visual['visual_intervals']['rain_mm']==c['visual_intervals']['rain_mm']
    assert visual['upper_air_coverage']['max_asl_m']==c['profile_max_asl_m']
    assert data['flight_environment']['temperature_offset_c']==c['temperature_offset_c']
    assert scenario['flight_environment']['temperature_offset_c']==0
    assert visual==scene_document(scenario,model,replay=True)['weather_visuals']


@pytest.mark.parametrize('source',['historical','forecast'])
@pytest.mark.parametrize('version',[0,1,2,3])
def test_legacy_weather_replay_preserves_saved_scene_without_new_lighting(tmp_path,monkeypatch,source,version):
    import hashlib
    import sys
    from redpoint.model import prepare, write_json
    from redpoint.world import viewer_command
    from redpoint.world_replay import replay_context
    from redpoint.protocol import Pose
    if source=='forecast':
        from test_forecast_weather import snapshot as make_snapshot
        from redpoint.forecast_weather import attach as apply_weather
    else:
        make_snapshot=snapshot;apply_weather=attach
    scenario=apply_weather(default_scenario(),make_snapshot())
    scenario['world']=dict(schema_version=1,mode='cesium-ion',site_id='custom',ion_asset_id=2275207,
                           origin_height_ellipsoid_m=0,height_reference='synthetic test')
    project=tmp_path/'viewer.uproject';project.write_text('{}')
    scenario.update(viewer_command=[sys.executable,str(project)],require_viewer=True)
    capability=dict(schema_version=1,cesium_version='2.31.0',fidelity_version=1)
    if version:
        capability['weather_visuals_version'] = version
    write_json(tmp_path/'redpoint-viewer.json',capability)
    monkeypatch.setenv('REDPOINT_CESIUM_ION_TOKEN','synthetic')
    run=prepare(scenario,tmp_path/'saved');model,_=resolve(scenario)
    legacy=scene_document(scenario,model,weather_visuals_version=version)
    if version:
        assert legacy['weather_visuals']['schema_version'] == version
        if version == 1:assert legacy['weather_visuals']['renderer']['rain'] == 'metadata-only'
    else:
        assert 'weather_visuals' not in legacy
    legacy['session']='a'*32;write_json(run/'viewer-world.json',legacy)
    meta=json.loads((run/'run.json').read_text());meta.update(state='mission-ended',world={'sha256':hashlib.sha256((run/'viewer-world.json').read_bytes()).hexdigest()})
    write_json(run/'run.json',meta)
    pose=Pose(0,0,0,-35,0,0,0,22,0,0,0,.5,2)
    (run/'poses.jsonl').write_text(json.dumps(pose.dict())+'\n')
    _,resolved,saved_model,frozen=replay_context(run/'poses.jsonl',scenario)
    assert frozen==legacy
    output=tmp_path/'replay';output.mkdir()
    _,context=viewer_command(resolved,output,saved_model,replay=True,scene=frozen)
    saved=json.loads((output/context['file']).read_text())
    if version:
        assert saved['weather_visuals'] == legacy['weather_visuals']
    else:
        assert 'weather_visuals' not in saved
    assert saved['flight_environment']==legacy['flight_environment']
    # A changed legacy scene still fails its original hash.
    (run/'viewer-world.json').write_text('{}')
    with pytest.raises(ValueError,match='missing or changed'):
        replay_context(run/'poses.jsonl',scenario)
