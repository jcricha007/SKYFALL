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
from redpoint.engineering.six_dof import draft_six_dof_definition, validate_six_dof_definition, captured_six_dof_request, assess_six_dof, read_six_dof_run, SixDOFAdapter
from redpoint.engineering.integrated.model import save_project, load_project
from redpoint.engineering.workspace import ProjectWorkspace

def definition():
    return draft_six_dof_definition()

def test_ballistic_motion_and_mechanical_energy_match_exact_solution(source):
    d = definition()
    d['initial_cg_position_ned_m'] = [1, 2, -100]
    d['initial_velocity_ned_m_s'] = [10, 3, -2]
    r = assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True))
    t = 2.0
    g = d['gravity_m_s2']
    last = r['samples'][-1]
    np.testing.assert_allclose(last['cg_position_ned_m'], [21, 8, -100 - 2 * t + 0.5 * g * t * t], atol=1e-10)
    np.testing.assert_allclose(last['velocity_ned_m_s'], [10, 3, -2 + g * t], atol=1e-10)
    assert r['numerics']['status'] == 'resolved' and r['conservation']['mechanical_energy_applicable']
    assert r['conservation']['max_mechanical_energy_drift_j'] < 1e-08
    assert r['source_mass']['screening_status'] == 'attention' and r['engineering_validity'] == 'not_assessed'

def test_hover_and_segment_boundary_impulses(source):
    d = definition()
    d.update(force_frame='local_ned', initial_velocity_ned_m_s=[0, 0, 0])
    d['segments'] = [{'duration_s': 0.13, 'force_n': [0, 0, -4 * d['gravity_m_s2']], 'moment_nm': [0, 0, 0]}, {'duration_s': 0.07, 'force_n': [4, 0, -4 * d['gravity_m_s2']], 'moment_nm': [0, 0, 0]}]
    d['step_s'] = 0.03
    r = assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True))
    last = r['samples'][-1]
    np.testing.assert_allclose(last['velocity_ned_m_s'], [0.07, 0, 0], atol=1e-12)
    np.testing.assert_allclose(last['cg_position_ned_m'], [0.5 * 0.07 ** 2, 0, 0], atol=1e-12)
    assert any((s['time_s'] == 0.13 for s in r['samples']))
    assert not r['conservation']['mechanical_energy_applicable'] and r['conservation']['max_mechanical_energy_drift_j'] is None

def test_rotating_body_force_couples_translation_to_attitude_analytically(source):
    d = definition()
    d.update(gravity_m_s2=0, initial_velocity_ned_m_s=[0, 0, 0], initial_body_rate_rad_s=[0, 0, 1])
    d['segments'] = [{'duration_s': 1, 'force_n': [4, 0, 0], 'moment_nm': [0, 0, 0]}]
    r = assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True))
    last = r['samples'][-1]
    np.testing.assert_allclose(last['velocity_ned_m_s'], [math.sin(1), 1 - math.cos(1), 0], atol=1e-10)
    np.testing.assert_allclose(last['cg_position_ned_m'], [1 - math.cos(1), 1 - math.sin(1), 0], atol=1e-10)
    assert r['numerics']['status'] == 'resolved'

@pytest.mark.parametrize('frame,expected', [('body_frd', [0, 0, -0.5]), ('local_ned', [0.5, 0, 0])])
def test_force_frame_and_active_pitch_direction_are_explicit(source, frame, expected):
    d = definition()
    d.update(gravity_m_s2=0, force_frame=frame, initial_velocity_ned_m_s=[0, 0, 0], initial_orientation_wxyz=[math.sqrt(0.5), 0, math.sqrt(0.5), 0])
    d['segments'] = [{'duration_s': 1, 'force_n': [4, 0, 0], 'moment_nm': [0, 0, 0]}]
    r = assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True))
    np.testing.assert_allclose(r['samples'][-1]['cg_position_ned_m'], expected, atol=1e-11)

def test_full_tensor_torque_free_freefall_invariants(source, tmp_path):
    folder = modified_source(source, tmp_path, 'coupled')
    d = definition()
    d['initial_body_rate_rad_s'] = [0.4, 0.8, 1.1]
    d['segments'][0]['duration_s'] = 0.5
    r = assess_six_dof(captured_six_dof_request(folder, d, confirmed=True))
    assert abs(r['source_mass']['mass_properties']['inertia_tensor_kg_m2'][0][1]) > 0.01
    assert r['conservation']['max_mechanical_energy_drift_j'] < 1e-08
    assert r['conservation']['max_ned_cg_angular_momentum_drift_kg_m2_s'] < 1e-08
    assert r['samples'][-1]['body_rate_rad_s'] != d['initial_body_rate_rad_s']

