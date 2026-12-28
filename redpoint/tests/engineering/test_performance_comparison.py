# Numerical regression cases migrated from PRISM at 0db8e38.
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil
from uuid import uuid4
import pytest
from redpoint.engineering.aircraft import add_configuration
from redpoint.engineering.analysis_contracts import AnalysisRequest
from redpoint.engineering.analysis_history import archive_analysis, saved_analysis, compare_request
from redpoint.engineering.integrated.model import new_project, save_project
from redpoint.engineering.mass_cases import get_budget, set_budget
from legacy_fixtures import example_budget
from redpoint.engineering.mission_performance import set_mission_plan
from redpoint.engineering.performance_cases import get_aero_definition, set_aero_definition, draft_aero_definition
from redpoint.engineering.performance_comparison import capture_run, verify_capture, make_comparison_request, assess_comparison, quantity_delta, read_comparison_run, PerformanceComparisonAdapter
from legacy_fixtures import example_operating_map
from redpoint.engineering.propulsion_operating import set_operating_map
from redpoint.engineering.workspace import ProjectWorkspace

@pytest.fixture
def sources(tmp_path):
    p = new_project()
    b = example_budget(p)
    for case in b['cases']:
        case.update(speed_m_s=40.0, load_factor=1.0)
    p = set_budget(p, b)
    p = set_operating_map(p, example_operating_map())
    p = set_aero_definition(p, draft_aero_definition(p))
    workspace = ProjectWorkspace(tmp_path / 'jobs')

    def submit(project, kind='cases', configuration='baseline'):
        method = workspace.submit_performance_cases if kind == 'cases' else workspace.submit_mission
        job = method(project, configuration=configuration, confirm_inputs=True, use_cache=False)
        assert job.wait(30).to_document()['status'] == 'succeeded'
        return job
    left = submit(p)
    yield (p, workspace, left, submit)
    workspace.close()

def test_same_sources_and_independent_signed_drag_delta(sources):
    p, w, left, submit = sources
    same = assess_comparison(make_comparison_request(left.directory, left.directory))
    assert same['comparison'] == 'same' and same['inputs_match'] and (same['counts']['same'] == 2)
    model = get_aero_definition(p)
    model['zero_lift_drag_coefficient'] += 0.01
    right = submit(set_aero_definition(p, model))
    report = assess_comparison(make_comparison_request(left.directory, right.directory))
    assert report['comparison'] == 'different' and (not report['inputs_match'])
    row = report['rows'][0]
    area = report['left']['reference_geometry']['area_m2']
    pressure = 0.5 * (101325 / (287.05287 * 288.15)) * 40 ** 2
    assert row['conditions_match'] and row['delta_basis'] == 'matched_conditions'
    assert row['quantity_deltas']['allowed_drag']['quantity']['value'] == pytest.approx(pressure * area * 0.01)
    assert row['quantity_deltas']['lower_thrust_margin']['quantity']['value'] == pytest.approx(-pressure * area * 0.01)
    reverse = assess_comparison(make_comparison_request(right.directory, left.directory))
    assert reverse['rows'][0]['quantity_deltas']['allowed_drag']['quantity']['value'] == pytest.approx(-pressure * area * 0.01)

def test_stable_ids_handle_reordering_names_unmatched_and_changed_conditions(sources):
    p, w, left, submit = sources
    b = get_budget(p)
    b['cases'].reverse()
    b['cases'][0]['name'] = 'Renamed captured case'
    b['cases'][0]['speed_m_s'] = 45.0
    right = submit(set_budget(p, b))
    r = assess_comparison(make_comparison_request(left.directory, right.directory))
    assert r['quantities']['matched_row_count']['value'] == 2
    row = next((x for x in r['rows'] if x['id'] == b['cases'][0]['id']))
    assert row['right']['name'] == 'Renamed captured case' and (not row['conditions_match'])
    assert row['delta_basis'] == 'captured_scenario_difference'
    b['cases'][0]['id'] = str(uuid4())
    right = submit(set_budget(p, b))
    r = assess_comparison(make_comparison_request(left.directory, right.directory))
    assert r['comparison'] == 'incomplete' and r['counts']['left_only'] == r['counts']['right_only'] == 1
    assert all((d['reason'] == 'row_alignment_changed' for d in r['summary_deltas'].values()))

