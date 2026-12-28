# Numerical regression cases migrated from PRISM at 0db8e38.
"""Independent fuel/mass/drag balances, source boundaries and captured lifecycle."""
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
from uuid import uuid4
import pytest
from redpoint.engineering.aircraft import add_configuration, update_configuration, remove_configuration
from redpoint.engineering.analysis_contracts import AnalysisRequest
from redpoint.engineering.analysis_history import archive_analysis, saved_analysis, compare_request
from redpoint.engineering.integrated.model import new_project, save_project, load_project, validate_project
from redpoint.engineering.mass_cases import get_budget, set_budget
from legacy_fixtures import example_budget
from redpoint.engineering.mission_performance import draft_mission_plan, validate_mission_plan, get_mission_plan, set_mission_plan, make_mission_request, assess_mission, read_mission_run, MissionPerformanceAdapter
from redpoint.engineering.performance_cases import draft_aero_definition, set_aero_definition
from legacy_fixtures import example_operating_map
from redpoint.engineering.propulsion_operating import set_operating_map, get_operating_map
from redpoint.engineering.workspace import ProjectWorkspace

@pytest.fixture
def project():
    p = new_project()
    p['propulsion'].update(engine_count=2, installed_thrust_factor=0.5)
    budget = example_budget(p)
    for case in budget['cases']:
        case.update(speed_m_s=40.0, load_factor=1.0)
    p = set_budget(p, budget)
    p = set_aero_definition(p, draft_aero_definition(p))
    p = set_operating_map(p, example_operating_map())
    plan = draft_mission_plan(p)
    plan.update(source='Synthetic fixed-condition schedule, not aircraft data', unusable_fuel_kg=0.5, reserve_fuel_kg=0.5)
    plan['segments'][0].update(name='First condition', duration_s=10.0, altitude_m=0.0, speed_m_s=40.0)
    plan['segments'].append({**deepcopy(plan['segments'][0]), 'id': str(uuid4()), 'name': 'Second condition', 'speed_m_s': 50.0})
    return set_mission_plan(p, plan)

def run(project):
    return assess_mission(make_mission_request(project, confirm_inputs=True))

def test_independent_two_segment_fuel_mass_distance_and_polar_average(project):
    before = deepcopy(project)
    request = make_mission_request(project, confirm_inputs=True)
    report = assess_mission(request)
    first, second = report['segments']
    q = report['quantities']
    burn = 2 * 0.028 * 10 + 2 * 0.03 * 10
    assert report['completion'] == 'completed' and report['screening_status'] == 'margins_met'
    assert q['fuel_burn']['value'] == pytest.approx(burn)
    assert q['final_mass']['value'] == pytest.approx(24 - burn)
    assert q['final_fuel']['value'] == pytest.approx(4 - burn)
    assert q['credited_duration']['value'] == 20 and q['credited_distance']['value'] == 900
    assert first['quantities']['end_mass'] == second['quantities']['start_mass']
    assert first['quantities']['end_fuel'] == second['quantities']['start_fuel']
    assert first['quantities']['lower_operating_thrust']['value'] == pytest.approx(2 * 84 * 0.9)
    geometry = report['reference_geometry']
    pressure = 0.5 * (101325 / (287.05287 * 288.15)) * 40 ** 2
    mean_square_mass = (24 ** 2 + 24 * (24 - 0.56) + (24 - 0.56) ** 2) / 3
    expected = pressure * geometry['area_m2'] * 0.03 + 9.80665 ** 2 * mean_square_mass / (pressure * geometry['area_m2'] * math.pi * 0.75 * geometry['aspect_ratio'])
    assert first['quantities']['average_allowed_drag']['value'] == pytest.approx(expected, rel=1e-07)
    assert first['samples'][0]['quantities']['allowed_drag']['value'] > first['samples'][-1]['quantities']['allowed_drag']['value']
    assert project == before
    project['mission_inputs']['configurations'].clear()
    assert assess_mission(request) == report

def test_unusable_is_a_hard_floor_reserve_is_a_signed_check_and_later_legs_block(project):
    plan = get_mission_plan(project)
    plan['segments'][0]['duration_s'] = 100.0
    report = run(set_mission_plan(project, plan))
    first, second = report['segments']
    assert report['stop_reason'] == 'usable_fuel_exhausted' and report['screening_status'] == 'attention'
    assert first['quantities']['credited_duration']['value'] == pytest.approx(3.5 / 0.056)
    assert report['quantities']['fuel_burn']['value'] == pytest.approx(3.5)
    assert report['quantities']['final_fuel']['value'] == pytest.approx(0.5)
    assert report['quantities']['final_mass']['value'] == pytest.approx(20.5)
    assert report['quantities']['reserve_headroom']['value'] == pytest.approx(-0.5)
    assert first['checks']['reserve_preserved'] is False
    assert second['status'] == 'not_run' and (not second['quantities']) and (not second['samples'])
    assert all((s['fuel_kg'] >= 0.5 for s in first['samples']))

