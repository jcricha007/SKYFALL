# Numerical regression cases migrated from PRISM at 0db8e38.
from copy import deepcopy
import json
import shutil
import pytest
from test_tvc_assessment import source
from redpoint.engineering.force_actuation import draft_force_actuated_trajectory_definition
from redpoint.engineering.actuation_study import run_study, inspect_study, validate_plan, main

def plan():
    return dict(force_limit_factors=[0.1, 1.0], slew_factors=[0.5, 1.0], maximum_attitude_error_rad=1.0, maximum_rate_rad_s=10.0, maximum_torque_residual_nm=100.0)

def test_study_portability_ranking_failure_and_resealed_summary(source, tmp_path):
    d = draft_force_actuated_trajectory_definition()
    d['segments'][0]['duration_s'] = 0.04
    d['force_actuation']['channels'][0]['initial_force_n'] = 1.0
    before = deepcopy(d)
    root = tmp_path / 'study'
    doc = run_study(source[1], d, plan(), root, confirmed=True)
    assert d == before and len(doc['cases']) == 4
    assert [c['status'] for c in doc['cases']] == ['failed', 'failed', 'succeeded', 'succeeded']
    assert set(doc['ranking']) == {'case-002', 'case-003'}
    shutil.rmtree(source[1])
    source[2].unlink()
    assert inspect_study(root) == doc
    path = root / 'study.json'
    bad = deepcopy(doc)
    bad['cases'][2]['metrics']['attitude_error_rad'] += 0.1
    path.write_text(json.dumps(bad))
    with pytest.raises(ValueError, match='semantics'):
        inspect_study(root)

@pytest.mark.parametrize('change', [{'force_limit_factors': [True]}, {'slew_factors': [1, 1]}, {'slew_factors': [float('inf')]}, {'force_limit_factors': [0.01]}, {'maximum_rate_rad_s': 0}, {'force_limit_factors': [1, 2, 3, 4, 5], 'slew_factors': [1, 2, 3, 4]}])
def test_study_bounds(change):
    p = plan()
    p.update(change)
    with pytest.raises(ValueError):
        validate_plan(p)

def test_no_feasible_candidate_no_clobber_and_cli(source, tmp_path, capsys):
    d = draft_force_actuated_trajectory_definition()
    d['segments'][0]['duration_s'] = 0.02
    p = plan()
    p.update(force_limit_factors=[1.0], slew_factors=[1.0], maximum_attitude_error_rad=1e-12)
    definition = tmp_path / 'definition.json'
    definition.write_text(json.dumps(d))
    spec = tmp_path / 'plan.json'
    spec.write_text(json.dumps(p))
    root = tmp_path / 'out'
    args = ['--confirm-inputs', '--source', str(source[1]), '--definition', str(definition), '--plan', str(spec), '--output', str(root)]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)['ranking'] == []
    assert main(args) == 1
    capsys.readouterr()
    assert main(['--inspect', str(root)]) == 0

def test_runtime_coverage_failure_and_csv_tamper(source, tmp_path):
    from redpoint.engineering.aircraft_forces import draft_propulsion_trajectory_definition
    d = draft_force_actuated_trajectory_definition()
    d['segments'][0]['duration_s'] = 0.04
    engine = draft_propulsion_trajectory_definition()['force_providers'][1]
    engine['operating_map']['speeds_m_s'] = [0.0, 10.001]
    d['force_providers'] = [engine]
    p = plan()
    p.update(force_limit_factors=[1.0], slew_factors=[1.0])
    root = tmp_path / 'failed'
    doc = run_study(source[1], d, p, root, confirmed=True)
    assert doc['cases'][0]['status'] == 'failed' and 'outside_declared_map' in doc['cases'][0]['error']
    assert inspect_study(root) == doc
    (root / 'cases.csv').write_text('tampered')
    with pytest.raises(ValueError, match='semantics'):
        inspect_study(root)
