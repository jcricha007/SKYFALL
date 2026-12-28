# Numerical regression cases migrated from PRISM at 0db8e38.
from copy import deepcopy
import hashlib
import json
import math
import numpy as np
import pytest
from test_tvc_assessment import source
from redpoint.engineering.point_polar import example_provider, validate_provider, evaluate_provider
from redpoint.engineering.aircraft_forces import draft_aircraft_trajectory_definition, force_evaluator
from redpoint.engineering.six_dof import validate_six_dof_definition, captured_six_dof_request, assess_six_dof, SixDOFAdapter, read_six_dof_run
from redpoint.engineering.analysis_adapters import execute_adapter

def definition(duration=0.1):
    d = draft_aircraft_trajectory_definition()
    d['force_providers'] = [d['force_providers'][0]]
    d['segments'][0]['duration_s'] = duration
    d['force_environment']['density_kg_m3'] = 1.0
    d['gravity_m_s2'] = 0.0
    d['attitude_control'].update(attitude_gain_nm=[0, 0, 0], rate_gain_nm_s_per_rad=[0, 0, 0])
    return d

def test_lift_drag_signs_pressure_and_reference_area():
    p = example_provider()
    p.update(cl=[0.8, 0.8, 0.8], cd=[0.2, 0.2, 0.2], reference_area_m2=2.0)
    force, row = evaluate_provider(p, 1.0, np.array([10.0, 0, 0]))
    np.testing.assert_allclose(force, [-20, 0, -80])
    assert row['dynamic_pressure_pa'] == 50
    assert row['interpolation'] == {'alpha_indices': [1, 1], 'fraction': 0.0}
    assert row['alpha_deg'] == row['sideslip_deg'] == 0

def test_interpolation_and_lift_orthogonality_at_alpha_and_sideslip():
    p = example_provider()
    p['maximum_abs_sideslip_deg'] = 15
    alpha = math.radians(10)
    beta = math.radians(10)
    velocity = 10 * np.array([math.cos(beta) * math.cos(alpha), math.sin(beta), math.cos(beta) * math.sin(alpha)])
    force, row = evaluate_provider(p, 1.0, velocity)
    assert row['cl'] == pytest.approx(0.25) and row['cd'] == pytest.approx(0.075)
    assert row['alpha_deg'] == pytest.approx(10) and row['sideslip_deg'] == pytest.approx(10)
    assert np.dot(row['lift_force_body_n'], velocity) == pytest.approx(0, abs=1e-12)
    assert np.dot(force, velocity) == pytest.approx(-0.5 * 1 * 10 ** 3 * 0.1 * 0.075)
    assert row['lift_force_body_n'][2] < 0

def test_pure_lift_matches_independent_circular_velocity_and_position(source):
    d = definition(1.0)
    d['force_providers'][0].update(cl=[0.8, 0.8, 0.8], cd=[0.0, 0.0, 0.0])
    report = assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True))
    last = report['samples'][-1]
    np.testing.assert_allclose(last['velocity_ned_m_s'], [10 * math.cos(0.1), 0, -10 * math.sin(0.1)], atol=2e-10)
    np.testing.assert_allclose(last['cg_position_ned_m'], [100 * math.sin(0.1), 0, 100 * (math.cos(0.1) - 1)], atol=2e-10)
    assert report['numerics']['status'] == 'resolved' and report['model_version'] == 6
    assert all((abs(s['air_relative_provider_power_w']) < 1e-12 for s in report['samples']))
    assert report['engineering_validity'] == 'not_assessed'

def test_polar_drag_decay_matches_analytic_solution(source):
    d = definition(1.0)
    d['force_providers'][0].update(cl=[0.0, 0.0, 0.0], cd=[0.4, 0.4, 0.4])
    report = assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True))
    last = report['samples'][-1]
    b = 0.5 * 0.1 * 0.4 / 4
    np.testing.assert_allclose(last['velocity_ned_m_s'], [10 / (1 + b * 10), 0, 0], atol=1e-10)
    np.testing.assert_allclose(last['cg_position_ned_m'], [math.log1p(b * 10) / b, 0, 0], atol=1e-10)

