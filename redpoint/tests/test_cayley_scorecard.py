import json
from types import SimpleNamespace
import subprocess
import pytest
from redpoint import cayley_scorecard as c


def validation(ok=False):
    return json.dumps({'example': {'name': 'Example', 'source': 'Manual',
        'rows': [dict(name='Speed', got=10, want=20 if not ok else 10, tol=1, unit='kt', ok=ok)]}})


def test_upstream_zero_exit_does_not_hide_misses(monkeypatch, tmp_path):
    def run(command, **kwargs):
        if '--version' in command: text = 'v22.0.0'
        elif '--json' in command: text = validation()
        elif 'test/trim.mjs' in command: text = 'trim diagnostic'
        else: text = '  ok  Good\n MISS Bad\n\n1/2\n'
        return SimpleNamespace(returncode=0, stdout=text, stderr='')
    monkeypatch.setattr(c, 'verify_source', lambda source: {'test_double': True})
    monkeypatch.setattr(c.subprocess, 'run', run)
    report = c.run_suites(tmp_path)
    assert report['status'] == 'failed'
    assert report['suites']['validation']['missed'] == 1
    assert report['suites']['validation']['aircraft']['example']['rows'][0]['got'] == 10
    assert report['suites']['systems']['misses'] == ['MISS Bad']
    assert report['suites']['trim']['status'] == 'diagnostic'


@pytest.mark.parametrize('text', ['0/0', '2/2', 'ok Good\nMISS Bad\n2/2', 'ok Good\n1/1\n1/1'])
def test_malformed_totals(text):
    with pytest.raises(ValueError): c.parse_totals(text)


def test_validation_rejects_false_status_and_empty_data():
    data = json.loads(validation()); data['example']['rows'][0]['ok'] = True
    for text in ('{}', '[]', json.dumps(data)):
        with pytest.raises(ValueError): c.parse_validation(text)


def test_missing_node_is_inconclusive(tmp_path):
    assert c.run_suites(tmp_path, node=str(tmp_path/'missing-node'))['status'] == 'inconclusive'


def test_timeout_retains_partial_output(monkeypatch, tmp_path):
    def run(command, **kwargs):
        if '--version' in command: return SimpleNamespace(stdout='v22', returncode=0)
        raise subprocess.TimeoutExpired(command, 1, output=b'partial', stderr=b'error')
    monkeypatch.setattr(c, 'verify_source', lambda source: {'test_double': True})
    monkeypatch.setattr(c.subprocess, 'run', run)
    result = c.run_suites(tmp_path, timeout=1)
    assert result['status'] == 'inconclusive'
    assert all(x['stdout'] == 'partial' for x in result['suites'].values())


def test_source_mutation_is_inconclusive(monkeypatch, tmp_path):
    (tmp_path / 'test').mkdir()
    script = tmp_path / 'test' / 'validate.mjs'; script.write_text('before')
    def run(command, **kwargs):
        if '--version' in command: return SimpleNamespace(stdout='v22', returncode=0)
        script.write_text('after')
        text = validation(True) if '--json' in command else 'ok Good\n1/1\n'
        return SimpleNamespace(stdout=text, stderr='', returncode=0)
    monkeypatch.setattr(c, 'verify_source', lambda source: {'test_double': True})
    monkeypatch.setattr(c.subprocess, 'run', run)
    result = c.run_suites(tmp_path)
    assert result['status'] == 'inconclusive'
    assert result['error'] == 'Source changed during execution'


def test_nonzero_process_with_passing_rows_still_fails(monkeypatch, tmp_path):
    def run(command, **kwargs):
        if '--version' in command: return SimpleNamespace(stdout='v22', returncode=0)
        text = validation(True) if '--json' in command else 'ok Good\n1/1\n'
        return SimpleNamespace(stdout=text, stderr='runtime error', returncode=1)
    monkeypatch.setattr(c, 'verify_source', lambda source: {'test_double': True})
    monkeypatch.setattr(c.subprocess, 'run', run)
    assert c.run_suites(tmp_path)['status'] == 'failed'


def test_manifest_and_executable_hashes_are_required(monkeypatch, tmp_path):
    import hashlib
    script = tmp_path / 'probe.mjs'; script.write_bytes(b'original')
    manifest = dict(commit=c.SOURCE_REVISION, files=[dict(path='probe.mjs', size=8,
                    sha256=hashlib.sha256(b'original').hexdigest())])
    raw = json.dumps(manifest).encode()
    (tmp_path / 'SNAPSHOT.json').write_bytes(raw)
    monkeypatch.setattr(c, 'MANIFEST_SHA256', hashlib.sha256(raw).hexdigest())
    assert c.verify_source(tmp_path)['files_verified'] == 1
    script.write_bytes(b'modified')
    with pytest.raises(ValueError, match='checksum'): c.verify_source(tmp_path)
    script.write_bytes(b'original')
    (tmp_path / 'injected.js').write_text('extra')
    with pytest.raises(ValueError, match='unlisted'): c.verify_source(tmp_path)
    (tmp_path / 'SNAPSHOT.json').write_bytes(raw+b' ')
    with pytest.raises(ValueError, match='manifest differs'): c.verify_source(tmp_path)


def test_unverified_source_never_executes(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        raise AssertionError('No subprocess may run before source verification')
    monkeypatch.setattr(c.subprocess, 'run', forbidden)
    result = c.run_suites(tmp_path)
    assert result['status'] == 'inconclusive' and result['suites'] == {}
