# Numerical regression cases migrated from PRISM at 0db8e38.
from copy import deepcopy
import math
import json
import hashlib
import numpy as np
import pytest
from test_tvc_assessment import source, modified_source
from redpoint.engineering.physical_actuation import AngleChannels, lag_position, draft_physical_trajectory_definition, validate_physical_definition
from redpoint.engineering.six_dof import assess_six_dof, captured_six_dof_request, read_six_dof_run, validate_six_dof_definition

def definition():
    d = draft_physical_trajectory_definition()
    d.update(gravity_m_s2=0.0, step_s=0.002)
    d['segments'][0]['duration_s'] = 0.06
    d['attitude_control'].update(controller_period_s=0.1, attitude_gain_nm=[0, 0, 0], rate_gain_nm_s_per_rad=[0, 0, 0])
    return d

def state(d):
    return np.array(d['initial_orientation_wxyz'] + d['initial_body_rate_rad_s'] + d['initial_cg_position_ned_m'] + d['initial_velocity_ned_m_s'], dtype=float)

def run(source, d):
    return assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True))

def test_exact_lag_and_rate_transition_reversal_semigroup():
    initial = np.array([0.0, 1.0, -0.2])
    target = np.array([1.0, 0.0, 0.3])
    rate = np.array([2.0, 3.0, 100.0])
    tau = np.array([0.1, 0.2, 0.5])
    assert lag_position(initial, target, rate, tau, 0.2)[0] == pytest.approx(0.4)
    actual = lag_position(initial, target, rate, tau, 0.5)
    assert actual[0] == pytest.approx(1 - 0.2 * math.exp(-1))
    assert actual[2] == pytest.approx(0.3 - 0.5 * math.exp(-1))
    split = lag_position(lag_position(initial, target, rate, tau, 0.17), target, rate, tau, 0.33)
    assert split == pytest.approx(actual, abs=1e-14)
    reversed = lag_position(actual, initial, rate, tau, 0.001)
    assert np.all(abs(reversed - actual) <= rate * 0.001 + 1e-14)
    assert lag_position(initial, target, rate, tau, 100) == pytest.approx(target)

def test_surface_bilinear_pressure_intrinsic_arm_and_local_rotational_velocity():
    d = definition()
    d['force_environment']['density_kg_m3'] = 2.0
    d['physical_actuation']['channels'] = d['physical_actuation']['channels'][:1]
    c = d['physical_actuation']['channels'][0]
    c['arm_from_cg_body_m'] = [1.0, 0.0, 0.0]
    law = c['law']
    law['cz'] = [[-0.6, 0, 0.6], [-0.3, 0, 0.3], [0, 0, 0]]
    law['cm'] = [[-0.15, 0, 0.15]] * 3
    y = state(d)
    y[10:13] = [10 * math.cos(math.radians(15)), 0, 10 * math.sin(math.radians(15))]
    channels = AngleChannels(validate_physical_definition(d))
    f, m, rows = channels.wrench(np.array([0.15]), y, evidence=True)
    assert f == pytest.approx([0, 0, 0.75])
    assert m == pytest.approx([0, -0.75 + 0.15, 0])
    assert rows[0]['coefficients']['cz'] == pytest.approx(0.075)
    y = state(d)
    y[4:7] = [0, 1, 0]
    _, _, rows = channels.wrench(np.array([0.15]), y, evidence=True)
    assert rows[0]['alpha_deg'] == pytest.approx(math.degrees(math.atan2(-1, 10)))

def test_tvc_rodrigues_moment_constant_force_magnitude_and_rank():
    d = definition()
    d['physical_actuation']['channels'] = d['physical_actuation']['channels'][1:]
    channels = AngleChannels(validate_physical_definition(d))
    f, m, _ = channels.wrench(np.array([0.2]), state(d))
    assert f == pytest.approx([4 * math.cos(0.2), 0, -4 * math.sin(0.2)])
    assert m == pytest.approx([0, -4 * math.sin(0.2), 0])
    assert np.linalg.norm(f) == pytest.approx(4)
    report = channels.authority(state(d), np.array([0.0]))
    assert report['local_rank'] == 1
    assert np.array(report['moment_jacobian_nm_per_rad'])[:, 0] == pytest.approx([0, -4, 0], abs=1e-09)

