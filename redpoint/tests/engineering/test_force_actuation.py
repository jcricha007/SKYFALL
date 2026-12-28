# Numerical regression cases migrated from PRISM at 0db8e38.
from copy import deepcopy
import hashlib
import json
import math
import numpy as np
import pytest
from test_tvc_assessment import source, modified_source
from redpoint.engineering.analysis_adapters import execute_adapter
from redpoint.engineering.force_actuation import ForceChannels, draft_force_actuated_trajectory_definition
from redpoint.engineering.six_dof import SixDOFAdapter, assess_six_dof, captured_six_dof_request, read_six_dof_run, six_dof_csv, validate_six_dof_definition

def fixed_demand():
    d = draft_force_actuated_trajectory_definition()
    d['segments'][0]['duration_s'] = 0.2
    d['step_s'] = 0.04
    d['gravity_m_s2'] = 0.0
    d['initial_velocity_ned_m_s'] = [0.0, 0.0, 0.0]
    c = d['attitude_control']
    c.update(controller_period_s=1.0, target_orientation_wxyz=[math.cos(0.05), 0.0, math.sin(0.05), 0.0], attitude_gain_nm=[0.0, 1 / math.sin(0.05), 0.0], rate_gain_nm_s_per_rad=[0.0, 0.0, 0.0])
    for channel in d['force_actuation']['channels']:
        channel.update(minimum_force_n=-1.0, maximum_force_n=1.0, slew_limit_n_s=7.0)
    return d

def run(source, d):
    return assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True))

def test_pure_couple_independent_ramp_rate_and_quaternion(source):
    d = fixed_demand()
    report = run(source, d)
    last = report['samples'][-1]
    duration, ramp, inertia = (0.2, 1 / 7, 22 / 3)
    rate = 2 / inertia * (duration - ramp / 2)
    angle = 2 / inertia * (duration ** 2 / 2 - duration * ramp / 2 + ramp ** 2 / 6)
    assert last['actuator_torque_nm'] == pytest.approx([0.0, 2.0, 0.0])
    assert last['body_rate_rad_s'] == pytest.approx([0.0, rate, 0.0], abs=1e-11)
    assert last['orientation_wxyz'] == pytest.approx([math.cos(angle / 2), 0.0, math.sin(angle / 2), 0.0], abs=1e-09)
    assert last['velocity_ned_m_s'] == pytest.approx([0.0, 0.0, 0.0], abs=1e-13)
    assert last['actuator_force_body_n'] == pytest.approx([0.0, 0.0, 0.0])
    assert last['torque_demand_residual_nm'] == pytest.approx([0.0, 0.0, 0.0], abs=1e-12)
    assert report['numerics']['status'] == 'resolved' and report['model_version'] == 9
    assert 'max_channel_force_difference_n' in report['numerics']
    assert 'max_actuator_difference_nm' not in report['numerics']

def test_cg_force_translates_without_hidden_ideal_control_torque(source):
    d = fixed_demand()
    channel = d['force_actuation']['channels'][0]
    channel.update(direction_body_frd=[1.0, 0.0, 0.0], arm_from_cg_body_m=[0.0, 0.0, 0.0], force_per_torque_n_per_nm=[0.0, 1.0, 0.0])
    d['force_actuation']['channels'] = [channel]
    report = run(source, d)
    last = report['samples'][-1]
    duration, ramp, mass = (0.2, 1 / 7, 4.0)
    speed = (duration - ramp / 2) / mass
    distance = (duration ** 2 / 2 - duration * ramp / 2 + ramp ** 2 / 6) / mass
    assert last['velocity_ned_m_s'] == pytest.approx([speed, 0, 0], abs=1e-12)
    assert last['cg_position_ned_m'] == pytest.approx([distance, 0, 0], abs=1e-12)
    assert last['body_rate_rad_s'] == pytest.approx([0, 0, 0], abs=1e-13)
    assert last['torque_demand_residual_nm'] == pytest.approx([0, 2, 0])
    update = report['controller_updates'][0]
    assert update['raw_channel_force_n'] == pytest.approx([2.0])
    assert update['force_limited_channels'] == [True]
    assert update['allocation_residual_nm'] == pytest.approx([0, 2, 0])
    assert report['actuator_activity']['force_limited_updates'] == 1
    assert 'channel_0_force_n' in six_dof_csv(report).splitlines()[0]

def test_force_provider_and_actuator_both_apply_in_rotated_body_frame(source):
    from redpoint.engineering.aircraft_forces import draft_propulsion_trajectory_definition
    d = fixed_demand()
    channel = d['force_actuation']['channels'][0]
    channel.update(direction_body_frd=[1.0, 0.0, 0.0], arm_from_cg_body_m=[0.0, 0.0, 0.0], initial_force_n=1.0, force_per_torque_n_per_nm=[0.0, 0.0, 0.0])
    d['force_actuation']['channels'] = [channel]
    q = [math.sqrt(0.5), 0.0, 0.0, math.sqrt(0.5)]
    d['initial_orientation_wxyz'] = q
    d['attitude_control']['target_orientation_wxyz'] = q
    d['force_providers'] = [draft_propulsion_trajectory_definition()['force_providers'][1]]
    report = run(source, d)
    last = report['samples'][-1]
    assert report['samples'][0]['net_force_body_n'] == pytest.approx([5.0, 0.0, 0.0])
    assert last['velocity_ned_m_s'] == pytest.approx([0.0, 0.2 + 1 / 56, 0.0], abs=1e-12)
    assert last['body_rate_rad_s'] == pytest.approx([0.0, 0.0, 0.0], abs=1e-13)

