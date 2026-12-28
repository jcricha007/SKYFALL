# Numerical regression cases migrated from PRISM at 0db8e38.
"""Independent numerical benchmarks and frozen engineering workflow checks."""
from copy import deepcopy
import gc
import json
import math
from pathlib import Path
import shutil
from threading import Event
import time
import numpy as np
import pytest
from redpoint.engineering.aircraft import add_configuration
from redpoint.engineering.analysis_contracts import AnalysisRequest
from redpoint.engineering.analysis_history import compare_request, archive_analysis, saved_analysis
from redpoint.engineering.com_layout import Component, layout_document
from redpoint.engineering.integrated.model import new_project, save_project, load_project
from redpoint.engineering.mass_sizing import make_sizing_request, assess_request, read_sizing_run, MassSizingAdapter, LayoutSourceError
from redpoint.engineering.workspace import ProjectWorkspace

@pytest.fixture(autouse=True)
def collect_tk_on_main_thread():
    yield
    gc.collect()

@pytest.fixture
def project(tmp_path):
    components = [Component('left box', 'box', [-1, 0, 0], dims={'lx': 1, 'ly': 2, 'lz': 3}, mass_mode='direct', mass_direct=2), Component('right box', 'box', [1, 0, 0], dims={'lx': 1, 'ly': 2, 'lz': 3}, mass_mode='direct', mass_direct=2)]
    path = tmp_path / 'layout.json'
    path.write_text(json.dumps(layout_document(components, [-2, 0, 0])))
    project = new_project()
    project['mass_properties']['layout_file'] = str(path)
    return project

def layout_request(project):
    return make_sizing_request(project, mass_basis='layout', confirm_layout_body_frame=True)

def test_two_box_inertia_parallel_axis_and_frame_benchmark(project):
    request = layout_request(project)
    report = assess_request(request)
    props = report['mass_properties']
    assert report['quantities']['assessment_mass']['value'] == 4
    assert props['center_of_mass_m'] == [0, 0, 0] and props['frame'] == 'body_frd'
    np.testing.assert_allclose(props['inertia_tensor_kg_m2'], np.diag([13 / 3, 22 / 3, 17 / 3]), atol=1e-12)
    assert props['com_to_gimbal_vector_m'] == [-2, 0, 0]
    assert props['tensor_reference'] == 'aggregate_center_of_mass'
    assert report['quantities']['Ixy']['value'] == 0
    assert report['quantities']['Ixx']['frame'] == 'body_frd'
    assert report['screens']['mass_not_below_declared_dry'] is False

def test_rotated_asymmetric_layout_and_off_diagonal_tensor(project):
    path = Path(project['mass_properties']['layout_file'])
    data = json.loads(path.read_text())
    data['components'] = data['components'][:1]
    data['components'][0]['pos'] = [-1, 2, -3]
    data['components'][0]['rot'] = [0, 0, 45]
    path.write_text(json.dumps(data))
    report = assess_request(layout_request(project))
    props = report['mass_properties']
    local = np.diag([13 / 6, 5 / 3, 5 / 6])
    c = math.sqrt(0.5)
    rotation = np.array([[c, -c, 0], [c, c, 0], [0, 0, 1]])
    np.testing.assert_allclose(props['inertia_tensor_kg_m2'], rotation @ local @ rotation.T, atol=1e-12)
    assert props['center_of_mass_geometry_m'] == [1, 2, 3]
    assert report['quantities']['Ixy']['value'] == pytest.approx(0.25)

def test_lift_equation_and_twin_thrust_independent_benchmark(project):
    project = add_configuration(project, 'Twin', {'propulsion.engine_count': 2, 'propulsion.installed_thrust_factor': 0.8, 'propulsion.thrust_uncertainty_fraction': 0.25, 'flight_condition.launch_speed_m_s': 10.0})
    request = make_sizing_request(project, configuration='Twin')
    report = assess_request(request)
    q = report['quantities']
    operating = request.to_document()['operating_conditions']
    assert operating['altitude']['value'] == project['flight_condition']['low_speed_altitude_m']
    assert operating['mach']['value'] < 0.1
    weight = 20 * 9.80665
    rho = report['conditions']['density_kg_m3']
    pressure = 0.5 * rho * 10 ** 2
    expected_thrust = 2 * project['propulsion']['static_thrust_n'] * 0.8
    assert q['required_wing_area']['value'] == pytest.approx(weight / (pressure * project['aerodynamics']['maximum_lift_coefficient']))
    assert q['required_lift_coefficient']['value'] == pytest.approx(weight / (pressure * 0.8))
    assert q['installed_static_thrust']['value'] == pytest.approx(expected_thrust)
    assert q['lower_static_thrust_to_weight']['value'] == pytest.approx(expected_thrust * 0.75 / weight)
    assert report['screening_status'] == 'attention' and (not report['screens']['lift_at_launch_speed'])
    assert report['mass_properties'] is None and 'Ixx' not in q

