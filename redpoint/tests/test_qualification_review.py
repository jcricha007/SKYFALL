from copy import deepcopy
import pytest
from redpoint.correlation import default_profile,engineering_review,validate_profile
import json


def test_passing_synthetic_trace_cannot_satisfy_engineering_review():
    report=dict(status='passed',coverage={'status':'passed'})
    result=engineering_review(default_profile(),{'aircraft_sha256':'a'*64},report)
    assert result['status']=='blocked' and len(result['blockers'])==4
    assert result['aircraft_accuracy']=='unvalidated'


def test_measured_review_requires_identity_uncertainty_and_declared_coverage():
    profile=default_profile();profile.update(reference_kind='measured',aircraft_sha256='a'*64,
        coverage=dict(minimum_duration_s=60,reference_ranges_si={'airspeed':[20,35]}))
    profile['channels']['airspeed']['uncertainty']=dict(standard_uncertainty_si=.05,coverage_factor=2,
        source='Synthetic fixture of a calibration record; no real aircraft qualification')
    validate_profile(profile)
    report=dict(status='passed',coverage={'status':'passed'})
    result=engineering_review(profile,{'aircraft_sha256':'a'*64},report)
    assert result['status']=='ready-for-engineering-review' and result['aircraft_accuracy']=='unvalidated'
    for change in ('identity','uncertainty','range','result'):
        p=deepcopy(profile);r=deepcopy(report);manifest={'aircraft_sha256':'a'*64}
        if change=='identity':manifest['aircraft_sha256']='b'*64
        if change=='uncertainty':p['channels']['airspeed'].pop('uncertainty')
        if change=='range':p['coverage']['reference_ranges_si']={}
        if change=='result':r['status']='inconclusive'
        assert engineering_review(p,manifest,r)['status']=='blocked'
    profile['aircraft_sha256']='not-a-hash'
    with pytest.raises(ValueError,match='SHA-256'):validate_profile(profile)


def test_wrong_aircraft_refused_before_trace_processing_or_output(tmp_path,monkeypatch):
    from redpoint import correlation
    run=tmp_path/'run';run.mkdir()
    (run/'run.json').write_text(json.dumps({'aircraft_sha256':'b'*64}))
    monkeypatch.setattr(correlation,'inspect_run',lambda path:dict(consistent=True,state='completed'))
    monkeypatch.setattr(correlation,'_trace',lambda *args:pytest.fail('Wrong-aircraft trace was processed'))
    profile=default_profile();profile['aircraft_sha256']='a'*64
    with pytest.raises(ValueError,match='aircraft identity'):
        correlation.compare_run(run,tmp_path/'reference.csv',profile,tmp_path/'output')
    assert not (tmp_path/'output').exists()