def test_unresolved_rotation_does_not_claim_trajectory_accuracy(source):
    d = definition()
    d.update(step_s=0.1, initial_body_rate_rad_s=[10, 0, 0])
    d['segments'][0]['duration_s'] = 0.2
    r = assess_six_dof(captured_six_dof_request(source[1], d, confirmed=True))
    assert r['numerics']['status'] == 'unresolved' and r['screening_status'] == 'attention'

@pytest.mark.parametrize('kind', ['schema', 'quat', 'frame', 'moment', 'reference', 'bool_force', 'negative_time', 'empty', 'nan', 'duration', 'steps', 'gravity', 'tolerance', 'extra'])
def test_definition_rejects_ambiguous_or_unbounded_inputs(kind):
    d = definition()
    if kind == 'schema':
        d['schema_version'] = True
    elif kind == 'quat':
        d['initial_orientation_wxyz'] = [2, 0, 0, 0]
    elif kind == 'frame':
        d['force_frame'] = 'geometry_aru'
    elif kind == 'moment':
        d['moment_frame'] = 'local_ned'
    elif kind == 'reference':
        d['position_reference'] = 'nose'
    elif kind == 'bool_force':
        d['segments'][0]['force_n'][0] = True
    elif kind == 'negative_time':
        d['segments'][0]['duration_s'] = -1
    elif kind == 'empty':
        d['segments'] = []
    elif kind == 'nan':
        d['initial_cg_position_ned_m'][0] = float('nan')
    elif kind == 'duration':
        d['segments'][0]['duration_s'] = 31
    elif kind == 'steps':
        d['step_s'] = 1e-06
    elif kind == 'gravity':
        d['gravity_m_s2'] = -9.81
    elif kind == 'tolerance':
        d['position_tolerance_m'] = 0
    elif kind == 'extra':
        d['auto_aero'] = True
    with pytest.raises(ValueError):
        validate_six_dof_definition(d)

def test_capture_confirmation_context_and_mid_integration_cancel(source):
    from redpoint.engineering.jobs import JobCancelled
    with pytest.raises(ValueError, match='Confirm'):
        captured_six_dof_request(source[1], definition())
    req = captured_six_dof_request(source[1], definition(), confirmed=True)
    doc = req.to_document()
    doc['geometry']['curves'][0]['points'][0][0] += 0.1
    with pytest.raises(ValueError, match='context differs'):
        assess_six_dof(AnalysisRequest.from_document(doc))

    class Context:
        checks = 0

        def checkpoint(self):
            self.checks += 1
            if self.checks == 10:
                raise JobCancelled('mid-trajectory')

        def progress(self, *args):
            pass
    with pytest.raises(JobCancelled, match='mid-trajectory'):
        assess_six_dof(req, context=Context())

@pytest.mark.parametrize('kind', ['report', 'csv', 'source'])
def test_resealed_semantic_corruption_rejected(source, tmp_path, kind):
    d = definition()
    d['segments'][0]['duration_s'] = 0.1
    req = captured_six_dof_request(source[1], d, confirmed=True)
    if kind == 'source':
        doc = req.to_document()
        doc['settings']['source_mass']['pins']['request.json'] = '0' * 64
        with pytest.raises(ValueError):
            assess_six_dof(AnalysisRequest.from_document(doc))
        return
    root = tmp_path / 'run'
    execute_adapter(SixDOFAdapter(), req, root)
    path = root / ('six-dof.json' if kind == 'report' else 'six-dof.csv')
    if kind == 'report':
        report = json.loads(path.read_text())
        report['samples'][-1]['cg_position_ned_m'][0] += 0.1
        path.write_text(json.dumps(report))
    else:
        path.write_text('wrong\n')
    result = json.loads((root / 'result.json').read_text())
    for a in result['artifacts']:
        if a['path'] == path.name:
            a['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    (root / 'result.json').write_text(json.dumps(result))
    with pytest.raises(ValueError, match='semantics'):
        read_six_dof_run(root)
