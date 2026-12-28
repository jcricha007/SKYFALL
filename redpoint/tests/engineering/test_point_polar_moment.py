# Numerical regression cases migrated from PRISM at 0db8e38.
from copy import deepcopy
import hashlib
import json
import math
import numpy as np
import pytest
from test_tvc_assessment import source
from redpoint.engineering.analysis_adapters import execute_adapter
from redpoint.engineering.aircraft_forces import draft_pitch_moment_trajectory_definition, force_evaluator
from redpoint.engineering.point_polar import example_moment_provider, evaluate_moment_provider
from redpoint.engineering.six_dof import SixDOFAdapter, assess_six_dof, captured_six_dof_request, read_six_dof_run, validate_six_dof_definition

def definition(duration=0.1):
    d = draft_pitch_moment_trajectory_definition()
    d['force_providers'] = [d['force_providers'][0]]
    d['force_providers'][0].update(cl=[0.0, 0.0, 0.0], cd=[0.0, 0.0, 0.0], cm=[0.5, 0.5, 0.5])
    d['segments'][0]['duration_s'] = duration
    d['force_environment']['density_kg_m3'] = 1.0
    d['gravity_m_s2'] = 0.0
    d['attitude_control'].update(attitude_gain_nm=[0, 0, 0], rate_gain_nm_s_per_rad=[0, 0, 0])
    return d

def test_independent_intrinsic_pitch_response_and_evidence(source):
    d = definition()
    report = assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True))
    first = report['samples'][0]
    final = report['samples'][-1]
    inertia_pitch = 22 / 3
    assert first['provider_force_body_n'] == pytest.approx([0, 0, 0])
    assert first['provider_moment_about_cg_body_nm'] == pytest.approx([0, 0.5, 0])
    assert first['force_provider_evaluation'][0]['intrinsic_pitch_moment_body_nm'] == pytest.approx([0, 0.5, 0])
    assert final['body_rate_rad_s'][1] == pytest.approx(0.5 / inertia_pitch * 0.1, abs=1e-10)
    assert final['velocity_ned_m_s'] == pytest.approx([10, 0, 0], abs=1e-10)
    assert report['numerics']['status'] == 'resolved' and report['model_version'] == 7
    assert report['engineering_validity'] == 'not_assessed'

def test_interpolation_arm_cross_force_and_negative_cm():
    p = example_moment_provider()
    p.update(reference_area_m2=2.0, reference_chord_m=0.5, arm_from_cg_body_m=[1, 0, 0], cl=[0.8] * 3, cd=[0.0] * 3, cm=[-0.2, 0, 0.2])
    v = [10 * math.cos(math.radians(10)), 0, 10 * math.sin(math.radians(10))]
    force, intrinsic, details = evaluate_moment_provider(p, 1.0, v)
    assert details['cm'] == pytest.approx(0.1)
    assert intrinsic == pytest.approx([0, 5.0, 0])
    assert details['interpolation'] == {'alpha_indices': [1, 2], 'fraction': 0.5}
    d = definition()
    d['force_providers'][0] = p
    evaluator = force_evaluator(d)
    state = np.array([1.0, 0, 0, 0, 0, 0, 0, 0, 0, 0, *v])
    applied, torque, rows = evaluator(state, evidence=True)
    np.testing.assert_allclose(applied, force)
    np.testing.assert_allclose(torque, np.cross([1, 0, 0], force) + intrinsic)
    assert rows[0]['moment_about_cg_body_nm'] == pytest.approx(torque.tolist())
    p['cm'] = [-0.2] * 3
    assert evaluate_moment_provider(p, 1.0, v)[1][1] == pytest.approx(-10.0)

@pytest.mark.parametrize('change', [{'cm': [0, 0]}, {'cm': [0, True, 0]}, {'cm': [0, float('nan'), 0]}, {'cm': [0, 21, 0]}, {'reference_chord_m': 0}, {'reference_chord_m': True}, {'reference_chord_m': 1001}, {'extra': 1}])
def test_invalid_moment_contract_rejected(change):
    d = definition()
    d['force_providers'][0].update(change)
    with pytest.raises(ValueError):
        validate_six_dof_definition(d)

def test_old_schemas_reject_moment_provider_and_uncovered_alpha():
    d = definition()
    for schema in (5, 6):
        old = deepcopy(d)
        old['schema_version'] = schema
        with pytest.raises(ValueError, match='Unsupported aircraft force provider'):
            validate_six_dof_definition(old)
    d['initial_velocity_ned_m_s'] = [0, 0, 10]
    with pytest.raises(ValueError, match='outside_declared_alpha'):
        validate_six_dof_definition(d)

def test_replay_rejects_resealed_pitch_evidence(source, tmp_path):
    root = tmp_path / 'run'
    execute_adapter(SixDOFAdapter(), captured_six_dof_request(source[1], definition(), confirmed=True), root)
    source[2].unlink()
    assert read_six_dof_run(root)['report']['model_version'] == 7
    path = root / 'six-dof.json'
    report = json.loads(path.read_text())
    report['samples'][-1]['force_provider_evaluation'][0]['cm'] += 0.01
    path.write_text(json.dumps(report))
    result = json.loads((root / 'result.json').read_text())
    next((a for a in result['artifacts'] if a['path'] == path.name))['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    (root / 'result.json').write_text(json.dumps(result))
    with pytest.raises(ValueError, match='semantics'):
        read_six_dof_run(root)