def test_solved_area_not_ignored_wing_draft_and_slot_inventory_not_mass_basis(project):
    project['geometry']['wing']['horizontal_te'] = True
    project['wing']['aspect_ratio'] = 8
    project['engineering']['component_slots']['fuselage']['mass_kg'] = 100
    report = assess_request(make_sizing_request(project))
    request = make_sizing_request(project)
    assert report['quantities']['available_wing_area']['value'] == request.to_document()['aircraft']['references']['area_m2']
    assert report['quantities']['assessment_mass']['value'] == project['aircraft']['design_mass_kg']
    assert report['mass_inventory']['known_mass_kg'] >= 100 and report['mass_inventory']['unknown_slots']

def test_capture_and_history_never_read_live_sources_in_worker(project, tmp_path, monkeypatch):
    request = layout_request(project)
    expected = assess_request(request)
    Path(project['mass_properties']['layout_file']).unlink()

    def forbidden(*a, **kw):
        pytest.fail('Worker/historical inspection must use frozen inputs')
    monkeypatch.setattr('redpoint.engineering.mass_sizing._capture_layout', forbidden)
    monkeypatch.setattr('redpoint.engineering.integrated.geometry.build_aircraft_geometry', forbidden)
    monkeypatch.setattr('subprocess.Popen', forbidden)
    from redpoint.engineering.analysis_adapters import execute_adapter
    run = tmp_path / 'run'
    result = execute_adapter(MassSizingAdapter(), request, run)
    assert result.to_document()['status'] == 'succeeded'
    assert read_sizing_run(run)['report'] == expected
    assert (run / 'mass-sizing.csv').read_text().startswith('quantity,value,unit,frame')

def test_cache_retain_freshness_and_source_unavailable(project, tmp_path):
    workspace = ProjectWorkspace(tmp_path / 'jobs')
    try:
        first = workspace.submit_sizing(project, mass_basis='layout', confirm_layout_body_frame=True)
        first.wait(15)
        second = workspace.submit_sizing(project, mass_basis='layout', confirm_layout_body_frame=True)
        second.wait(15)
        assert second.snapshot()['cache_hit']
        assert read_sizing_run(first.directory)['report'] == read_sizing_run(second.directory)['report']
        project_path = save_project(project, tmp_path / 'project.prism')
        saved, identifier = archive_analysis(project, project_path, first.directory)
        assert saved_analysis(saved, project_path, identifier)['comparison'] == 'current'
        layout = Path(project['mass_properties']['layout_file'])
        data = json.loads(layout.read_text())
        data['components'][0]['mass_direct'] = 3
        layout.write_text(json.dumps(data))
        assert compare_request(first.request, project) == 'stale'
        changed = workspace.submit_sizing(project, mass_basis='layout', confirm_layout_body_frame=True)
        changed.wait(15)
        assert not changed.snapshot()['cache_hit']
        layout.unlink()
        assert compare_request(first.request, project) == 'source_unavailable'
        assert read_sizing_run(first.directory)['report']['quantities']['assessment_mass']['value'] == 4
        assert saved_analysis(saved, project_path, identifier)['comparison'] == 'source_unavailable'
    finally:
        workspace.close()

def test_explicit_configuration_and_model_vs_source_freshness(project, tmp_path):
    project = add_configuration(project, 'Twin', {'propulsion.engine_count': 2})
    request = make_sizing_request(project, configuration='Twin')
    changed = deepcopy(project)
    changed['aircraft']['design_mass_kg'] = 21
    assert compare_request(request, changed) == 'stale'
    assert compare_request(request, new_project()) == 'different_project'
    changed = deepcopy(project)
    changed['design_configurations']['items'] = changed['design_configurations']['items'][:1]
    assert compare_request(request, changed) == 'configuration_missing'
    Path(project['mass_properties']['layout_file']).unlink()
    assert compare_request(request, project) == 'current'
    layout = tmp_path / 'bad.json'
    layout.write_text('{}')
    project['mass_properties']['layout_file'] = str(layout)
    with pytest.raises(LayoutSourceError):
        layout_request(project)

