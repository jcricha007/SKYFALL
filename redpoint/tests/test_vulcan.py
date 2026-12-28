import json
from copy import deepcopy
from pathlib import Path
import struct
import pytest
from redpoint.vulcan import visual_scenario, write_stl, tessellate, CG_M
from redpoint.scenario import default_scenario


def viewer(tmp_path):
    project = tmp_path / 'viewer.uproject'
    project.write_text('{}')
    (tmp_path / 'redpoint-viewer.json').write_text(json.dumps({'vulcan_visual_version':1}))
    s = default_scenario()
    s['viewer_command'] = ['UnrealEditor.exe',str(project),'-OxcartStl=old.stl','-OxcartScale=5']
    return s


def test_visual_import_preserves_physics(tmp_path):
    s = viewer(tmp_path); before = deepcopy(s)
    result = visual_scenario(s, tmp_path/'vulcan.stl')
    assert s == before
    for key in s:
        if key not in {'name','viewer_command','native_setup'}: assert result[key] == s[key]
    assert '-OxcartScale=1' in result['viewer_command']
    assert '-RedpointVulcanVisual' in result['viewer_command']
    assert '-OxcartStl=old.stl' not in result['viewer_command']
    assert CG_M == [.9,0,0]


def test_old_viewer_rejected(tmp_path):
    s=viewer(tmp_path)
    (tmp_path/'redpoint-viewer.json').write_text('{}')
    with pytest.raises(ValueError,match='Rebuild'): visual_scenario(s,tmp_path/'v.stl')


def test_binary_stl_units_and_axes(tmp_path):
    p=tmp_path/'test.stl'
    bounds=write_stl(p, [[[0,-.48,-.095],[1.62,.48,-.095],[.9,0,.27]]])
    record=struct.unpack('<12fH',p.read_bytes()[84:])
    assert record[3:6] == pytest.approx([0,-480,-95])
    assert record[6:9] == pytest.approx([1620,480,-95])
    assert bounds['triangles']==1
    with pytest.raises(FileExistsError): write_stl(p, [[[0,-.48,-.095],[1.62,.48,-.095],[.9,0,.27]]])


def test_wrong_units_empty_and_nonfinite_rejected(tmp_path):
    for tris in [[], [[[0,0,0],[1500,960,0],[900,0,365]]], [[[0,0,0],[float('nan'),1,2],[1,2,3]]]]:
        with pytest.raises(ValueError): write_stl(tmp_path/'bad.stl',tris)
    assert not (tmp_path/'bad.stl').exists()


def test_wrong_cad_rejected_before_gmsh(tmp_path):
    p=tmp_path/'wrong.step';p.write_text('not canonical CAD')
    with pytest.raises(ValueError,match='hash-pinned'): tessellate(p,tmp_path/'v.stl')


def test_overlay_registers_visual_pivot_after_dynamic_cg(tmp_path):
    from redpoint.native_viewer import install_overlay
    module=tmp_path/'Source/UEReferenceApp';module.mkdir(parents=True)
    (module/'UEReferenceApp.Build.cs').write_text('public UEReferenceApp(ReadOnlyTargetRules Target) : base(Target) { }')
    (tmp_path/'UEReferenceApp.uproject').write_text('{}')
    install_overlay(tmp_path)
    text=(module/'OxcartPlane.cpp').read_text()
    assert text.index('RedpointVulcanVisual') > text.index('RedpointCgZ=')
    assert 'CgStlMm = FVector(900.f, 0.f, 0.f)' in text
    assert 'if (!FParse::Param(FCommandLine::Get(), TEXT("RedpointVulcanVisual")) && (StlPath.IsEmpty()' in text
    assert 'VULCAN VISUAL ONLY - dynamics unchanged' in (module/'OxcartHUD.cpp').read_text()
    assert json.loads((tmp_path/'redpoint-viewer.json').read_text())['vulcan_visual_version']==1
