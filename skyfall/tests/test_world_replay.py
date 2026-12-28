"""Real UDP/process replay tests substitute only the unavailable Unreal executable."""
import hashlib
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace

import pytest
from skyfall import world, world_replay
from skyfall.model import prepare, resolve, write_json
from skyfall.scenario import default_scenario
from skyfall.protocol import Pose


@pytest.fixture
def saved_scene(tmp_path, monkeypatch):
    viewer = tmp_path / 'viewer.py'
    viewer.write_text('''import json, os, socket, sys, time
from pathlib import Path
scene = json.loads(Path(next(a.split('=',1)[1] for a in sys.argv if a.startswith('-RedpointWorld='))).read_text())
sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
# A restricted Windows host can only check readiness using a short bind.
# Retry that conflict briefly without socket sharing or suppressing other errors.
deadline = time.monotonic() + 1
while True:
    try:
        sock.bind(('127.0.0.1',9003))
        break
    except OSError as exc:
        if getattr(exc, 'winerror', None) != 10048 or time.monotonic() >= deadline:
            raise
        time.sleep(.025)
sock.settimeout(.1)
seq = 0
denied = False
exit_read_denied = False
while True:
    if Path('fixture-exit-request').exists():
        try:
            if os.environ.get('SKYFALL_FIXTURE_DENY_EXIT_READ') == '1' and not exit_read_denied:
                exit_read_denied = True
                Path('fixture-exit-read-denied').touch()
                raise PermissionError('fixture: exit request temporarily locked')
            exit_code = int(Path('fixture-exit-request').read_text())
        except PermissionError:
            # A Windows reader can race the parent's atomic replacement. Keep
            # serving poses and retry the exact request on the next iteration.
            pass
        else:
            sys.exit(exit_code)
    try:
        packet = sock.recv(512)
        with Path('received.bin').open('ab') as f: f.write(packet)
    except socket.timeout: pass
    seq += 1
    state = dict(schema_version=1, session=scene['session'], sequence=seq, progress=100, state='view-loaded')
    Path('state.tmp').write_text(json.dumps(state))
    try:
        # Reproduce a Windows reader holding the destination during replace.
        if os.environ.get('SKYFALL_FIXTURE_DENY_REPLACE') == '1' and seq >= 3 and not denied:
            denied = True
            Path('fixture-replace-denied').touch()
            raise PermissionError('fixture: destination temporarily open')
        Path('state.tmp').replace('viewer-state.json')
    except PermissionError:
        # Like the native viewer, try the next status update; keep serving poses.
        pass
''')
    write_json(tmp_path / 'redpoint-viewer.json', {'cesium_version':world.CESIUM_VERSION})
    monkeypatch.setenv(world.TOKEN_ENV, 'fixture-not-a-real-token')
    scenario = world.apply_site(default_scenario(), 'china-lake')
    scenario.update(require_viewer=True, viewer_command=[sys.executable, str(viewer)])
    run = prepare(scenario, tmp_path / 'saved')
    model, _ = resolve(scenario)
    _, context = world.viewer_command(scenario, run, model)
    meta = json.loads((run / 'run.json').read_text())
    meta.update(state='mission-ended', world=context)
    write_json(run / 'run.json', meta)
    poses = [Pose(i*.05, i, i*2, -35, 0, 0, 1.57, 22, 0, 0, 0, .5, 2) for i in range(21)]
    (run / 'poses.jsonl').write_text(''.join(json.dumps(p.dict())+'\n' for p in poses))
    return run, world.apply_site(scenario, 'dix-park')


def test_replay_uses_recorded_world_while_current_ui_has_different_site(saved_scene):
    run, runtime = saved_scene
    _, scenario, model, scene = world_replay.replay_context(run / 'poses.jsonl', runtime)
    assert scenario['world']['site_id'] == 'china-lake'
    assert runtime['world']['site_id'] == 'dix-park'
    assert scene['home'] == world.sites()['china-lake']['home']
    assert model['environment']['home'] == scene['home']


@pytest.mark.parametrize('state', [
    'mission-ended', 'stopped', 'failed', 'engine-smoke-completed',
    'duration-reached', 'duration-ended',
])
def test_replay_accepts_completed_states_without_rewriting_saved_evidence(saved_scene, state):
    run, runtime = saved_scene
    meta = json.loads((run / 'run.json').read_text())
    meta['state'] = state
    write_json(run / 'run.json', meta)
    before = {p: p.read_bytes() for p in run.rglob('*') if p.is_file()}
    recording, _, _, _ = world_replay.replay_context(run / 'poses.jsonl', runtime)
    assert recording == run / 'poses.jsonl'
    assert all(p.read_bytes() == data for p, data in before.items())


