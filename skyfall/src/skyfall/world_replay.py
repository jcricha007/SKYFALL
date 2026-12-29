"""Owned Unreal replay with the saved geographic reference and no autopilot launch."""
import hashlib
import json
import math
from pathlib import Path
import subprocess
import threading

from .model import write_json
from .inspection import _object, _decode_object
from .scenario import validate_scenario
from .session import ports_available, stop_viewer, wait_for_viewer
from .telemetry import read_poses, recording_digest, replay
from .world import scene_document, validate_viewer, viewer_command, WorldStatus



def replay_viewer_command(saved, runtime):
    """Relocate the launcher, never borrow another scenario's visual identity.

    Older runs did not retain STL hashes. Requiring the original absolute asset
    prevents substitution but cannot prove that its bytes have not since changed.
    """
    recorded = list(saved.get('viewer_command', []))
    current = list(runtime.get('viewer_command', []))
    if len(current) < 2:
        raise ValueError('Open the configured native setup before Unreal replay')
    if len(recorded) == 1:
        raise ValueError('Saved run has an incomplete native viewer configuration')
    names = {'-oxcartstl', '-oxcartscale', '-redpointvulcanvisual', '-redpointcgx', '-redpointcgy', '-redpointcgz'}
    def visual(arg):
        return arg.lower().split('=', 1)[0] in names
    # Saved files supply only appearance, never execution hooks or startup flags.
    command = current[:2] + [arg for arg in current[2:] if not visual(arg)]
    command += [arg for arg in recorded[2:] if visual(arg)]
    if not Path(command[0]).is_file(): raise ValueError('Unreal executable is missing')
    if not Path(command[1]).is_file(): raise ValueError('Unreal project is missing')
    selectors = {}
    for name in ('OxcartStl', 'OxcartScale', 'RedpointVulcanVisual'):
        matches = [arg for arg in command[2:] if arg.lower().split('=', 1)[0] == '-' + name.lower()]
        if len(matches) > 1:
            raise ValueError('Ambiguous saved visual argument: ' + name)
        selectors[name] = matches[0] if matches else None
    asset = selectors['OxcartStl']
    if asset:
        if '=' not in asset or not asset.split('=', 1)[1]:
            raise ValueError('Saved visual STL path is missing')
        path = Path(asset.split('=', 1)[1])
        if not path.is_absolute(): raise ValueError('Saved visual STL path is ambiguous; an absolute path is required')
        if not path.is_file(): raise ValueError('Saved visual STL is missing; restore the recorded asset before replay')
    scale = selectors['OxcartScale']
    if scale:
        try:
            value = float(scale.split('=', 1)[1])
            if not math.isfinite(value) or value <= 0: raise ValueError()
        except (ValueError, IndexError):
            raise ValueError('Saved visual scale is invalid') from None
    vulcan = selectors['RedpointVulcanVisual']
    if vulcan:
        if vulcan.lower() != '-redpointvulcanvisual' or not asset:
            raise ValueError('Saved Vulcan visual requires an unambiguous flag and STL asset')
        capability = Path(command[1]).parent / 'redpoint-viewer.json'
        if not capability.is_file() or json.loads(capability.read_text()).get('vulcan_visual_version') != 1:
            raise ValueError('Rebuild the native viewer for the saved Vulcan visual before replay')
    return command


def replay_context(recording, runtime):
    context, _ = _preflight(recording, runtime)
    return context


def _preflight(recording, runtime):
    recording = Path(recording).resolve()
    source = recording.parent
    if recording.name != 'poses.jsonl': raise ValueError('Choose poses.jsonl from a saved SKYFALL run')
    meta = _object(source / 'run.json')
    raw_scenario = (source / 'scenario.json').read_bytes()
    if 'scenario_sha256' in meta and hashlib.sha256(raw_scenario).hexdigest() != meta['scenario_sha256']:
        raise ValueError('Saved scenario hash does not match the run')
    scenario = validate_scenario(_decode_object(raw_scenario, 'scenario.json'))
    visual_pin = meta.get('visual_identity_sha256')
    if visual_pin is not None:
        from .visual_identity import verify
        raw = (source / 'visual-identity.json').read_bytes()
        if hashlib.sha256(raw).hexdigest() != visual_pin:
            raise ValueError('Saved visual identity manifest changed')
        verify(json.loads(raw), scenario.get('viewer_command', []))
    # The session supervisor writes duration-reached; keep the older accepted
    # duration-ended spelling compatible without rewriting saved run evidence.
    if meta.get('state') not in {'mission-ended', 'stopped', 'failed', 'engine-smoke-completed', 'duration-reached', 'duration-ended'}:
        raise ValueError('Replay requires a stopped saved run')
    model_path = source / 'sim/model_resolved.json'
    raw_model = model_path.read_bytes()
    if hashlib.sha256(raw_model).hexdigest() != meta.get('model_sha256'):
        raise ValueError('Saved model hash does not match the run')
    model = _decode_object(raw_model, model_path.name)
    frozen = scene_document(scenario, model)
    if frozen:
        file = source / 'viewer-world.json'
        expected = meta.get('world', {}).get('sha256')
        if not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != expected:
            raise ValueError('Saved geographic scene is missing or changed')
        stored = json.loads(file.read_text())
        # Regenerate against the saved contract only after verifying its hash.
        # V1 recordings remain sun-only; absent weather blocks remain absent.
        version = 0
        if 'weather_visuals' in stored:
            visual = stored['weather_visuals']
            if not isinstance(visual, dict) or type(visual.get('schema_version')) is not int or visual['schema_version'] not in (1, 2, 3):
                raise ValueError('Unsupported saved weather visuals version')
            version = visual['schema_version']
        frozen = scene_document(scenario, model, weather_visuals_version=version)
        if any(stored.get(key) != value for key, value in frozen.items()):
            raise ValueError('Saved scene differs from its scenario/model')
        frozen = stored
    # Runtime launch options stay local; appearance belongs to the saved scenario.
    scenario['viewer_command'] = replay_viewer_command(scenario, runtime)
    scenario['require_viewer'] = True
    validate_viewer(scenario, require_weather_visuals=bool(frozen and 'weather_visuals' in frozen),
                    weather_visuals_version=frozen.get('weather_visuals', {}).get('schema_version', 1) if frozen else 1)
    # Reject a malformed recording before spawning anything.
    if sum(1 for _ in read_poses(recording)) == 0: raise ValueError('The recording contains no poses')
    return (recording, scenario, model, frozen), recording_digest(recording, meta)


