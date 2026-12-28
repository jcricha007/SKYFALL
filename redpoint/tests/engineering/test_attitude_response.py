# Numerical regression cases migrated from PRISM at 0db8e38.
from copy import deepcopy
import hashlib
import json
import math
import shutil
import numpy as np
import pytest
from test_tvc_assessment import source, modified_source
from redpoint.engineering.analysis_adapters import execute_adapter
from redpoint.engineering.analysis_contracts import AnalysisRequest
from redpoint.engineering.analysis_history import archive_analysis, saved_analysis, compare_request
from redpoint.engineering.attitude_response import draft_attitude_definition, validate_attitude_definition, captured_attitude_request, assess_attitude, read_attitude_run, AttitudeAdapter, angular_acceleration, quaternion_derivative
from redpoint.engineering.com_layout import Component, layout_document
from redpoint.engineering.mass_sizing import make_sizing_request, MassSizingAdapter
from redpoint.engineering.integrated.model import new_project, save_project, load_project
from redpoint.engineering.workspace import ProjectWorkspace

def definition():
    return draft_attitude_definition()

def test_euler_acceleration_retains_off_diagonal_and_gyroscopic_terms():
    tensor = np.array([[3.0, 1, 0], [1, 2, 0], [0, 0, 4]])
    np.testing.assert_allclose(angular_acceleration(tensor, [1, 2, 3], [4, 5, 6]), [-2.4, 2.2, 2.75], atol=1e-14)
    np.testing.assert_allclose(quaternion_derivative([math.sqrt(0.5), 0, math.sqrt(0.5), 0], [2, 0, 0]), [0, math.sqrt(0.5), 0, -math.sqrt(0.5)])

def test_rest_to_rest_pitch_matches_independent_exact_solution(source):
    d = definition()
    report = assess_attitude(captured_attitude_request(source[1], d, confirmed=True))
    last = report['samples'][-1]
    angle = 1 / (4 * (22 / 3))
    np.testing.assert_allclose(last['body_rate_rad_s'], [0, 0, 0], atol=1e-13)
    np.testing.assert_allclose(last['orientation_wxyz'], [math.cos(angle / 2), 0, math.sin(angle / 2), 0], atol=1e-12)
    assert report['numerics']['status'] == 'resolved' and report['numerics']['coarse_steps'] == 100
    assert not report['conservation']['applicable'] and report['conservation']['max_absolute_energy_drift_j'] is None
    assert report['quantities']['final_body_rate']['unit'] == 'rad/s' and report['quantities']['final_rotational_energy']['unit'] == 'J'
    assert report['source_mass']['screening_status'] == 'attention' and report['engineering_validity'] == 'not_assessed'

def test_boundary_splitting_prevents_moment_smearing(source):
    d = definition()
    d['step_s'] = 0.03
    d['segments'] = [{'duration_s': 0.1, 'moment_nm': [0, 1, 0]}, {'duration_s': 0.07, 'moment_nm': [0, -2, 0]}]
    r = assess_attitude(captured_attitude_request(source[1], d, confirmed=True))
    samples = r['samples']
    last = samples[-1]
    expected_rate = (0.1 - 2 * 0.07) / (22 / 3)
    expected_angle = (0.5 * 0.1 ** 2 + 0.1 * 0.07 - 0.07 ** 2) / (22 / 3)
    assert any((s['time_s'] == 0.1 for s in samples)) and last['time_s'] == pytest.approx(0.17)
    assert last['body_rate_rad_s'][1] == pytest.approx(expected_rate, abs=1e-13)
    assert last['orientation_wxyz'][2] == pytest.approx(math.sin(expected_angle / 2), abs=1e-12)

def test_full_tensor_torque_free_conserves_reference_momentum_and_energy(source, tmp_path):
    folder = modified_source(source, tmp_path, 'coupled')
    d = definition()
    d['initial_body_rate_rad_s'] = [0.4, 0.8, 1.1]
    d['segments'] = [{'duration_s': 1.0, 'moment_nm': [0, 0, 0]}]
    r = assess_attitude(captured_attitude_request(folder, d, confirmed=True))
    assert abs(r['source_mass']['mass_properties']['inertia_tensor_kg_m2'][0][1]) > 0.01
    assert r['conservation']['applicable'] and r['conservation']['max_absolute_energy_drift_j'] < 1e-08
    assert r['conservation']['max_reference_momentum_vector_drift_kg_m2_s'] < 1e-08
    assert r['numerics']['status'] == 'resolved'
    assert r['samples'][-1]['body_rate_rad_s'] != d['initial_body_rate_rad_s']
    assert max((abs(np.linalg.norm(s['orientation_wxyz']) - 1) for s in r['samples'])) < 1e-14

