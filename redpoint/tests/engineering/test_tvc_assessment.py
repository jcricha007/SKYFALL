# Numerical regression cases migrated from PRISM at 0db8e38.
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import shutil
from threading import Event
import pytest
from redpoint.engineering.analysis_contracts import AnalysisRequest
from redpoint.engineering.analysis_history import archive_analysis, saved_analysis, compare_request
from redpoint.engineering.com_layout import Component, layout_document
from redpoint.engineering.integrated.model import new_project, save_project, load_project
from redpoint.engineering.mass_sizing import make_sizing_request, MassSizingAdapter
from redpoint.engineering.analysis_adapters import execute_adapter
from redpoint.engineering.tvc_assessment import draft_tvc_definition, validate_definition, capture_mass_source, verify_mass_source, make_tvc_request, assess_tvc, read_tvc_run, TVCAdapter
from redpoint.engineering.workspace import ProjectWorkspace

@pytest.fixture
def source(tmp_path):
    components = [Component('left', 'box', [-1, 0, 0], dims={'lx': 1, 'ly': 2, 'lz': 3}, mass_mode='direct', mass_direct=2), Component('right', 'box', [1, 0, 0], dims={'lx': 1, 'ly': 2, 'lz': 3}, mass_mode='direct', mass_direct=2)]
    path = tmp_path / 'layout.json'
    path.write_text(json.dumps(layout_document(components, [-2, 0, 0])))
    p = new_project()
    p['mass_properties']['layout_file'] = str(path)
    request = make_sizing_request(p, mass_basis='layout', confirm_layout_body_frame=True)
    folder = tmp_path / 'mass-run'
    result = execute_adapter(MassSizingAdapter(), request, folder).to_document()
    assert result['status'] == 'succeeded'
    return (p, folder, path)

def definition(mode='internal'):
    d = draft_tvc_definition()
    d['bench_thrust_n'] = 1000.0
    if mode == 'external':
        d.update(configuration='external', roll_correction_rad=0.0)
    return d

def request(source, mode='internal'):
    return make_tvc_request(source[1], definition(mode), confirmed=True)

def test_external_independent_torque_force_area_and_axis_benchmark(source):
    report = assess_tvc(request(source, 'external'))
    r = report['sizing']
    q = report['quantities']
    d = definition('external')
    alpha = 4 * d['theta_max_rad'] / d['correction_time_s'] ** 2
    pitch = 22 / 3 * alpha * 1.5
    yaw = 17 / 3 * alpha * 1.5
    force = pitch / 2
    expected_area = force * math.pi * 0.05 ** 2 / (800 * 0.65 * math.sin(d['deflection_rad']))
    assert r['I_pitch_kgm2'] == pytest.approx(22 / 3) and r['I_yaw_kgm2'] == pytest.approx(17 / 3)
    assert q['pitch_required_moment'] == {'value': pytest.approx(pitch), 'unit': 'N*m'}
    assert q['yaw_required_moment']['value'] == pytest.approx(yaw)
    assert q['required_vane_area']['value'] == pytest.approx(expected_area)
    assert r['F_side_N'] == pytest.approx(force) and r['model_version'] == 2
    assert r['M_ctrl_Nm'] == pytest.approx(pitch)
    assert report['source_mass']['mass_properties']['tensor_reference'] == 'aggregate_center_of_mass'
    assert report['screening_status'] == 'met' and report['source_mass']['screening_status'] == 'attention'
    assert report['engineering_validity'] == 'not_assessed'

def test_internal_rest_to_rest_roll_and_simultaneous_allocation_benchmark(source):
    d = definition()
    d['combine_axes'] = True
    r = assess_tvc(make_tvc_request(source[1], d, confirmed=True))['sizing']
    pitch = 22 / 3 * (4 * d['theta_max_rad']) * 1.5 / (2 * 2)
    roll = 13 / 3 * (4 * d['roll_correction_rad']) * 1.5 / (4 * 0.03)
    assert r['I_roll_kgm2'] == pytest.approx(13 / 3) and r['roll_requirement_mode'] == 'rest-to-rest'
    assert r['F_vane_gov_N'] == pytest.approx(pitch + roll)
    total = pitch + roll + abs(pitch - roll) + 2 * roll
    assert r['A_frac_worst'] == pytest.approx(total / (800 * 0.65))

@pytest.mark.parametrize('key,value', [('schema_version', True), ('bench_thrust_n', True), ('correction_time_s', 0), ('vane_effectiveness', 1.1), ('deflection_rad', math.pi / 2), ('theta_max_rad', math.pi + 0.01), ('roll_arm_m', 0.2), ('moment_safety_factor', 0.9), ('plume_engine_count', 2), ('installed_thrust_factor', 0), ('pitch_disturbance_nm', -1), ('bench_thrust_n', float('nan')), ('combine_axes', 1)])
def test_definition_rejects_ambiguous_or_out_of_domain_inputs(key, value):
    d = definition()
    d[key] = value
    with pytest.raises(ValueError):
        validate_definition(d)

