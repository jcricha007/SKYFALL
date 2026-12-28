"""Live Cayley sessions: one fixed-step plant, bounded lockstep IPC, retained recording."""
from copy import deepcopy
import json
import math
import queue
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from .cayley_headless import validate_request, _controls, CONTROLS, COMMIT, LIMITATIONS
from .cayley_lab import verify_snapshot, RESOURCES, SOURCE
from .cayley_bridge import validate
from .session_contract import SessionContract


class Inputs:
    """Thread-safe mailbox. Released controls revert to the scheduled experiment."""
    def __init__(self):
        self.lock=threading.Lock(); self.value=None; self.paused=False
        self.revision=0; self.submitted=time.monotonic()
        self.time_scale=1.
        self.expires_at=None
    def set(self,values,*,valid_for_s=None):
        values=_controls(values)
        if valid_for_s is not None and (type(valid_for_s) not in (int,float) or not math.isfinite(valid_for_s) or not .05<=valid_for_s<=1):
            raise ValueError('Input validity must be 0.05 to 1 second')
        with self.lock:
            self.value=values; self.revision+=1; self.submitted=time.monotonic()
            self.expires_at=None if valid_for_s is None else self.submitted+valid_for_s
    def release(self):
        with self.lock:
            self.value=None; self.revision+=1; self.submitted=time.monotonic()
            self.expires_at=None
    def _expire(self):
        if self.expires_at is not None and time.monotonic()>=self.expires_at:
            self.value=None;self.expires_at=None;self.revision+=1;self.submitted=time.monotonic()
    def pause(self,value):
        if type(value) is not bool: raise ValueError('Pause must be boolean')
        with self.lock: self.paused=value
    def snapshot(self):
        with self.lock:
            self._expire();return deepcopy(self.value),self.paused

    def command(self):
        with self.lock:
            self._expire()
            return deepcopy(self.value),self.paused,dict(revision=self.revision,submitted=self.submitted)

    def speed(self,value=None):
        with self.lock:
            if value is not None:
                if type(value) not in (int,float) or not math.isfinite(value) or not .25<=value<=4:
                    raise ValueError('Time scale must be between 0.25 and 4')
                self.time_scale=float(value)
            return self.time_scale


def recording(request,rows,reason,final,commands):
    return dict(schema_version=1,kind='redpoint-cayley-reference',source_commit=COMMIT,
        physics_authority='cayley-reference-only',units='SI-radians-NED-MSL',
        origin={**request['origin'],'aircraft':request['aircraft']},samples=rows,
        request=request,stop_reason=reason,source_final=final,limitations=LIMITATIONS,
        accepted_commands=commands,execution=dict(step_hz=240,sample_hz=20,live=True,
        systems_enabled=False,environment='stillAir-ISA-flat-ground',network=False))


def _cleanup(process,reader):
    errors=[]
    if process is None:return errors
    try:
        if process.poll() is None:
            try:process.terminate();process.wait(timeout=2)
            except (OSError,subprocess.TimeoutExpired):process.kill();process.wait(timeout=2)
    except Exception as exc:errors.append(str(exc))
    if reader is not None and reader.ident is not None:
        reader.join(timeout=2)
        if reader.is_alive():errors.append('Live reader cleanup unconfirmed')
    for stream in (process.stdin,process.stdout):
        if stream is not None:
            if stream is process.stdout and reader is not None and reader.is_alive():continue
            try:stream.close()
            except Exception as exc:errors.append(str(exc))
    return errors