def test_spherical_free_spin_nonidentity_quaternion_and_antipodes(tmp_path):
    p = new_project()
    layout = tmp_path / 'sphere.json'
    layout.write_text(json.dumps(layout_document([Component('sphere', 'sphere', [0, 0, 0], dims={'radius': 1}, mass_mode='direct', mass_direct=2)], [-2, 0, 0])))
    p['mass_properties']['layout_file'] = str(layout)
    folder = tmp_path / 'mass'
    execute_adapter(MassSizingAdapter(), make_sizing_request(p, mass_basis='layout', confirm_layout_body_frame=True), folder)
    d = definition()
    d['initial_orientation_wxyz'] = [math.sqrt(0.5), 0, math.sqrt(0.5), 0]
    d['initial_body_rate_rad_s'] = [1, 0, 0]
    d['segments'] = [{'duration_s': 1.0, 'moment_nm': [0, 0, 0]}]
    a = assess_attitude(captured_attitude_request(folder, d, confirmed=True))
    s = math.sqrt(0.5)
    expected = [s * math.cos(0.5), s * math.sin(0.5), s * math.cos(0.5), -s * math.sin(0.5)]
    np.testing.assert_allclose(a['samples'][-1]['orientation_wxyz'], expected, atol=1e-11)
    d['initial_orientation_wxyz'] = [-v for v in d['initial_orientation_wxyz']]
    b = assess_attitude(captured_attitude_request(folder, d, confirmed=True))
    np.testing.assert_allclose(a['samples'][-1]['orientation_wxyz'], -np.array(b['samples'][-1]['orientation_wxyz']), atol=1e-14)

def test_coarse_spin_is_explicitly_unresolved(source):
    d = definition()
    d['initial_body_rate_rad_s'] = [10, 0, 0]
    d['step_s'] = 0.1
    d['segments'] = [{'duration_s': 1, 'moment_nm': [0, 0, 0]}]
    report = assess_attitude(captured_attitude_request(source[1], d, confirmed=True))
    assert report['numerics']['status'] == 'unresolved' and report['screening_status'] == 'attention'
    assert report['numerics']['max_step_rotation_rad'] > 0.25
    assert any(('diagnostic only' in w for w in report['warnings']))

@pytest.mark.parametrize('mutation', ['schema', 'quaternion', 'rate_bool', 'moment_frame', 'reference', 'negative_time', 'empty', 'bool_moment', 'nan', 'unknown', 'too_many_steps', 'too_many_segments', 'duration', 'tolerance', 'step'])
def test_definition_guards(mutation):
    d = definition()
    if mutation == 'schema':
        d['schema_version'] = True
    elif mutation == 'quaternion':
        d['initial_orientation_wxyz'] = [2, 0, 0, 0]
    elif mutation == 'rate_bool':
        d['initial_body_rate_rad_s'] = [True, 0, 0]
    elif mutation == 'moment_frame':
        d['moment_frame'] = 'geometry_aru'
    elif mutation == 'reference':
        d['moment_reference'] = 'gimbal'
    elif mutation == 'negative_time':
        d['segments'][0]['duration_s'] = -1
    elif mutation == 'empty':
        d['segments'] = []
    elif mutation == 'bool_moment':
        d['segments'][0]['moment_nm'][1] = True
    elif mutation == 'nan':
        d['step_s'] = float('nan')
    elif mutation == 'unknown':
        d['gimbal_torque'] = 1
    elif mutation == 'too_many_steps':
        d['step_s'] = 1e-06
    elif mutation == 'too_many_segments':
        d['segments'] *= 17
    elif mutation == 'duration':
        d['segments'][0]['duration_s'] = 31
    elif mutation == 'tolerance':
        d['attitude_tolerance_rad'] = 0
    elif mutation == 'step':
        d['step_s'] = 1e-08
    with pytest.raises(ValueError):
        validate_attitude_definition(d)

def test_source_guards_confirmation_and_no_ui_thread_integration(source, tmp_path, monkeypatch):
    with pytest.raises(ValueError, match='Confirm'):
        captured_attitude_request(source[1], definition())
    folder = tmp_path / 'design'
    execute_adapter(MassSizingAdapter(), make_sizing_request(source[0]), folder)
    with pytest.raises(ValueError, match='layout tensor'):
        captured_attitude_request(folder, definition(), confirmed=True)
    monkeypatch.setattr('redpoint.engineering.attitude_response.assess_attitude', lambda *a, **kw: pytest.fail('Capture must not integrate'))
    captured_attitude_request(source[1], definition(), confirmed=True)