@pytest.mark.parametrize('mutation', ['frame', 'empty', 'unknown_version', 'duplicate', 'nan', 'bool_mass', 'bool_pos', 'bad_dimension', 'too_many'])
def test_invalid_layouts_cannot_fall_back_to_design_mass(project, mutation):
    path = Path(project['mass_properties']['layout_file'])
    data = json.loads(path.read_text())
    if mutation == 'frame':
        data['frame'] = 'geometry_aru'
    elif mutation == 'empty':
        data['components'] = []
    elif mutation == 'unknown_version':
        data['schema_version'] = 3
    elif mutation == 'bool_mass':
        data['components'][0]['mass_direct'] = True
    elif mutation == 'bool_pos':
        data['components'][0]['pos'][0] = False
    elif mutation == 'bad_dimension':
        data['components'][0]['dims']['lx'] = -1
    elif mutation == 'too_many':
        data['components'] *= 257
    elif mutation == 'nan':
        data['gimbal'][0] = float('nan')
    if mutation == 'duplicate':
        path.write_text('{"components":[],"components":[]}')
    else:
        path.write_text(json.dumps(data))
    with pytest.raises((LayoutSourceError, ValueError)):
        layout_request(project)

@pytest.mark.parametrize('basis,confirm', [('guess', False), ('layout', False), ('design', True)])
def test_mass_basis_and_frame_must_be_explicit(project, basis, confirm):
    with pytest.raises(ValueError):
        make_sizing_request(project, mass_basis=basis, confirm_layout_body_frame=confirm)

def test_tampered_result_rejected_even_with_updated_checksums(project, tmp_path):
    from redpoint.engineering.analysis_adapters import execute_adapter
    request = make_sizing_request(project)
    run = tmp_path / 'run'
    execute_adapter(MassSizingAdapter(), request, run)
    result = json.loads((run / 'result.json').read_text())
    result['quantities']['assessment_mass']['value'] += 1
    (run / 'result.json').write_text(json.dumps(result))
    with pytest.raises(ValueError, match='disagrees'):
        read_sizing_run(run)

@pytest.mark.parametrize('name,value', [('altitude', 1000), ('mach', 0.9), ('alpha', 0.1), ('beta', 0.2)])
def test_inconsistent_operating_conditions_cannot_be_ignored(project, name, value):
    doc = make_sizing_request(project).to_document()
    doc['operating_conditions'][name]['value'] = value
    with pytest.raises(ValueError, match='operating conditions'):
        assess_request(AnalysisRequest.from_document(doc))


def test_desktop_assessment_retain_compare_and_close_wait(project,tmp_path,monkeypatch):
    import tkinter as tk
    from ui_harness import EngineeringTestWindow as IntegratedWorkflowUI
    import ui_harness as workspace_ui
    from redpoint.engineering import mass_sizing_ui as ui
    try:root=tk.Tk()
    except tk.TclError:pytest.skip('Tk display unavailable')
    root.withdraw();errors=[];app=None
    monkeypatch.setattr(workspace_ui,'APP_DATA_DIRECTORY',tmp_path)
    monkeypatch.setattr(ui.messagebox,'showerror',lambda *a,**kw:errors.append(a))
    try:
        app=IntegratedWorkflowUI(root);app.project=project;app.project_path=save_project(project,tmp_path/'desktop.prism')
        panel=app.mass_sizing_panel;panel.refresh_saved();panel.basis.set('layout');panel.confirm.set(True)
        panel.run();deadline=time.monotonic()+30
        while panel.busy() and time.monotonic()<deadline:root.update();time.sleep(.01)
        panel._poll();assert panel.directory is not None and not errors
        assert 'assessment mass: 4 kg' in panel.summary.get('1.0','end')
        panel.retain();assert len(panel._choices)==1
        panel.open_saved();assert 'current' in panel.message.get()
        path=Path(project['mass_properties']['layout_file']);path.unlink();panel.compare()
        assert 'source_unavailable' in panel.message.get()
        selected=panel.directory;monkeypatch.setattr(ui.filedialog,'askdirectory',lambda **kw:'');panel.open();assert panel.directory==selected
        # Capture a blocked worker to prove normal application close waits and cancels it.
        entered,release=Event(),Event();original=MassSizingAdapter.execute_job
        def controlled(self,request,directory,context):
            entered.set();assert release.wait(15);return original(self,request,directory,context)
        monkeypatch.setattr(MassSizingAdapter,'execute_job',controlled)
        panel.basis.set('design');panel.reuse.set(False);panel.run();assert entered.wait(15)
        closed=[];app.request_close(lambda:closed.append(True));assert not closed
        release.set();deadline=time.monotonic()+30
        while not closed and time.monotonic()<deadline:root.update();time.sleep(.01)
        assert closed==[True] and not panel.busy()
    finally:
        if 'release' in locals():release.set()
        if app:app.close()
        root.destroy()
