import json
import pytest
from redpoint.cayley_headless import default_request
from redpoint.live_session import Inputs,run
from redpoint.live_qualification import refinement,timing


def test_real_timestep_refinement(tmp_path):
    request=default_request();request['duration_s']=1.
    result=refinement(request,tmp_path/'refinement')
    assert result['status']=='passed'
    assert result['comparisons'][0]['step_hz']==[120,240]
    assert (tmp_path/'refinement/declaration.json').is_file()


def test_too_short_a_trajectory_cannot_pass_on_its_initial_state(tmp_path):
    request=default_request();request['duration_s']=.05
    result=refinement(request,tmp_path/'short')
    assert result['status']=='inconclusive'


def test_time_scale_preserves_fixed_step_trajectory(tmp_path):
    request=default_request();request['duration_s']=.3
    docs=[]
    for speed in (.5,4):
        inputs=Inputs();inputs.speed(speed);inputs.set({'roll':.2})
        output=tmp_path/str(speed);run(request,output,inputs=inputs)
        docs.append(json.loads((output/'reference.json').read_text()))
    assert docs[0]['samples']==docs[1]['samples']
    assert docs[1]['accepted_commands'][1]['time_scale']==4
    report=timing(docs[1]);assert report['input_to_acceptance']['count']==1
    assert timing(docs[1],input_budget_s=0)['status']=='failed'
    with pytest.raises(ValueError):inputs.speed(True)
