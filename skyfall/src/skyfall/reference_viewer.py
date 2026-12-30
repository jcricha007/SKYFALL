"""Owned Unreal pose sink shared by reference replay and live reference sessions."""
from copy import deepcopy
import argparse
import json
from pathlib import Path
import subprocess
import threading
import time
from .cayley_bridge import load, AIRCRAFT
from .network import DatagramSender
from .session import ports_available, wait_for_viewer, stop_viewer
from .visual_identity import verify,sha256


def viewer_command(runtime,identity,aircraft):
    if not isinstance(identity,dict) or set(identity)!={'aircraft','visual'}:
        raise ValueError('Invalid reference visual registration')
    if aircraft not in AIRCRAFT or identity['aircraft']!=aircraft:
        raise ValueError('Visual aircraft does not match flight')
    command=runtime.get('viewer_command',[])
    from .world import validate_world
    if (not isinstance(command,list) or len(command)<2 or
            any(not isinstance(a,str) or not a for a in command) or validate_world(runtime.get('world'))['mode']!='local'):
        raise ValueError('Reference relay requires a configured local viewer; geographic scenes are not supported')
    visual=identity['visual']
    if (not isinstance(visual,dict) or not isinstance(visual.get('asset'),str) or
            type(visual.get('schema_version')) is not int or visual['schema_version']!=1 or
            type(visual.get('scale')) not in (int,float) or type(visual.get('vulcan_visual')) is not bool or visual['vulcan_visual'] or
            not isinstance(visual.get('cg_stl_mm'),list) or len(visual['cg_stl_mm'])!=3 or
            any(type(x) not in (int,float) for x in visual['cg_stl_mm'])):
        raise ValueError('Reference relay requires explicit CG registration and a reference-specific mesh')
    names={'-oxcartstl','-oxcartscale','-redpointcgx','-redpointcgy','-redpointcgz','-redpointvulcanvisual'}
    command=command[:2]+[a for a in command[2:] if a.lower().split('=',1)[0] not in names]
    command+=['-OxcartStl='+visual['asset'],'-OxcartScale='+str(visual['scale'])]
    command+=['-RedpointCg'+a.upper()+'='+str(v) for a,v in zip('xyz',visual['cg_stl_mm'])]
    verify(visual,command)
    return command


class ViewerSession:
    """Context-managed pose sink; owns only its viewer, sender and monitor thread."""
    def __init__(self,runtime,identity,origin,output,*,stop_event=None,on_viewer=None):
        self.on_viewer=on_viewer
        self.identity=deepcopy(identity); self.origin=deepcopy(origin)
        self.command=viewer_command(runtime,self.identity,origin['aircraft'])
        self.output=Path(output); self.stop=stop_event or threading.Event()
        self.proc=None; self.sender=None; self.log=None; self.monitor=None
        self.finished=threading.Event(); self.viewer_failed=False; self.previous=None
        self.runtime_identity=None
        self.receipt=dict(kind='redpoint-reference-viewer',state='starting',identity=self.identity,
            physics_authority='cayley-reference-only',controls='unavailable; neutral placeholders',
            origin=self.origin,samples_sent=0,dropped_sends=0,max_send_duration_s=0.,
            delivery='UDP send acceptance; no rendering acknowledgement',rendering_acceptance='not_assessed')

    def _watch(self):
        while not self.finished.wait(.05):
            try:exited=self.proc.poll() is not None
            except OSError:exited=True
            if exited:
                self.viewer_failed=True; self.stop.set(); return

    def _freeze_mesh(self):
        source=Path(self.identity['visual']['asset']);target=self.output/'aircraft.stl';size=0
        with source.open('rb') as original,target.open('xb') as copied:
            for block in iter(lambda:original.read(1024*1024),b''):
                size+=len(block)
                if size>256*1024*1024:raise ValueError('Reference mesh exceeds 256 MiB')
                copied.write(block)
        if sha256(target)!=self.identity['visual']['sha256']:raise ValueError('Visual identity changed during snapshot')
        verify(self.identity['visual'],self.command)
        self.runtime_identity=deepcopy(self.identity)
        self.runtime_identity['visual']['asset']=str(target.resolve())
        self.command=viewer_command({'viewer_command':self.command},self.runtime_identity,self.origin['aircraft'])
        self.receipt['runtime_identity']=self.runtime_identity
        self.receipt['mesh_snapshot']='aircraft.stl'
        with (self.output/'visual-identity.json').open('x',encoding='utf-8') as stream:
            json.dump(self.runtime_identity,stream,indent=2,allow_nan=False)

    def __enter__(self):
        self.output.mkdir(parents=True,exist_ok=False)
        try:
            if self.stop.is_set():raise InterruptedError('Viewer startup stopped')
            ports_available(viewer=True)
            verify(self.identity['visual'],self.command)
            self._freeze_mesh()
            from .viewer_metrics import instrument
            self.command=instrument(self.command,self.output)
            if self.on_viewer:
                from .viewer_dock import prepare_command
                self.command,window_receipt=prepare_command(self.command,self.output)
            self.log=(self.output/'viewer.log').open('w',encoding='utf-8')
            self.proc=subprocess.Popen(self.command,cwd=self.output,stdout=self.log,stderr=subprocess.STDOUT)
            self.receipt['pid']=self.proc.pid
            if self.on_viewer:self.receipt['presentation']=self.on_viewer(self.proc,self.stop,window_receipt)
            if not wait_for_viewer(self.proc,self.stop,frame_log=self.output/'viewer-frames.csv'):
                if self.stop.is_set(): raise InterruptedError('Viewer startup stopped')
                raise RuntimeError('Reference viewer did not become ready')
            self.sender=DatagramSender()
            self.monitor=threading.Thread(target=self._watch,name='skyfall-reference-viewer',daemon=True)
            self.monitor.start(); self.receipt['state']='ready'
            return self
        except BaseException as exc:
            self.__exit__(type(exc),exc,exc.__traceback__); raise

    def __call__(self,pose):
        if self.viewer_failed or self.proc.poll() is not None:
            raise RuntimeError('Reference viewer exited unexpectedly')
        if self.previous is not None and pose.t<=self.previous:
            raise ValueError('Viewer pose clock must strictly increase')
        start=time.monotonic()
        packet=pose.encode();sent=self.sender.sendto(packet,('127.0.0.1',9003))
        self.receipt['max_send_duration_s']=max(self.receipt['max_send_duration_s'],time.monotonic()-start)
        self.receipt['samples_sent' if sent==len(packet) else 'dropped_sends']+=1; self.previous=pose.t
        self.receipt['last_simulation_time_s']=pose.t

    def __exit__(self,kind,exc,traceback):
        cleanup_error=None
        try:
            if exc is None:
                if self.viewer_failed or (self.proc is not None and self.proc.poll() is not None): raise RuntimeError('Reference viewer exited unexpectedly')
                verify(self.runtime_identity['visual'],self.command)
            self.receipt['state']='stopped' if self.stop.is_set() else 'completed'
        except BaseException as error:
            cleanup_error=error
        finally:
            self.finished.set()
            if self.monitor and self.monitor.ident is not None:
                self.monitor.join(timeout=1)
                if self.monitor.is_alive():cleanup_error=cleanup_error or RuntimeError('Viewer monitor cleanup unconfirmed')
            def close_viewer():
                self.receipt["viewer_shutdown"] = stop_viewer(self.proc, self.command, self.output)
            for resource,close in ((self.sender,lambda:self.sender.close()),(self.proc,close_viewer),(self.log,lambda:self.log.close())):
                if resource is not None:
                    try: close()
                    except BaseException as error: cleanup_error=cleanup_error or error
            if self.proc: self.receipt['exit_code']=self.proc.returncode
            error=exc or cleanup_error
            if error:
                self.receipt.update(state='stopped' if not cleanup_error and isinstance(error,InterruptedError) and self.stop.is_set() else 'failed',error=str(error))
            if cleanup_error:self.receipt['cleanup_error']=str(cleanup_error)
            self.receipt['delivery_status']='incomplete' if self.receipt['dropped_sends'] or not self.receipt['samples_sent'] else 'sent'
            from .viewer_metrics import summarize
            try:self.receipt['frame_metrics']=summarize(self.output/'viewer-frames.csv')
            except (OSError,ValueError) as metrics_error:self.receipt['frame_metrics']=dict(status='inconclusive',error=str(metrics_error))
            (self.output/'reference-viewer.json').write_text(json.dumps(self.receipt,indent=2,allow_nan=False)+'\n',encoding='utf-8')
        if cleanup_error is not None and exc is None: raise cleanup_error
        return False