def test_position_saturation_sampled_deadband_jam_and_unavailable_axes():
    d = definition()
    channels = AngleChannels(validate_physical_definition(d))
    raw, target = channels.command(np.array([5.0, 100.0, -3.0]), channels.initial)
    assert raw == pytest.approx([-2, -2]) and target == pytest.approx([-0.3, -0.3])
    d['physical_actuation']['channels'][0].update(mode='jammed', initial_position_rad=0.1)
    d['physical_actuation']['channels'][1]['command_deadband_rad'] = 0.1
    channels = AngleChannels(validate_physical_definition(d))
    _, target = channels.command(np.array([1.0, 1.0, 1.0]), channels.initial)
    assert target == pytest.approx([0.1, 0.0])
    assert channels.authority(state(d), channels.initial)['local_rank'] == 1

@pytest.mark.parametrize('key,value', [('time_constant_s', 0), ('rate_limit_rad_s', True), ('command_deadband_rad', -1), ('minimum_position_rad', 1), ('initial_position_rad', 1), ('mode', 'unknown'), ('source', ''), ('position_per_torque_rad_per_nm', [0, float('nan'), 0])])
def test_invalid_angle_channel_contract(key, value):
    d = definition()
    d['physical_actuation']['channels'][0][key] = value
    with pytest.raises(ValueError):
        validate_six_dof_definition(d)

def test_table_coverage_and_incremental_zero_guards():
    d = definition()
    d['physical_actuation']['channels'][0]['law']['cz'][0][1] = 0.1
    with pytest.raises(ValueError, match='zero deflection'):
        validate_physical_definition(d)
    d = definition()
    d['initial_velocity_ned_m_s'] = [0, 0, 0]
    with pytest.raises(ValueError, match='outside_declared'):
        validate_physical_definition(d)
    d = definition()
    d['physical_actuation']['channels'][1]['law']['hinge_axis_body_frd'] = [1, 0, 0]
    with pytest.raises(ValueError, match='perpendicular'):
        validate_physical_definition(d)
    d = definition()
    d['schema_version'] = 9
    with pytest.raises(ValueError):
        validate_six_dof_definition(d)

def test_gimbal_cg_rotated_translation_independent_reference(source):
    d = definition()
    d['physical_actuation']['channels'] = d['physical_actuation']['channels'][1:]
    c = d['physical_actuation']['channels'][0]
    c.update(arm_from_cg_body_m=[0, 0, 0], trim_position_rad=0.2, initial_position_rad=0.2)
    q = [math.sqrt(0.5), 0, 0, math.sqrt(0.5)]
    d['initial_orientation_wxyz'] = q
    d['attitude_control']['target_orientation_wxyz'] = q
    d['initial_velocity_ned_m_s'] = [0, 0, 0]
    report = run(source, d)
    last = report['samples'][-1]
    t = 0.06
    assert last['velocity_ned_m_s'] == pytest.approx([0, t * math.cos(0.2), -t * math.sin(0.2)], abs=1e-12)
    assert last['cg_position_ned_m'] == pytest.approx([0, 0.5 * t * t * math.cos(0.2), -0.5 * t * t * math.sin(0.2)], abs=1e-12)
    assert last['body_rate_rad_s'] == pytest.approx([0, 0, 0], abs=1e-12)
    assert report['numerics']['status'] == 'resolved' and report['model_version'] == 10

