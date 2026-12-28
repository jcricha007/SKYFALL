# Numerical regression cases migrated from PRISM at 0db8e38.
from copy import deepcopy
import csv
import hashlib
import json
import math
import numpy as np
import pytest
from test_tvc_assessment import source
from redpoint.engineering.aircraft_forces import draft_propulsion_trajectory_definition, force_evaluator
from redpoint.engineering.six_dof import validate_six_dof_definition, captured_six_dof_request, assess_six_dof, SixDOFAdapter, read_six_dof_run, rotation_matrix, six_dof_csv
from redpoint.engineering.analysis_adapters import execute_adapter
from redpoint.engineering.propulsion_operating import evaluate_map

def definition(duration=0.2):
    d = draft_propulsion_trajectory_definition()
    d['segments'][0]['duration_s'] = duration
    d.update(gravity_m_s2=0.0, initial_velocity_ned_m_s=[0.0, 0.0, 0.0])
    d['attitude_control'].update(attitude_gain_nm=[0, 0, 0], rate_gain_nm_s_per_rad=[0, 0, 0])
    d['force_providers'] = d['force_providers'][1:]
    return d

def state():
    return np.array([1.0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 10, 0, 0])

def test_constant_thrust_matches_analytic_acceleration(source):
    d = definition(1.0)
    report = assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True))
    last = report['samples'][-1]
    np.testing.assert_allclose(last['velocity_ned_m_s'], [1, 0, 0], atol=1e-12)
    np.testing.assert_allclose(last['cg_position_ned_m'], [0.5, 0, 0], atol=1e-12)
    assert report['model_version'] == 5 and report['numerics']['status'] == 'resolved'
    assert last['air_relative_provider_power_w'] == pytest.approx(4)
    assert 'air_relative_drag_power_w' not in last
    rows = list(csv.DictReader(six_dof_csv(report).splitlines()))
    assert float(rows[-1]['air_relative_provider_power_w']) == pytest.approx(4)
    assert report['engineering_validity'] == 'not_assessed'

def test_engine_map_matches_existing_bilinear_contract_and_source_is_detached():
    d = definition()
    p = d['force_providers'][0]
    p['operating_map'].update(altitudes_m=[0, 100], speeds_m_s=[0, 20], net_thrust_n=[[4, 8], [12, 20]], fuel_flow_kg_s=[[0.1, 0.2], [0.3, 0.4]], thrust_reduction_fraction=0.25)
    d['force_environment'].update(local_origin_altitude_m=60, wind_velocity_ned_m_s=[2, 0, 0])
    y = state()
    y[9] = 10
    y[10] = 12
    expected = evaluate_map(p['operating_map'], 50, 10, 1)
    evaluator = force_evaluator(d)
    p['operating_map']['net_thrust_n'][0][0] = 1000
    force, moment, rows = evaluator(y, evidence=True)
    assert force[0] == expected['quantities']['lower_operating_thrust']['value']
    assert rows[0]['installed_fuel_flow_kg_s'] == expected['quantities']['installed_fuel_flow']['value']
    assert rows[0]['map_interpolation'] == expected['interpolation']
    assert rows[0]['map_altitude_m'] == 50 and rows[0]['map_cg_airspeed_m_s'] == 10
    np.testing.assert_allclose(moment, [0, 0, 0])

def test_body_direction_and_offset_moment_use_cg_reference_and_point_power():
    d = definition()
    p = d['force_providers'][0]
    p.update(arm_from_cg_body_m=[0, 1, 0], direction_body_frd=[0, 0, -1])
    y = state()
    y[4] = 2
    force, moment, rows = force_evaluator(d)(y, evidence=True)
    np.testing.assert_allclose(force, [0, 0, -4])
    np.testing.assert_allclose(moment, [-4, 0, 0])
    assert rows[0]['air_relative_power_w'] == -8
    assert rows[0]['map_cg_airspeed_m_s'] == 10
    y[:4] = [math.sqrt(0.5), 0, math.sqrt(0.5), 0]
    force, _, _ = force_evaluator(d)(y)
    np.testing.assert_allclose(rotation_matrix(y[:4]) @ force, [-4, 0, 0], atol=1e-12)