@pytest.mark.parametrize('state', ['prepared', 'starting', 'running', 'unknown', None])
def test_replay_rejects_active_or_unknown_states_before_launch(saved_scene, state, monkeypatch, tmp_path):
    run, runtime = saved_scene
    meta = json.loads((run / 'run.json').read_text())
    if state is None:
        meta.pop('state')
    else:
        meta['state'] = state
    write_json(run / 'run.json', meta)
    monkeypatch.setattr(world_replay.subprocess, 'Popen', lambda *_a, **_kw: pytest.fail('Must validate before launching'))
    with pytest.raises(ValueError, match='Replay requires a stopped saved run'):
        world_replay.replay_in_viewer(run / 'poses.jsonl', runtime, tmp_path / 'refused')
    assert not (tmp_path / 'refused').exists()


@pytest.mark.parametrize('tamper', ['scene', 'model', 'active', 'scenario', 'recording'])
def test_invalid_replay_refused_before_any_process(saved_scene, tamper, monkeypatch, tmp_path):
    run, runtime = saved_scene
    if tamper == 'scene': (run / 'viewer-world.json').write_text('{}')
    if tamper == 'model': (run / 'sim/model_resolved.json').write_text('{}')
    if tamper == 'active':
        meta = json.loads((run / 'run.json').read_text()); meta['state'] = 'running'; write_json(run / 'run.json', meta)
    if tamper == 'scenario':
        scenario = json.loads((run / 'scenario.json').read_text()); scenario = world.apply_site(scenario, 'dix-park'); write_json(run / 'scenario.json', scenario)
    if tamper == 'recording':
        with (run / 'poses.jsonl').open('a') as f: f.write('broken final line\n')
    monkeypatch.setattr(world_replay.subprocess, 'Popen', lambda *_a, **_kw: pytest.fail('Must validate before launching'))
    with pytest.raises(ValueError): world_replay.replay_in_viewer(run / 'poses.jsonl', runtime, tmp_path / 'refused')
    assert not (tmp_path / 'refused').exists()


@pytest.mark.parametrize('sharing_conflict', [False, True])
@pytest.mark.parametrize('state', ['mission-ended', 'duration-reached'])
def test_real_replay_stops_cleans_up_and_restarts_with_saved_environment(saved_scene, tmp_path, monkeypatch, sharing_conflict, state):
    if sharing_conflict: monkeypatch.setenv('SKYFALL_FIXTURE_DENY_REPLACE', '1')
    run, runtime = saved_scene
    meta = json.loads((run / 'run.json').read_text())
    meta['state'] = state
    write_json(run / 'run.json', meta)
    before = {p: p.read_bytes() for p in run.rglob('*') if p.is_file()}
    for interrupted in (True, False):
        stop = threading.Event()
        samples, observations = [], []
        def receive(pose):
            samples.append(pose)
            if interrupted and pose.t >= .4: stop.set()
        output = tmp_path / ('cancelled' if interrupted else 'complete')
        try:
            world_replay.replay_in_viewer(run / 'poses.jsonl', runtime, output, stop_event=stop, callback=receive, emit=lambda _:None, on_world=observations.append)
        except RuntimeError as exc:
            # This log is from our synthetic viewer, not a user's native runtime.
            log = output / 'viewer.log'
            pytest.fail(f'{exc}\nFixture viewer log:\n{log.read_text() if log.exists() else "not created"}', pytrace=False)
        meta = json.loads((output / 'replay.json').read_text())
        scene = json.loads((output / 'viewer-world.json').read_text())
        assert meta['state'] == ('stopped' if interrupted else 'completed')
        assert scene['playback'] == 'replay' and scene['world']['site_id'] == 'china-lake'
        assert scene['session'] != json.loads((run / 'viewer-world.json').read_text())['session']
        assert meta['process']['exit_code'] is not None
        assert meta['process']['stop_requests'] == ['terminate'], (output / 'viewer.log').read_text()
        assert meta['process']['exit_before_stop'] is False
        assert samples and len(samples) == (9 if interrupted else 21)
        assert (output / 'received.bin').stat().st_size >= 52
        assert any(o['state'] == 'view-loaded' for o in observations)
        assert 'fixture-not-a-real-token' not in (output / 'replay.json').read_text()
        if sharing_conflict:
            assert (output / 'fixture-replace-denied').exists()
            assert json.loads((output / 'viewer-state.json').read_text())['sequence'] > 3
    assert all(p.read_bytes() == data for p,data in before.items())


