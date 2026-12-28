from copy import deepcopy
import json
from pathlib import Path

import pytest

from redpoint.airframe_link import load_pair
from redpoint.airframe_visual import attach_visual
from redpoint.model import prepare, resolve
from redpoint.scenario import default_scenario
from redpoint.visual_identity import verify
from test_airframe_link import pair


def test_unreal_visual_is_retained_for_replay_without_changing_dynamics(tmp_path):
    asset = load_pair(pair(tmp_path), {})
    scenario = default_scenario()
    scenario['viewer_command'] = ['unreal', 'project', '-game', '-OxcartStl=old',
                                  '-RedpointVulcanVisual', '-redpointcgx=12', '-OxcartScale=3']
    before = deepcopy(scenario)
    actual = attach_visual(scenario, asset, tmp_path/'cache')
    assert scenario == before
    assert resolve(before)[1] == resolve(actual)[1]
    command = actual['viewer_command']
    assert command[:3] == ['unreal', 'project', '-game']
    assert '-RedpointVulcanVisual' not in command
    prepare(actual, tmp_path/'run')
    visual = json.loads((tmp_path/'run/visual-identity.json').read_text())
    assert visual['sha256'] == asset.mesh_hash and visual['scale'] == 1
    assert visual['cg_stl_mm'][0] == pytest.approx(resolve(actual)[0]['_derived']['cg_x_m'] * 1000)
    (tmp_path/'aircraft.stl').unlink()
    verify(visual, command)
    Path(visual['asset']).write_bytes(b'changed')
    with pytest.raises(ValueError):
        attach_visual(scenario, asset, tmp_path/'cache')


def test_unconfigured_or_missing_visual(tmp_path):
    scenario = default_scenario()
    assert attach_visual(scenario, None, tmp_path) is scenario
    scenario['viewer_command'] = ['unreal', 'project']
    with pytest.raises(ValueError, match='Wait'):
        attach_visual(scenario, None, tmp_path)


@pytest.mark.parametrize("reviewed,weather,mesh", [
    (False, False, True), (True, False, False), (True, False, True),
    (False, True, True), (True, True, True), (False, False, False),
])
def test_linked_registration_survives_live_and_replay_commands(tmp_path, reviewed, weather, mesh):
    import sys
    from redpoint.helix_properties import review_helix
    from redpoint.flight_environment import default_environment
    from redpoint.model import write_json
    from redpoint.protocol import Pose
    from redpoint.world import viewer_command
    from redpoint.world_replay import replay_context
    from test_helix_properties import design

    doc = design()
    asset = load_pair(pair(tmp_path, doc['project']), doc['project'])
    project = tmp_path / 'viewer.uproject'
    project.write_text('{}')
    write_json(tmp_path / 'redpoint-viewer.json', {'fidelity_version': 1})
    base = default_scenario()
    base.update(require_viewer=True, viewer_command=[sys.executable, str(project)])
    if weather:
        base['flight_environment'] = default_environment()
    scenario = review_helix(base, doc) if reviewed else base
    linked = attach_visual(scenario, asset, tmp_path / 'cache') if mesh else scenario
    model, xml = resolve(linked)
    assert xml == resolve(scenario)[1]
    run = prepare(linked, tmp_path / 'run')
    live, _ = viewer_command(linked, run, model)
    meta = json.loads((run / 'run.json').read_bytes())
    write_json(run / 'run.json', dict(meta, state='stopped'))
    pose = Pose(1, 0, 0, -30, 0, 0, 0, 20, 0, 0, 0, .5, 2)
    (run / 'poses.jsonl').write_text(json.dumps(pose.dict()))
    _, saved, saved_model, scene = replay_context(run / 'poses.jsonl', base)
    replayed, _ = viewer_command(saved, tmp_path, saved_model, replay=True, scene=scene)
    def registration(command):
        return [arg for arg in command if arg.startswith('-RedpointCg')]
    assert registration(live) == registration(replayed)
    assert len(registration(live)) == (3 if mesh or reviewed or weather else 0)
    if reviewed:
        assert registration(live) == ['-RedpointCgX=300', '-RedpointCgY=10', '-RedpointCgZ=20']
    if mesh:
        identity = json.loads((run / 'visual-identity.json').read_bytes())
        verify(identity, live)
        verify(identity, replayed)
    if mesh and reviewed:
        for bad in ['-RedpointCgX=1', '-redpointcgx=300', '-RedpointPlaybackDelay=1']:
            conflict = dict(linked, viewer_command=linked['viewer_command'] + [bad])
            with pytest.raises(ValueError, match='manually supplied'):
                viewer_command(conflict, run, model)
