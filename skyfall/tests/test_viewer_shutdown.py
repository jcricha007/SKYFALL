"""A native viewer exit needs evidence from both the supervisor and EndPlay."""
import json
import subprocess

import pytest

from skyfall.native_acceptance import viewer_lifecycle
from skyfall.session import request_viewer_stop, stop_viewer
from skyfall.viewer_metrics import instrument, supports_shutdown, verify_shutdown


def frames(folder, count=3):
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / 'viewer-frames.csv'
    log.write_bytes(b'frame,frame_s,pose_age_s,buffer_lag_s,rendered_t,camera,width,height\n'
                    + b''.join(f'{i},0.01,0.02,0.05,{i},0,960,540\n'.encode() for i in range(count)))
    return log


def command(folder, version=1):
    (folder / 'redpoint-viewer.json').write_text(json.dumps({'shutdown_version': version}))
    return instrument(['UnrealEditor', str(folder / 'test.uproject')], folder)


class Viewer:
    pid = 513

    def __init__(self, folder, mode='normal'):
        self.folder = folder
        self.mode = mode
        self.code = None
        self.terminated = False

    def poll(self):
        return self.code

    def wait(self, timeout):
        if self.code is None:
            assert (self.folder / 'viewer-frames.csv.stop').read_bytes().strip() == b'stop'
            if self.mode == 'timeout':
                raise subprocess.TimeoutExpired('viewer', timeout)
            if self.mode == 'normal':
                frames(self.folder, 125)
                (self.folder / 'viewer-frames.csv.closed').write_text(json.dumps(dict(pid=self.pid, frames=125)))
            self.code = 0
        return self.code

    def terminate(self):
        self.terminated = True
        self.code = 1


def test_stop_flushes_partial_block_and_journals_only_request(tmp_path):
    frames(tmp_path, 120)
    proc = Viewer(tmp_path)
    journal = []
    result = stop_viewer(proc, command(tmp_path), tmp_path, journal.append)
    assert result == dict(supported=True, status='graceful', frames=125, exit_code=0,
                          stop_requests=['stop-file'])
    assert journal == ['stop-file'] and not proc.terminated


def test_stop_before_bridge_drain_handles_exit_before_reap(tmp_path):
    frames(tmp_path, 120)
    proc = Viewer(tmp_path)
    cmd = command(tmp_path)
    pending = request_viewer_stop(proc, cmd, tmp_path)
    assert pending == (True, True) and proc.poll() is None
    proc.wait(timeout=1)
    journal = ['stop-file']
    result = stop_viewer(proc, cmd, tmp_path, journal.append, pending=pending)
    assert result['status'] == 'graceful' and result['frames'] == 125
    assert result['stop_requests'] == journal == ['stop-file']


@pytest.mark.parametrize('mode', ['slow', 'hung', 'wrong-pid', 'mutated'])
def test_extra_wait_requires_verified_receipt_and_final_recheck(tmp_path, mode):
    waits = []
    log = frames(tmp_path, 120)

    class SlowExit(Viewer):
        def wait(self, timeout):
            if self.terminated:
                return self.code
            waits.append(timeout)
            if len(waits) == 1:
                ack = dict(pid=self.pid + int(mode == 'wrong-pid'), frames=120)
                log.with_suffix('.csv.closed').write_text(json.dumps(ack))
                raise subprocess.TimeoutExpired('viewer', timeout)
            if mode == 'hung':
                raise subprocess.TimeoutExpired('viewer', timeout)
            if mode == 'mutated':
                frames(tmp_path, 121)
            self.code = 0
            return self.code

    result = stop_viewer(SlowExit(tmp_path), command(tmp_path), tmp_path)
    assert waits == ([12] if mode == 'wrong-pid' else [12, 18])
    assert result['status'] == {'slow': 'graceful', 'mutated': 'unconfirmed'}.get(mode, 'forced')


@pytest.mark.parametrize('mode', ['timeout', 'missing', 'legacy', 'stale', 'existing', 'ambiguous', 'other', 'early'])
def test_no_incomplete_stop_can_pass(tmp_path, mode):
    frames(tmp_path, 120)
    proc = Viewer(tmp_path, mode)
    cmd = command(tmp_path, 0 if mode == 'legacy' else 1)
    request = tmp_path / 'viewer-frames.csv.stop'
    receipt = tmp_path / 'viewer-frames.csv.closed'
    if mode == 'stale':
        receipt.write_text('{"pid":513,"frames":120}')
    if mode == 'existing':
        request.write_text('occupied')
    if mode == 'ambiguous':
        cmd.append('-redpointmetrics=duplicate')
    if mode == 'other':
        cmd = instrument(cmd, tmp_path / 'other')
    if mode == 'early':
        proc.code = 0
    result = stop_viewer(proc, cmd, tmp_path)
    assert result['status'] == {'missing': 'unconfirmed', 'early': 'early-exit'}.get(mode, 'forced')
    if mode == 'timeout':
        assert result['stop_requests'] == ['stop-file', 'terminate']
    elif mode == 'existing':
        assert request.read_text() == 'occupied'
    elif mode != 'missing':
        assert not request.exists()
    assert proc.terminated == (mode not in ('missing', 'early'))


