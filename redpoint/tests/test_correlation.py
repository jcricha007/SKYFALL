from copy import deepcopy
import csv
import json

import pytest

from redpoint.correlation import default_profile,compare_run
from redpoint.scenario import default_scenario
from redpoint.session import run_session


@pytest.fixture
def recording(tmp_path):
    return run_session(default_scenario(),tmp_path/'flight',smoke=True)


def reference(run,path,offset=0.,bias=0.):
    rows=list(csv.DictReader((run/'truth.csv').open()))
    with path.open('w',newline='') as out:
        writer=csv.writer(out);writer.writerow(['time','speed'])
        for row in rows:writer.writerow([float(row['t'])+offset,float(row['airspeed'])+bias])
    p=default_profile();p['measurement_time_column']='time'
    p['channels']['airspeed']['measurement_column']='speed'
    p['measurement_time_offset_s']=offset
    return p


def test_exact_alignment_bias_failure_retained_inputs_and_no_overwrite(recording,tmp_path):
    path=tmp_path/'measured.csv';p=reference(recording,path,offset=100,bias=.2)
    p['reference_kind']='measured';p['reference_source']='Synthetic test marked measured to verify no automatic promotion'
    original=(recording/'truth.csv').read_bytes()
    r=compare_run(recording,path,p,tmp_path/'pass')
    assert r['status']=='passed' and r['aircraft_accuracy']=='unvalidated'
    assert r['unmatched_samples']==0
    assert r['channels']['airspeed']['rms_error']==pytest.approx(.2)
    assert (tmp_path/'pass/reference.csv').read_bytes()==path.read_bytes()
    assert (tmp_path/'pass/correlation.png').exists()
    p['channels']['airspeed']['max_abs_limit']=.1
    assert compare_run(recording,path,p,tmp_path/'fail')['status']=='failed'
    assert (recording/'truth.csv').read_bytes()==original
    with pytest.raises(FileExistsError):compare_run(recording,path,p,tmp_path/'fail')


def test_unmatched_clock_and_nonfinite_references_are_not_success(recording,tmp_path):
    path=tmp_path/'measured.csv';p=reference(recording,path,offset=100)
    p['measurement_time_offset_s']=0
    r=compare_run(recording,path,p,tmp_path/'unmatched')
    assert r['status']=='inconclusive' and r['matched_samples']==0 and r['unmatched_samples']>0
    path.write_text('time,speed\n0,1\n1,nan\n')
    with pytest.raises(ValueError,match='nonfinite'):compare_run(recording,path,p,tmp_path/'nan')


def test_reference_conversion_and_time_gap_guard(recording,tmp_path):
    path=tmp_path/'measured.csv';p=reference(recording,path)
    p['channels']['airspeed']['scale_to_si']=2
    assert compare_run(recording,path,p,tmp_path/'wrong-units')['status']=='failed'
    rows=list(csv.DictReader(path.open()))
    with path.open('w',newline='') as out:
        writer=csv.writer(out);writer.writerow(['time','speed'])
        for row in rows:writer.writerow([float(row['time'])+.001,float(row['speed'])])
    p['max_interpolation_gap_s']=.001
    r=compare_run(recording,path,p,tmp_path/'gaps')
    assert r['status']=='inconclusive' and r['matched_samples']==0