def test_point_velocity_moment_and_frozen_capture():
    d = definition()
    p = d['force_providers'][0]
    p.update(arm_from_cg_body_m=[1, 0, 0], cl=[1.0, 1.0, 1.0], cd=[0, 0, 0])
    evaluator = force_evaluator(d)
    p['cl'] = [0, 0, 0]
    state = np.array([1.0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 10, 0, 0])
    before = state.copy()
    force, moment, rows = evaluator(state, evidence=True)
    np.testing.assert_allclose(rows[0]['relative_air_velocity_body_m_s'], [10, 0, -1])
    np.testing.assert_allclose(moment, np.cross([1, 0, 0], force))
    assert moment[1] > 0 and np.array_equal(state, before)

@pytest.mark.parametrize('change', [{'alpha_deg': [0, 0, 1]}, {'cl': [0, 1]}, {'cd': [-1, 0, 1]}, {'source': ''}, {'reference_area_m2': 0}, {'reference_area_m2': True}, {'minimum_speed_m_s': 0}, {'maximum_speed_m_s': 0.5}, {'maximum_abs_sideslip_deg': 31}, {'coefficient_axes': 'geometry_aru'}, {'alpha_deg': [-90, 0, 90]}, {'cl': [0, float('nan'), 0]}, {'unknown': 1}, {'arm_from_cg_body_m': [100000.0, 0, 0]}])
def test_invalid_table_rejected(change):
    d = definition()
    d['force_providers'][0].update(change)
    with pytest.raises(ValueError):
        validate_six_dof_definition(d)

@pytest.mark.parametrize('velocity,reason', [([0, 0, 0], 'speed'), ([101, 0, 0], 'speed'), ([10, 5, 0], 'sideslip'), ([10, 0, 5], 'alpha'), ([-10, 0, 0], 'alpha')])
def test_uncovered_initial_state_rejected(velocity, reason):
    d = definition()
    d['initial_velocity_ned_m_s'] = velocity
    with pytest.raises(ValueError, match='outside_declared_' + reason):
        validate_six_dof_definition(d)

def test_intermediate_coverage_loss_fails_instead_of_extrapolating(source):
    d = definition(1.0)
    d['force_providers'][0].update(alpha_deg=[-0.1, 0, 0.1], cl=[0.8, 0.8, 0.8], cd=[0, 0, 0])
    request = captured_six_dof_request(source[1], d, confirmed=True)
    with pytest.raises(ValueError, match='outside_declared_alpha'):
        assess_six_dof(request)

def test_old_schema_rejects_new_provider_and_changed_source_changes_fingerprint(source):
    d = definition()
    a = captured_six_dof_request(source[1], d, confirmed=True)
    d['force_providers'][0]['source'] = 'New reviewed data'
    assert a.input_fingerprint != captured_six_dof_request(source[1], d, confirmed=True).input_fingerprint
    d['schema_version'] = 5
    with pytest.raises(ValueError):
        validate_six_dof_definition(d)

def test_force_table_replay_rejects_resealed_coefficient_evidence(source, tmp_path):
    root = tmp_path / 'run'
    execute_adapter(SixDOFAdapter(), captured_six_dof_request(source[1], definition(0.03), confirmed=True), root)
    source[2].unlink()
    assert read_six_dof_run(root)['report']['model_version'] == 6
    path = root / 'six-dof.json'
    report = json.loads(path.read_text())
    report['samples'][-1]['force_provider_evaluation'][0]['cl'] += 0.01
    path.write_text(json.dumps(report))
    result = json.loads((root / 'result.json').read_text())
    next((a for a in result['artifacts'] if a['path'] == path.name))['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    (root / 'result.json').write_text(json.dumps(result))
    with pytest.raises(ValueError, match='semantics'):
        read_six_dof_run(root)
