# Numerical regression cases migrated from PRISM at 0db8e38.
from copy import deepcopy
import hashlib
import json
import math
import numpy as np
import pytest
from test_tvc_assessment import source
from redpoint.engineering.dynamic_forces import draft_drag_trajectory_definition, force_evaluator
from redpoint.engineering.six_dof import validate_six_dof_definition, captured_six_dof_request, assess_six_dof, SixDOFAdapter, read_six_dof_run, rotation_matrix
from redpoint.engineering.analysis_adapters import execute_adapter

def definition(duration=1.0):
    d = draft_drag_trajectory_definition()
    d['segments'][0]['duration_s'] = duration
    d.update(gravity_m_s2=0, initial_velocity_ned_m_s=[10, 0, 0])
    c = d['attitude_control']
    c.update(target_orientation_wxyz=[1, 0, 0, 0], attitude_gain_nm=[0, 0, 0], rate_gain_nm_s_per_rad=[0, 0, 0])
    d['force_environment']['density_kg_m3'] = 1.0
    d['force_providers'][0]['cd_area_m2'] = 0.4
    return d

def state():
    return np.array([1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 10, 0, 0], dtype=float)

def run(source, d):
    return assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True))

def test_drag_decay_matches_independent_exact_velocity_and_position(source):
    d = definition(2.0)
    r = run(source, d)
    last = r['samples'][-1]
    b = 0.2 / 4
    np.testing.assert_allclose(last['velocity_ned_m_s'], [10 / (1 + b * 10 * 2), 0, 0], atol=2e-10)
    np.testing.assert_allclose(last['cg_position_ned_m'], [math.log1p(b * 10 * 2) / b, 0, 0], atol=2e-09)
    assert r['numerics']['status'] == 'resolved' and r['force_model']['evaluation'] == 'each_rk4_stage_own_state'
    assert r['samples'][0]['provider_force_body_n'] == [-20, 0, 0]
    assert abs(last['provider_force_body_n'][0]) < 20
    assert r['quantities']['final_provider_force'] == {'value': last['provider_force_body_n'], 'unit': 'N', 'frame': 'body_frd'}

def test_thrust_drag_matches_tanh_solution_from_rest(source):
    d = definition(2.0)
    d['initial_velocity_ned_m_s'] = [0, 0, 0]
    d['segments'][0]['loads'] = [{'id': 'thrust', 'force_body_n': [4, 0, 0], 'point_body_m': [0, 0, 0]}]
    last = run(source, d)['samples'][-1]
    a = 1.0
    b = 0.05
    vt = math.sqrt(a / b)
    scale = 2 * math.sqrt(a * b)
    np.testing.assert_allclose(last['velocity_ned_m_s'], [vt * math.tanh(scale), 0, 0], atol=1e-10)
    np.testing.assert_allclose(last['cg_position_ned_m'], [math.log(math.cosh(scale)) / b, 0, 0], atol=1e-10)

def test_wind_is_air_velocity_toward_ned_and_zero_relative_flow_is_zero():
    d = definition()
    d['force_environment']['wind_velocity_ned_m_s'] = [10, 0, 0]
    evaluate = force_evaluator(d)
    force, moment, rows = evaluate(state(), evidence=True)
    assert force.tolist() == [0, 0, 0] and moment.tolist() == [0, 0, 0] and (rows[0]['air_relative_power_w'] == 0)
    y = state()
    y[10:13] = [0, 0, 0]
    force, _, rows = evaluate(y, evidence=True)
    assert force[0] > 0 and rows[0]['relative_air_velocity_body_m_s'] == [-10, 0, 0]
    assert rows[0]['air_relative_power_w'] < 0

def test_cg_isotropic_force_is_frame_covariant_and_snapshot_is_detached():
    d = definition()
    evaluate = force_evaluator(d)
    d['force_providers'][0]['cd_area_m2'] = 100
    y = state()
    y[:4] = [math.sqrt(0.5), 0, 0, math.sqrt(0.5)]
    force, _, _ = evaluate(y)
    np.testing.assert_allclose(rotation_matrix(y[:4]) @ force, [-20, 0, 0], atol=1e-12)

def test_off_cg_point_velocity_generates_damping_moment_and_air_relative_power():
    d = definition()
    d['force_providers'][0].update(cd_area_m2=2, arm_from_cg_body_m=[1, 0, 0])
    y = state()
    y[10:13] = 0
    y[6] = 2
    force, moment, rows = force_evaluator(d)(y, evidence=True)
    np.testing.assert_allclose(force, [0, -4, 0])
    np.testing.assert_allclose(moment, [0, 0, -4])
    assert rows[0]['relative_air_velocity_body_m_s'] == [0, 2, 0] and rows[0]['air_relative_power_w'] == -8

