"""Current-source Stop/two-flight/replay acceptance with runtime fingerprints."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
from .acceptance import capture_build,file_hash
from .campaign import run_campaign
from .scenario import load_scenario
from .world_replay import replay_in_viewer
from .viewer_metrics import summarize


def viewer_timing(output, campaign):
    # A scheduled Stop can end before the minimum active measurement span.
    paths = [output / 'campaign' / t['run'] for t in campaign['trials'] if t['kind'] == 'flight']
    reports = {}
    for folder in [*paths, output / 'replay']:
        try:
            reports[folder.name] = summarize(folder / 'viewer-frames.csv')
        except (OSError, ValueError) as exc:
            reports[folder.name] = dict(status='inconclusive', error=str(exc))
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
            # The uproject and engine executable do not identify the compiled
            # REDPOINT adapter. A stale DLL must change the acceptance identity.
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
    return dict(files=files,issues=issues,gpu=gpu,scope='listed executables, SITL DLLs and capability manifests; not a full Unreal installation hash')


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
        campaign=run_campaign(scenario,output/'campaign',repeats=2,profile=profile,stop_event=stop_event)
        result['campaign']=campaign;checkpoint()
        if campaign['integration_status']=='passed':
            recording=output/'campaign'/next(t['run'] for t in campaign['trials'] if t['kind']=='flight')/'poses.jsonl'
            replay_in_viewer(recording,scenario,output/'replay',stop_event=stop_event)
            result['replay']=json.loads((output/'replay/replay.json').read_text())
        result['runtime_after']=runtime_identity(scenario);after=capture_build(source)
        result['unchanged_source']=after['exact_clean_source'] and after['git_head']==result['build']['git_head'] and after['source_sha256']==result['build']['source_sha256']
        result['unchanged_runtime']=result['runtime_before']['files']==result['runtime_after']['files'] and not result['runtime_after']['issues']
        result['integration_status']='passed' if campaign['integration_status']=='passed' and result.get('replay',{}).get('state')=='completed' and result['unchanged_source'] and result['unchanged_runtime'] else 'incomplete'
        result['mission_status']=campaign['flight_profile_status']
        result['viewer_timing'] = viewer_timing(output, campaign)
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