@pytest.mark.parametrize('interrupted', [False, True])
@pytest.mark.parametrize('exit_code', [0, 73])
@pytest.mark.parametrize('read_conflict', [False, True])
def test_viewer_exit_between_last_monitor_poll_and_shutdown_is_failure(saved_scene, tmp_path, monkeypatch, interrupted, exit_code, read_conflict):
    if read_conflict: monkeypatch.setenv('SKYFALL_FIXTURE_DENY_EXIT_READ', '1')
    run, runtime = saved_scene
    output = tmp_path / 'unexpected-exit'
    stop = threading.Event()
    processes = []
    popen = world_replay.subprocess.Popen
    def launch(*args, **kwargs):
        proc = popen(*args, **kwargs)
        processes.append(proc)
        return proc
    monkeypatch.setattr(world_replay.subprocess, 'Popen', launch)

    # Model the gap after the final background poll deterministically. The child,
    # UDP transport, replay clock and shutdown path remain real.
    class BetweenPolls:
        def __init__(self, **kwargs): pass
        def start(self): pass
        def join(self, *args): pass
    monkeypatch.setattr(world_replay, 'threading', SimpleNamespace(Thread=BetweenPolls, Event=threading.Event))
    def receive(pose):
        if pose.t >= (.4 if interrupted else 1.):
            request = output / 'fixture-exit.tmp'
            request.write_text(str(exit_code))
            request.replace(output / 'fixture-exit-request')
            assert processes[0].wait(timeout=5) == exit_code
            if interrupted: stop.set()
    with pytest.raises(RuntimeError, match='Unreal exited.*viewer.log'):
        world_replay.replay_in_viewer(run / 'poses.jsonl', runtime, output,
                                     stop_event=stop, callback=receive, emit=lambda _: None)
    meta = json.loads((output / 'replay.json').read_text())
    assert meta['state'] == 'failed'
    assert meta['process']['exit_code'] == exit_code
    assert meta['process']['stop_requests'] == []
    assert meta['process']['exit_before_stop'] is True
    assert (output / 'fixture-exit-read-denied').is_file() is read_conflict
    assert (output / 'received.bin').stat().st_size >= 52


def replace_fixture_scenario(run, scenario):
    """Model the scenario as originally recorded, including its on-disk pin."""
    write_json(run / 'scenario.json', scenario)
    meta = json.loads((run / 'run.json').read_bytes())
    meta['scenario_sha256'] = hashlib.sha256((run / 'scenario.json').read_bytes()).hexdigest()
    write_json(run / 'run.json', meta)


def test_replay_refuses_changed_local_scale_before_viewer_launch(saved_scene):
    run, runtime = saved_scene
    saved = json.loads((run / 'scenario.json').read_bytes())
    saved['viewer_command'].append('-OxcartScale=7')
    write_json(run / 'scenario.json', saved)
    with pytest.raises(ValueError, match='scenario hash'):
        world_replay.replay_context(run / 'poses.jsonl', runtime)


