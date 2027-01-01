"""Current-source Stop/two-flight/replay acceptance with runtime fingerprints."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from .acceptance import capture_build,file_hash
from .campaign import run_campaign
from .scenario import load_scenario
from .session import ports_available
from .world_replay import replay_in_viewer
from .viewer_metrics import clean_shutdown, summarize, supports_shutdown, verify_shutdown


def viewer_lifecycle(output, campaign, replay):
    """Cross-check the four EndPlay receipts after replay, including scheduled Stop."""
    checks = {}
    trials = campaign['trials']
    sessions = [(output / 'campaign' / trial['run'], trial.get('viewer_shutdown'),
                 trial.get('processes', {}).get('viewer')) for trial in trials]
    sessions.append((output / 'replay', replay.get('viewer_shutdown'), replay.get('process')))
    for folder, outcome, process in sessions:
        try:
            if not clean_shutdown(outcome, process) or type(process.get('pid')) is not int:
                raise ValueError('Missing or unconfirmed graceful viewer exit')
            count = verify_shutdown(folder / 'viewer-frames.csv', process['pid'])
            if count != outcome['frames']:
                raise ValueError('Frame count changed after shutdown')
            checks[folder.name] = dict(status='passed', frames=count)
        except (OSError, ValueError) as exc:
            checks[folder.name] = dict(status='failed', error=str(exc),
                                       shutdown=outcome.get('status') if isinstance(outcome, dict) else None)
    passed = ([t['kind'] for t in trials] == ['stop', 'flight', 'flight'] and len(checks) == 4
              and all(entry['status'] == 'passed' for entry in checks.values()))
    return dict(status='passed' if passed else 'failed', sessions=checks)


def viewer_timing(output, campaign, replay=None):
    # A scheduled Stop can end before the minimum active measurement span.
    paths = [output / 'campaign' / t['run'] for t in campaign['trials'] if t['kind'] == 'flight']
    reports = {}
    for folder in [*paths, output / 'replay']:
        try:
            reports[folder.name] = summarize(folder / 'viewer-frames.csv')
        except (OSError, ValueError) as exc:
            reports[folder.name] = dict(status='inconclusive', error=str(exc))
    for trial in campaign['trials']:
        if trial['kind'] == 'flight' and trial.get('pose_delivery'):
            reports[Path(trial['run']).name]['pose_delivery'] = trial['pose_delivery']
    if replay and replay.get('pose_delivery'):
        reports['replay']['pose_delivery'] = replay['pose_delivery']
    statuses = {report['status'] for report in reports.values()}
    passed = len(paths) == 2 and len(reports) == 3 and statuses == {'passed'}
    return dict(status='passed' if passed else 'failed' if 'failed' in statuses else 'inconclusive',
                measurements=reports)


def runtime_identity(scenario):
    files={};issues=[]
    def pin(role,path):
        path=Path(path).resolve()
        if not path.is_file():issues.append(role+': missing '+str(path));return
        files[role]=dict(path=str(path),sha256=file_hash(path))
    if scenario.get('sitl_executable'):
        path=Path(scenario['sitl_executable']);pin('sitl',path)
        for dll in sorted(path.parent.glob('*.dll')):pin('sitl-dll/'+dll.name,dll)
    for field in ('viewer_command','mission_planner_command'):
        command=scenario.get(field,[])
        if command:pin(field+'/executable',command[0])
        if field=='viewer_command' and len(command)>1:
            editor_modules=Path(command[0]).with_name('UnrealEditor.modules')
            if editor_modules.is_file():pin('unreal-editor-manifest',editor_modules)
            project=Path(command[1]);pin('unreal-project',project)
            mesh = [arg.partition('=')[2] for arg in command[2:]
                    if arg.partition('=')[0].lower() == '-oxcartstl']
            if mesh:
                if len(mesh) != 1 or not Path(mesh[0]).is_absolute():
                    issues.append('Expected one absolute path for the active Unreal aircraft mesh')
                else:
                    pin('unreal-aircraft-stl', mesh[0])
            if any(arg.partition('?')[0].lower() == '/game/levels/startuplevel' for arg in command[2:]):
                pin('unreal-startup-map', project.parent / 'Content/Levels/StartupLevel.umap')
            # The uproject and engine executable do not identify the compiled
            # SKYFALL adapter. A stale DLL must change the acceptance identity.
            pin('unreal-viewer-module',project.parent/'Binaries/Win64/UnrealEditor-UEReferenceApp.dll')
            modules=project.parent/'Binaries/Win64/UnrealEditor.modules'
            if modules.is_file():pin('unreal-module-manifest',modules)
            plugin=project.parent/'Plugins/JSBSimFlightDynamicsModel/Binaries/Win64'
            for dll in sorted(plugin.glob('*.dll')):pin('unreal-jsbsim/'+dll.name,dll)
            for name in ('Config/DefaultEngine.ini','redpoint-viewer.json','Plugins/CesiumForUnreal/CesiumForUnreal.uplugin'):
                candidate=project.parent/name
                if candidate.is_file():pin('unreal/'+name,candidate)
    gpu=dict(status='unavailable')
    executable=shutil.which('nvidia-smi')
    if executable:
        try:
            p=subprocess.run([executable,'--query-gpu=name,driver_version,memory.total','--format=csv,noheader'],capture_output=True,text=True,timeout=5)
            gpu=dict(status='observed' if p.returncode==0 else 'unavailable',exit_code=p.returncode,devices=p.stdout.strip()[:4096])
        except (OSError,subprocess.TimeoutExpired) as exc:gpu['error']=str(exc)
    return dict(files=files,issues=issues,gpu=gpu,scope='listed executables, DLLs, manifests, selected aircraft mesh and default startup map')


def configured_demo(root):
    """Use the stock EDF mission with the activated local viewer, without an external GCS."""
    from .native import owned
    from .scenario import default_scenario, validate_scenario
    from .sitl_check import probe_command
    from .sitl_discovery import inspect_candidate
    from .world import validate_viewer

    root = Path(root).resolve(strict=True)
    pointer = json.loads(owned(root, root / '.runtime/native.json').read_bytes())
    saved = load_scenario(owned(root, pointer['scenario']))
    setup_file = owned(root, pointer['setup'])
    setup = json.loads(setup_file.read_bytes())
    command = probe_command(root, saved)
    if (setup['state'] != 'built' or setup['project'] != command[1] or
            owned(root, command[1]).parent != setup_file.parent / 'viewer'
            or setup['paths']['sitl'] != saved['sitl_executable']
            or saved['native_setup']['viewer_sha256'] != setup['viewer_sha256']
            or saved['native_setup']['source_hashes'] != setup['source_hashes']):
        raise ValueError('Active native profile differs from its build. Configure it again.')
    if not supports_shutdown(command):
        raise ValueError('Rebuild the native viewer with shutdown receipts before full acceptance')
    scenario = validate_scenario(dict(default_scenario(), name='SKYFALL EDF simulation acceptance',
                                      sitl_executable=saved['sitl_executable'], sitl_terrain=False,
                                      mission_planner_command=[], viewer_command=command,
                                      require_viewer=True, viewer_status=True))
    validate_viewer(scenario)
    identity = runtime_identity(scenario)
    if identity['issues']:
        raise ValueError(', '.join(identity['issues']))
    for role, expected in [('sitl', setup['source_hashes']['sitl']),
                           ('unreal-aircraft-stl', setup['source_hashes']['stl']),
                           ('unreal-viewer-module', setup['viewer_sha256'])]:
        if identity['files'].get(role, {}).get('sha256') != expected:
            raise ValueError(f'{role} differs from the activated build. Configure it again.')
    inspect_candidate(Path(scenario['sitl_executable']))
    return scenario


def run(scenario,source,output,*,profile=None,stop_event=None):
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    result=dict(schema_version=1,kind='redpoint-current-native-acceptance',status='incomplete',physical_qualification='not_assessed')
    def checkpoint():(output/'acceptance.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    try:
        result['build']=capture_build(source);result['runtime_before']=runtime_identity(scenario);checkpoint()
        if not result['build']['exact_clean_source']:raise ValueError('Exact native acceptance requires the loaded clean candidate checkout')
        if result['runtime_before']['issues']:raise ValueError('Configured runtime artifacts are missing')
        if not scenario.get('require_viewer') or not scenario.get('viewer_command'):
            raise ValueError('Full native acceptance requires the configured Unreal viewer')
        if not supports_shutdown(scenario['viewer_command']):
            raise ValueError('Rebuild the native viewer with shutdown receipts before full acceptance')
        campaign=run_campaign(scenario,output/'campaign',repeats=2,profile=profile,stop_event=stop_event)
        result['campaign']=campaign;checkpoint()
        if campaign['integration_status']=='passed':
            recording=output/'campaign'/next(t['run'] for t in campaign['trials'] if t['kind']=='flight')/'poses.jsonl'
            replay_in_viewer(recording,scenario,output/'replay',stop_event=stop_event)
            result['replay']=json.loads((output/'replay/replay.json').read_text())
            try:
                ports_available(viewer=True, viewer_status=bool(scenario.get('viewer_status')))
                result['replay_ports_released'] = True
            except OSError as exc:
                result['replay_ports_released'] = False
                result['replay_port_error'] = str(exc)
        result['runtime_after']=runtime_identity(scenario);after=capture_build(source)
        result['unchanged_source']=after['exact_clean_source'] and after['git_head']==result['build']['git_head'] and after['source_sha256']==result['build']['source_sha256']
        result['unchanged_runtime']=result['runtime_before']['files']==result['runtime_after']['files'] and not result['runtime_after']['issues']
        # A failed loader probe has no viewer or replay receipts to evaluate.
        trials = campaign['trials']
        if len(trials) == 1 and not trials[0].get('processes'):
            startup = trials[0].get('sitl_startup')
            if startup and startup.get('error'):
                result.update(sitl_startup=dict(scope='startup-only', passed=False,
                                               checks=[dict(vehicle='ArduPlane', **startup)]),
                              error=startup['error'], integration_status='incomplete',
                              mission_status='inconclusive',
                              viewer_lifecycle=dict(status='not-started', sessions={}),
                              viewer_timing=dict(status='not-started', measurements={}))
                return result
        result['viewer_lifecycle'] = viewer_lifecycle(output, campaign, result.get('replay', {}))
        integrated = (campaign['integration_status'] == 'passed' and result.get('replay', {}).get('state') == 'completed'
                      and result['viewer_lifecycle']['status'] == 'passed' and result.get('replay_ports_released')
                      and result['unchanged_source'] and result['unchanged_runtime'])
        result['integration_status'] = 'passed' if integrated else 'incomplete'
        result['mission_status']=campaign['flight_profile_status']
        result['viewer_timing'] = viewer_timing(output, campaign, result.get('replay'))
        if (result['integration_status'] == 'passed' and campaign['accepted']
                and result['viewer_timing']['status'] == 'passed'):
            result['status'] = 'passed'
        result['pending_visual_checks']=['camera/geometry registration','weather appearance','GPU/frame timing review']
        result['scope']='automated native lifecycle, mission and replay checks; visual and physical qualification reported separately'
    except Exception as exc:result['error']=str(exc);raise
    finally:checkpoint()
    return result


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--scenario',type=Path,required=True)
    p.add_argument('--source',type=Path,default=Path(__file__).resolve().parents[2]);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--profile',type=Path);a=p.parse_args(argv)
    from .assessment import load_profile
    result=run(load_scenario(a.scenario),a.source,a.output,profile=load_profile(a.profile) if a.profile else None)
    return 0 if result['status']=='passed' else 1


if __name__=='__main__':raise SystemExit(main())
