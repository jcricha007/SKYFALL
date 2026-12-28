import json
import pytest
from redpoint.performance_scorecard import score_quantities, score_native_run, validate_targets, main
from redpoint.assessment import save_assessment
from test_assessment import recorded, snapshot


def target(**changes):
    return dict(metric='max_airspeed_mps', unit='m/s', expected=20., tolerance=1.,
                source='Synthetic fixture, not flight measurements', condition='Recorded mission peak', **changes)


def test_native_reuses_evidence_without_mutation(recorded, tmp_path):
    run, profile = recorded
    before = snapshot(run)
    result = score_native_run(run, [target()], profile=profile)
    assert result['status'] == 'passed'
    assert result['rows'][0]['measured'] == 20
    assert result['aircraft_accuracy'] == 'unvalidated'
    assert result['provenance']['input_sha256'] == result['assessment']['input_sha256']
    assert snapshot(run) == before
    output = tmp_path / 'score.json'
    save_assessment(result, output)
    assert json.loads(output.read_text()) == result
    with pytest.raises(FileExistsError): save_assessment(result, output)
    with pytest.raises(ValueError): save_assessment(result, run / 'score.json')


def test_missing_metric_and_mismatched_unit_are_inconclusive(recorded):
    run, profile = recorded
    t = target(); t['metric'] = 'cruise_airspeed_mps'
    assert score_native_run(run, [t], profile=profile)['status'] == 'inconclusive'
    t = target(); t['unit'] = 'kt'
    assert score_native_run(run, [t], profile=profile)['rows'][0]['reason'] == 'unit_mismatch'


def test_missing_evidence_and_miss(recorded):
    run, profile = recorded
    t = target(); t['expected'] = 25
    result = score_native_run(run, [t], profile=profile)
    assert result['status'] == 'failed' and result['rows'][0]['error'] == -5
    (run / 'poses.jsonl').unlink()
    result = score_native_run(run, [target()], profile=profile)
    assert result['status'] == 'inconclusive'


@pytest.mark.parametrize('key,value', [('expected', float('nan')), ('expected', True), ('expected', 10**1000),
    ('tolerance', -1), ('condition', ''), ('source', None)])
def test_invalid_targets(key, value):
    t = target(); t[key] = value
    with pytest.raises(ValueError): validate_targets([t])


def test_duplicates_and_nonfinite_metrics():
    with pytest.raises(ValueError): validate_targets([target(), target()])
    for value in (None, float('inf'), True, [20]):
        rows = score_quantities({'max_airspeed_mps': {'value': value, 'unit': 'm/s'}}, [target()])
        assert rows[0]['status'] == 'inconclusive'
    t = target(); t.update(expected=-1e308, tolerance=1)
    assert score_quantities({'max_airspeed_mps': {'value': 1e308, 'unit': 'm/s'}}, [t])[0]['reason'] == 'numeric_overflow'


def test_module_cli_inconclusive_exit_and_report(tmp_path):
    targets = tmp_path / 'targets.json'; targets.write_text(json.dumps([target()]))
    output = tmp_path / 'score.json'
    assert main([str(tmp_path / 'absent'), str(targets), str(output)]) == 2
    assert json.loads(output.read_text())['status'] == 'inconclusive'