@pytest.mark.parametrize('saved_vulcan', [False, True])
def test_replay_visual_identity_survives_changed_current_scenario(saved_scene, tmp_path, saved_vulcan):
    run, runtime = saved_scene
    saved = json.loads((run / 'scenario.json').read_text())
    original_project = Path(saved['viewer_command'][1])
    asset = tmp_path / 'recorded.stl'
    asset.write_bytes(b'recorded visual fixture')
    saved['viewer_command'] += ['-OxcartStl=' + str(asset), '-OxcartScale=1.25', '-ExecCmds=untrusted', '-ResX=999']
    if saved_vulcan: saved['viewer_command'].append('-RedpointVulcanVisual')
    replace_fixture_scenario(run, saved)
    current_project = tmp_path / 'current' / 'viewer.py'
    current_project.parent.mkdir()
    current_project.write_bytes(original_project.read_bytes())
    write_json(current_project.parent / 'redpoint-viewer.json',
               {'cesium_version': world.CESIUM_VERSION, 'vulcan_visual_version': 1})
    runtime['viewer_command'] = [sys.executable, str(current_project), '-OxcartStl=unrelated.stl', '-OxcartScale=7', '-windowed', '-ResX=800']
    if not saved_vulcan: runtime['viewer_command'].append('-RedpointVulcanVisual')
    before = {p: p.read_bytes() for p in run.rglob('*') if p.is_file()}
    _, scenario, _, _ = world_replay.replay_context(run / 'poses.jsonl', runtime)
    expected = runtime['viewer_command'][:2] + ['-windowed', '-ResX=800', '-OxcartStl=' + str(asset), '-OxcartScale=1.25']
    if saved_vulcan: expected.append('-RedpointVulcanVisual')
    assert scenario['viewer_command'] == expected
    # Both Stop and a subsequent complete replay launch the preserved appearance.
    for interrupted in (True, False):
        stop = threading.Event()
        def receive(pose):
            if interrupted and pose.t >= .4: stop.set()
        output = tmp_path / ('visual-stopped' if interrupted else 'visual-complete')
        world_replay.replay_in_viewer(run / 'poses.jsonl', runtime, output,
                                     stop_event=stop, callback=receive, emit=lambda _: None)
        meta = json.loads((output / 'replay.json').read_text())
        argv = meta['process']['argv']
        assert argv[:2] == expected[:2]
        assert all(arg in argv for arg in expected[2:])
        assert ('-RedpointVulcanVisual' in argv) is saved_vulcan
        assert '-OxcartStl=unrelated.stl' not in argv
        assert '-OxcartScale=7' not in argv
        assert '-ExecCmds=untrusted' not in argv
        assert '-ResX=999' not in argv
        assert meta['state'] == ('stopped' if interrupted else 'completed')
        assert meta['process']['stop_requests'] == ['terminate']
        assert (output / 'received.bin').stat().st_size >= 52
    assert all(p.read_bytes() == data for p, data in before.items())


@pytest.mark.parametrize('defect', ['old-viewer', 'missing-capability', 'missing-asset',
                                  'relative-asset', 'duplicate-asset', 'duplicate-flag',
                                  'invalid-flag', 'invalid-scale', 'duplicate-scale',
                                  'no-asset', 'missing-project', 'missing-executable', 'incomplete-saved-command'])
def test_saved_visual_errors_rejected_before_launch(saved_scene, tmp_path, monkeypatch, defect):
    run, runtime = saved_scene
    saved = json.loads((run / 'scenario.json').read_text())
    asset = tmp_path / 'recorded.stl'
    asset.write_bytes(b'fixture')
    visual = ['-OxcartStl=' + str(asset), '-OxcartScale=1', '-RedpointVulcanVisual']
    capability = Path(runtime['viewer_command'][1]).parent / 'redpoint-viewer.json'
    write_json(capability, {'cesium_version': world.CESIUM_VERSION, 'vulcan_visual_version': 1})
    if defect == 'old-viewer': write_json(capability, {'cesium_version': world.CESIUM_VERSION})
    if defect == 'missing-capability': capability.unlink()
    if defect == 'missing-asset': asset.unlink()
    if defect == 'relative-asset': visual[0] = '-OxcartStl=relative.stl'
    if defect == 'duplicate-asset': visual.append('-oxcartstl=other.stl')
    if defect == 'duplicate-flag': visual.append('-redpointvulcanvisual')
    if defect == 'invalid-flag': visual[-1] += '=false'
    if defect == 'invalid-scale': visual[1] = '-OxcartScale=nan'
    if defect == 'duplicate-scale': visual.append('-OxcartScale=2')
    if defect == 'no-asset': visual.pop(0)
    saved['viewer_command'] += visual
    if defect == 'incomplete-saved-command': saved['viewer_command'] = [sys.executable]
    replace_fixture_scenario(run, saved)
    if defect == 'missing-project': runtime['viewer_command'][1] += '.missing'
    if defect == 'missing-executable': runtime['viewer_command'][0] += '.missing'
    before = {p: p.read_bytes() for p in run.rglob('*') if p.is_file()}
    monkeypatch.setattr(world_replay.subprocess, 'Popen', lambda *_a, **_kw: pytest.fail('Must validate before launching'))
    with pytest.raises(ValueError):
        world_replay.replay_in_viewer(run / 'poses.jsonl', runtime, tmp_path / 'refused')
    assert not (tmp_path / 'refused').exists()
    assert all(p.read_bytes() == data for p, data in before.items())