def replay(recording,runtime,identity,output,*,stop_event=None,callback=lambda p:None,on_viewer=None):
    raw,document,poses=load(recording)
    viewer=ViewerSession(runtime,identity,document['origin'],output,stop_event=stop_event,on_viewer=on_viewer)
    try:
        with viewer:
            (viewer.output/'reference.json').write_bytes(raw)
            start=time.monotonic(); first=poses[0].t
            for pose in poses:
                if viewer.stop.wait(max(0,pose.t-first-(time.monotonic()-start))): break
                viewer(pose); callback(pose)
    except InterruptedError:
        if not viewer.stop.is_set(): raise
    return viewer.receipt


def live(request,output,*,runtime,identity,inputs=None,stop_event=None,callback=lambda p:None,emit=lambda t:None,on_viewer=None):
    """Requires the live-session increment; one Cayley plant and one owned viewer."""
    from .live_session import run
    from .cayley_headless import validate_request
    request=validate_request(request,max_duration_s=600); stop=stop_event or threading.Event()
    output=Path(output); origin={**request['origin'],'aircraft':request['aircraft']}
    viewer=ViewerSession(runtime,identity,origin,output/'viewer',stop_event=stop,on_viewer=on_viewer)
    output.mkdir(parents=True,exist_ok=False)
    receipt=dict(kind='redpoint-live-visual-session',state='starting',flight='flight/reference.json',viewer='viewer/reference-viewer.json')
    try:
        with viewer:
            emit('Unreal viewer ready; starting live reference physics')
            def receive(pose): viewer(pose); callback(pose)
            result=run(request,output/'flight',inputs=inputs,stop_event=stop,callback=receive,emit=emit)
        receipt['state']='stopped' if stop.is_set() else 'completed'
        return result
    except InterruptedError:
        receipt['state']='stopped'
        if not stop.is_set(): raise
        return 'Live visual session stopped before physics started'
    except BaseException as exc:
        receipt.update(state='failed',error=str(exc)); raise
    finally:
        (output/'visual-session.json').write_text(json.dumps(receipt,indent=2)+'\n',encoding='utf-8')


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('recording',type=Path); p.add_argument('--runtime',type=Path,required=True)
    p.add_argument('--identity',type=Path,required=True); p.add_argument('--output',type=Path,required=True)
    a=p.parse_args(argv)
    from .scenario import load_scenario
    from .visual_identity import load_identity
    replay(a.recording,load_scenario(a.runtime),load_identity(a.identity),a.output)


if __name__=='__main__': main()
