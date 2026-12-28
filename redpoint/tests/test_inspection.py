"""Read-only evidence inspection is not physical validation."""
import json
import hashlib
from pathlib import Path
import threading
import pytest
from redpoint.cli import main
from redpoint.inspection import inspect_run
from redpoint.model import prepare, write_json
from redpoint.protocol import Pose
from redpoint.scenario import default_scenario
from redpoint.session import report
from redpoint.telemetry import read_poses


def snapshot(run):
    return {str(p.relative_to(run)): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in run.rglob('*') if p.is_file()}

@pytest.fixture
def run(tmp_path):
    run = prepare(default_scenario(), tmp_path / 'run')
    poses = [Pose(t, t, t, -t, 0, 0, 0, 20, 0, 0, 0, .5, 2).dict() for t in (10, 11, 13)]
    (run / 'poses.jsonl').write_text(''.join(json.dumps(p)+'\n' for p in poses))
    modify_meta(run, state='engine-smoke-completed', mode='engine-smoke', report=report(run))
    return run

def modify_meta(run, **values):
    path = run / 'run.json'
    write_json(path, {**json.loads(path.read_text()), **values})

def codes(result):
    return {x['code'] for x in result['issues']}

def test_consistent_saved_evidence_is_read_only(run):
    before = snapshot(run)
    result = inspect_run(run)
    assert result['consistent'] and result['model_hash_matches']
    assert result['model_status'] == 'estimated-unvalidated'
    assert result['recording']['elapsed_s'] == 3
    assert result['recording']['first_time_s'] == 10
    assert result['recording']['last_time_s'] == 13
    assert result['recording']['max_sample_gap_s'] == 2
    assert snapshot(run) == before

