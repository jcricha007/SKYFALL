import json
import pytest
from skyfall import native_acceptance as n
from skyfall.scenario import default_scenario


def test_native_timing_requires_both_flights_and_replay(tmp_path):
    campaign = dict(trials=[dict(kind='flight', run=name) for name in ('a', 'b')])
    def metrics(folder, age):
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'viewer-frames.csv').write_text(
            'frame,frame_s,pose_age_s,buffer_lag_s,rendered_t,camera,width,height\n' +
            ''.join(f'{i},0.016,{age if i == 51 else 0},0.05,{i/60},0,800,600\n' for i in range(120)))
    for name in ('a', 'b'):
        metrics(tmp_path / 'campaign' / name, .25)
    assert n.viewer_timing(tmp_path, campaign)['status'] == 'inconclusive'
    metrics(tmp_path / 'replay', .01)
    assert n.viewer_timing(tmp_path, campaign)['status'] == 'passed'
    metrics(tmp_path / 'campaign' / 'b', .251)
    assert n.viewer_timing(tmp_path, campaign)['status'] == 'failed'


def test_worker_delivers_validated_pose_before_recording(monkeypatch):
    from skyfall.worker import PoseOutput
    from skyfall.protocol import Pose
    output = PoseOutput(9003)
    calls = []
    def send(data, dest):
        calls.append((data, dest))
    monkeypatch.setattr(output.viewer, 'sendto', send)
    monkeypatch.setattr(output.recorder, 'sendto', send)
    recorder = ('127.0.0.1', 19003)
    def packet(t):
        return Pose(t, 0, 0, -3, 0, 0, 0, 10, 0, 0, 0, .5, 2).encode()
    try:
        output.sendto(packet(2), recorder)
        for bad in (b'bad', packet(1), packet(float('nan'))):
            with pytest.raises(ValueError):
                output.sendto(bad, recorder)
        assert calls == [(packet(2), ('127.0.0.1', 9003)), (packet(2), recorder)]
    finally:
        output.close()


def test_doctor_distinguishes_required_and_optional_viewers(tmp_path, monkeypatch):
    import sys
    from skyfall import cli, session
    from skyfall.flight_environment import default_environment
    monkeypatch.setattr(session, 'ports_available', lambda **kwargs: None)
    path = tmp_path / 'scenario.json'
    project = tmp_path / 'viewer.uproject'
    scenario = dict(default_scenario(), sitl_executable=sys.executable,
                    viewer_command=[str(tmp_path / 'missing.exe'), str(project)])
    def check():
        path.write_text(json.dumps(scenario))
        return cli.main(['doctor', '--scenario', str(path)])
    assert check() == 0
    scenario['require_viewer'] = True
    assert check() == 1
    scenario['viewer_command'][0] = sys.executable
    assert check() == 1
    project.write_text('{}')
    assert check() == 0
    scenario['flight_environment'] = default_environment()
    assert check() == 1
    (tmp_path / 'redpoint-viewer.json').write_text('{"fidelity_version":1}')
    assert check() == 0
    (tmp_path / 'redpoint-viewer.json').write_text('[]')
    assert check() == 1


def test_editor_build_mismatch_prevents_viewer_launch(tmp_path, monkeypatch):
    import sys
    from skyfall import cli, session
    from skyfall.world import validate_viewer
    monkeypatch.setattr(session, 'ports_available', lambda **kwargs: None)
    editor = tmp_path / 'UnrealEditor.exe'
    project = tmp_path / 'viewer.uproject'
    editor.touch()
    project.write_text('{}')
    scenario = dict(default_scenario(), sitl_executable=sys.executable, require_viewer=True,
                    viewer_command=[str(editor), str(project)])
    path = tmp_path / 'scenario.json'
    path.write_text(json.dumps(scenario))
    editor.with_suffix('.modules').write_text('{"BuildId":"new"}')
    modules = tmp_path / 'Binaries/Win64/UnrealEditor.modules'
    modules.parent.mkdir(parents=True)
    modules.write_text('{"BuildId":"old"}')
    assert cli.main(['doctor', '--scenario', str(path)]) == 1
    with pytest.raises(ValueError, match='build IDs differ'):
        validate_viewer(scenario)
    modules.write_text('{"BuildId":"new"}')
    assert cli.main(['doctor', '--scenario', str(path)]) == 0
    modules.write_text('{}')
    assert cli.main(['doctor', '--scenario', str(path)]) == 1


def test_dirty_source_retains_incomplete_receipt_without_launch(tmp_path,monkeypatch):
    monkeypatch.setattr(n,'capture_build',lambda p:dict(exact_clean_source=False))
    monkeypatch.setattr(n,'runtime_identity',lambda s:dict(files={},issues=[]))
    monkeypatch.setattr(n,'run_campaign',lambda *a,**k:pytest.fail('dirty-source launch'))
    with pytest.raises(ValueError,match='clean'):n.run(default_scenario(),tmp_path,tmp_path/'audit')
    saved=json.loads((tmp_path/'audit/acceptance.json').read_text())
    assert saved['status']=='incomplete' and 'error' in saved