def test_empty_usable_fuel_and_zero_declared_flow_are_finite_distinct_cases(project):
    plan = get_mission_plan(project)
    plan['unusable_fuel_kg'] = 4.0
    plan['reserve_fuel_kg'] = 0.0
    p = set_mission_plan(project, plan)
    empty = run(p)
    assert empty['stop_reason'] == 'usable_fuel_exhausted' and empty['quantities']['credited_duration']['value'] == 0
    assert empty['quantities']['fuel_burn']['value'] == 0
    model = get_operating_map(p)
    model['fuel_flow_kg_s'] = [[0.0, 0.0], [0.0, 0.0]]
    zero = run(set_operating_map(p, model))
    assert zero['completion'] == 'completed' and zero['quantities']['credited_duration']['value'] == 20
    assert zero['quantities']['fuel_burn']['value'] == 0 and zero['quantities']['final_mass']['value'] == 24
    assert 'not unlimited endurance' in ' '.join(zero['warnings'])

@pytest.mark.parametrize('change,reason', [('no_map', 'operating_map_missing'), ('outside_map', 'outside_declared_map'), ('outside_aero', 'outside_declared_mach_range')])
def test_missing_coverage_never_credits_fuel_distance_or_later_segments(project, change, reason):
    p = project
    if change == 'no_map':
        p = set_operating_map(p, None)
    else:
        plan = get_mission_plan(p)
        plan['segments'][0]['speed_m_s'] = 60.0 if change == 'outside_map' else 200.0
        p = set_mission_plan(p, plan)
    report = run(p)
    assert report['completion'] == 'stopped' and report['stop_reason'] == reason
    assert report['screening_status'] == 'incomplete'
    assert report['quantities']['credited_duration']['value'] == 0 and report['quantities']['fuel_burn']['value'] == 0
    assert report['segments'][1]['status'] == 'not_run'

def test_second_segment_coverage_failure_preserves_only_preceding_credit(project):
    plan = get_mission_plan(project)
    plan['segments'][1]['altitude_m'] = 5000.0
    report = run(set_mission_plan(project, plan))
    assert report['stop_reason'] == 'outside_declared_map'
    assert report['quantities']['credited_duration']['value'] == 10
    assert report['quantities']['fuel_burn']['value'] == pytest.approx(0.56)

def _table():
    return {'schema_version': 1, 'name': 'Synthetic piecewise total drag', 'source': 'Synthetic arithmetic only', 'applicability': 'Fixed-condition arithmetic; no physical validity claim', 'model': 'tabulated_total_drag', 'force_basis': 'whole_aircraft_wind_axes', 'reference_area_basis': 'declared_fixed_area', 'reference_area_m2': 1.0, 'mach_values': [0.0, 0.3], 'lift_coefficient_values': [0.2, 0.22, 0.24, 0.26], 'total_drag_coefficients': [[0.02, 0.2, 0.03, 0.02], [0.02, 0.2, 0.03, 0.02]], 'drag_multiplier': 1.0, 'maximum_dynamic_pressure_pa': 50000.0}

def test_piecewise_cl_crossing_finds_interior_drag_peak_and_exact_average(project):
    plan = get_mission_plan(project)
    plan['segments'] = plan['segments'][:1]
    plan['segments'][0]['duration_s'] = 60.0
    report = run(set_mission_plan(set_aero_definition(project, _table()), plan))
    row = report['segments'][0]
    samples = row['samples']
    q = row['quantities']
    pressure = 0.5 * (101325 / (287.05287 * 288.15)) * 40 ** 2
    assert row['status'] == 'completed'
    assert samples[0]['quantities']['lower_thrust_margin']['value'] > 0 and samples[-1]['quantities']['lower_thrust_margin']['value'] > 0
    assert q['maximum_allowed_drag']['value'] == pytest.approx(pressure * 0.2)
    assert q['minimum_lower_thrust_margin']['value'] < 0 and report['screening_status'] == 'attention'
    assert any((s['quantities']['source_required_lift_coefficient']['value'] == pytest.approx(0.22) for s in samples))
    c0 = 24 * 9.80665 / pressure
    c1 = (24 - 0.056 * 60) * 9.80665 / pressure
    nodes = [(c1, 0.02 + (0.2 - 0.02) * (c1 - 0.2) / 0.02), (0.22, 0.2), (0.24, 0.03), (c0, 0.03 + (0.02 - 0.03) * (c0 - 0.24) / 0.02)]
    expected = pressure * sum(((b[0] - a[0]) * (a[1] + b[1]) / 2 for a, b in zip(nodes, nodes[1:]))) / (c0 - c1)
    assert q['average_allowed_drag']['value'] == pytest.approx(expected, rel=1e-07)
    assert len(samples) <= 2 * 64 + 1

