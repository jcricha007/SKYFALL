import json
import pytest
from skyfall.session_contract import SessionContract
from skyfall.protocol import Pose


def test_backend_identity_capabilities_and_epoch_are_explicit():
    native=SessionContract('native',{'design':'one'})
    reference=SessionContract('reference-live',{'aircraft':'ask21'})
    with pytest.raises(ValueError):native.require('pause')
    reference.require('pause');assert 'throttle' not in reference.capabilities['controls']
    native.transition('running')
    pose=Pose(1,0,0,-10,0,0,0,30,0,0,0,.5,2)
    with pytest.raises(ValueError,match='epoch'):native.sample(pose,reference.epoch)
    assert native.sample(pose,native.epoch)['sequence']==1
    native.transition('stopped')
    with pytest.raises(ValueError):native.sample(pose,native.epoch)
    with pytest.raises(ValueError):native.transition('running')


def test_native_wrapper_retains_contract_and_does_not_touch_prior_runs(tmp_path,monkeypatch):
    from skyfall import session
    def fake(scenario,output,*args):
        output.mkdir();(output/'run.json').write_text('{"state":"stopped"}')
        args[3](Pose(1,0,0,-10,0,0,0,30,0,0,0,.5,2))
        return output
    monkeypatch.setattr(session,'_run_session',fake)
    output=tmp_path/'run';session.run_session({},output)
    doc=json.loads((output/'session-contract.json').read_text())
    assert doc['state']=='stopped' and doc['sequence']==1 and doc['backend']=='native'
    raw=(output/'session-contract.json').read_bytes()
    with pytest.raises(FileExistsError):session.run_session({},output)
    assert (output/'session-contract.json').read_bytes()==raw


def test_replay_uses_same_contract_and_refuses_changed_recording(tmp_path,monkeypatch):
    from skyfall import telemetry
    class Sender:
        def __enter__(self):return self
        def __exit__(self,*args):pass
    monkeypatch.setattr(telemetry,'DatagramSender',Sender)
    path=tmp_path/'poses.jsonl';pose=Pose(0,0,0,-10,0,0,0,30,0,0,0,.5,2)
    path.write_text(json.dumps(pose.dict())+'\n')
    receipt=telemetry.replay(path,viewer_port=None)
    assert receipt['state']=='completed' and receipt['backend']=='replay' and receipt['sequence']==1
    assert receipt['capabilities']['controls']==[]
    with pytest.raises(ValueError,match='changed'):
        telemetry.replay(path,viewer_port=None,callback=lambda _:path.write_text(''))


def test_native_replay_prepares_before_sending_and_rechecks_digest(tmp_path, monkeypatch):
    from skyfall import telemetry
    sent = []

    class Sender:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def sendto(self, data, address):
            sent.append(Pose.decode(data).t)
            return len(data)

    monkeypatch.setattr(telemetry, 'DatagramSender', Sender)
    path = tmp_path / 'poses.jsonl'
    pose = Pose(0,0,0,-10,0,0,0,30,0,0,0,.5,2)
    line = json.dumps(pose.dict()) + '\n'
    path.write_text(line + '{}\n')
    with pytest.raises(ValueError, match='line 2'):
        telemetry.replay(path, expected_sha256=telemetry.recording_digest(path))
    assert sent == []
    path.write_text(line * 2)
    pin = telemetry.recording_digest(path)
    receipt = telemetry.replay(path, expected_sha256=pin)
    assert sent == [0, 0] and receipt['max_pose_send_gap_s'] >= 0
    with pytest.raises(ValueError, match='changed during playback'):
        telemetry.replay(path, expected_sha256=pin, callback=lambda _: path.write_text(''))