def test_load_boundary_does_not_reset_channel_ramp_or_controller_clock(source):
    d = fixed_demand()
    reference = run(source, d)
    segment = deepcopy(d['segments'][0])
    d['segments'] = [deepcopy(segment), segment]
    d['segments'][0]['duration_s'] = 0.035
    d['segments'][1]['duration_s'] = 0.165
    split = run(source, d)
    assert len(split['controller_updates']) == 1
    assert split['samples'][-1]['body_rate_rad_s'] == pytest.approx(reference['samples'][-1]['body_rate_rad_s'], abs=1e-11)
    assert split['samples'][-1]['force_channel_values_n'] == pytest.approx([1.0, -1.0])

@pytest.mark.parametrize('change', [{'direction_body_frd': [2.0, 0.0, 0.0]}, {'arm_from_cg_body_m': [10001.0, 0.0, 0.0]}, {'force_per_torque_n_per_nm': [0.0, float('nan'), 0.0]}, {'force_per_torque_n_per_nm': [0.0, True, 0.0]}, {'minimum_force_n': 1.0}, {'maximum_force_n': 10000000.0}, {'initial_force_n': 2.0}, {'slew_limit_n_s': 0.0}, {'extra': 1}, {'id': ' '}])
def test_invalid_channel_contract(change):
    d = fixed_demand()
    d['force_actuation']['channels'][0].update(change)
    with pytest.raises(ValueError):
        validate_six_dof_definition(d)

def test_schema_separation_duplicate_channels_and_source_are_checked():
    d = fixed_demand()
    for schema in (3, 8):
        old = deepcopy(d)
        old['schema_version'] = schema
        with pytest.raises(ValueError):
            validate_six_dof_definition(old)
    for change in ({'source': ''}, {'force_tolerance_n': True}, {'channels': []}, {'channels': d['force_actuation']['channels'] * 2}):
        bad = deepcopy(d)
        bad['force_actuation'].update(change)
        with pytest.raises(ValueError):
            validate_six_dof_definition(bad)
    d['attitude_control']['initial_actuator_torque_nm'] = [0, 0, 0]
    with pytest.raises(ValueError):
        validate_six_dof_definition(d)

def test_saturation_and_unavailable_axis_are_visible_in_supplied_allocation():
    d = fixed_demand()
    channels = ForceChannels(validate_six_dof_definition(d))
    raw, limited = channels.command(np.array([3.0, 8.0, -4.0]))
    assert raw == pytest.approx([4.0, -4.0]) and limited == pytest.approx([1.0, -1.0])
    force, moment = channels.wrench(limited)
    assert force == pytest.approx([0, 0, 0])
    assert np.array([3.0, 8.0, -4.0]) - moment == pytest.approx([3.0, 6.0, -4.0])

def test_replay_rejects_resealed_channel_evidence(source, tmp_path):
    root = tmp_path / 'run'
    execute_adapter(SixDOFAdapter(), captured_six_dof_request(source[1], fixed_demand(), confirmed=True), root)
    source[2].unlink()
    assert read_six_dof_run(root)['report']['model_version'] == 9
    path = root / 'six-dof.json'
    report = json.loads(path.read_text())
    report['samples'][1]['force_channel_values_n'][0] += 0.01
    path.write_text(json.dumps(report))
    result = json.loads((root / 'result.json').read_text())
    next((a for a in result['artifacts'] if a['path'] == path.name))['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    (root / 'result.json').write_text(json.dumps(result))
    with pytest.raises(ValueError, match='semantics'):
        read_six_dof_run(root)

def test_coupled_inertia_refinement_and_continuous_channel_limits(source, tmp_path):
    path = modified_source(source, tmp_path, 'coupled')
    d = draft_force_actuated_trajectory_definition()
    d.update(step_s=0.04, initial_body_rate_rad_s=[0.3, 0.4, 0.2])
    d['attitude_control']['controller_period_s'] = 0.08
    coarse = assess_six_dof(captured_six_dof_request(path, d, confirmed=True))
    d['step_s'] = 0.02
    fine = assess_six_dof(captured_six_dof_request(path, d, confirmed=True))
    assert [u['time_s'] for u in coarse['controller_updates']] == [u['time_s'] for u in fine['controller_updates']]
    assert fine['numerics']['max_rate_difference_rad_s'] < coarse['numerics']['max_rate_difference_rad_s']
    for a, b in zip(fine['samples'], fine['samples'][1:]):
        actual = np.array(b['force_channel_values_n'])
        assert np.all(abs(actual) <= 5.0 + 1e-13)
        assert np.all(abs(actual - a['force_channel_values_n']) <= 10 * (b['time_s'] - a['time_s']) + 1e-13)

def test_polar_csv_keeps_force_channel_configuration():
    from redpoint.engineering.point_polar import example_three_axis_provider
    from redpoint.engineering.point_polar_csv import import_polar_csv, export_polar_csv
    d = draft_force_actuated_trajectory_definition()
    d['force_providers'] = [example_three_axis_provider()]
    before = deepcopy(d)
    updated = import_polar_csv(d, 'aero', export_polar_csv(d, 'aero').encode())
    assert d == before and updated['force_actuation'] == d['force_actuation']
    assert updated['attitude_control'] == d['attitude_control'] and updated['schema_version'] == 9

def test_unresolved_rotation_and_midrun_cancellation(source):
    from redpoint.engineering.jobs import JobCancelled
    d = fixed_demand()
    d.update(step_s=0.1, initial_body_rate_rad_s=[10.0, 0.0, 0.0])
    report = run(source, d)
    assert report['numerics']['status'] == 'unresolved' and report['tracking']['status'] == 'not_assessed'

    class Context:
        calls = 0

        def checkpoint(self):
            self.calls += 1
            if self.calls == 3:
                raise JobCancelled('force channels')

        def progress(self, *args):
            pass
    with pytest.raises(JobCancelled):
        assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True), context=Context())
