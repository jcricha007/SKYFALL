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
from redpoint.engineering.analysis_history import archive_analysis, saved_analysis
from redpoint.engineering.attitude_control import draft_control_definition, validate_control_definition, captured_control_request, assess_control, read_control_run, ControlAdapter, body_error_quaternion, control_command, actuator_torque
from redpoint.engineering.integrated.model import save_project, load_project
from redpoint.engineering.workspace import ProjectWorkspace

def definition():
    return draft_control_definition()

def test_quaternion_pd_signs_antipodes_and_body_reference():
    d = definition()
    state = np.array([1.0, 0, 0, 0, 0, 0, 0])
    raw, _ = control_command(state, d)
    assert raw[1] == pytest.approx(40 * math.sin(math.radians(5))) and raw[0] == raw[2] == 0
    d['target_orientation_wxyz'] = [-q for q in d['target_orientation_wxyz']]
    np.testing.assert_allclose(control_command(state, d)[0], raw, atol=1e-14)
    state[:4] *= -1
    np.testing.assert_allclose(control_command(state, d)[0], raw, atol=1e-14)
    np.testing.assert_allclose(body_error_quaternion([1, 0, 0, 0], [0, -1, 0, 0]), [0, 1, 0, 0])
    d['attitude_gain_nm'] = [0, 0, 0]
    state[4:] = [1, -2, 3]
    np.testing.assert_allclose(control_command(state, d)[0], [-20, 40, -60])

def test_declared_continuous_slew_ramp_and_independent_axes():
    a = np.array([0.0, 1.0, -0.5])
    target = np.array([1.0, -1.0, 1.0])
    slew = np.array([2.0, 1.0, 4.0])
    np.testing.assert_allclose(actuator_torque(a, target, slew, 0.25), [0.5, 0.75, 0.5])
    np.testing.assert_allclose(actuator_torque(a, target, slew, 3), target)

def test_default_closed_loop_reduces_error_and_honors_limits(source):
    d = definition()
    r = assess_control(captured_control_request(source[1], d, confirmed=True))
    assert r['numerics']['status'] == 'resolved'
    assert r['tracking']['final_attitude_error_rad'] < math.radians(1)
    assert r['tracking']['final_rate_norm_rad_s'] < math.radians(1)
    assert r['tracking']['status'] == 'met' and r['screening_status'] == 'met'
    assert r['numerics']['controller_updates'] == 100 and r['numerics']['coarse_steps'] == 400
    assert r['source_mass']['screening_status'] == 'attention' and r['engineering_validity'] == 'not_assessed'
    for s in r['samples']:
        assert np.all(abs(np.array(s['actuator_torque_nm'])) <= np.array(d['torque_limit_nm']) + 1e-12)
    for a, b in zip(r['samples'], r['samples'][1:]):
        dt = b['time_s'] - a['time_s']
        assert dt > 0
        assert np.all(abs(np.array(b['actuator_torque_nm']) - a['actuator_torque_nm']) <= np.array(d['torque_slew_limit_nm_s']) * dt + 1e-12)

def test_saturated_pitch_ramp_matches_independent_integrated_moment(source):
    d = definition()
    d.update(duration_s=1.0, controller_period_s=1.0, step_s=0.02, attitude_gain_nm=[100, 100, 100], torque_limit_nm=[0.1, 0.1, 0.1], torque_slew_limit_nm_s=[0.2, 0.2, 0.2])
    r = assess_control(captured_control_request(source[1], d, confirmed=True))
    last = r['samples'][-1]
    inertia = 22 / 3
    expected_rate = 0.075 / inertia
    angle = 7 / 240 / inertia
    assert r['actuator_activity']['magnitude_limited_updates'] == 1 and r['actuator_activity']['slew_active_updates'] == 1
    assert last['body_rate_rad_s'][1] == pytest.approx(expected_rate, abs=1e-12)
    assert last['orientation_wxyz'][2] == pytest.approx(math.sin(angle / 2), abs=1e-12)
    assert r['tracking']['status'] == 'not_met'

