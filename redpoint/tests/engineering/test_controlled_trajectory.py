# Numerical regression cases migrated from PRISM at 0db8e38.
from copy import deepcopy
import hashlib
import json
import math
import numpy as np
import pytest
from test_tvc_assessment import source, modified_source
from redpoint.engineering.analysis_adapters import execute_adapter
from redpoint.engineering.attitude_control import draft_control_definition, captured_control_request, assess_control
from redpoint.engineering.controlled_trajectory import draft_controlled_trajectory_definition, point_load_definition
from redpoint.engineering.six_dof import captured_six_dof_request, assess_six_dof, validate_six_dof_definition, SixDOFAdapter, read_six_dof_run

def definition(duration=0.4):
    d = draft_controlled_trajectory_definition()
    d['segments'][0]['duration_s'] = duration
    return d

def run(source, d):
    return assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True))

def test_controller_rotation_matches_existing_attitude_plant_and_translation_is_ballistic(source):
    d = definition(1.0)
    d['initial_velocity_ned_m_s'] = [2, 3, -1]
    report = run(source, d)
    old = draft_control_definition()
    old['duration_s'] = 1.0
    reference = assess_control(captured_control_request(source[1], old, confirmed=True))
    np.testing.assert_allclose(report['samples'][-1]['orientation_wxyz'], reference['samples'][-1]['orientation_wxyz'], atol=1e-12)
    np.testing.assert_allclose(report['samples'][-1]['body_rate_rad_s'], reference['samples'][-1]['body_rate_rad_s'], atol=1e-12)
    np.testing.assert_allclose(report['samples'][-1]['cg_position_ned_m'], [2, 3, -1 + 0.5 * d['gravity_m_s2']], atol=1e-12)
    assert report['controller_updates'][0]['raw_command_nm'] == reference['controller_updates'][0]['raw_command_nm']
    assert report['numerics']['status'] == 'resolved' and report['model_version'] == 3

def test_analytic_ramp_completion_is_split_and_no_position_controller_is_invented(source):
    d = definition(0.8)
    d.update(gravity_m_s2=0, step_s=0.13, initial_velocity_ned_m_s=[0, 0, 0])
    c = d['attitude_control']
    c.update(controller_period_s=1.0, attitude_gain_nm=[0, 0, 0], rate_gain_nm_s_per_rad=[0, 0, 0], initial_actuator_torque_nm=[0, 0, 1], torque_slew_limit_nm_s=[2, 2, 2])
    report = run(source, d)
    last = report['samples'][-1]
    inertia = 17 / 3
    theta = (1 / 12 + 0.25 * (0.8 - 0.5)) / inertia
    np.testing.assert_allclose(last['body_rate_rad_s'], [0, 0, 0.25 / inertia], atol=1e-12)
    np.testing.assert_allclose(last['orientation_wxyz'], [math.cos(theta / 2), 0, 0, math.sin(theta / 2)], atol=2e-09)
    assert last['actuator_torque_nm'] == [0, 0, 0] and last['cg_position_ned_m'] == [0, 0, 0]
    assert report['numerics']['coarse_internal_steps'] > report['numerics']['coarse_steps']
    assert not report['conservation']['mechanical_energy_applicable']

def test_body_force_rotates_with_closed_loop_attitude_and_cg_moment_is_added_once(source):
    d = definition(1.0)
    d.update(gravity_m_s2=0, initial_velocity_ned_m_s=[0, 0, 0])
    c = d['attitude_control']
    c['target_orientation_wxyz'] = [math.cos(0.2), 0, 0, math.sin(0.2)]
    d['segments'][0]['loads'] = [{'id': 'thrust', 'force_body_n': [4, 0, 0], 'point_body_m': [0, 0, 0]}]
    report = run(source, d)
    last = report['samples'][-1]
    assert last['cg_position_ned_m'][1] > 0.001 and last['orientation_wxyz'][3] > 0
    for s in report['samples']:
        assert s['net_moment_about_cg_body_nm'] == s['actuator_torque_nm']
    assert report['load_assembly']['segments'][0]['net_moment_about_cg_body_nm'] == [0, 0, 0]
    assert report['engineering_validity'] == 'not_assessed' and report['design_feedback'] == 'not_applied'

def test_load_events_do_not_restart_controller_clock_or_actuator_ramp(source):
    d = definition(0.13)
    second = deepcopy(d['segments'][0])
    second['duration_s'] = 0.07
    second['free_moment_body_nm'] = [0, 0, 20]
    d['segments'].append(second)
    d['attitude_control']['torque_limit_nm'] = [0.1, 0.1, 0.1]
    d['attitude_control']['torque_slew_limit_nm_s'] = [0.2, 0.2, 0.2]
    report = run(source, d)
    samples = report['samples']
    np.testing.assert_allclose([u['time_s'] for u in report['controller_updates']], [0, 0.04, 0.08, 0.12, 0.16], atol=1e-15)
    assert any((s['time_s'] == 0.13 for s in samples))
    for a, b in zip(samples, samples[1:]):
        assert b['time_s'] > a['time_s']
        assert np.all(abs(np.array(b['actuator_torque_nm'])) <= 0.1 + 1e-15)
        assert np.all(abs(np.array(b['actuator_torque_nm']) - a['actuator_torque_nm']) <= 0.2 * (b['time_s'] - a['time_s']) + 1e-14)
    assert any((s['net_moment_about_cg_body_nm'][2] > 19 for s in samples))
    assert report['numerics']['coarse_internal_steps'] + report['numerics']['refined_internal_steps'] <= 6000

