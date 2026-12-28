from test_performance_comparison import sources
from redpoint.engineering.performance_comparison import capture_run, verify_capture, _rows
from redpoint.performance_scorecard import score_performance_run


def test_existing_verified_performance_capture_is_scorecard_source(sources):
    _, _, job, _ = sources
    capture = capture_run(job.directory)
    details = verify_capture(capture)
    case = next(iter(_rows(details['report']).values()))
    name, quantity = next((name, q) for name, q in case['quantities'].items()
                          if type(q['value']) in (int, float))
    target = dict(metric=name, unit=quantity['unit'], expected=quantity['value'],
                  tolerance=0, source='Synthetic exact-capture regression', condition='Selected captured case')
    result = score_performance_run(job.directory, [target], case_id=case['id'])
    assert result['status'] == 'passed', case['status']
    assert result['capture'] == capture
    assert result['provenance']['case']['conditions'] == case['conditions']
    assert result['provenance']['source']['source_file_pins'] == capture['pins']
    assert score_performance_run(job.directory, [target], case_id='missing')['status'] == 'inconclusive'