def test_sampling_period_is_not_changed_by_numerical_refinement(source):
    d = definition()
    d.update(duration_s=0.1, controller_period_s=0.04, step_s=0.02)
    a = assess_control(captured_control_request(source[1], d, confirmed=True))
    d['step_s'] = 0.01
    b = assess_control(captured_control_request(source[1], d, confirmed=True))
    assert [u['time_s'] for u in a['controller_updates']] == [0.0, 0.04, 0.08] == [u['time_s'] for u in b['controller_updates']]
    assert a['controller_updates'][-1]['hold_duration_s'] == pytest.approx(0.02)
    assert b['numerics']['controller_updates'] == 3
    assert b['numerics']['max_attitude_difference_rad'] <= a['numerics']['max_attitude_difference_rad'] + 1e-12

def test_full_tensor_response_and_zero_control_conservation(source, tmp_path):
    folder = modified_source(source, tmp_path, 'coupled')
    d = definition()
    d.update(duration_s=0.4, initial_body_rate_rad_s=[0.4, 0.8, 1.1], attitude_gain_nm=[0, 0, 0], rate_gain_nm_s_per_rad=[0, 0, 0])
    r = assess_control(captured_control_request(folder, d, confirmed=True))
    samples = r['samples']
    first = samples[0]
    assert abs(r['source_mass']['mass_properties']['inertia_tensor_kg_m2'][0][1]) > 0.01
    assert max((abs(s['rotational_energy_j'] - first['rotational_energy_j']) for s in samples)) < 1e-08
    assert max((math.dist(s['reference_angular_momentum_kg_m2_s'], first['reference_angular_momentum_kg_m2_s']) for s in samples)) < 1e-08

def test_unresolved_numerics_do_not_claim_terminal_success(source):
    d = definition()
    d.update(duration_s=0.1, controller_period_s=0.1, step_s=0.1, initial_body_rate_rad_s=[10, 0, 0], attitude_gain_nm=[0, 0, 0], rate_gain_nm_s_per_rad=[0, 0, 0], terminal_attitude_tolerance_rad=math.pi, terminal_rate_tolerance_rad_s=100)
    r = assess_control(captured_control_request(source[1], d, confirmed=True))
    assert r['numerics']['status'] == 'unresolved' and r['tracking']['status'] == 'not_assessed' and (r['screening_status'] == 'attention')

@pytest.mark.parametrize('kind', ['schema', 'quat', 'target', 'frame', 'reference', 'bool_gain', 'negative_gain', 'zero_limit', 'initial_limit', 'nan', 'duration', 'ticks', 'steps', 'period', 'tolerance', 'extra'])
def test_invalid_definitions_rejected(kind):
    d = definition()
    if kind == 'schema':
        d['schema_version'] = True
    elif kind == 'quat':
        d['initial_orientation_wxyz'] = [0, 0, 0, 0]
    elif kind == 'target':
        d['target_orientation_wxyz'] = [True, 0, 0, 0]
    elif kind == 'frame':
        d['moment_frame'] = 'geometry_aru'
    elif kind == 'reference':
        d['moment_reference'] = 'gimbal'
    elif kind == 'bool_gain':
        d['attitude_gain_nm'][0] = True
    elif kind == 'negative_gain':
        d['rate_gain_nm_s_per_rad'][0] = -1
    elif kind == 'zero_limit':
        d['torque_slew_limit_nm_s'][1] = 0
    elif kind == 'initial_limit':
        d['initial_actuator_torque_nm'][0] = 6
    elif kind == 'nan':
        d['disturbance_moment_nm'][0] = float('nan')
    elif kind == 'duration':
        d['duration_s'] = 11
    elif kind == 'ticks':
        d['controller_period_s'] = 0.001
        d['step_s'] = 0.001
    elif kind == 'steps':
        d['step_s'] = 1e-05
    elif kind == 'period':
        d['controller_period_s'] = 2
    elif kind == 'tolerance':
        d['torque_tolerance_nm'] = 0
    elif kind == 'extra':
        d['auto_gain_tune'] = True
    with pytest.raises(ValueError):
        validate_control_definition(d)