def test_symmetric_drag_points_match_analytic_rotational_damping(source):
    d = definition()
    d.update(initial_velocity_ned_m_s=[0, 0, 0], initial_body_rate_rad_s=[0, 0, 1])
    d['force_providers'][0].update(cd_area_m2=0.1, arm_from_cg_body_m=[1, 0, 0])
    other = deepcopy(d['force_providers'][0])
    other.update(id='opposite', arm_from_cg_body_m=[-1, 0, 0])
    d['force_providers'].append(other)
    r = run(source, d)
    last = r['samples'][-1]
    b = 0.1 / (17 / 3)
    angle = math.log1p(b) / b
    np.testing.assert_allclose(last['body_rate_rad_s'], [0, 0, 1 / (1 + b)], atol=1e-12)
    np.testing.assert_allclose(last['orientation_wxyz'], [math.cos(angle / 2), 0, 0, math.sin(angle / 2)], atol=2e-11)
    np.testing.assert_allclose(last['cg_position_ned_m'], [0, 0, 0], atol=1e-12)
    assert all((s['air_relative_drag_power_w'] <= 0 for s in r['samples']))

@pytest.mark.parametrize('kind', ['schema', 'air', 'wind', 'density', 'bool', 'unknown', 'model', 'point_reference', 'arm', 'area', 'duplicate', 'count', 'nan'])
def test_invalid_provider_inputs_rejected(kind):
    d = definition()
    p = d['force_providers'][0]
    air = d['force_environment']
    if kind == 'schema':
        d['schema_version'] = True
    elif kind == 'air':
        air['model'] = 'standard_atmosphere'
    elif kind == 'wind':
        air['wind_convention'] = 'wind_from'
    elif kind == 'density':
        air['density_kg_m3'] = -1
    elif kind == 'bool':
        p['cd_area_m2'] = True
    elif kind == 'unknown':
        p['auto_cad_area'] = True
    elif kind == 'model':
        p['model'] = 'aircraft_polar'
    elif kind == 'point_reference':
        p['point_reference'] = 'nose_centerline'
    elif kind == 'arm':
        p['arm_from_cg_body_m'] = [100000.0, 0, 0]
    elif kind == 'area':
        p['cd_area_m2'] = 1001
    elif kind == 'duplicate':
        d['force_providers'] *= 2
    elif kind == 'count':
        d['force_providers'] *= 9
    elif kind == 'nan':
        air['wind_velocity_ned_m_s'][0] = float('nan')
    with pytest.raises(ValueError):
        validate_six_dof_definition(d)

def test_initial_overflow_rejected_before_capture():
    d = definition()
    d['initial_velocity_ned_m_s'] = [1e+308, 0, 0]
    with pytest.raises(ValueError, match='overflow'):
        validate_six_dof_definition(d)

def test_provider_refinement_is_state_dependent_and_changed_parameters_change_fingerprint(source):
    d = definition()
    d.update(step_s=0.04)
    d['attitude_control']['controller_period_s'] = 0.08
    coarse = run(source, d)
    d['step_s'] = 0.02
    fine = run(source, d)
    assert fine['numerics']['max_velocity_difference_m_s'] < coarse['numerics']['max_velocity_difference_m_s']
    assert fine['numerics']['max_position_difference_m'] < coarse['numerics']['max_position_difference_m']
    a = captured_six_dof_request(source[1], d, confirmed=True)
    d['force_environment']['wind_velocity_ned_m_s'] = [1, 0, 0]
    b = captured_six_dof_request(source[1], d, confirmed=True)
    assert a.input_fingerprint != b.input_fingerprint

@pytest.mark.parametrize('field', ['force', 'power', 'model'])
def test_resealed_provider_evidence_rejected(source, tmp_path, field):
    d = definition(0.1)
    root = tmp_path / 'run'
    execute_adapter(SixDOFAdapter(), captured_six_dof_request(source[1], d, confirmed=True), root)
    assert read_six_dof_run(root)['report']['model_version'] == 4
    path = root / 'six-dof.json'
    report = json.loads(path.read_text())
    if field == 'force':
        report['samples'][-1]['force_provider_evaluation'][0]['force_body_n'][0] += 0.1
    elif field == 'power':
        report['samples'][-1]['air_relative_drag_power_w'] += 0.1
    else:
        report['force_model']['evaluation'] = 'controller_ticks_only'
    path.write_text(json.dumps(report))
    result = json.loads((root / 'result.json').read_text())
    for artifact in result['artifacts']:
        if artifact['path'] == path.name:
            artifact['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    (root / 'result.json').write_text(json.dumps(result))
    with pytest.raises(ValueError, match='semantics'):
        read_six_dof_run(root)

@pytest.mark.parametrize('disabled', ['density', 'area', 'empty'])
def test_disabled_drag_returns_exactly_zero_without_changing_state(disabled):
    d = definition()
    if disabled == 'density':
        d['force_environment']['density_kg_m3'] = 0
    elif disabled == 'area':
        d['force_providers'][0]['cd_area_m2'] = 0
    else:
        d['force_providers'] = []
    y = state()
    before = y.copy()
    force, moment, rows = force_evaluator(d)(y, evidence=True)
    assert force.tolist() == [0, 0, 0] and moment.tolist() == [0, 0, 0]
    assert np.array_equal(y, before) and all((r['air_relative_power_w'] == 0 for r in rows))
