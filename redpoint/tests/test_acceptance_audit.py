import pytest
import csv
import json
from redpoint.acceptance import align_events
from redpoint.protocol import Pose
from test_assessment import recorded


def pose(t): return Pose(t,10*t,0,-20,0,0,0,20,0,0,0,0,2)


def test_explicit_clock_never_extrapolates_or_drops_unmatched():
    result=align_events([pose(1),pose(2),pose(3)],
        [{'time_s':100.9},{'time_s':102.04},{'time_s':104}],clock_offset_s=100,max_gap_s=.1)
    assert [r['matched'] for r in result]==[False,True,False]
    assert result[1]['pose']['north']==20
    assert result[1]['residual_s']==pytest.approx(-.04)


@pytest.mark.parametrize('invalid', [float('nan'), float('inf'), float('-inf')])
def test_nonfinite_pose_clocks_rejected(invalid):
    with pytest.raises(ValueError, match='finite'):
        align_events([pose(1), pose(invalid)], [], clock_offset_s=0, max_gap_s=.1)


def test_reset_clocks_rejected():
    with pytest.raises(ValueError): align_events([pose(1),pose(0)],[],clock_offset_s=0,max_gap_s=.1)
    with pytest.raises(ValueError): align_events([pose(1)],[{'time_s':float('nan')}],clock_offset_s=0,max_gap_s=.1)


def test_waypoint_diagnosis_preserves_order_and_separates_constraints():
    from redpoint.acceptance import diagnose_waypoints
    profile=dict(waypoint_radius_m=50,waypoint_altitude_tolerance_m=10)
    gate=dict(index=2,status='missed',closest_horizontal_m=37.5,altitude_error_at_closest_m=26.2,
        phase_at_closest=2,closest_eligible_horizontal_m=122.4)
    blocked=dict(gate,index=3,status='blocked',closest_horizontal_m=None,altitude_error_at_closest_m=None,closest_eligible_horizontal_m=None)
    result=diagnose_waypoints(dict(profile=profile,waypoints=[gate,blocked]))
    assert result[0]['diagnosis']=='altitude-miss-at-closest-approach'
    assert result[0]['horizontal_margin_at_closest_m']==12.5
    assert result[0]['altitude_margin_at_closest_m']==pytest.approx(-16.2)
    assert result[1]['diagnosis']=='prior-gate-not-passed'
    assert all(r['controller_cause']=='not_determined' for r in result)


def test_waypoint_export_retains_truth_and_refuses_source_output(recorded,tmp_path):
    from redpoint.acceptance import export_waypoint_windows
    from test_assessment import snapshot
    run,_=recorded
    poses=[json.loads(line) for line in (run/'poses.jsonl').read_text().splitlines()]
    with (run/'truth.csv').open('w',newline='') as stream:
        writer=csv.writer(stream);writer.writerow(['t','N','E','D','airspeed'])
        writer.writerows([p['t'],p['north'],p['east'],p['down'],p['airspeed']] for p in poses)
    before=snapshot(run)
    result=export_waypoint_windows(run,tmp_path/'diagnostic')
    assert result['status']=='exported' and result['rows']>0
    assert (tmp_path/'diagnostic/gate-truth.csv').read_text().startswith('gate_index,t,N,E,D,airspeed')
    assert snapshot(run)==before
    with pytest.raises(ValueError,match='outside'):export_waypoint_windows(run,run/'diagnostic')
    with pytest.raises(FileExistsError):export_waypoint_windows(run,tmp_path/'diagnostic')


def test_bad_truth_clock_retains_inconclusive_diagnostic(recorded,tmp_path):
    from redpoint.acceptance import export_waypoint_windows
    run,_=recorded
    (run/'truth.csv').write_text('t,airspeed\n1,20\n0,20\n')
    with pytest.raises(ValueError,match='strictly increase'):export_waypoint_windows(run,tmp_path/'diagnostic')
    assert json.loads((tmp_path/'diagnostic/waypoints.json').read_text())['status']=='inconclusive'


def test_acceptance_cannot_pass_with_wrong_source_or_no_runs():
    from redpoint.acceptance import acceptance_verdict
    runs=[dict(integrity=dict(consistent=True, poses_hash_matches=True),mission=dict(passed=True),
               events=dict(available=True, consistent=True), bridge_shutdown=dict(passed=True))]
    assert acceptance_verdict(dict(exact_clean_source=False),runs)['status']=='incomplete'
    assert acceptance_verdict(dict(exact_clean_source=True),[])['status']=='incomplete'
    assert acceptance_verdict(dict(exact_clean_source=True),runs)['status']=='passed'
    for field in ('available', 'consistent'):
        damaged = dict(runs[0], events={**runs[0]['events'], field: False})
        assert acceptance_verdict(dict(exact_clean_source=True), [damaged])['status']=='incomplete'
    runs[0]['bridge_shutdown']['passed'] = False
    assert acceptance_verdict(dict(exact_clean_source=True), runs)['status']=='incomplete'


@pytest.mark.parametrize('failure',['parser','source-change',None])
def test_dataflash_export_is_exclusive_and_never_publishes_partial(tmp_path,monkeypatch,failure):
    from pymavlink import DFReader
    from types import SimpleNamespace
    from redpoint.acceptance import export_dataflash
    source=tmp_path/'flight.BIN';source.write_bytes(b'fixture');target=tmp_path/'events.csv'
    count=0;closed=[]
    def receive():
        nonlocal count
        count+=1
        if count==1:return SimpleNamespace(get_type=lambda:'ATT',to_dict=lambda:dict(TimeUS=1000,Pitch=.1))
        if failure=='parser':raise ValueError('invalid log')
        if failure=='source-change':source.write_bytes(b'changed')
        return None
    monkeypatch.setattr(DFReader,'DFReader_binary',lambda *a,**k:SimpleNamespace(recv_msg=receive,close=lambda:closed.append(True)))
    if failure:
        with pytest.raises(ValueError):export_dataflash(source,target)
        assert not target.exists()
    else:
        assert export_dataflash(source,target)['rows']==1
        before=target.read_bytes()
        with pytest.raises(FileExistsError):export_dataflash(source,target)
        assert target.read_bytes()==before
    assert closed==[True] and not list(tmp_path.glob('.redpoint-dataflash-*'))