def test_cross_configuration_area_change_suppresses_coefficients_but_keeps_forces(sources):
    p, w, left, submit = sources
    q = add_configuration(p, 'Variant', {'wing.area_m2': 1.0})
    q = set_budget(q, get_budget(p), 'Variant')
    q = set_operating_map(q, example_operating_map(), 'Variant')
    q = set_aero_definition(q, draft_aero_definition(q, 'Variant'), 'Variant')
    right = submit(q, configuration='Variant')
    r = assess_comparison(make_comparison_request(left.directory, right.directory))
    assert r['left']['configuration']['id'] != r['right']['configuration']['id']
    assert r['left']['reference_geometry']['area_m2'] != r['right']['reference_geometry']['area_m2']
    d = r['rows'][0]['quantity_deltas']
    assert d['total_drag_coefficient']['reason'] == 'reference_basis_changed'
    assert d['allowed_drag']['status'] == 'compared'

def test_aero_only_sources_do_not_invent_margin_or_complete_coverage(sources):
    p, w, left, submit = sources
    no_map = submit(set_operating_map(p, None))
    r = assess_comparison(make_comparison_request(no_map.directory, no_map.directory))
    assert r['comparison'] == 'incomplete' and r['inputs_match']
    assert r['rows'][0]['quantity_deltas']['allowed_drag']['status'] == 'compared'
    assert r['rows'][0]['quantity_deltas']['lower_thrust_margin']['reason'] == 'quantity_missing'
    assert all((d['reason'] == 'partial_source_coverage' for d in r['summary_deltas'].values()))

@pytest.mark.parametrize('left,right,reason', [(None, {'value': 1, 'unit': 'N'}, 'quantity_missing'), ({'value': 1, 'unit': 'N'}, {'value': 1, 'unit': 'kg'}, 'unit_or_frame_mismatch'), ({'value': [1, 2, 3], 'unit': 'm', 'frame': 'body_frd'}, {'value': [1, 2, 3], 'unit': 'm', 'frame': 'geometry_aru'}, 'unit_or_frame_mismatch'), ({'value': 1, 'unit': '1'}, {'value': [1, 2, 3], 'unit': '1'}, 'shape_mismatch'), ({'value': -1e+308, 'unit': 'N'}, {'value': 1e+308, 'unit': 'N'}, 'numeric_overflow')])
def test_delta_boundaries_never_make_missing_values_zero(left, right, reason):
    assert quantity_delta(left, right) == {'status': 'not_comparable', 'reason': reason}

def test_vector_deltas_preserve_frame():
    a = {'value': [1, 2, 3], 'unit': 'm', 'frame': 'body_frd'}
    b = {**a, 'value': [2, 0, 4]}
    assert quantity_delta(a, b)['quantity'] == {**a, 'value': [1, -2, 1]}

@pytest.mark.parametrize('change', ['pin', 'csv_repin', 'extra', 'duplicate', 'path', 'schema'])
def test_embedded_capture_validation_and_semantic_corruption(sources, change):
    p, w, left, submit = sources
    c = capture_run(left.directory)
    if change == 'pin':
        c['pins']['request.json'] = '0' * 64
    elif change == 'csv_repin':
        name = next((x for x in c['files'] if x.endswith('.csv')))
        c['files'][name] += 'corruption\n'
        c['pins'][name] = hashlib.sha256(c['files'][name].encode()).hexdigest()
        result = json.loads(c['files']['result.json'])
        next((x for x in result['artifacts'] if x['path'] == name))['sha256'] = c['pins'][name]
        c['files']['result.json'] = json.dumps(result)
        c['pins']['result.json'] = hashlib.sha256(c['files']['result.json'].encode()).hexdigest()
    elif change == 'extra':
        c['extra'] = 1
    elif change == 'duplicate':
        c['files']['request.json'] = '{"schema_version":1,' + c['files']['request.json'][1:]
        c['pins']['request.json'] = hashlib.sha256(c['files']['request.json'].encode()).hexdigest()
    elif change == 'path':
        name = next((x for x in c['files'] if x.endswith('.csv')))
        c['files']['../outside'] = c['files'].pop(name)
        c['pins']['../outside'] = c['pins'].pop(name)
    else:
        c['schema_version'] = True
    with pytest.raises(ValueError):
        verify_capture(c)

