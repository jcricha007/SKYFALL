import json
import pytest

from skyfall import flight_case as fc, workspace_scene as scene, world
from test_flight_workspace import mesh


def test_environment_only_and_verified_geographic_handoff(tmp_path,monkeypatch):
    draft = fc.Draft(fc.FIXED, mesh=mesh())
    config = world.apply_site(draft.scenario,next(iter(world.sites())))
    config.update(name="Other aircraft", viewer_command=["ignore-me"])
    changed = scene.transfer(draft,config)
    assert changed.scenario["name"] == draft.scenario["name"]
    assert not scene.geographic(draft.scenario)
    with pytest.raises(ValueError,match="ArduPlane"):
        fc.build(changed,tmp_path/"invalid",fc.TRIM,30,allow_estimates=True)
    case = fc.build(changed,tmp_path/"case",fc.MISSION,30,allow_estimates=True)
    assert "ignore-me" not in json.dumps(case.verify())
    doc = json.loads((case.directory/"scene.json").read_bytes())
    assert doc["visual_terrain_only"] and doc["world"] == config["world"]
    monkeypatch.setattr("skyfall.sitl_link.local_sitl_scenario",lambda s:dict(s))
    runtime = {"viewer_command":["local",str(tmp_path/"game.uproject"),"-OxcartStl=old"]}
    with pytest.raises(ValueError,match="Cesium"):
        scene.geographic_launch(case,runtime)
    (tmp_path/"redpoint-viewer.json").write_text(json.dumps(dict(
        cesium_version=world.CESIUM_VERSION,fidelity_version=1,weather_visuals_version=3)))
    monkeypatch.setattr(world,"ion_token",lambda env:True)
    launch = scene.geographic_launch(case,runtime)
    assert launch["viewer_command"][0] == "local"
    assert "-OxcartStl=old" not in launch["viewer_command"]
    assert "-OxcartStl="+str(case.directory/"aircraft.stl") in launch["viewer_command"]
    assert launch["require_viewer"] and launch["mission_planner_command"] == []