def test_external_roll_demand_and_confirmation_are_explicit(source):
    d = definition('external')
    d['roll_correction_rad'] = 0.1
    with pytest.raises(ValueError, match='roll'):
        validate_definition(d)
    with pytest.raises(ValueError, match='Confirm'):
        make_tvc_request(source[1], definition())

def modified_source(source, tmp_path, kind):
    p = deepcopy(source[0])
    doc = json.loads(source[2].read_text())
    if kind == 'coupled':
        doc['components'][0]['rot'] = [0, 0, 30]
    elif kind == 'offset':
        doc['gimbal'] = [-2, 0.1, 0]
    elif kind == 'zero_arm':
        doc['gimbal'] = [0, 0, 0]
    elif kind == 'multi':
        p['propulsion']['engine_count'] = 2
    path = tmp_path / (kind + '.json')
    path.write_text(json.dumps(doc))
    p['mass_properties']['layout_file'] = str(path)
    req = make_sizing_request(p, mass_basis='layout', confirm_layout_body_frame=True)
    folder = tmp_path / kind
    assert execute_adapter(MassSizingAdapter(), req, folder).to_document()['status'] == 'succeeded'
    return folder

@pytest.mark.parametrize('kind,reason', [('coupled', 'coupled_inertia'), ('offset', 'force_point_not_on'), ('zero_arm', 'axial_moment_arm'), ('multi', 'multi_engine_force')])
def test_unsupported_scalar_axis_context_is_blocked_without_fabricated_results(source, tmp_path, kind, reason):
    folder = modified_source(source, tmp_path, kind)
    report = assess_tvc(make_tvc_request(folder, definition(), confirmed=True))
    assert report['screening_status'] == 'blocked' and report['applicability']['coverage'] == 'blocked'
    assert not report['quantities'] and report['sizing'] is None and any((reason in r for r in report['applicability']['reasons']))

def test_plume_coverage_exceeded_suppresses_unphysical_thrust(source):
    d = definition()
    d['bench_thrust_n'] = 1.0
    report = assess_tvc(make_tvc_request(source[1], d, confirmed=True))
    assert report['applicability']['coverage'] == 'model_domain_exceeded' and report['screening_status'] == 'attention'
    assert report['quantities']['projected_plume_fraction']['value'] > 1
    assert 'ideal_loss_axial_thrust' not in report['quantities'] and report['sizing']['T_net_N'] is None
    assert report['sizing']['TWR_net'] is None

def test_source_design_mass_cannot_invent_inertia(source, tmp_path):
    folder = tmp_path / 'design'
    execute_adapter(MassSizingAdapter(), make_sizing_request(source[0]), folder)
    with pytest.raises(ValueError, match='intrinsic inertia'):
        make_tvc_request(folder, definition(), confirmed=True)

@pytest.mark.parametrize('change', ['pins', 'unsafe', 'source_csv', 'outer_geometry', 'report', 'csv'])
def test_source_and_resealed_report_corruption_rejected(source, tmp_path, change):
    capture = capture_mass_source(source[1])
    if change in {'pins', 'unsafe', 'source_csv'}:
        if change == 'pins':
            capture['pins']['request.json'] = '0' * 64
        elif change == 'unsafe':
            capture['files']['../outside'] = capture['files'].pop('request.json')
            capture['pins']['../outside'] = capture['pins'].pop('request.json')
        else:
            name = next((n for n in capture['files'] if n.endswith('.csv')))
            capture['files'][name] = 'wrong\n'
            raw = capture['files'][name].encode()
            capture['pins'][name] = hashlib.sha256(raw).hexdigest()
            result = json.loads(capture['files']['result.json'])
            for a in result['artifacts']:
                if a['path'] == name:
                    a['sha256'] = capture['pins'][name]
            capture['files']['result.json'] = json.dumps(result)
            capture['pins']['result.json'] = hashlib.sha256(capture['files']['result.json'].encode()).hexdigest()
        with pytest.raises(ValueError):
            verify_mass_source(capture)
    else:
        req = make_tvc_request(capture, definition(), confirmed=True)
        if change == 'outer_geometry':
            d = req.to_document()
            d['geometry']['curves'][0]['points'][0][0] += 0.01
            with pytest.raises(ValueError, match='context differs'):
                assess_tvc(AnalysisRequest.from_document(d))
        else:
            root = tmp_path / 'run'
            execute_adapter(TVCAdapter(), req, root)
            name = 'tvc-assessment.json' if change == 'report' else 'tvc-assessment.csv'
            path = root / name
            if change == 'report':
                d = json.loads(path.read_text())
                d['quantities']['required_vane_area']['value'] *= 2
                path.write_text(json.dumps(d))
            else:
                path.write_text('wrong\n')
            result = json.loads((root / 'result.json').read_text())
            for a in result['artifacts']:
                if a['path'] == name:
                    a['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
            (root / 'result.json').write_text(json.dumps(result))
            with pytest.raises(ValueError):
                read_tvc_run(root)
