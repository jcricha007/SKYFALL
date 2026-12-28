# Numerical regression cases migrated from PRISM at 0db8e38.
"""Independent map benchmarks, captured reports and bounded input lifecycle."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from threading import Event
import pytest
from redpoint.engineering.aircraft import add_configuration, remove_configuration, update_configuration
from redpoint.engineering.analysis_contracts import AnalysisRequest
from redpoint.engineering.analysis_history import compare_request
from redpoint.engineering.integrated.model import new_project, save_project, load_project, validate_project
from redpoint.engineering.mass_cases import get_budget, set_budget
from legacy_fixtures import example_budget
from legacy_fixtures import example_operating_map
from redpoint.engineering.propulsion_operating import PropulsionCasesAdapter, get_operating_map, set_operating_map, validate_map, evaluate_map, make_propulsion_request, assess_propulsion, read_propulsion_run
from redpoint.engineering.propulsion_operating_ui import map_points, map_from_points
from redpoint.engineering.workspace import ProjectWorkspace

@pytest.fixture
def project():
    p = new_project()
    p['propulsion'].update(engine_count=2, installed_thrust_factor=0.5)
    p = set_budget(p, example_budget(p))
    return set_operating_map(p, example_operating_map())

def test_independent_bilinear_and_installation_benchmark():
    from redpoint.engineering.conventions.units import to_si
    assert to_si(0.04, 'kg/s', dimension='mass_flow') == 0.04
    data = example_operating_map()
    before = deepcopy(data)
    value = evaluate_map(data, 2000, 25, 2)
    assert value['quantities']['installed_operating_thrust'] == {'value': 140.0, 'unit': 'N'}
    assert value['quantities']['lower_operating_thrust']['value'] == 126.0
    assert value['quantities']['installed_fuel_flow']['value'] == pytest.approx(0.04)
    assert evaluate_map(data, 1000, 10, 1)['quantities']['installed_operating_thrust']['value'] == pytest.approx(86.0)
    assert evaluate_map(data, 0, 0, 1)['quantities']['installed_operating_thrust']['value'] == 100
    assert evaluate_map(data, 4000, 50, 1)['quantities']['installed_operating_thrust']['value'] == 40
    assert data == before

def test_single_node_axes_are_exact_coverage_only():
    data = example_operating_map()
    data.update(altitudes_m=[1000], speeds_m_s=[20], net_thrust_n=[[30]], fuel_flow_kg_s=[[0]])
    assert evaluate_map(data, 1000, 20, 1)['quantities']['installed_operating_thrust']['value'] == 30
    for altitude, speed in [(999, 20), (1000, 19), (1001, 21)]:
        row = evaluate_map(data, altitude, speed, 1)
        assert row == {'status': 'outside_declared_map', 'quantities': {}, 'interpolation': None}
    data.update(altitudes_m=[0, 1000], net_thrust_n=[[50], [30]], fuel_flow_kg_s=[[0.02], [0.01]])
    assert evaluate_map(data, 500, 20, 1)['quantities']['installed_operating_thrust']['value'] == 40

@pytest.mark.parametrize('change', ['bool_schema', 'extra_field', 'gross_basis', 'empty_source', 'empty_power', 'empty_axis', 'duplicate_node', 'reverse_axis', 'bool_node', 'nan_node', 'high_altitude', 'too_many_nodes', 'incomplete_matrix', 'extra_column', 'negative_thrust', 'bool_thrust', 'negative_flow', 'infinite_flow', 'reduction_one', 'negative_reduction'])
def test_map_rejects_malformed_and_ambiguous_inputs(change):
    data = example_operating_map()
    if change == 'bool_schema':
        data['schema_version'] = True
    elif change == 'extra_field':
        data['hidden_factor'] = 0.8
    elif change == 'gross_basis':
        data['basis'] = 'gross'
    elif change == 'empty_source':
        data['source'] = ' '
    elif change == 'empty_power':
        data['power_setting'] = ''
    elif change == 'empty_axis':
        data['altitudes_m'] = []
    elif change == 'duplicate_node':
        data['speeds_m_s'] = [0, 0]
    elif change == 'reverse_axis':
        data['speeds_m_s'] = [50, 0]
    elif change == 'bool_node':
        data['speeds_m_s'][0] = False
    elif change == 'nan_node':
        data['speeds_m_s'][0] = float('nan')
    elif change == 'high_altitude':
        data['altitudes_m'][1] = 20001
    elif change == 'too_many_nodes':
        data['altitudes_m'] = list(range(17))
    elif change == 'incomplete_matrix':
        data['net_thrust_n'].pop()
    elif change == 'extra_column':
        data['net_thrust_n'][0].append(4)
    elif change == 'negative_thrust':
        data['net_thrust_n'][0][0] = -1
    elif change == 'bool_thrust':
        data['net_thrust_n'][0][0] = True
    elif change == 'negative_flow':
        data['fuel_flow_kg_s'][0][0] = -0.1
    elif change == 'infinite_flow':
        data['fuel_flow_kg_s'][0][0] = float('inf')
    elif change == 'reduction_one':
        data['thrust_reduction_fraction'] = 1
    else:
        data['thrust_reduction_fraction'] = -0.1
    with pytest.raises(ValueError):
        validate_map(data)

def test_captured_case_thrust_fuel_duration_and_no_implicit_installation_losses(project):
    before = deepcopy(project)
    request = make_propulsion_request(project, confirm_budget=True)
    report = assess_propulsion(request)
    full, reserve = report['cases']
    assert full['operating']['quantities']['installed_operating_thrust']['value'] == 180
    assert reserve['operating']['quantities']['installed_operating_thrust']['value'] == 140
    assert full['operating']['quantities']['installed_fuel_flow']['value'] == pytest.approx(0.05)
    assert full['operating']['quantities']['constant_flow_fuel_duration']['value'] == pytest.approx(80)
    assert reserve['operating']['quantities']['constant_flow_fuel_duration']['value'] == pytest.approx(25)
    assert full['operating']['quantities']['operating_thrust_to_weight']['value'] == pytest.approx(180 / (24 * 9.80665))
    assert full['inertia_tensor_kg_m2'] is None
    assert report['operating_coverage'] == 'complete'
    extrema = report['sampled_operating_envelope']
    assert extrema['minimum_lower_operating_thrust_to_weight']['case_ids'] == [reserve['id']]
    assert extrema['maximum_installed_fuel_flow']['case_ids'] == [full['id']]
    assert extrema['minimum_constant_flow_fuel_duration']['quantity']['value'] == pytest.approx(25)
    assert full['quantities']['static_thrust_to_weight']['value'] != full['operating']['quantities']['operating_thrust_to_weight']['value']
    project['propulsion_operating']['configurations'].clear()
    assert assess_propulsion(request) == report
    assert before['aircraft'] == project['aircraft']

def test_missing_coverage_and_zero_flow_never_invent_duration_or_static_fallback(project):
    data = get_operating_map(project)
    data['altitudes_m'] = [0, 1000]
    data['fuel_flow_kg_s'] = [[0, 0], [0, 0]]
    report = assess_propulsion(make_propulsion_request(set_operating_map(project, data), confirm_budget=True))
    first, second = report['cases']
    assert report['operating_coverage'] == 'incomplete'
    assert first['operating']['fuel_duration_status'] == 'zero_declared_flow'
    assert 'constant_flow_fuel_duration' not in first['operating']['quantities']
    assert second['operating']['status'] == 'outside_declared_map' and (not second['operating']['quantities'])
    assert 'static_thrust_to_weight' in second['quantities']
    extrema = report['sampled_operating_envelope']
    assert extrema['minimum_constant_flow_fuel_duration']['status'] == 'unavailable'
    assert extrema['minimum_lower_operating_thrust_to_weight']['excluded_case_ids'] == [second['id']]

def test_map_editing_is_configuration_owned_and_identity_preserving(project):
    original = deepcopy(project)
    request = make_propulsion_request(project, confirm_budget=True)
    changed = add_configuration(project, 'Other', {})
    assert get_operating_map(changed, 'Other') is None
    changed = set_operating_map(changed, example_operating_map(), 'Other')
    assert compare_request(request, changed) == 'current'
    renamed = update_configuration(changed, 'Other', {}, new_name='Renamed')
    assert get_operating_map(renamed, 'Renamed') == example_operating_map()
    removed = remove_configuration(renamed, 'Renamed')
    assert len(removed['propulsion_operating']['configurations']) == 1
    removed = set_operating_map(removed, None)
    assert compare_request(request, removed) == 'operating_map_missing'
    assert project == original
    malformed = deepcopy(project)
    malformed['propulsion_operating']['configurations']['unknown'] = example_operating_map()
    with pytest.raises(ValueError, match='unknown configuration'):
        validate_project(malformed)

def test_jobs_verified_cache_invalidation_and_semantic_artifact_verification(project, tmp_path):
    workspace = ProjectWorkspace(tmp_path)
    try:
        first = workspace.submit_propulsion_cases(project, confirm_budget=True, use_cache=False)
        assert first.wait(30).to_document()['status'] == 'succeeded'
        expected = read_propulsion_run(first.directory)['report']
        cached = workspace.submit_propulsion_cases(project, confirm_budget=True)
        cached.wait(30)
        assert cached.snapshot()['cache_hit'] and read_propulsion_run(cached.directory)['report'] == expected
        data = get_operating_map(project)
        data['net_thrust_n'][0][0] += 1
        changed = set_operating_map(project, data)
        assert compare_request(first.request, changed) == 'stale'
        fresh = workspace.submit_propulsion_cases(changed, confirm_budget=True)
        fresh.wait(30)
        assert not fresh.snapshot()['cache_hit']
        report_path = first.directory / 'execution' / 'propulsion-cases.json'
        tampered = json.loads(report_path.read_text())
        tampered['cases'][0]['operating']['quantities']['installed_operating_thrust']['value'] = 999
        report_path.write_text(json.dumps(tampered))
        result_path = first.directory / 'result.json'
        result = json.loads(result_path.read_text())
        next((x for x in result['artifacts'] if Path(x['path']).name == report_path.name))['sha256'] = hashlib.sha256(report_path.read_bytes()).hexdigest()
        result_path.write_text(json.dumps(result))
        with pytest.raises(ValueError, match='disagrees'):
            read_propulsion_run(first.directory)
        retried = workspace.submit_propulsion_cases(project, confirm_budget=True)
        retried.wait(30)
        assert not retried.snapshot()['cache_hit']
        assert read_propulsion_run(retried.directory)['report'] == expected
    finally:
        workspace.close()

def test_cancellation_and_failure_are_isolated_and_not_reused(project, tmp_path, monkeypatch):
    workspace = ProjectWorkspace(tmp_path)
    entered, release = (Event(), Event())
    original = PropulsionCasesAdapter.execute_job

    def controlled(self, request, directory, context):
        entered.set()
        assert release.wait(15)
        return original(self, request, directory, context)
    monkeypatch.setattr(PropulsionCasesAdapter, 'execute_job', controlled)
    try:
        cancelled = workspace.submit_propulsion_cases(project, confirm_budget=True)
        assert entered.wait(15)
        cancelled.cancel()
        assert not workspace.ready_to_close()
        release.set()
        assert cancelled.wait(30).to_document()['status'] == 'cancelled'

        def failure(*args):
            raise ValueError('isolated fixture error')
        monkeypatch.setattr(PropulsionCasesAdapter, 'execute_job', failure)
        failed = workspace.submit_propulsion_cases(project, confirm_budget=True)
        assert failed.wait(30).to_document()['status'] == 'failed'
        monkeypatch.setattr(PropulsionCasesAdapter, 'execute_job', original)
        fresh = workspace.submit_propulsion_cases(project, confirm_budget=True)
        fresh.wait(30)
        assert fresh.snapshot()['status'] == 'succeeded' and (not fresh.snapshot()['cache_hit'])
    finally:
        release.set()
        workspace.close()
    with pytest.raises(RuntimeError, match='closed'):
        workspace.submit_propulsion_cases(project, confirm_budget=True)

def test_point_editor_roundtrip_and_incomplete_grid_rejection():
    data = example_operating_map()
    kwargs = dict(name=data['name'], source=data['source'], power_setting=data['power_setting'], reduction=data['thrust_reduction_fraction'])
    assert map_from_points(map_points(data), **kwargs) == data
    lines = map_points(data).splitlines()
    with pytest.raises(ValueError, match='rectangular'):
        map_from_points('\n'.join(lines[:-1]), **kwargs)
    with pytest.raises(ValueError, match='Duplicate'):
        map_from_points('\n'.join(lines + [lines[1]]), **kwargs)
    with pytest.raises(ValueError, match='headings'):
        map_from_points('thrust_n\n100', **kwargs)