def run(request, output, *, inputs=None, callback=lambda pose:None, stop_event=None, emit=lambda text:None, step_hz=240, paced=True):
    request=validate_request(request,max_duration_s=600); verify_snapshot()
    if type(step_hz) is not int or step_hz not in (120,240,480) or type(paced) is not bool:raise ValueError('Unsupported integration configuration')
    inputs=inputs or Inputs(); stop_event=stop_event or threading.Event()
    node=shutil.which('node')
    if node is None: raise RuntimeError('Node.js is required for live reference flight')
    output=Path(output); output.mkdir(parents=True,exist_ok=False)
    rows=[]; commands=[]; final={}; reason='failed'; error=None; process=None; reader=None
    contract=SessionContract('reference-live',dict(aircraft=request['aircraft'],source_commit=COMMIT,request=request))
    epoch=contract.epoch; replies=queue.Queue(maxsize=2); seq=-1
    def read():
        try:
            while True:
                line=process.stdout.readline(65537)
                if not line: break
                if len(line)>65536: raise ValueError('Oversized live response')
                replies.put_nowait(json.loads(line))
        except Exception as exc:
            try: replies.put_nowait(exc)
            except queue.Full: pass
    def exchange(action,*,input_receipt=None,pacing_scale=None,**fields):
        nonlocal seq
        seq+=1; sent=time.monotonic()
        packet=dict(protocol=1,epoch=epoch,seq=seq,action=action,**fields)
        process.stdin.write(json.dumps(packet,allow_nan=False)+'\n'); process.stdin.flush()
        while True:
            if stop_event.is_set(): raise InterruptedError('Live session stopped')
            try: value=replies.get(timeout=.05); break
            except queue.Empty:
                if process.poll() is not None: raise RuntimeError('Live backend exited')
                if time.monotonic()-sent>5: raise TimeoutError('Live backend response timeout')
        if isinstance(value,Exception): raise value
        if not isinstance(value,dict) or type(value.get('protocol')) is not int or value['protocol']!=1 or value.get('epoch')!=epoch or type(value.get('seq')) is not int or value['seq']!=seq:
            raise ValueError('Live backend identity/sequence mismatch')
        doc=recording(request,[value['sample']],'sampling',{},[])
        pose=validate(doc)[0]
        if rows and pose.t<=rows[-1]['t']: raise ValueError('Live clock did not advance')
        applied=_controls({key:value['controls'][key] for key in CONTROLS})
        if type(value.get('ended')) is not bool: raise ValueError('Invalid backend stop state')
        state=value.get('final')
        if not isinstance(state,dict) or set(state)!={'time','mass_kg','fuel_kg','rpm','crashed'} or type(state['crashed']) is not bool:
            raise ValueError('Invalid backend final state')
        if any(type(state[k]) not in (int,float) or not math.isfinite(state[k]) for k in ('time','mass_kg','fuel_kg','rpm')):
            raise ValueError('Nonfinite backend final state')
        previous=rows[-1]['t'] if rows else None
        contract.sample(pose,epoch)
        rows.append(value['sample']); final.update(value['final'])
        commands.append(dict(seq=seq,simulation_time=pose.t,controls=fields.get('controls'),
            applied_controls=applied,interval_start_s=previous,requested_steps=fields.get('steps',0),
            input_revision=None if input_receipt is None else input_receipt['revision'],
            input_age_at_send_s=None if input_receipt is None else sent-input_receipt['submitted'],
            time_scale=pacing_scale,
            response_latency_s=time.monotonic()-sent))
        observed=time.monotonic()
        try:callback(pose)
        finally:commands[-1]['telemetry_callback_s']=time.monotonic()-observed
        return value
    try:
        if stop_event.is_set():raise InterruptedError('Live session stopped before startup')
        contract.transition('running')
        with (output/'backend-stderr.txt').open('w',encoding='utf-8') as stderr:
            process=subprocess.Popen([node,str(RESOURCES/'live.mjs'),str(SOURCE)],stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,stderr=stderr,text=True,encoding='utf-8',bufsize=1,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            reader=threading.Thread(target=read,name='redpoint-live-reader',daemon=True); reader.start()
            response=exchange('start',request=request,step_hz=step_hz); deadline=time.monotonic()
            total_steps=int((request['duration_s']-rows[-1]['t'])*step_hz+1e-8);steps_done=0
            reason='duration-complete'
            while steps_done<total_steps:
                if response['ended']: reason='airborne-envelope-ended'; break
                if stop_event.is_set(): reason='operator-stop'; break
                controls,paused=inputs.snapshot()
                if paused:
                    if process.poll() is not None:raise RuntimeError('Live backend exited while paused')
                    stop_event.wait(.02); deadline=time.monotonic(); continue
                if request['aircraft']=='ask21' and controls and controls.get('throttle',0): raise ValueError('ASK 21 has no engine')
                steps=min(step_hz//20,total_steps-steps_done)
                if steps<1: break
                pacing_scale=inputs.speed();deadline+=steps/step_hz/pacing_scale
                if paced and stop_event.wait(max(0,deadline-time.monotonic())): reason='operator-stop'; break
                # Sample after pacing: a release/pause during the wait must take effect
                # before the next integration block, not one block later.
                controls,paused,input_receipt=inputs.command()
                if paused: deadline=time.monotonic(); continue
                if request['aircraft']=='ask21' and controls and controls.get('throttle',0): raise ValueError('ASK 21 has no engine')
                response=exchange('step',steps=steps,controls=controls,input_receipt=input_receipt,pacing_scale=pacing_scale)
                steps_done+=steps
                if paced and time.monotonic()-deadline>1: raise RuntimeError('Live backend cannot maintain pacing; recording retained')
            if response['ended']: reason='airborne-envelope-ended'
    except InterruptedError as exc:
        if stop_event.is_set():reason='operator-stop'
        else:error=exc;reason='failed'
    except BaseException as exc:
        error=exc; reason='failed'
    finally:
        cleanup_errors=_cleanup(process,reader)
        try:verify_snapshot()
        except Exception as exc:cleanup_errors.append(str(exc))
        if cleanup_errors:
            error=error or RuntimeError('; '.join(cleanup_errors));reason='failed'
        contract.transition('failed' if error else 'stopped' if reason=='operator-stop' else 'completed',error=str(error) if error else None)
        if rows:
            doc=recording(request,rows,reason,final,commands); validate(doc)
            doc['execution'].update(step_hz=step_hz,live=paced,pacing='wall-clock' if paced else 'qualification-offline')
            (output/'reference.json').write_text(json.dumps(doc,separators=(',',':'),allow_nan=False)+'\n',encoding='utf-8')
            from .live_qualification import timing
            (output/'control-timing.json').write_text(json.dumps(timing(doc),indent=2,allow_nan=False)+'\n',encoding='utf-8')
        (output/'session.json').write_text(json.dumps(dict(epoch=epoch,state=reason,error=str(error) if error else None,
            contract=contract.snapshot(),
            cleanup_errors=cleanup_errors,
            samples=len(rows),physics_authority='cayley-reference-only',
            telemetry=dict(step_hz=step_hz,sample_hz=20,command_count=len(commands),
                max_response_latency_s=max((c['response_latency_s'] for c in commands),default=None)),
            controls='applied normalized demands at sample end; not measured actuator positions'),indent=2)+'\n',encoding='utf-8')
    if error is not None: raise error
    emit(f'Live reference evidence: {output / ("reference.json" if rows else "session.json")}')
    return f'Live reference {reason}; {len(rows)} samples'