def test_loader_denial_keeps_campaign_incomplete_without_blame_on_viewer(tmp_path, monkeypatch):
    monkeypatch.setattr(n, "capture_build", lambda p: dict(exact_clean_source=True, git_head="g", source_sha256="s"))
    monkeypatch.setattr(n, "runtime_identity", lambda s: dict(files={}, issues=[]))
    monkeypatch.setattr(n, "supports_shutdown", lambda command: True)
    startup = dict(status="cygwin-access-denied", error="Cygwin denied")
    campaign = dict(integration_status="incomplete", trials=[dict(processes={}, sitl_startup=startup)])
    monkeypatch.setattr(n, "run_campaign", lambda *a, **kw: campaign)
    scenario = dict(default_scenario(), require_viewer=True, viewer_command=["viewer"])
    result = n.run(scenario, tmp_path, tmp_path/"audit")
    assert result["status"] == "incomplete" and not result["sitl_startup"]["passed"]
    assert result["viewer_lifecycle"]["status"] == result["viewer_timing"]["status"] == "not-started"
    assert result["unchanged_source"] and result["unchanged_runtime"]
    assert json.loads((tmp_path/"audit/acceptance.json").read_bytes()) == result


def test_runtime_identity_tracks_dll_changes(tmp_path,monkeypatch):
    monkeypatch.setattr(n.shutil,'which',lambda _:None)
    exe=tmp_path/'sitl.exe';exe.write_bytes(b'exe');dll=tmp_path/'runtime.dll';dll.write_bytes(b'old')
    s=default_scenario();s['sitl_executable']=str(exe)
    first=n.runtime_identity(s);dll.write_bytes(b'new');second=n.runtime_identity(s)
    assert first['files']['sitl']==second['files']['sitl']
    assert first['files']['sitl-dll/runtime.dll']!=second['files']['sitl-dll/runtime.dll']


def test_compiled_viewer_is_required_and_fingerprinted(tmp_path,monkeypatch):
    monkeypatch.setattr(n.shutil,'which',lambda _:None)
    exe=tmp_path/'UnrealEditor.exe';exe.write_bytes(b'engine')
    project=tmp_path/'UEReferenceApp.uproject';project.write_text('{}')
    scenario={'viewer_command':[str(exe),str(project)]}
    assert any('unreal-viewer-module' in error for error in n.runtime_identity(scenario)['issues'])
    dll=tmp_path/'Binaries/Win64/UnrealEditor-UEReferenceApp.dll';dll.parent.mkdir(parents=True)
    dll.write_bytes(b'old adapter');before=n.runtime_identity(scenario)
    dll.write_bytes(b'new adapter');after=n.runtime_identity(scenario)
    assert not before['issues'] and not after['issues']
    assert before['files']['unreal-viewer-module']!=after['files']['unreal-viewer-module']


def test_active_demo_pins_mesh_and_map_and_leaves_saved_profile_alone(tmp_path, monkeypatch):
    from skyfall import native, sitl_discovery
    monkeypatch.setattr(n.shutil, 'which', lambda _: None)
    monkeypatch.setattr(sitl_discovery, 'inspect_candidate', lambda _: None)
    workspace = tmp_path / '.runtime/n-test'
    viewer = workspace / 'viewer'
    project = viewer / 'UEReferenceApp.uproject'
    binary = viewer / 'Binaries/Win64/UnrealEditor-UEReferenceApp.dll'
    startup = viewer / 'Content/Levels/StartupLevel.umap'
    stl = tmp_path / 'demo plane.stl'
    editor = tmp_path / 'UnrealEditor.exe'
    sitl = tmp_path / 'ArduPlane.exe'
    for path in (binary, startup, project, stl, editor, sitl):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'original')
    (viewer / 'redpoint-viewer.json').write_text('{"schema_version":1,"shutdown_version":1}')
    cmd = [str(editor), str(project), '/Game/Levels/StartupLevel?game=Demo', '-game', '-OxcartStl=' + str(stl)]
    scenario = dict(default_scenario(), sitl_executable=str(sitl), viewer_command=cmd, viewer_status=True,
                    require_viewer=True, mission_planner_command=[str(tmp_path / 'planner.exe')])
    setup = workspace / 'setup.json'
    paths = dict(stl=str(stl), sitl=str(sitl))
    setup.write_text(json.dumps(dict(paths=paths, project=str(project), scenario=scenario,
                                     source_hashes={k: native.digest(v) for k,v in paths.items()})))
    saved = native.activate(tmp_path, setup)
    pin = saved.read_bytes()
    demo = n.configured_demo(tmp_path)
    assert demo['mission_planner_command'] == [] and demo['sitl_executable'] == str(sitl)
    assert '-d3d11' in demo['viewer_command'] and saved.read_bytes() == pin
    before = n.runtime_identity(demo)
    startup.write_bytes(b'new map')
    stl.write_bytes(b'new geometry')
    after = n.runtime_identity(demo)
    for role in ('unreal-aircraft-stl', 'unreal-startup-map'):
        assert before['files'][role] != after['files'][role]
    with pytest.raises(ValueError, match='unreal-aircraft-stl'):
        n.configured_demo(tmp_path)
    stl.write_bytes(b'original')
    binary.write_bytes(b'other viewer')
    with pytest.raises(ValueError, match='unreal-viewer-module'):
        n.configured_demo(tmp_path)
    for extra in (['-oxcartstl'], ['-OxcartStl=relative.stl'], ['-OxcartStl=' + str(stl)] * 2):
        assert n.runtime_identity(dict(viewer_command=cmd[:-1] + extra))['issues']
    assert saved.read_bytes() == pin
