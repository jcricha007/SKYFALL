import json
import threading
import time
import pytest
from redpoint.live_session import Inputs,run
from redpoint.cayley_headless import default_request
from redpoint.cayley_bridge import load


def test_live_controls_before_end_and_recording(tmp_path):
    request=default_request(); request['duration_s']=.4
    inputs=Inputs(); seen=[]
    def receive(pose):
        seen.append(pose)
        if len(seen)==2: inputs.set({'roll':.5})
    result=run(request,tmp_path/'live',inputs=inputs,callback=receive)
    _,doc,poses=load(tmp_path/'live/reference.json')
    assert len(poses)>3 and 'duration-complete' in result
    assert any(c['controls']=={'roll':.5} for c in doc['accepted_commands'])
    assert poses[-1].t<=request['duration_s']
    assert doc['execution']['live'] is True


def test_pause_cancel_retains_partial(tmp_path):
    request=default_request(); inputs=Inputs(); stop=threading.Event(); seen=[]
    def receive(pose):
        seen.append(pose); inputs.pause(True)
        threading.Timer(.15,stop.set).start()
    run(request,tmp_path/'stopped',inputs=inputs,callback=receive,stop_event=stop)
    _,doc,poses=load(tmp_path/'stopped/reference.json')
    assert len(poses)==1 and doc['stop_reason']=='operator-stop'
    assert not any(t.name=='redpoint-live-reader' and t.is_alive() for t in threading.enumerate())


@pytest.mark.parametrize('aircraft',['c172s','c152','c182t','sr22','pa28','dr400','j3','extra300','ask21'])
def test_every_source_aircraft_live(tmp_path,aircraft):
    request=default_request(aircraft);request['duration_s']=.1
    run(request,tmp_path/aircraft)
    _,doc,poses=load(tmp_path/aircraft/'reference.json')
    assert len(poses)>=2 and doc['origin']['aircraft']==aircraft


def test_callback_failure_retains_failed_recording(tmp_path):
    def fail(_): raise ValueError('observer failed')
    with pytest.raises(ValueError,match='observer failed'):run(default_request(),tmp_path/'fail',callback=fail)
    _,doc,_=load(tmp_path/'fail/reference.json')
    assert doc['stop_reason']=='failed'
    assert not any(t.name=='redpoint-live-reader' and t.is_alive() for t in threading.enumerate())


def test_release_restores_schedule_and_receipts_record_applied_values(tmp_path):
    request=default_request(); request['duration_s']=.35
    request['events']=[dict(time_s=.1,controls=dict(roll=-.2,trim=.1))]
    inputs=Inputs(); inputs.set({'roll':.7}); count=0
    def receive(pose):
        nonlocal count
        count+=1
        if count==4: inputs.release()
    run(request,tmp_path/'release',inputs=inputs,callback=receive)
    _,doc,_=load(tmp_path/'release/reference.json')
    commands=doc['accepted_commands']
    assert commands[1]['applied_controls']['roll']==.7
    assert commands[-1]['controls'] is None
    assert commands[-1]['applied_controls']['roll']==-.2
    assert commands[-1]['applied_controls']['trim']==.1
    assert commands[-1]['input_revision']>commands[1]['input_revision']
    assert all(c['response_latency_s']>=0 for c in commands)


def test_release_during_pacing_applies_to_next_block(tmp_path):
    request=default_request(); request['duration_s']=.15
    inputs=Inputs(); inputs.set({'roll':.7}); timer=None
    def receive(pose):
        nonlocal timer
        if timer is None:
            timer=threading.Timer(.01,inputs.release); timer.start()
    run(request,tmp_path/'timing',inputs=inputs,callback=receive)
    timer.join()
    _,doc,_=load(tmp_path/'timing/reference.json')
    assert doc['accepted_commands'][1]['applied_controls']['roll']==0


def test_cleanup_error_retains_failed_recording(tmp_path,monkeypatch):
    from redpoint import live_session as live
    real=live._cleanup
    def cleanup(*args):return real(*args)+['injected cleanup failure']
    monkeypatch.setattr(live,'_cleanup',cleanup)
    request=default_request();request['duration_s']=.1
    with pytest.raises(RuntimeError,match='cleanup failure'):run(request,tmp_path/'failed')
    _,doc,poses=load(tmp_path/'failed/reference.json')
    assert doc['stop_reason']=='failed' and poses
    assert json.loads((tmp_path/'failed/session.json').read_text())['cleanup_errors']==['injected cleanup failure']


@pytest.mark.parametrize('failure',[InterruptedError,KeyboardInterrupt])
def test_observer_interrupt_without_stop_is_failed_and_retained(tmp_path,failure):
    def observer(pose):raise failure('observer interruption')
    with pytest.raises(failure):run(default_request(),tmp_path/'interrupted',callback=observer)
    _,doc,_=load(tmp_path/'interrupted/reference.json')
    assert doc['stop_reason']=='failed'


def test_cancel_before_start_never_launches_backend(tmp_path,monkeypatch):
    from redpoint import live_session as live
    stop=threading.Event();stop.set()
    monkeypatch.setattr(live.subprocess,'Popen',lambda *a,**k:pytest.fail('Cancelled session launched Node'))
    run(default_request(),tmp_path/'stopped',stop_event=stop)
    assert json.loads((tmp_path/'stopped/session.json').read_text())['state']=='operator-stop'
    assert not (tmp_path/'stopped/reference.json').exists()


def test_backend_exit_while_paused_does_not_hang(tmp_path,monkeypatch):
    from redpoint import live_session as live
    real=live.subprocess.Popen;processes=[];inputs=Inputs()
    def launch(*a,**k):
        p=real(*a,**k);processes.append(p);return p
    monkeypatch.setattr(live.subprocess,'Popen',launch)
    def receive(pose):inputs.pause(True);processes[0].terminate()
    with pytest.raises(RuntimeError,match='paused'):run(default_request(),tmp_path/'exited',inputs=inputs,callback=receive)
    assert processes[0].poll() is not None
    assert json.loads((tmp_path/'exited/session.json').read_text())['state']=='failed'