def test_capture_confirmation_context_and_cancellation(source):
    from redpoint.engineering.jobs import JobCancelled
    with pytest.raises(ValueError, match='Confirm'):
        captured_control_request(source[1], definition())
    req = captured_control_request(source[1], definition(), confirmed=True)
    doc = req.to_document()
    doc['geometry']['curves'][0]['points'][0][0] += 0.01
    with pytest.raises(ValueError, match='context differs'):
        assess_control(AnalysisRequest.from_document(doc))

    class Context:
        checks = 0

        def checkpoint(self):
            self.checks += 1
            if self.checks == 10:
                raise JobCancelled('mid-control')

        def progress(self, *args):
            pass
    with pytest.raises(JobCancelled, match='mid-control'):
        assess_control(req, context=Context())

@pytest.mark.parametrize('kind', ['report', 'csv', 'source'])
def test_resealed_semantic_corruption_rejected(source, tmp_path, kind):
    d = definition()
    d['duration_s'] = 0.1
    req = captured_control_request(source[1], d, confirmed=True)
    if kind == 'source':
        doc = req.to_document()
        doc['settings']['source_mass']['pins']['request.json'] = '0' * 64
        with pytest.raises(ValueError):
            assess_control(AnalysisRequest.from_document(doc))
        return
    run = tmp_path / 'run'
    execute_adapter(ControlAdapter(), req, run)
    path = run / ('attitude-control.json' if kind == 'report' else 'attitude-control.csv')
    if kind == 'report':
        report = json.loads(path.read_text())
        report['samples'][-1]['actuator_torque_nm'][1] += 0.1
        path.write_text(json.dumps(report))
    else:
        path.write_text('wrong\n')
    result = json.loads((run / 'result.json').read_text())
    for a in result['artifacts']:
        if a['path'] == path.name:
            a['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    (run / 'result.json').write_text(json.dumps(result))
    with pytest.raises(ValueError, match='semantics'):
        read_control_run(run)

def test_controller_clock_has_no_spurious_zero_length_final_tick(source):
    d = definition()
    d.update(duration_s=0.07, controller_period_s=0.01, step_s=0.01)
    r = assess_control(captured_control_request(source[1], d, confirmed=True))
    assert len(r['controller_updates']) == 7 and all((u['hold_duration_s'] > 0 for u in r['controller_updates']))
    assert r['samples'][-1]['time_s'] == 0.07 and len(r['samples']) == 8
    assert all((b['time_s'] > a['time_s'] for a, b in zip(r['samples'], r['samples'][1:])))

def test_disturbance_is_external_to_actuator_limits(source):
    d = definition()
    d.update(duration_s=0.1, attitude_gain_nm=[0, 0, 0], rate_gain_nm_s_per_rad=[0, 0, 0], torque_limit_nm=[0.001, 0.001, 0.001], disturbance_moment_nm=[0, 1, 0])
    r = assess_control(captured_control_request(source[1], d, confirmed=True))
    last = r['samples'][-1]
    assert last['actuator_torque_nm'] == [0, 0, 0]
    assert last['body_rate_rad_s'][1] == pytest.approx(0.1 / (22 / 3), abs=1e-13)
    assert last['orientation_wxyz'][2] == pytest.approx(math.sin(0.5 * 0.1 ** 2 / (22 / 3) / 2), abs=1e-13)

def test_nonidentity_error_is_resolved_in_current_body_axes():
    s = math.sqrt(0.5)
    angle = 0.2
    current = [s, 0, s, 0]
    target = [s * math.cos(angle / 2), s * math.sin(angle / 2), s * math.cos(angle / 2), -s * math.sin(angle / 2)]
    np.testing.assert_allclose(body_error_quaternion(current, target), [math.cos(angle / 2), math.sin(angle / 2), 0, 0], atol=1e-14)