def test_surface_lag_pure_intrinsic_roll_analytic_rate_and_angle(source):
    d = definition()
    d['physical_actuation']['channels'] = d['physical_actuation']['channels'][:1]
    c = d['physical_actuation']['channels'][0]
    c.update(arm_from_cg_body_m=[0, 0, 0], trim_position_rad=0.1, rate_limit_rad_s=100, time_constant_s=0.02)
    c['law']['cz'] = [[0] * 3] * 3
    c['law']['cl'] = [[-0.3, 0, 0.3]] * 3
    d['force_environment']['density_kg_m3'] = 1.0
    report = run(source, d)
    t = 0.06
    tau = 0.02
    k = 0.5 * 100 * 0.1 * 0.5 * 0.1 / (13 / 3)
    expected_rate = k * (t - tau * (1 - math.exp(-t / tau)))
    expected_angle = k * (t * t / 2 - tau * t + tau * tau * (1 - math.exp(-t / tau)))
    assert report['samples'][-1]['body_rate_rad_s'][0] == pytest.approx(expected_rate, abs=2e-09)
    assert report['samples'][-1]['orientation_wxyz'] == pytest.approx([math.cos(expected_angle / 2), math.sin(expected_angle / 2), 0, 0], abs=2e-09)

def test_split_load_boundary_refinement_coupled_inertia_and_cancellation(source, tmp_path):
    from redpoint.engineering.jobs import JobCancelled
    d = definition()
    d['physical_actuation']['channels'][1]['trim_position_rad'] = 0.1
    ref = run(source, d)
    segment = deepcopy(d['segments'][0])
    d['segments'] = [deepcopy(segment), segment]
    d['segments'][0]['duration_s'] = 0.013
    d['segments'][1]['duration_s'] = 0.047
    split = run(source, d)
    assert split['samples'][-1]['actuator_positions_rad'] == pytest.approx(ref['samples'][-1]['actuator_positions_rad'], abs=1e-14)
    assert len(split['controller_updates']) == len(ref['controller_updates']) == 1
    path = modified_source(source, tmp_path, 'coupled')
    d['initial_body_rate_rad_s'] = [0.3, 0.4, 0.2]
    d['step_s'] = 0.01
    coarse = assess_six_dof(captured_six_dof_request(path, d, confirmed=True))
    d['step_s'] = 0.005
    fine = assess_six_dof(captured_six_dof_request(path, d, confirmed=True))
    assert fine['numerics']['max_rate_difference_rad_s'] < coarse['numerics']['max_rate_difference_rad_s']

    class Context:
        calls = 0

        def checkpoint(self):
            self.calls += 1
            if self.calls == 4:
                raise JobCancelled('physical actuator')

        def progress(self, *args):
            pass
    with pytest.raises(JobCancelled):
        assess_six_dof(captured_six_dof_request(path, d, confirmed=True), context=Context())

def test_full_rank_and_fault_rank_loss_are_local_diagnostics():
    d = definition()
    base = d['physical_actuation']['channels'][0]
    base['arm_from_cg_body_m'] = [0, 0, 0]
    channels = []
    for i, key in enumerate(('cl', 'cm', 'cn')):
        c = deepcopy(base)
        c['id'] = key
        for k in ('cx', 'cy', 'cz', 'cl', 'cm', 'cn'):
            c['law'][k] = [[0.0] * 3 for _ in range(3)]
        c['law'][key] = [[-0.3, 0, 0.3] for _ in range(3)]
        channels.append(c)
    d['physical_actuation']['channels'] = channels
    runtime = AngleChannels(validate_physical_definition(d))
    assert runtime.authority(state(d), runtime.initial)['local_rank'] == 3
    d['physical_actuation']['channels'][1]['mode'] = 'jammed'
    runtime = AngleChannels(validate_physical_definition(d))
    assert runtime.authority(state(d), runtime.initial)['local_rank'] == 2

def test_unresolved_rotation_remains_diagnostic(source):
    d = definition()
    d['initial_body_rate_rad_s'] = [30, 0, 0]
    d['step_s'] = 0.03
    report = run(source, d)
    assert report['numerics']['status'] == 'unresolved' and report['tracking']['status'] == 'not_assessed'