def test_decimal_coincident_events_have_no_ghost_updates(source):
    d = definition(0.1 + 0.02)
    d['segments'].append({'duration_s': 0.08, 'loads': [], 'free_moment_body_nm': [0, 0, 0]})
    report = run(source, d)
    assert len(report['controller_updates']) == 5
    times = [s['time_s'] for s in report['samples']]
    assert all((b - a > 1e-12 for a, b in zip(times, times[1:]))) and times[-1] == pytest.approx(0.2)

def test_refinement_uses_same_feedback_schedule_and_improves_coupled_solution(source, tmp_path):
    path = modified_source(source, tmp_path, 'coupled')
    d = definition(0.4)
    d.update(step_s=0.04, initial_body_rate_rad_s=[0.3, 0.4, 0.2])
    d['attitude_control']['controller_period_s'] = 0.08
    coarse = assess_six_dof(captured_six_dof_request(path, d, confirmed=True))
    d['step_s'] = 0.02
    fine = assess_six_dof(captured_six_dof_request(path, d, confirmed=True))
    assert [u['time_s'] for u in coarse['controller_updates']] == [u['time_s'] for u in fine['controller_updates']]
    assert fine['numerics']['max_attitude_difference_rad'] < coarse['numerics']['max_attitude_difference_rad']
    assert fine['numerics']['max_rate_difference_rad_s'] < coarse['numerics']['max_rate_difference_rad_s']
    assert abs(fine['source_mass']['mass_properties']['inertia_tensor_kg_m2'][0][1]) > 0.01

def test_unresolved_and_cancellation_do_not_claim_tracking(source):
    from redpoint.engineering.jobs import JobCancelled
    d = definition(0.2)
    d.update(step_s=0.1, initial_body_rate_rad_s=[10, 0, 0])
    d['attitude_control']['controller_period_s'] = 0.1
    report = run(source, d)
    assert report['numerics']['status'] == 'unresolved' and report['tracking']['status'] == 'not_assessed'

    class Context:
        count = 0

        def checkpoint(self):
            self.count += 1
            if self.count == 4:
                raise JobCancelled('controlled trajectory')

        def progress(self, *args):
            pass
    with pytest.raises(JobCancelled):
        assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True), context=Context())

@pytest.mark.parametrize('kind', ['frame', 'feedback', 'actuation', 'target', 'gain', 'limit', 'slew', 'initial', 'unknown', 'missing', 'period', 'duration', 'steps', 'schema'])
def test_controller_definition_bounds_and_ambiguities(kind):
    d = definition()
    c = d['attitude_control']
    if kind == 'frame':
        c['target_frame'] = 'body_frd'
    elif kind == 'feedback':
        c['feedback'] = 'estimated_state'
    elif kind == 'actuation':
        c['actuation'] = 'automatic_tvc'
    elif kind == 'target':
        c['target_orientation_wxyz'] = [2, 0, 0, 0]
    elif kind == 'gain':
        c['attitude_gain_nm'][0] = -1
    elif kind == 'limit':
        c['torque_limit_nm'][0] = True
    elif kind == 'slew':
        c['torque_slew_limit_nm_s'][0] = 0
    elif kind == 'initial':
        c['initial_actuator_torque_nm'][0] = 100
    elif kind == 'unknown':
        c['disturbance_moment_nm'] = [0, 0, 0]
    elif kind == 'missing':
        del d['attitude_control']
    elif kind == 'period':
        c['controller_period_s'] = 0.001
    elif kind == 'duration':
        d['segments'][0]['duration_s'] = 11
    elif kind == 'steps':
        d['step_s'] = 1e-05
    elif kind == 'schema':
        d['schema_version'] = True
    with pytest.raises(ValueError):
        validate_six_dof_definition(d)

@pytest.mark.parametrize('field', ['controller_updates', 'tracking', 'samples'])
def test_resealed_controlled_report_tamper_rejected(source, tmp_path, field):
    d = definition(0.1)
    root = tmp_path / 'run'
    execute_adapter(SixDOFAdapter(), captured_six_dof_request(source[1], d, confirmed=True), root)
    assert read_six_dof_run(root)['report']['model_version'] == 3
    path = root / 'six-dof.json'
    report = json.loads(path.read_text())
    if field == 'controller_updates':
        report[field][0]['limited_command_nm'][1] += 0.1
    elif field == 'tracking':
        report[field]['final_attitude_error_rad'] += 0.1
    else:
        report[field][-1]['net_moment_about_cg_body_nm'][1] += 0.1
    path.write_text(json.dumps(report))
    result = json.loads((root / 'result.json').read_text())
    for artifact in result['artifacts']:
        if artifact['path'] == path.name:
            artifact['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    (root / 'result.json').write_text(json.dumps(result))
    with pytest.raises(ValueError, match='semantics'):
        read_six_dof_run(root)

def test_joint_event_grid_budget_is_checked_before_submission():
    d = definition(5e-05)
    d['segments'].append({'duration_s': 0.14995, 'loads': [], 'free_moment_body_nm': [0, 0, 0]})
    d['step_s'] = 0.0001
    d['attitude_control']['controller_period_s'] = 0.001
    with pytest.raises(ValueError, match='event-aligned'):
        validate_six_dof_definition(d)

def test_changed_target_changes_capture_and_input_is_detached(source):
    d = definition(0.1)
    a = captured_six_dof_request(source[1], d, confirmed=True)
    d['attitude_control']['target_orientation_wxyz'] = [1, 0, 0, 0]
    b = captured_six_dof_request(source[1], d, confirmed=True)
    assert a.input_fingerprint != b.input_fingerprint
    assert a.to_document()['settings']['six_dof_definition']['attitude_control']['target_orientation_wxyz'] != [1, 0, 0, 0]