def test_thrust_plus_drag_matches_independent_tanh_solution(source):
    d = definition(1.0)
    drag = draft_propulsion_trajectory_definition()['force_providers'][0]
    drag['cd_area_m2'] = 0.4
    d['force_providers'].append(drag)
    d['force_environment']['density_kg_m3'] = 1
    report = assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True))
    np.testing.assert_allclose(report['samples'][-1]['velocity_ned_m_s'], [math.sqrt(20) * math.tanh(math.sqrt(0.05)), 0, 0], atol=1e-10)

@pytest.mark.parametrize('kind', ['direction', 'bool', 'duplicate', 'unknown', 'origin', 'basis', 'point', 'map', 'schema', 'nonfinite'])
def test_invalid_declarations_fail_before_capture(kind):
    d = definition()
    p = d['force_providers'][0]
    if kind == 'direction':
        p['direction_body_frd'] = [2, 0, 0]
    elif kind == 'bool':
        p['direction_body_frd'] = [True, 0, 0]
    elif kind == 'duplicate':
        d['force_providers'] *= 2
    elif kind == 'unknown':
        p['auto_throttle'] = True
    elif kind == 'origin':
        del d['force_environment']['local_origin_altitude_m']
    elif kind == 'basis':
        p['thrust_basis'] = 'uninstalled'
    elif kind == 'point':
        p['point_reference'] = 'nose'
    elif kind == 'map':
        p['operating_map']['speeds_m_s'] = [1, 0]
    elif kind == 'schema':
        d['schema_version'] = True
    else:
        p['arm_from_cg_body_m'][0] = float('nan')
    with pytest.raises(ValueError):
        validate_six_dof_definition(d)

def test_map_coverage_at_initial_and_later_rk_stage_fails_without_clipping(source):
    d = definition()
    d['force_providers'][0]['operating_map']['speeds_m_s'] = [0, 0.05]
    d['initial_velocity_ned_m_s'] = [0.1, 0, 0]
    with pytest.raises(ValueError, match='outside_declared_map'):
        validate_six_dof_definition(d)
    d['initial_velocity_ned_m_s'] = [0, 0, 0]
    request = captured_six_dof_request(source[1], d, confirmed=True)
    with pytest.raises(ValueError, match='outside_declared_map'):
        assess_six_dof(request)

def test_fingerprint_source_and_fuel_flow_are_frozen(source):
    d = definition()
    a = captured_six_dof_request(source[1], d, confirmed=True)
    d['force_providers'][0]['operating_map']['source'] = 'Reviewed new source'
    b = captured_six_dof_request(source[1], d, confirmed=True)
    assert a.input_fingerprint != b.input_fingerprint
    assert a.to_document()['settings']['six_dof_definition'] != d

def test_portable_replay_and_resealed_provider_tamper(source, tmp_path):
    root = tmp_path / 'run'
    d = definition(0.05)
    execute_adapter(SixDOFAdapter(), captured_six_dof_request(source[1], d, confirmed=True), root)
    source[2].unlink()
    assert read_six_dof_run(root)['report']['model_version'] == 5
    path = root / 'six-dof.json'
    report = json.loads(path.read_text())
    report['samples'][-1]['force_provider_evaluation'][0]['map_altitude_m'] += 1
    path.write_text(json.dumps(report))
    result = json.loads((root / 'result.json').read_text())
    next((a for a in result['artifacts'] if a['path'] == path.name))['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    (root / 'result.json').write_text(json.dumps(result))
    with pytest.raises(ValueError, match='semantics'):
        read_six_dof_run(root)
