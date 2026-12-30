"""Vulcan visual and frozen weather integration contracts."""
import json
from copy import deepcopy

import pytest
from skyfall.native_viewer import install_overlay, install_cesium_overlay
from skyfall.scenario import default_scenario
from skyfall.vulcan import visual_scenario
from skyfall.model import resolve
from skyfall.world import scene_document, validate_viewer


def project(tmp_path, cesium=True):
    module=tmp_path/'Source/UEReferenceApp';module.mkdir(parents=True)
    (module/'UEReferenceApp.Build.cs').write_text('public UEReferenceApp(ReadOnlyTargetRules Target) : base(Target) { }')
    path=tmp_path/'UEReferenceApp.uproject';path.write_text('{}')
    install_overlay(tmp_path)
    if cesium: install_cesium_overlay(tmp_path)
    return path


def weather(kind):
    if kind=='historical':
        from test_historical_weather import snapshot
        from skyfall.historical_weather import attach
    else:
        from test_forecast_weather import snapshot
        from skyfall.forecast_weather import attach
    return attach(default_scenario(),snapshot())


def test_cesium_overlay_retains_both_capabilities(tmp_path):
    project(tmp_path)
    data=json.loads((tmp_path/'redpoint-viewer.json').read_text())
    assert data==dict(schema_version=1,cesium_version='2.31.0',fidelity_version=1,vulcan_visual_version=1,weather_visuals_version=3,window_receipt_version=1,shutdown_version=1)
    module=tmp_path/'Source/UEReferenceApp'
    assert 'RedpointVulcanVisual' in (module/'OxcartPlane.cpp').read_text()
    assert 'Sky->TimeZone = 0.0' in (module/'RedpointWorld.cpp').read_text()
    assert (module/'RedpointWeatherMath.h').is_file()
    hud=(module/'OxcartHUD.cpp').read_text()
    assert 'VULCAN VISUAL ONLY - dynamics unchanged' in hud
    assert 'Plane->RedpointWorld->Display' in hud


def test_non_cesium_overlay_does_not_claim_weather(tmp_path):
    project(tmp_path,cesium=False)
    data=json.loads((tmp_path/'redpoint-viewer.json').read_text())
    assert data['vulcan_visual_version']==1
    assert 'weather_visuals_version' not in data


def test_commented_slate_dependency_does_not_suppress_link_requirement(tmp_path):
    module=tmp_path/'Source/UEReferenceApp';module.mkdir(parents=True)
    build=module/'UEReferenceApp.Build.cs'
    build.write_text('public UEReferenceApp(ReadOnlyTargetRules Target) : base(Target) {\n'
        '// PrivateDependencyModuleNames.AddRange(new string[] { "SlateCore" });\n}')
    (tmp_path/'UEReferenceApp.uproject').write_text('{}')
    install_overlay(tmp_path)
    import re
    active=re.sub(r'//[^\n]*','',build.read_text())
    assert '"SlateCore"' in active and '"ApplicationCore"' in active
    assert (module/'OxcartPlane.cpp').read_text().splitlines()[0]=='#include "OxcartPlane.h"'


@pytest.mark.parametrize('kind',['historical','forecast'])
def test_visual_substitution_preserves_weather_and_physics(tmp_path,kind):
    path=project(tmp_path)
    s=weather(kind)
    s['world']=dict(schema_version=1,mode='cesium-ion',site_id='custom',ion_asset_id=2275207,origin_height_ellipsoid_m=0,height_reference='synthetic test')
    s.update(viewer_command=['UnrealEditor.exe',str(path)],require_viewer=True)
    before=deepcopy(s)
    output=visual_scenario(s,tmp_path/'vulcan.stl')
    assert s==before
    assert output['flight_environment']==s['flight_environment']
    model,_=resolve(s);visual_model,_=resolve(output)
    assert visual_model==model
    assert scene_document(output,visual_model)['weather_visuals']==scene_document(s,model)['weather_visuals']
    assert scene_document(output,visual_model)['weather_visuals']==scene_document(output,visual_model,replay=True)['weather_visuals']
    validate_viewer(output,environ={'SKYFALL_CESIUM_ION_TOKEN':'synthetic'})


@pytest.mark.parametrize('kind',['historical','forecast'])
@pytest.mark.parametrize('missing',['vulcan_visual_version','weather_visuals_version'])
def test_missing_capability_is_rejected_not_silently_downgraded(tmp_path,kind,missing):
    path=project(tmp_path);s=weather(kind)
    s['world']=dict(schema_version=1,mode='cesium-ion',site_id='custom',ion_asset_id=2275207,origin_height_ellipsoid_m=0,height_reference='synthetic test')
    s.update(viewer_command=['UnrealEditor.exe',str(path)],require_viewer=True)
    cap=tmp_path/'redpoint-viewer.json';data=json.loads(cap.read_text());del data[missing];cap.write_text(json.dumps(data))
    if missing=='vulcan_visual_version':
        with pytest.raises(ValueError,match='Rebuild'):visual_scenario(s,tmp_path/'vulcan.stl')
    else:
        s=visual_scenario(s,tmp_path/'vulcan.stl')
        with pytest.raises(ValueError,match='frozen weather sunlight'):validate_viewer(s,environ={'SKYFALL_CESIUM_ION_TOKEN':'synthetic'})