def replay_in_viewer(recording, runtime, output, *, stop_event=None, callback=None, emit=None, on_world=None, on_viewer=None):
    (recording, scenario, model, frozen), pin = _preflight(recording, runtime)
    stop = stop_event or threading.Event()
    emit, on_world = emit or print, on_world or (lambda _: None)
    ports_available(viewer=True)
    run = Path(output).resolve()
    run.mkdir(parents=True, exist_ok=False)
    command, context = viewer_command(scenario, run, model, replay=True, scene=frozen)
    status = WorldStatus(run, context) if context else None
    meta = {'schema_version': 1, 'kind': 'redpoint-viewer-replay', 'state': 'starting',
            'source': str(recording), 'recording_sha256': pin,
            'world': context}
    proc = thread = None
    error = []
    finished = threading.Event()
    def exit_message(code):
        return f'Unreal exited before SKYFALL requested shutdown (code {code}); see {run / "viewer.log"}'
    write_json(run / 'replay.json', meta)
    try:
        if on_viewer:
            from .viewer_dock import prepare_command
            command,window_receipt=prepare_command(command,run)
        with (run / 'viewer.log').open('w') as log:
            from .world import viewer_environment
            proc = subprocess.Popen(command, cwd=run, stdout=log, stderr=subprocess.STDOUT, env=viewer_environment())
            meta['process'] = {'pid': proc.pid, 'argv': command}
            if on_viewer:meta['presentation']=on_viewer(proc,stop,window_receipt)
            emit('Opening Unreal replay using the saved run environment')
            if not wait_for_viewer(proc, stop, frame_log=run / "viewer-frames.csv"):
                meta['state'] = 'stopped'
                return run
            def monitor():
                while not finished.wait(.2):
                    code = proc.poll()
                    if code is not None:
                        error.append(exit_message(code))
                        stop.set()
                        return
                    if status:
                        observation = status.poll()
                        if observation:
                            meta['world']['last_observation'] = observation
                            on_world(observation)
            thread = threading.Thread(target=monitor, daemon=True)
            thread.start()
            meta['state'] = 'replaying'
            playback = replay(recording, callback=callback, stop_event=stop, expected_sha256=pin)
            if playback:
                meta['pose_delivery'] = {key: playback.get(key) for key in
                                         ('sequence', 'max_pose_send_gap_s', 'gap_after_pose_t')}
            if error: raise RuntimeError(error[0])
            meta['state'] = 'stopped' if stop.is_set() else 'completed'
    except BaseException as exc:
        meta.update(state='failed', error=str(exc))
        raise
    finally:
        finished.set()
        if thread: thread.join(2)
        late_error = error[0] if error else None
        if proc:
            actions = []
            meta["viewer_shutdown"] = stop_viewer(proc, command, run, on_action=actions.append)
            code = proc.poll()
            # A viewer can exit after the final background poll. An empty list
            # means it ended without our shutdown request, even if its code is 0.
            exited_before_stop = code is not None and not actions
            meta['process'].update(exit_code=code, stop_requests=actions,
                                   exit_before_stop=exited_before_stop)
            if exited_before_stop: late_error = late_error or exit_message(code)
        # Preserve an earlier validation/replay error; otherwise fail an exit
        # missed by the periodic monitor before announcing completion.
        raise_late_error = late_error is not None and meta['state'] != 'failed'
        if raise_late_error: meta.update(state='failed', error=late_error)
        write_json(run / 'replay.json', meta)
        if raise_late_error: raise RuntimeError(late_error)
    emit('Unreal replay ' + meta['state'])
    return run