def test_source_lower_cl_boundary_stops_partial_credit_without_extrapolation(project):
    table = _table()
    table['lift_coefficient_values'] = [0.23, 0.26]
    table['total_drag_coefficients'] = [[0.03, 0.03], [0.03, 0.03]]
    plan = get_mission_plan(project)
    plan['segments'][0]['duration_s'] = 60.0
    report = run(set_mission_plan(set_aero_definition(project, table), plan))
    pressure = 0.5 * (101325 / (287.05287 * 288.15)) * 40 ** 2
    expected = (24 - 0.23 * pressure / 9.80665) / 0.056
    assert report['stop_reason'] == 'source_cl_lower_boundary' and report['screening_status'] == 'incomplete'
    assert report['quantities']['credited_duration']['value'] == pytest.approx(expected, rel=1e-07)
    assert report['segments'][1]['status'] == 'not_run'
    assert all((s['aerodynamic_status'] == 'available' for s in report['segments'][0]['samples']))

def test_negative_force_margins_and_q_limits_are_completed_attention_findings(project):
    operating = get_operating_map(project)
    operating['net_thrust_n'] = [[1.0, 1.0], [1.0, 1.0]]
    p = set_operating_map(project, operating)
    model = draft_aero_definition(p)
    model['maximum_dynamic_pressure_pa'] = 1.0
    report = run(set_aero_definition(p, model))
    assert report['completion'] == 'completed' and report['screening_status'] == 'attention'
    assert report['segments'][0]['quantities']['minimum_lower_thrust_margin']['value'] < 0
    assert report['segments'][0]['checks']['dynamic_pressure_within_limit'] is False

@pytest.mark.parametrize('key,value', [('schema_version', True), ('model', 'trajectory_solver'), ('name', ' '), ('source', ''), ('source', 'x' * 2001), ('initial_case_id', 'missing'), ('reserve_fuel_kg', -1), ('unusable_fuel_kg', True), ('reserve_fuel_kg', float('nan')), ('unusable_fuel_kg', 10 ** 1000), ('segments', []), ('segments', 'bad')])
def test_invalid_schedule_contract(project, key, value):
    plan = get_mission_plan(project)
    plan[key] = value
    with pytest.raises(ValueError):
        validate_mission_plan(plan)

@pytest.mark.parametrize('key,value', [('duration_s', 0), ('duration_s', True), ('duration_s', 86401), ('duration_s', float('inf')), ('altitude_m', -1), ('altitude_m', 20001), ('speed_m_s', 0), ('speed_m_s', True), ('speed_m_s', '40')])
def test_invalid_segment_contract(project, key, value):
    plan = get_mission_plan(project)
    plan['segments'][0][key] = value
    with pytest.raises(ValueError):
        validate_mission_plan(plan)

def test_limits_identity_extra_fields_and_initial_case_constraints(project):
    plan = get_mission_plan(project)
    for mutation in ('duplicate', 'too_many', 'too_long', 'extra', 'unusable', 'missing_case'):
        bad = deepcopy(plan)
        if mutation == 'duplicate':
            bad['segments'][1]['id'] = bad['segments'][0]['id']
        elif mutation == 'too_many':
            bad['segments'] *= 17
        elif mutation == 'too_long':
            for leg in bad['segments']:
                leg['duration_s'] = 50000.0
        elif mutation == 'extra':
            bad['segments'][0]['load_factor'] = 2.0
        elif mutation == 'unusable':
            bad['unusable_fuel_kg'] = 5.0
        else:
            bad['initial_case_id'] = str(uuid4())
        with pytest.raises(ValueError):
            make_mission_request(set_mission_plan(project, bad), confirm_inputs=True)
    for confirmed in (False, 1, 'yes', None):
        with pytest.raises(ValueError, match='Confirm'):
            make_mission_request(project, confirm_inputs=confirmed)
    with pytest.raises(ValueError):
        validate_mission_plan(draft_mission_plan(project))