def test_horizontal_edit_breaks_pin_for_inspection_assessment_and_replay(run):
    import sys
    from redpoint.assessment import assess_run
    from redpoint.telemetry import replay
    from redpoint.world_replay import replay_context
    path = run / 'poses.jsonl'
    assert inspect_run(run)['poses_hash_matches'] is None  # legacy recording
    modify_meta(run, poses_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    assert inspect_run(run)['poses_hash_matches'] is True
    rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    rows[1]['north'] += 110
    path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    assert codes(inspect_run(run)) == {'poses-hash'}
    assert assess_run(run)['status'] == 'inconclusive'
    with pytest.raises(ValueError, match='poses_sha256'):
        replay(path, viewer_port=None)
    with pytest.raises(ValueError, match='poses_sha256'):
        replay_context(path, {'viewer_command': [sys.executable, str(Path(__file__).resolve())]})


def test_prepared_run_has_no_trajectory(tmp_path):
    run = prepare(default_scenario(), tmp_path / 'prepared')
    before = snapshot(run)
    result = inspect_run(run)
    assert result['consistent'] and result['recording'] is None
    assert result['state'] == 'prepared' and snapshot(run) == before

@pytest.mark.parametrize('owned_aircraft', [False, True], ids=['legacy', 'owned-aircraft'])
@pytest.mark.parametrize('newline', ['\n', '\r\n'], ids=['LF', 'CRLF'])
def test_xml_manifest_hashes_saved_bytes_and_detects_line_ending_changes(tmp_path, monkeypatch, owned_aircraft, newline):
    # Exercise real text-stream translation on every platform, including CI/Linux.
    # The digest must describe the persisted XML, not the generator's LF string.
    original_write = Path.write_text
    def translated_write(path, data, encoding=None, errors=None, newline=None):
        return original_write(path, data, encoding=encoding, errors=errors,
                              newline=xml_newline if path.suffix == '.xml' else newline)
    xml_newline = newline
    monkeypatch.setattr(Path, 'write_text', translated_write)
    scenario = default_scenario()
    if owned_aircraft:
        from redpoint.aircraft_definition import attach, capture
        scenario = attach(scenario, capture(scenario))
    run = prepare(scenario, tmp_path / 'prepared')
    xml, = (run / 'jsbsim_root/aircraft').glob('*/*.xml')
    raw = xml.read_bytes()
    assert (b'\r\n' in raw) == (newline == '\r\n')
    meta = json.loads((run / 'run.json').read_text())
    assert meta['model_xml_sha256'] == hashlib.sha256(raw).hexdigest()
    before = snapshot(run)
    assert inspect_run(run)['consistent']
    assert snapshot(run) == before
    # Do not normalize during verification: even a later newline-only rewrite
    # changes the saved evidence and must remain visible to inspection.
    altered = raw.replace(b'\r\n', b'\n') if newline == '\r\n' else raw.replace(b'\n', b'\r\n')
    xml.write_bytes(altered)
    result = inspect_run(run)
    assert not result['consistent'] and 'xml-hash' in codes(result)

@pytest.mark.parametrize('owned_environment', [False, True], ids=['legacy', 'owned-weather'])
def test_native_smoke_with_crlf_xml_passes_inspection_and_wind_check(tmp_path, monkeypatch, owned_environment):
    from redpoint.session import run_session
    from redpoint.wind_check import check_wind
    original_write = Path.write_text
    def windows_xml(path, data, encoding=None, errors=None, newline=None):
        return original_write(path, data, encoding=encoding, errors=errors,
                              newline='\r\n' if path.suffix == '.xml' else newline)
    monkeypatch.setattr(Path, 'write_text', windows_xml)
    scenario = default_scenario()
    if owned_environment:
        from redpoint.aircraft_definition import attach, capture
        from redpoint.flight_environment import default_environment
        scenario = attach(scenario, capture(scenario))
        scenario['flight_environment'] = default_environment()
    run = run_session(scenario, tmp_path / 'smoke', smoke=True)
    xml, = (run / 'jsbsim_root/aircraft').glob('*/*.xml')
    assert b'\r\n' in xml.read_bytes()
    result = inspect_run(run)
    assert result['consistent'], result['issues']
    assert result['poses_hash_matches'] is True
    assert result['state'] == 'engine-smoke-completed'
    assert check_wind(run)['status'] == 'matched'

def test_tampered_model_and_stale_both_reports(run):
    (run / 'sim/model_resolved.json').write_text('{}')
    (run / 'poses.jsonl').write_text((run / 'poses.jsonl').read_text().splitlines()[0]+'\n')
    before = snapshot(run)
    result = inspect_run(run)
    assert not result['consistent']
    assert {'model-hash', 'report-mismatch'} <= codes(result)
    assert any(x['message'].startswith('run.json report') for x in result['issues'])
    assert any(x['message'].startswith('report.json') for x in result['issues'])
    assert snapshot(run) == before

@pytest.mark.parametrize('embedded', [False, True])
def test_prepared_run_with_orphan_report_is_inconclusive(tmp_path, embedded):
    run = prepare(default_scenario(), tmp_path / 'prepared')
    if embedded:
        modify_meta(run, report={})
    else:
        write_json(run / 'report.json', {})
    before = snapshot(run)
    result = inspect_run(run)
    assert not result['consistent'] and 'report' in codes(result)
    assert snapshot(run) == before

@pytest.mark.parametrize('state', ['running', 'starting', 'surprise', [], None])
def test_active_or_unknown_lifecycle(run, state):
    modify_meta(run, state=state)
    assert 'lifecycle' in codes(inspect_run(run))

def test_failed_run_is_not_hidden(run):
    modify_meta(run, state='failed', error='SITL exited', mission={'status': 'disarmed'})
    result = inspect_run(run)
    assert result['consistent']  # Consistency is not mission success.
    assert result['state'] == 'failed' and result['session_error'] == 'SITL exited'
    assert result['mission']['status'] == 'disarmed'

@pytest.mark.parametrize('name', ['run.json', 'sim/model_resolved.json', 'report.json', 'poses.jsonl'])
def test_missing_file_fails_closed(run, name):
    (run / name).unlink()
    before = snapshot(run)
    assert not inspect_run(run)['consistent']
    assert snapshot(run) == before

@pytest.mark.parametrize('value', ['[]', 'null', '{', '{"schema_version": NaN}'])
def test_malformed_manifest(run, value):
    (run / 'run.json').write_text(value)
    assert 'manifest' in codes(inspect_run(run))

def test_status_and_schema(run):
    modify_meta(run, schema_version=True, model_status='validated')
    result = inspect_run(run)
    assert {'manifest-schema', 'model-status'} <= codes(result)
    assert result['model_status'] == 'estimated-unvalidated'

@pytest.mark.parametrize('replacement', ['{}', '[]', 'null', '{', '{"t": NaN}'])
def test_corrupt_recording_localized(run, replacement):
    with (run / 'poses.jsonl').open('a') as stream: stream.write(replacement+'\n')
    before = snapshot(run)
    result = inspect_run(run)
    assert 'recording' in codes(result) and 'line 4' in result['issues'][-1]['message']
    assert snapshot(run) == before

@pytest.mark.parametrize('field,value', [('t', -1), ('t', 1e100), ('t', True), ('north', '1'), ('phase', 1.5), ('phase', 9)])
def test_invalid_pose_values(run, field, value):
    p = json.loads((run / 'poses.jsonl').read_text().splitlines()[0]); p[field] = value
    (run / 'poses.jsonl').write_text(json.dumps(p)+'\n')
    with pytest.raises(ValueError, match='line 1'): list(read_poses(run / 'poses.jsonl'))

def test_backwards_empty_cancel(run):
    path = run / 'poses.jsonl'; original = path.read_text()
    path.write_text('\n'.join(reversed(original.splitlines()))+'\n')
    assert 'monotonic' in inspect_run(run)['issues'][-1]['message']
    path.write_text('')
    assert 'recording-empty' in codes(inspect_run(run))
    path.write_text(original)
    stop = threading.Event(); stop.set()
    assert 'cancelled' in codes(inspect_run(run, stop_event=stop))

def test_cli_exit_and_read_only(run, capsys):
    before = snapshot(run)
    assert main(['inspect', str(run)]) == 0
    assert json.loads(capsys.readouterr().out)['consistent'] and snapshot(run) == before
    (run / 'report.json').write_text('{}')
    assert main(['inspect', str(run)]) == 1
    assert not json.loads(capsys.readouterr().out)['consistent']

@pytest.mark.parametrize('embedded', [False, True])
def test_boolean_report_phase_is_not_integer_phase(run, embedded):
    path = run / 'poses.jsonl'
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    for row in rows: row['phase'] = 1
    path.write_text(''.join(json.dumps(row)+'\n' for row in rows))
    good = report(run)
    modify_meta(run, report=good)
    bad = {**good, 'phases': [True]}
    if embedded: modify_meta(run, report=bad)
    else: write_json(run / 'report.json', bad)
    assert 'report-mismatch' in codes(inspect_run(run))

@pytest.mark.parametrize('name', ['run.json', 'report.json'])
def test_overflow_json_numbers_are_diagnostics(run, name):
    path = run / name
    text = path.read_text().rstrip().removesuffix('}') + ', "untrusted": {"items": [1e999]}}'
    path.write_text(text)
    result = inspect_run(run)
    assert not result['consistent']
    json.dumps(result, allow_nan=False)