@pytest.mark.parametrize('version', [True, 1.0, None, 0, '1'])
def test_only_known_version_enables_shutdown(tmp_path, version):
    assert not supports_shutdown(command(tmp_path, version))


@pytest.mark.parametrize('damage', ['wrong-pid', 'count', 'truncated', 'duplicate', 'header', 'oversized'])
def test_shutdown_requires_complete_matching_file(tmp_path, damage):
    log = frames(tmp_path)
    data = dict(pid=12 if damage == 'wrong-pid' else 11, frames=2 if damage == 'count' else 3)
    log.with_suffix('.csv.closed').write_text(json.dumps(data) + (' ' * 512 if damage == 'oversized' else ''))
    raw = log.read_bytes()
    if damage == 'truncated':
        log.write_bytes(raw[:-1])
    if damage == 'duplicate':
        log.write_bytes(raw.replace(b'\n2,', b'\n1,'))
    if damage == 'header':
        log.write_bytes(raw.replace(b'width', b'bad'))
    with pytest.raises(ValueError):
        verify_shutdown(log, 11)


def test_acceptance_rechecks_all_four_receipts(tmp_path):
    campaign = dict(trials=[])
    for pid, name in enumerate(['000-stop', '001-flight', '002-flight', 'replay'], start=41):
        folder = tmp_path / name if name == 'replay' else tmp_path / 'campaign' / name
        frames(folder).with_suffix('.csv.closed').write_text(json.dumps(dict(pid=pid, frames=3)))
        process = dict(pid=pid, exit_code=0, stop_requests=['stop-file'])
        outcome = dict(supported=True, status='graceful', frames=3, exit_code=0, stop_requests=['stop-file'])
        if name == 'replay':
            replay = dict(process=process, viewer_shutdown=outcome)
        else:
            campaign['trials'].append(dict(kind=name.split('-')[1], run=name,
                                           processes=dict(viewer=process), viewer_shutdown=outcome))
    assert viewer_lifecycle(tmp_path, campaign, replay)['status'] == 'passed'
    replay['process']['exit_code'] = 1
    assert viewer_lifecycle(tmp_path, campaign, replay)['status'] == 'failed'
    replay['process']['exit_code'] = 0
    frames(tmp_path / 'campaign/000-stop', 2)
    result = viewer_lifecycle(tmp_path, campaign, replay)
    assert result['status'] == result['sessions']['000-stop']['status'] == 'failed'


@pytest.mark.parametrize('busy', [False, True])
def test_full_gate_requires_restart_after_replay(monkeypatch, tmp_path, busy):
    from skyfall import native_acceptance as native

    def session(folder, pid):
        frames(folder, 125).with_suffix('.csv.closed').write_text(json.dumps(dict(pid=pid, frames=125)))
        process = dict(pid=pid, exit_code=0, stop_requests=['stop-file'])
        outcome = dict(supported=True, status='graceful', frames=125, exit_code=0, stop_requests=['stop-file'])
        return process, outcome

    def campaign(scenario, output, **kwargs):
        trials = []
        for pid, kind in enumerate(['stop', 'flight', 'flight'], start=50):
            name = f'trials/{pid}-{kind}'
            process, outcome = session(output / name, pid)
            trials.append(dict(kind=kind, run=name, processes=dict(viewer=process), viewer_shutdown=outcome))
        return dict(trials=trials, accepted=True, integration_status='passed', flight_profile_status='passed')

    def replay(recording, scenario, folder, **kwargs):
        assert recording.parent.name == '51-flight'
        process, outcome = session(folder, 53)
        (folder / 'replay.json').write_text(json.dumps(
            dict(state='completed', process=process, viewer_shutdown=outcome)))

    def restart(*, viewer, viewer_status):
        assert viewer and viewer_status
        if busy:
            raise OSError('UDP 9006 is still occupied')

    monkeypatch.setattr(native, 'ports_available', restart)
    monkeypatch.setattr(native, 'runtime_identity', lambda _: dict(files={}, issues=[]))
    monkeypatch.setattr(native, 'capture_build', lambda _: dict(
        exact_clean_source=True, git_head='test', source_sha256={}))
    monkeypatch.setattr(native, 'run_campaign', campaign)
    monkeypatch.setattr(native, 'replay_in_viewer', replay)
    scenario = dict(require_viewer=True, viewer_command=command(tmp_path), viewer_status=True)
    result = native.run(scenario, tmp_path, tmp_path / 'acceptance')
    assert result['viewer_lifecycle']['status'] == result['viewer_timing']['status'] == 'passed'
    assert result['replay_ports_released'] == (not busy)
    assert result['status'] == ('incomplete' if busy else 'passed')
    if busy:
        assert '9006' in result['replay_port_error']
