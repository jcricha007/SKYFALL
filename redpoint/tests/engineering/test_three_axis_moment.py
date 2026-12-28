# Numerical regression cases migrated from PRISM at 0db8e38.
"""Independent body-axis moment arithmetic and captured schema-8 replay."""
from copy import deepcopy
import hashlib
import json
import math
import numpy as np
import pytest
from test_tvc_assessment import source
from redpoint.engineering.analysis_adapters import execute_adapter
from redpoint.engineering.aircraft_forces import draft_three_axis_moment_trajectory_definition, force_evaluator
from redpoint.engineering.point_polar import evaluate_three_axis_provider
from redpoint.engineering.point_polar_csv import import_polar_csv, export_polar_csv
from redpoint.engineering.six_dof import SixDOFAdapter, assess_six_dof, captured_six_dof_request, read_six_dof_run, validate_six_dof_definition

def definition():
    d = draft_three_axis_moment_trajectory_definition()
    d['force_providers'] = [d['force_providers'][0]]
    p = d['force_providers'][0]
    p.update(cl=[0.0] * 3, cd=[0.0] * 3, cl_roll=[0.1] * 3, cm=[0.2] * 3, cn_yaw=[-0.3] * 3, reference_area_m2=2.0, reference_span_m=3.0, reference_chord_m=0.5)
    d['segments'][0]['duration_s'] = 0.02
    d['gravity_m_s2'] = 0.0
    d['force_environment']['density_kg_m3'] = 1.0
    d['attitude_control'].update(attitude_gain_nm=[0, 0, 0], rate_gain_nm_s_per_rad=[0, 0, 0])
    return d

def test_independent_three_axis_couple_and_cg_arm(source):
    d = definition()
    p = d['force_providers'][0]
    force, intrinsic, details = evaluate_three_axis_provider(p, 1.0, [10.0, 0.0, 0.0])
    assert force == pytest.approx([0.0, 0.0, 0.0])
    assert intrinsic == pytest.approx([30.0, 10.0, -90.0])
    assert details['intrinsic_moment_body_nm'] == pytest.approx(intrinsic.tolist())
    p.update(cl=[1.0] * 3, arm_from_cg_body_m=[1.0, 0.0, 0.0])
    state = np.array([1.0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 10, 0, 0])
    applied, torque, rows = force_evaluator(d)(state, evidence=True)
    assert torque == pytest.approx(np.cross([1.0, 0.0, 0.0], applied) + intrinsic)
    assert rows[0]['moment_about_cg_body_nm'] == pytest.approx(torque)
    p.update(cl=[0.0] * 3, arm_from_cg_body_m=[0.0, 0.0, 0.0])
    report = assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True))
    assert report['model_version'] == 8 and report['numerics']['status'] == 'resolved'
    assert report['samples'][0]['provider_moment_about_cg_body_nm'] == pytest.approx(intrinsic)
    assert report['engineering_validity'] == 'not_assessed'

@pytest.mark.parametrize('change', [{'reference_span_m': 0}, {'reference_span_m': True}, {'reference_span_m': 1001}, {'cl_roll': [0, 0]}, {'cl_roll': [0, float('nan'), 0]}, {'cn_yaw': [0, 21, 0]}, {'cn_yaw': [0, False, 0]}, {'extra': 1}])
def test_three_axis_contract_rejects_invalid_declarations(change):
    d = definition()
    d['force_providers'][0].update(change)
    with pytest.raises(ValueError):
        validate_six_dof_definition(d)

def test_old_schemas_reject_three_axis_and_csv_is_atomic():
    d = definition()
    for schema in (5, 6, 7):
        old = deepcopy(d)
        old['schema_version'] = schema
        with pytest.raises(ValueError, match='Unsupported aircraft force provider'):
            validate_six_dof_definition(old)
    before = deepcopy(d)
    data = b'alpha_deg,cl,cd,cl_roll,cm,cn_yaw\n-20,0,0,.1,.2,-.3\n0,0,0,.1,.2,-.3\n20,0,0,.1,.2,-.3\n'
    updated = import_polar_csv(d, 'aero', data)
    assert d == before and updated['force_providers'][0]['reference_span_m'] == 3.0
    assert updated['force_providers'][0]['cn_yaw'] == [-0.3] * 3
    assert export_polar_csv(updated, 'aero').splitlines()[0] == 'alpha_deg,cl,cd,cl_roll,cm,cn_yaw'
    for invalid in (data.replace(b'cn_yaw', b'Cn'), data.replace(b'.1,.2,-.3', b'.1,.2,21'), b'alpha_deg,cl,cd,cm\n-20,0,0,0\n20,0,0,0\n'):
        with pytest.raises(ValueError):
            import_polar_csv(d, 'aero', invalid)
        assert d == before

def test_replay_detects_resealed_three_axis_evidence(source, tmp_path):
    root = tmp_path / 'run'
    execute_adapter(SixDOFAdapter(), captured_six_dof_request(source[1], definition(), confirmed=True), root)
    source[2].unlink()
    assert read_six_dof_run(root)['report']['model_version'] == 8
    path = root / 'six-dof.json'
    report = json.loads(path.read_text())
    report['samples'][0]['force_provider_evaluation'][0]['cn_yaw'] += 0.01
    path.write_text(json.dumps(report))
    result = json.loads((root / 'result.json').read_text())
    next((a for a in result['artifacts'] if a['path'] == path.name))['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    (root / 'result.json').write_text(json.dumps(result))
    with pytest.raises(ValueError, match='semantics'):
        read_six_dof_run(root)