def test_configuration_ownership_currentness_and_unused_case_edit(project):
    request = make_mission_request(project, confirm_inputs=True)
    p = add_configuration(project, 'Other', {})
    assert get_mission_plan(p, 'Other') is None
    p = set_mission_plan(p, get_mission_plan(project), 'Other')
    assert compare_request(request, p) == 'current'
    p = update_configuration(p, 'Other', {}, new_name='Renamed')
    assert get_mission_plan(p, 'Renamed') is not None
    assert len(remove_configuration(p, 'Renamed')['mission_inputs']['configurations']) == 1
    plan = get_mission_plan(p)
    plan['reserve_fuel_kg'] += 0.1
    assert compare_request(request, set_mission_plan(p, plan)) == 'stale'
    assert compare_request(request, set_mission_plan(p, None)) == 'mission_plan_missing'
    b = get_budget(p)
    b['cases'][1]['speed_m_s'] = 30.0
    assert compare_request(request, set_budget(p, b)) == 'current'
    b['cases'][0]['loads_kg'][b['items'][1]['id']] -= 0.1
    assert compare_request(request, set_budget(p, b)) == 'stale'
    bad = deepcopy(p)
    bad['mission_inputs']['configurations']['unknown'] = plan
    with pytest.raises(ValueError):
        validate_project(bad)

@pytest.mark.parametrize('change', ['adapter', 'operation', 'unreviewed', 'extra_setting', 'null_map', 'initial_case'])
def test_captured_request_rejects_semantic_incompatibility(project, change):
    doc = make_mission_request(project, confirm_inputs=True).to_document()
    if change == 'adapter':
        doc['adapter_id'] = 'other'
    elif change == 'operation':
        doc['operation'] = 'trajectory'
    elif change == 'unreviewed':
        doc['settings']['review_confirmed'] = False
    elif change == 'extra_setting':
        doc['settings']['throttle_solution'] = True
    elif change == 'null_map':
        doc['settings']['operating_map'] = None
    else:
        doc['settings']['mission_plan']['initial_case_id'] = str(uuid4())
    with pytest.raises(ValueError):
        assess_mission(AnalysisRequest.from_document(doc))

@pytest.mark.parametrize('artifact', ['mission-performance.json', 'mission-performance.csv'])
def test_jobs_cache_and_repinned_semantic_corruption(project, tmp_path, artifact):
    workspace = ProjectWorkspace(tmp_path)
    try:
        job = workspace.submit_mission(project, confirm_inputs=True, use_cache=False)
        assert job.wait(30).to_document()['status'] == 'succeeded'
        expected = read_mission_run(job.directory)['report']
        second = workspace.submit_mission(project, confirm_inputs=True)
        second.wait(30)
        assert second.snapshot()['cache_hit']
        path = job.directory / 'execution' / artifact
        if artifact.endswith('.json'):
            report = json.loads(path.read_text())
            report['segments'][0]['samples'][0]['mass_kg'] += 1.0
            path.write_text(json.dumps(report))
        else:
            path.write_bytes(path.read_bytes() + b'corrupt\n')
        result_path = job.directory / 'result.json'
        result = json.loads(result_path.read_text())
        next((x for x in result['artifacts'] if Path(x['path']).name == artifact))['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        result_path.write_text(json.dumps(result))
        with pytest.raises(ValueError, match='disagrees'):
            read_mission_run(job.directory)
        second_result = json.loads((second.directory / 'result.json').read_text())
        other = next((x['path'] for x in second_result['artifacts'] if Path(x['path']).name == artifact))
        (second.directory / other).write_bytes(b'corrupt')
        retry = workspace.submit_mission(project, confirm_inputs=True)
        retry.wait(30)
        assert not retry.snapshot()['cache_hit'] and read_mission_run(retry.directory)['report'] == expected
    finally:
        workspace.close()

def test_cooperative_cancellation_and_monotonic_progress(project):
    from redpoint.engineering.jobs import JobCancelled
    seen = []

    def checkpoint(value, message):
        seen.append(value)
        if 'sample' in message:
            raise JobCancelled('Synthetic cancellation')
    with pytest.raises(JobCancelled):
        assess_mission(make_mission_request(project, confirm_inputs=True), checkpoint=checkpoint)
    assert seen == sorted(seen)

@pytest.mark.parametrize('speed', [1e-200, 1e+200])
def test_unrepresentable_condition_arithmetic_is_a_validation_error(project, speed):
    plan = get_mission_plan(project)
    plan['segments'][0]['speed_m_s'] = speed
    with pytest.raises(ValueError, match='representable'):
        make_mission_request(set_mission_plan(project, plan), confirm_inputs=True)
