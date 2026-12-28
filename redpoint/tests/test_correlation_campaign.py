import json
import pytest
from redpoint import correlation_campaign as c
from redpoint.correlation import default_profile
from redpoint.model import prepare,write_json
from redpoint.protocol import Pose
from redpoint.scenario import default_scenario
from redpoint.session import report


@pytest.fixture
def campaign(tmp_path):
    # Analytical trace only; this deliberately does not run or qualify a flight.
    run=prepare(default_scenario(),tmp_path/'run')
    poses=[Pose(t,20*t,0,-30,0,0,0,20,0,0,0,.5,2) for t in (0.,1.,2.)]
    (run/'poses.jsonl').write_text(''.join(json.dumps(p.dict())+'\n' for p in poses))
    meta=json.loads((run/'run.json').read_text());meta.update(state='mission-ended',mode='sitl-mission',mission={'status':'disarmed'},report=report(run))
    write_json(run/'run.json',meta)
    trace='t,airspeed\n0,20\n1,20\n2,20\n'
    (run/'truth.csv').write_text(trace);(tmp_path/'reference.csv').write_text(trace)
    profile=default_profile();profile['min_samples']=2
    (tmp_path/'profile.json').write_text(json.dumps(profile))
    cases=[dict(id=name,run='run',reference='reference.csv',profile='profile.json') for name in ('first','second')]
    plan=tmp_path/'plan.json';plan.write_text(json.dumps(dict(schema_version=1,cases=cases)))
    return plan


def test_predeclared_uncertainty_can_fail_an_exact_trace(campaign,tmp_path):
    profile=json.loads((tmp_path/'profile.json').read_text())
    profile['channels']['airspeed']['uncertainty']=dict(standard_uncertainty_si=.4,coverage_factor=2,source='Synthetic instrument budget')
    (tmp_path/'profile.json').write_text(json.dumps(profile))
    result=c.run_campaign(campaign,tmp_path/'uncertainty')
    assert result['status']=='failed'
    channel=result['cases'][0]['channels']['airspeed']
    assert channel['rms_error']==0 and channel['expanded_uncertainty_si']==.8
    assert channel['observed_reference_range_si']==[20,20]


def test_real_comparisons_pin_all_inputs_and_preserve_inconclusive(campaign,tmp_path):
    result=c.run_campaign(campaign,tmp_path/'passed')
    assert result['status']=='passed' and result['completed_cases']==2
    declared=json.loads((tmp_path/'passed/declared-inputs.json').read_text())
    assert result['cases'][0]['input_sha256']==declared[0]['input_sha256']
    assert (tmp_path/'passed/declared-profiles/first.json').read_bytes()==(tmp_path/'profile.json').read_bytes()
    profile=json.loads((tmp_path/'profile.json').read_text());profile['measurement_time_offset_s']=100
    (tmp_path/'profile.json').write_text(json.dumps(profile))
    result=c.run_campaign(campaign,tmp_path/'inconclusive')
    assert result['status']=='inconclusive'
    assert all(case['unmatched_samples']==3 for case in result['cases'])


@pytest.mark.parametrize('changed',['profile.json','reference.csv','run/truth.csv'])
def test_source_change_retains_incomplete_campaign(campaign,tmp_path,monkeypatch,changed):
    real=c.compare_run
    def compare(*args):
        result=real(*args)
        path=tmp_path/changed;path.write_bytes(path.read_bytes()+b' ')
        return result
    monkeypatch.setattr(c,'compare_run',compare)
    with pytest.raises(ValueError,match='changed'):c.run_campaign(campaign,tmp_path/'out')
    result=json.loads((tmp_path/'out/campaign.json').read_text())
    assert result['status']=='inconclusive' and result['completed_cases']==1


@pytest.mark.parametrize('name',['first','CON','NUL','Declared-Profiles'])
def test_duplicate_or_reserved_ids_rejected_before_output(campaign,tmp_path,name):
    plan=json.loads(campaign.read_text());plan['cases'][1]['id']=name;campaign.write_text(json.dumps(plan))
    with pytest.raises(ValueError,match='case IDs'):c.run_campaign(campaign,tmp_path/'out')
    assert not (tmp_path/'out').exists()


def test_bad_profile_rejected_before_any_comparison(campaign,tmp_path):
    (tmp_path/'profile.json').write_text('{"schema_version":1,"schema_version":1}')
    with pytest.raises(ValueError,match='Duplicate'):c.run_campaign(campaign,tmp_path/'out')
    assert not (tmp_path/'out').exists()


def test_predeclared_range_and_duration_coverage_gate_campaign(campaign,tmp_path):
    profile=json.loads((tmp_path/'profile.json').read_text())
    profile['coverage']=dict(minimum_duration_s=2,reference_ranges_si={'airspeed':[19.9,20.1]})
    (tmp_path/'profile.json').write_text(json.dumps(profile))
    result=c.run_campaign(campaign,tmp_path/'narrow')
    assert result['status']=='inconclusive' # Exact residuals cannot replace coverage.
    assert result['cases'][0]['coverage']['reference_ranges_si']['airspeed']['covered'] is False
    (tmp_path/'reference.csv').write_text('t,airspeed\n0,19.9\n1,20\n2,20.1\n')
    result=c.run_campaign(campaign,tmp_path/'covered')
    assert result['status']=='passed' and result['cases'][0]['coverage']['matched_duration_s']==2
    profile['coverage']['minimum_duration_s']=3
    (tmp_path/'profile.json').write_text(json.dumps(profile))
    assert c.run_campaign(campaign,tmp_path/'short')['status']=='inconclusive'


@pytest.mark.parametrize('coverage',[
    {'minimum_duration_s':0,'reference_ranges_si':{}},
    {'minimum_duration_s':1,'reference_ranges_si':{'unknown':[0,1]}},
    {'minimum_duration_s':1,'reference_ranges_si':{'airspeed':[20,20]}},
    {'minimum_duration_s':1,'reference_ranges_si':{'airspeed':[False,20]}},
])
def test_invalid_coverage_refused_before_output(campaign,tmp_path,coverage):
    profile=json.loads((tmp_path/'profile.json').read_text());profile['coverage']=coverage
    (tmp_path/'profile.json').write_text(json.dumps(profile))
    with pytest.raises(ValueError):c.run_campaign(campaign,tmp_path/'bad')
    assert not (tmp_path/'bad').exists()