@pytest.mark.parametrize('target', ['outer', 'report', 'csv', 'source'])
def test_resealed_semantic_corruption_rejected(source, tmp_path, target):
    request = captured_attitude_request(source[1], definition(), confirmed=True)
    if target == 'outer':
        doc = request.to_document()
        doc['geometry']['curves'][0]['points'][0][0] += 0.01
        with pytest.raises(ValueError, match='context differs'):
            assess_attitude(AnalysisRequest.from_document(doc))
        return
    if target == 'source':
        doc = request.to_document()
        doc['settings']['source_mass']['pins']['request.json'] = '0' * 64
        with pytest.raises(ValueError):
            assess_attitude(AnalysisRequest.from_document(doc))
        return
    root = tmp_path / 'run'
    execute_adapter(AttitudeAdapter(), request, root)
    path = root / ('attitude-response.json' if target == 'report' else 'attitude-response.csv')
    if target == 'report':
        report = json.loads(path.read_text())
        report['samples'][-1]['body_rate_rad_s'][0] += 0.1
        path.write_text(json.dumps(report))
    else:
        path.write_text('wrong\n')
    result = json.loads((root / 'result.json').read_text())
    for artifact in result['artifacts']:
        if artifact['path'] == path.name:
            artifact['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    (root / 'result.json').write_text(json.dumps(result))
    with pytest.raises(ValueError, match='semantics'):
        read_attitude_run(root)

def test_refinement_changes_diagnostic_without_asserting_physical_validation(source, tmp_path):
    folder = modified_source(source, tmp_path, 'coupled')
    d = definition()
    d['initial_body_rate_rad_s'] = [1, 2, 3]
    d['segments'] = [{'duration_s': 1.0, 'moment_nm': [0, 0, 0]}]
    d['step_s'] = 0.1
    coarse = assess_attitude(captured_attitude_request(folder, d, confirmed=True))
    d['step_s'] = 0.02
    fine = assess_attitude(captured_attitude_request(folder, d, confirmed=True))
    assert fine['numerics']['max_rate_difference_rad_s'] < coarse['numerics']['max_rate_difference_rad_s'] / 100
    assert fine['numerics']['max_attitude_difference_rad'] < coarse['numerics']['max_attitude_difference_rad'] / 100
    assert coarse['numerics']['status'] == 'unresolved' and fine['numerics']['status'] == 'resolved'
    assert fine['engineering_validity'] == 'not_assessed'

def test_cooperative_cancellation_during_integration(source):
    from redpoint.engineering.jobs import JobCancelled

    class Context:
        checks = 0

        def checkpoint(self):
            self.checks += 1
            if self.checks == 15:
                raise JobCancelled('test mid-integration')

        def progress(self, *args):
            pass
    context = Context()
    with pytest.raises(JobCancelled, match='mid-integration'):
        assess_attitude(captured_attitude_request(source[1], definition(), confirmed=True), context=context)
    assert context.checks == 15

def test_actual_integrator_initial_acceleration_matches_rotated_box_tensor(source, tmp_path):
    folder = modified_source(source, tmp_path, 'coupled')
    d = definition()
    d['initial_body_rate_rad_s'] = [1, 2, 3]
    d['segments'] = [{'duration_s': 1e-06, 'moment_nm': [4, 5, 6]}]
    d['step_s'] = 1e-06
    report = assess_attitude(captured_attitude_request(folder, d, confirmed=True))
    a = 101 / 24
    b = math.sqrt(3) / 8
    c = 179 / 24
    z = 17 / 3
    hx = a + 2 * b
    hy = b + 2 * c
    hz = 3 * z
    bx = 4 - (2 * hz - 3 * hy)
    by = 5 - (3 * hx - hz)
    bz = 6 - (hy - 2 * hx)
    expected = [(c * bx - b * by) / (a * c - b * b), (-b * bx + a * by) / (a * c - b * b), bz / z]
    actual = (np.array(report['samples'][-1]['body_rate_rad_s']) - d['initial_body_rate_rad_s']) / 1e-06
    np.testing.assert_allclose(actual, expected, atol=1e-05, rtol=0)

def test_retained_named_configuration_survives_its_removal(source, tmp_path):
    from redpoint.engineering.aircraft import add_configuration
    p = add_configuration(source[0], 'Captured variant', {})
    folder = tmp_path / 'variant'
    execute_adapter(MassSizingAdapter(), make_sizing_request(p, configuration='Captured variant', mass_basis='layout', confirm_layout_body_frame=True), folder)
    run = tmp_path / 'response'
    execute_adapter(AttitudeAdapter(), captured_attitude_request(folder, definition(), confirmed=True), run)
    path = save_project(p, tmp_path / 'variant.prism')
    p, identifier = archive_analysis(p, path, run)
    p['design_configurations']['items'] = p['design_configurations']['items'][:1]
    saved = saved_analysis(p, path, identifier)
    assert saved['comparison'] == 'historical_capture' and read_attitude_run(saved['directory'])['report']['configuration']['name'] == 'Captured variant'