def test_captured_comparison_needs_no_original_folders_or_live_geometry(sources, tmp_path, monkeypatch):
    p, w, left, submit = sources
    c = capture_run(left.directory)
    request = make_comparison_request(c, c)
    shutil.rmtree(left.directory)
    from redpoint.engineering.integrated import geometry
    monkeypatch.setattr(geometry, 'build_aircraft_geometry', lambda *a, **k: (_ for _ in ()).throw(AssertionError('live geometry invoked')))
    report = assess_comparison(request)
    assert report['comparison'] == 'same'
    job = w.submit_performance_comparison(c, c)
    assert job.wait(30).to_document()['status'] == 'succeeded'
    assert read_comparison_run(job.directory)['report'] == report

@pytest.mark.parametrize('artifact', ['performance-comparison.json', 'performance-comparison.csv'])
def test_cache_and_repinned_comparison_corruption(sources, artifact):
    p, w, left, submit = sources
    c = capture_run(left.directory)
    a = w.submit_performance_comparison(c, c)
    assert a.wait(30).to_document()['status'] == 'succeeded'
    b = w.submit_performance_comparison(c, c)
    b.wait(30)
    assert b.snapshot()['cache_hit']
    path = a.directory / 'execution' / artifact
    if artifact.endswith('.json'):
        report = json.loads(path.read_text())
        report['rows'][0]['conditions_match'] = False
        path.write_text(json.dumps(report))
    else:
        path.write_bytes(path.read_bytes() + b'corrupt')
    result_path = a.directory / 'result.json'
    result = json.loads(result_path.read_text())
    next((x for x in result['artifacts'] if Path(x['path']).name == artifact))['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    result_path.write_text(json.dumps(result))
    with pytest.raises(ValueError, match='disagrees'):
        read_comparison_run(a.directory)
    other = json.loads((b.directory / 'result.json').read_text())
    name = next((x['path'] for x in other['artifacts'] if Path(x['path']).name == artifact))
    (b.directory / name).write_bytes(b'corrupt')
    retry = w.submit_performance_comparison(c, c)
    retry.wait(30)
    assert not retry.snapshot()['cache_hit']

def test_retained_comparison_is_historical_after_live_edits_and_config_deletion(sources, tmp_path):
    p, w, left, submit = sources
    job = w.submit_performance_comparison(left.directory, left.directory)
    job.wait(30)
    path = save_project(p, tmp_path / 'project.prism')
    p, identifier = archive_analysis(p, path, job.directory)
    assert saved_analysis(p, path, identifier)['comparison'] == 'historical_capture'
    p['wing']['area_m2'] *= 1.1
    assert compare_request(job.request, p) == 'historical_capture'
    assert read_comparison_run(saved_analysis(p, path, identifier)['directory'])['report']['comparison'] == 'same'

def test_outer_context_cannot_claim_another_geometry(sources):
    p, w, left, submit = sources
    doc = make_comparison_request(left.directory, left.directory).to_document()
    doc['aircraft']['references']['area_m2'] *= 2
    with pytest.raises(ValueError, match='context'):
        assess_comparison(AnalysisRequest.from_document(doc))

def test_comparison_cancellation_is_cooperative(sources):
    from redpoint.engineering.jobs import JobCancelled
    p, w, left, submit = sources
    request = make_comparison_request(left.directory, left.directory)
    seen = []

    def checkpoint(progress, message):
        seen.append(progress)
        if progress >= 0.6:
            raise JobCancelled('Synthetic cancellation')
    with pytest.raises(JobCancelled):
        assess_comparison(request, checkpoint=checkpoint)
    assert seen == sorted(seen)