@pytest.mark.parametrize('kind', ['historical', 'forecast'])
@pytest.mark.parametrize('saved_vulcan', [False, True])
@pytest.mark.parametrize('changed_runtime', [False, True])
def test_visual_replay_keeps_frozen_weather_and_model(tmp_path, monkeypatch, kind, saved_vulcan, changed_runtime):
    import hashlib
    from skyfall.native_viewer import install_overlay, install_cesium_overlay
    if kind == 'historical':
        from test_historical_weather import snapshot
        from skyfall.historical_weather import attach
    else:
        from test_forecast_weather import snapshot
        from skyfall.forecast_weather import attach
    def project(directory):
        module = directory / 'Source/UEReferenceApp'
        module.mkdir(parents=True)
        (module / 'UEReferenceApp.Build.cs').write_text('public UEReferenceApp(ReadOnlyTargetRules Target) : base(Target) { }')
        path = directory / 'UEReferenceApp.uproject'
        path.write_text('{}')
        install_overlay(directory)
        install_cesium_overlay(directory)
        return path
    path = project(tmp_path / 'original')
    asset = tmp_path / 'recorded.stl'
    asset.write_bytes(b'visual fixture')
    scenario = attach(default_scenario(), snapshot())
    scenario['world'] = dict(schema_version=1, mode='cesium-ion', site_id='custom', ion_asset_id=2275207,
                             origin_height_ellipsoid_m=0, height_reference='synthetic test')
    scenario.update(viewer_command=[sys.executable, str(path), '-OxcartStl=' + str(asset), '-OxcartScale=1'], require_viewer=True)
    if saved_vulcan: scenario['viewer_command'].append('-RedpointVulcanVisual')
    run = prepare(scenario, tmp_path / 'saved')
    model, _ = resolve(scenario)
    scene = world.scene_document(scenario, model)
    scene['session'] = 'a' * 32
    write_json(run / 'viewer-world.json', scene)
    meta = json.loads((run / 'run.json').read_text())
    meta.update(state='duration-reached', world={'sha256': hashlib.sha256((run / 'viewer-world.json').read_bytes()).hexdigest()})
    write_json(run / 'run.json', meta)
    pose = Pose(0, 0, 0, -35, 0, 0, 0, 22, 0, 0, 0, .5, 2)
    (run / 'poses.jsonl').write_text(json.dumps(pose.dict()) + '\n')
    runtime = scenario
    if changed_runtime:
        runtime = {'viewer_command': [sys.executable, str(project(tmp_path / 'current')), '-OxcartStl=unrelated.stl']}
        if not saved_vulcan: runtime['viewer_command'].append('-RedpointVulcanVisual')
    before = {p: p.read_bytes() for p in run.rglob('*') if p.is_file()}
    monkeypatch.setenv(world.TOKEN_ENV, 'synthetic')
    _, replayed, saved_model, frozen = world_replay.replay_context(run / 'poses.jsonl', runtime)
    assert replayed['viewer_command'] == runtime['viewer_command'][:2] + scenario['viewer_command'][2:]
    assert replayed['flight_environment'] == scenario['flight_environment']
    assert saved_model == model
    assert frozen == scene
    assert frozen['weather_visuals'] == scene['weather_visuals']
    assert all(p.read_bytes() == data for p, data in before.items())


def test_plain_saved_viewer_does_not_import_current_visual_selectors(saved_scene):
    run, runtime = saved_scene
    runtime['viewer_command'] += ['-OxcartStl=unrelated.stl', '-OxcartScale=7', '-RedpointVulcanVisual', '-windowed']
    _, scenario, _, _ = world_replay.replay_context(run / 'poses.jsonl', runtime)
    assert scenario['viewer_command'] == runtime['viewer_command'][:2] + ['-windowed']


def test_local_engine_smoke_without_saved_viewer_keeps_legacy_default_mesh(tmp_path):
    scenario = default_scenario()
    scenario['viewer_command'] = []
    run = prepare(scenario, tmp_path / 'saved')
    meta = json.loads((run / 'run.json').read_text())
    meta['state'] = 'engine-smoke-completed'
    write_json(run / 'run.json', meta)
    pose = Pose(0, 0, 0, -35, 0, 0, 0, 22, 0, 0, 0, .5, 2)
    (run / 'poses.jsonl').write_text(json.dumps(pose.dict()) + '\n')
    project = tmp_path / 'viewer.uproject'
    project.write_text('{}')
    runtime = {'viewer_command': [sys.executable, str(project), '-game', '-OxcartStl=unrelated.stl',
                                  '-OxcartScale=7', '-RedpointVulcanVisual']}
    before = {p: p.read_bytes() for p in run.rglob('*') if p.is_file()}
    _, replayed, _, frozen = world_replay.replay_context(run / 'poses.jsonl', runtime)
    assert replayed['viewer_command'] == [sys.executable, str(project), '-game']
    assert frozen is None
    assert all(p.read_bytes() == data for p, data in before.items())
