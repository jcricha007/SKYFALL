# Numerical regression cases migrated from PRISM at 0db8e38.
from copy import deepcopy
import hashlib
import json
import math
import numpy as np
import pytest
from test_tvc_assessment import source
from redpoint.engineering.analysis_adapters import execute_adapter
from redpoint.engineering.mass_sizing import make_sizing_request, MassSizingAdapter
from redpoint.engineering.prescribed_loads import draft_point_load_definition, assemble_point_loads
from redpoint.engineering.six_dof import validate_six_dof_definition, captured_six_dof_request, assess_six_dof, SixDOFAdapter, read_six_dof_run

def load(name, force, point):
    return {'id': name, 'force_body_n': force, 'point_body_m': point}

def test_assembly_uses_captured_nose_cg_and_right_hand_cross_product():
    d = draft_point_load_definition()
    d['segments'][0].update(loads=[load('engine', [4, 5, 6], [4, 4, 5])], free_moment_body_nm=[1, 2, 3])
    before = deepcopy(d)
    segments, audit = assemble_point_loads(d, [3, 2, 2])
    assert segments[0]['force_n'] == [4, 5, 6]
    assert segments[0]['moment_nm'] == [-2, 8, 0]
    assert audit['segments'][0]['loads'][0]['arm_from_cg_body_m'] == [1, 2, 3]
    assert d == before

def test_force_at_cg_and_cancellation_are_not_duplicated():
    d = draft_point_load_definition()
    d['segments'][0]['loads'] = [load('a', [4, 0, 0], [3, 2, 1]), load('b', [-4, 0, 0], [3, 2, 1])]
    s, _ = assemble_point_loads(d, [3, 2, 1])
    assert s[0]['force_n'] == [0, 0, 0] and s[0]['moment_nm'] == [0, 0, 0]

def test_equal_opposite_point_forces_match_analytic_yaw_couple(source):
    d = draft_point_load_definition()
    d.update(gravity_m_s2=0, initial_velocity_ned_m_s=[0, 0, 0])
    d['segments'] = [{'duration_s': 0.5, 'loads': [load('left', [2, 0, 0], [0, -1, 0]), load('right', [-2, 0, 0], [0, 1, 0])], 'free_moment_body_nm': [0, 0, 0]}]
    report = assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True))
    last = report['samples'][-1]
    alpha = 4 / (17 / 3)
    theta = 0.5 * alpha * 0.5 ** 2
    np.testing.assert_allclose(last['orientation_wxyz'], [math.cos(theta / 2), 0, 0, math.sin(theta / 2)], atol=1e-11)
    np.testing.assert_allclose(last['body_rate_rad_s'], [0, 0, alpha * 0.5], atol=1e-12)
    np.testing.assert_allclose(last['cg_position_ned_m'], [0, 0, 0], atol=1e-12)
    assert report['numerics']['status'] == 'resolved'
    assert not report['conservation']['cg_angular_momentum_applicable']
    assert report['load_assembly']['segments'][0]['net_moment_about_cg_body_nm'] == [0, 0, 4]

def test_shifted_layout_cg_is_used_not_live_project_or_origin(source, tmp_path):
    project, _, layout = source
    doc = json.loads(layout.read_text())
    for component in doc['components']:
        component['pos'][0] += 3
    layout.write_text(json.dumps(doc))
    root = tmp_path / 'shifted'
    execute_adapter(MassSizingAdapter(), make_sizing_request(project, mass_basis='layout', confirm_layout_body_frame=True), root)
    d = draft_point_load_definition()
    d['segments'][0].update(duration_s=0.1, loads=[load('engine', [0, 2, 0], [4, 0, 0])])
    request = captured_six_dof_request(root, d, confirmed=True)
    layout.unlink()
    report = assess_six_dof(request)
    assert report['load_assembly']['captured_cg_body_m'] == [3, 0, 0]
    assert report['load_assembly']['segments'][0]['net_moment_about_cg_body_nm'] == [0, 0, 2]

@pytest.mark.parametrize('kind', ['frame', 'origin', 'model', 'duplicate', 'unknown', 'nan', 'bool', 'oversize', 'schema', 'empty_id', 'control_id', 'legacy_segment', 'duration', 'steps'])
def test_ambiguous_point_loads_rejected(kind):
    d = draft_point_load_definition()
    s = d['segments'][0]
    s['loads'] = [load('engine', [1, 0, 0], [0, 0, 0])]
    if kind == 'frame':
        d['force_frame'] = 'local_ned'
    elif kind == 'origin':
        d['point_origin'] = 'aggregate_cg'
    elif kind == 'model':
        d['load_model'] = 'automatic_thrust'
    elif kind == 'duplicate':
        s['loads'] *= 2
    elif kind == 'unknown':
        s['loads'][0]['auto_lapse'] = True
    elif kind == 'nan':
        s['loads'][0]['point_body_m'][0] = float('nan')
    elif kind == 'bool':
        s['loads'][0]['force_body_n'][0] = True
    elif kind == 'oversize':
        s['loads'] *= 33
    elif kind == 'schema':
        d['schema_version'] = True
    elif kind == 'empty_id':
        s['loads'][0]['id'] = ' '
    elif kind == 'control_id':
        s['loads'][0]['id'] = 'engine\n1'
    elif kind == 'legacy_segment':
        s['force_n'] = [0, 0, 0]
    elif kind == 'duration':
        s['duration_s'] = 31
    elif kind == 'steps':
        d['step_s'] = 1e-06
    with pytest.raises(ValueError):
        validate_six_dof_definition(d)

def test_assembly_overflow_rejected():
    d = draft_point_load_definition()
    d['segments'][0]['loads'] = [load('huge', [1e+308, 0, 0], [0, 1e+308, 0])]
    with pytest.raises(ValueError, match='overflow'):
        assemble_point_loads(d, [0, 0, 0])

def test_resealed_load_contribution_tamper_rejected(source, tmp_path):
    d = draft_point_load_definition()
    d['segments'][0]['duration_s'] = 0.1
    d['segments'][0]['loads'] = [load('engine', [0, 2, 0], [1, 0, 0])]
    request = captured_six_dof_request(source[1], d, confirmed=True)
    root = tmp_path / 'run'
    execute_adapter(SixDOFAdapter(), request, root)
    assert read_six_dof_run(root)['report']['model_version'] == 2
    path = root / 'six-dof.json'
    report = json.loads(path.read_text())
    report['load_assembly']['segments'][0]['loads'][0]['moment_about_cg_body_nm'][2] += 0.01
    path.write_text(json.dumps(report))
    result = json.loads((root / 'result.json').read_text())
    for artifact in result['artifacts']:
        if artifact['path'] == path.name:
            artifact['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    (root / 'result.json').write_text(json.dumps(result))
    with pytest.raises(ValueError, match='semantics'):
        read_six_dof_run(root)

def test_moving_application_point_changes_fingerprint_and_derived_moment(source):
    d = draft_point_load_definition()
    d['segments'][0]['duration_s'] = 0.1
    d['segments'][0]['loads'] = [load('engine', [0, 2, 0], [1, 0, 0])]
    a = captured_six_dof_request(source[1], d, confirmed=True)
    d['segments'][0]['loads'][0]['point_body_m'][0] = 2
    b = captured_six_dof_request(source[1], d, confirmed=True)
    assert a.input_fingerprint != b.input_fingerprint
    assert assess_six_dof(a)['load_assembly']['segments'][0]['net_moment_about_cg_body_nm'] == [0, 0, 2]
    assert assess_six_dof(b)['load_assembly']['segments'][0]['net_moment_about_cg_body_nm'] == [0, 0, 4]
