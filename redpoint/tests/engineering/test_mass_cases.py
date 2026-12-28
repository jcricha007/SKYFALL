# Numerical regression cases migrated from PRISM at 0db8e38.
"""Independent static-loading benchmarks, captured lifecycle and real Tk forms."""
from copy import deepcopy
import gc
import hashlib
import json
import math
from pathlib import Path
from threading import Event
import time
from uuid import uuid4
import pytest
from redpoint.engineering.aircraft import add_configuration, update_configuration, remove_configuration
from redpoint.engineering.analysis_contracts import AnalysisRequest
from redpoint.engineering.analysis_history import archive_analysis, saved_analysis, compare_request
from redpoint.engineering.integrated.model import new_project, load_project, save_project, validate_project
from redpoint.engineering.mass_cases import MassCasesAdapter, get_budget, set_budget, seed_budget, edit_item, remove_item, validate_budget, make_cases_request, assess_cases, read_cases_run, cases_csv
from redpoint.engineering.workspace import ProjectWorkspace

@pytest.fixture(autouse=True)
def collect_tk_on_main_thread():
    yield
    gc.collect()

@pytest.fixture
def project():
    p = new_project()
    p['aircraft'].update(design_mass_kg=16.0, dry_mass_kg=10.0, maximum_takeoff_mass_kg=15.0)
    p['propulsion'].update(engine_count=2, static_thrust_n=100.0, installed_thrust_factor=0.8, thrust_uncertainty_fraction=0.2, weight_g=90000.0)
    dry, payload, fuel = [str(uuid4()) for _ in range(3)]
    budget = {'schema_version': 1, 'items': [{'id': dry, 'name': 'Airframe and engines', 'category': 'dry', 'mass_kg': 10.0, 'position_m': [-1.0, 0.0, 0.0]}, {'id': payload, 'name': 'Payload', 'category': 'payload', 'mass_kg': 2.0, 'position_m': [1.0, 0.0, 0.0]}, {'id': fuel, 'name': 'Tank', 'category': 'fuel', 'mass_kg': 4.0, 'position_m': [-2.0, 0.0, 0.0]}], 'cases': [{'id': str(uuid4()), 'name': 'Full', 'loads_kg': {payload: 2.0, fuel: 4.0}, 'altitude_m': 0.0, 'speed_m_s': 20.0, 'load_factor': 1.0}, {'id': str(uuid4()), 'name': 'Empty tank', 'loads_kg': {payload: 2.0, fuel: 0.0}, 'altitude_m': 5000.0, 'speed_m_s': 30.0, 'load_factor': 2.0}]}
    return set_budget(p, budget)

def request(project):
    return make_cases_request(project, confirm_budget=True)

def test_independent_loading_lift_and_static_installation_benchmarks(project):
    before = deepcopy(project)
    r = request(project)
    report = assess_cases(r)
    full, empty = report['cases']
    q = full['quantities']
    assert project == before
    assert [x['quantities']['assessment_mass']['value'] for x in (full, empty)] == [16, 12]
    assert q['center_of_mass_body'] == {'value': [-1.0, 0.0, 0.0], 'unit': 'm', 'frame': 'body_frd'}
    assert q['center_of_mass_geometry']['value'] == [1.0, 0.0, 0.0]
    assert empty['quantities']['center_of_mass_body']['value'][0] == pytest.approx(-2 / 3)
    rho = 101325 / (287.05287 * 288.15)
    pressure = 0.5 * rho * 20 ** 2
    cl = project['aerodynamics']['maximum_lift_coefficient']
    assert q['required_wing_area']['value'] == pytest.approx(16 * 9.80665 / (pressure * cl), rel=1e-07)
    assert q['static_thrust_to_weight']['value'] == pytest.approx(160 / (16 * 9.80665))
    assert q['lower_static_thrust_to_weight']['value'] == pytest.approx(128 / (16 * 9.80665))
    assert q['takeoff_mass_headroom']['value'] == -1 and full['screens']['mass_within_takeoff_limit'] is False
    assert report['propulsion']['engine_mass_kg'] == 180
    assert q['available_wing_area']['value'] == r.to_document()['aircraft']['references']['area_m2']
    assert full['inertia_tensor_kg_m2'] is None and (not any((x.startswith('Ixx') for x in q)))
    assert report['sampled_case_envelope']['maximum_mass']['case_ids'] == [full['id']]
    assert report['quantities']['minimum_takeoff_headroom']['value'] == -1

def test_positive_lift_load_does_not_scale_static_thrust_to_weight(project):
    budget = get_budget(project)
    a = budget['cases'][0]
    b = deepcopy(a)
    b.update(id=str(uuid4()), name='Two g', load_factor=2.0)
    budget['cases'] = [a, b]
    report = assess_cases(request(set_budget(project, budget)))
    q1, q2 = [x['quantities'] for x in report['cases']]
    assert q2['required_wing_area']['value'] == 2 * q1['required_wing_area']['value']
    assert q2['required_lift_coefficient']['value'] == 2 * q1['required_lift_coefficient']['value']
    assert q2['lower_static_thrust_to_weight'] == q1['lower_static_thrust_to_weight']
    assert report['sampled_case_envelope']['maximum_mass']['case_ids'] == [a['id'], b['id']]

def test_unknown_loaded_locations_and_zero_fuel_are_explicit(project):
    budget = get_budget(project)
    budget['items'][2]['position_m'] = None
    full, empty = assess_cases(request(set_budget(project, budget)))['cases']
    assert full['cg_status'] == 'unknown_locations' and 'center_of_mass_body' not in full['quantities']
    assert full['unknown_location_item_ids'] == [budget['items'][2]['id']]
    assert empty['cg_status'] == 'declared_locations' and empty['quantities']['fuel_mass']['value'] == 0

def test_draft_seed_is_dry_only_and_never_infers_fuel_or_locations(project):
    draft = seed_budget(project)
    assert len(draft['items']) == 1 and draft['items'][0]['mass_kg'] == 10 and (draft['items'][0]['position_m'] is None)
    assert draft['cases'][0]['loads_kg'] == {}
    p = set_budget(project, {'schema_version': 1, 'items': [], 'cases': []})
    validate_project(p)
    with pytest.raises(ValueError, match='requires a dry'):
        request(p)

def test_editing_budget_is_immutable_and_preserves_case_ids(project):
    before = deepcopy(project)
    budget = get_budget(project)
    original = deepcopy(budget)
    item = {'id': str(uuid4()), 'name': 'Extra payload', 'category': 'payload', 'mass_kg': 1.0, 'position_m': None}
    changed = edit_item(budget, item)
    assert budget == original and all((x['loads_kg'][item['id']] == 0 for x in changed['cases']))
    assert [x['id'] for x in changed['cases']] == [x['id'] for x in original['cases']]
    revised = set_budget(project, changed)
    assert revised['lineage']['revision'] > project['lineage']['revision']
    assert project == before
    with pytest.raises(ValueError, match='capacity'):
        edit_item(budget, {**budget['items'][2], 'mass_kg': 1.0})
    assert budget == original
    dry = edit_item(budget, {**budget['items'][2], 'category': 'dry'})
    assert all((budget['items'][2]['id'] not in x['loads_kg'] for x in dry['cases']))
    restored = edit_item(dry, budget['items'][2])
    assert all((x['loads_kg'][budget['items'][2]['id']] == 0 for x in restored['cases']))
    removed = remove_item(budget, budget['items'][2]['id'])
    assert len(removed['items']) == 2 and all((len(x['loads_kg']) == 1 for x in removed['cases']))

@pytest.mark.parametrize('field,value', [('mass', True), ('mass', 0), ('mass', -1), ('mass', float('nan')), ('mass', '3'), ('load', True), ('load', -1), ('load', 5), ('altitude', True), ('altitude', 20001), ('speed', 0), ('speed', False), ('factor', 0), ('factor', 21), ('factor', float('inf')), ('position', [False, 0, 0]), ('position', [0, 0]), ('position', [0, float('nan'), 0]), ('name', ' tank '), ('schema', True)])
def test_rejects_invalid_budget_numbers_and_structure(project, field, value):
    b = get_budget(project)
    if field == 'mass':
        b['items'][2]['mass_kg'] = value
    elif field == 'load':
        b['cases'][0]['loads_kg'][b['items'][2]['id']] = value
    elif field in ('altitude', 'speed', 'factor'):
        b['cases'][0][{'altitude': 'altitude_m', 'speed': 'speed_m_s', 'factor': 'load_factor'}[field]] = value
    elif field == 'position':
        b['items'][0]['position_m'] = value
    elif field == 'name':
        b['items'][0]['name'] = value
    else:
        b['schema_version'] = value
    with pytest.raises(ValueError):
        validate_budget(b)

@pytest.mark.parametrize('change', ['missing_load', 'extra_load', 'duplicate_item', 'duplicate_case', 'duplicate_name', 'unknown_category', 'extra_field', 'too_many_items', 'too_many_cases'])
def test_budget_references_and_limits(project, change):
    b = get_budget(project)
    if change == 'missing_load':
        b['cases'][0]['loads_kg'].pop(b['items'][2]['id'])
    elif change == 'extra_load':
        b['cases'][0]['loads_kg'][str(uuid4())] = 0
    elif change == 'duplicate_item':
        b['items'].append(deepcopy(b['items'][0]))
    elif change == 'duplicate_case':
        b['cases'].append(deepcopy(b['cases'][0]))
    elif change == 'duplicate_name':
        b['items'][1]['name'] = b['items'][0]['name'].upper()
    elif change == 'unknown_category':
        b['items'][0]['category'] = 'engine'
    elif change == 'extra_field':
        b['items'][0]['hidden_mass'] = 20
    elif change == 'too_many_items':
        b['items'] *= 22
    elif change == 'too_many_cases':
        b['cases'] *= 9
    with pytest.raises(ValueError):
        validate_budget(b)

def test_confirmation_and_missing_budget_are_required(project):
    for value in (False, 1, 'yes', None):
        with pytest.raises(ValueError, match='Confirm'):
            make_cases_request(project, confirm_budget=value)
    p = deepcopy(project)
    p.pop('mass_cases')
    with pytest.raises(ValueError, match='Create a mass budget'):
        request(p)
    source = request(project).to_document()
    source['settings']['review_confirmed'] = False
    with pytest.raises(ValueError, match='review'):
        assess_cases(AnalysisRequest.from_document(source))

def test_explicit_cases_ignore_unrelated_launch_conditions_and_live_layout(project):
    expected = assess_cases(request(project))
    project['flight_condition']['launch_speed_m_s'] = 0
    project['flight_condition']['low_speed_altitude_m'] = 30000
    project['mass_properties']['layout_file'] = 'missing-layout.json'
    actual = assess_cases(request(project))
    assert actual['cases'] == expected['cases']
    assert actual['quantities'] == expected['quantities']

def test_other_configuration_budget_edits_do_not_invalidate_current_inputs(project):
    project = add_configuration(project, 'Other', {})
    captured = request(project)
    changed = set_budget(project, seed_budget(project, 'Other'), 'Other')
    assert compare_request(captured, changed) == 'current'

def test_configuration_budgets_are_independent_and_follow_stable_identity(project):
    p = add_configuration(project, 'Twin alternative', {'aircraft.design_mass_kg': 18.0})
    original = get_budget(p)
    assert get_budget(p, 'Twin alternative') is None
    p = set_budget(p, seed_budget(p, 'Twin alternative'), 'Twin alternative')
    r = make_cases_request(p, configuration='Twin alternative', confirm_budget=True)
    renamed = update_configuration(p, 'Twin alternative', {'aircraft.design_mass_kg': 18.0}, new_name='Renamed')
    assert get_budget(renamed, 'Renamed') == get_budget(p, 'Twin alternative') and get_budget(renamed) == original
    assert compare_request(r, renamed) == 'stale'
    removed = remove_configuration(renamed, 'Renamed')
    assert compare_request(r, removed) == 'configuration_missing' and len(removed['mass_cases']['configurations']) == 1
    bad = deepcopy(p)
    bad['mass_cases']['configurations'][str(uuid4())] = original
    with pytest.raises(ValueError, match='unknown configuration'):
        validate_project(bad)

def test_frozen_evaluation_ignores_live_files_builders_and_solver_launches(project, monkeypatch):
    r = request(project)
    expected = assess_cases(r)

    def forbidden(*a, **kw):
        raise AssertionError('Frozen evaluation attempted live input/runtime access')
    monkeypatch.setattr('redpoint.engineering.mass_sizing.make_sizing_request', forbidden)
    monkeypatch.setattr('redpoint.engineering.integrated.geometry.build_aircraft_geometry', forbidden)
    monkeypatch.setattr('subprocess.run', forbidden)
    project.clear()
    assert assess_cases(r) == expected

@pytest.mark.parametrize('field', ['altitude', 'mach', 'alpha', 'beta'])
def test_captured_first_case_condition_cannot_disagree(project, field):
    source = request(project).to_document()
    source['operating_conditions'][field]['value'] += 0.1
    with pytest.raises(ValueError, match='operating conditions'):
        assess_cases(AnalysisRequest.from_document(source))

def test_job_cache_history_freshness_and_frozen_exports(project, tmp_path):
    path = save_project(project, tmp_path / 'case.prism')
    p = load_project(path)
    with_workspace = ProjectWorkspace(tmp_path / 'jobs')
    try:
        first = with_workspace.submit_mass_cases(p, confirm_budget=True, use_cache=False)
        first.wait(30)
        second = with_workspace.submit_mass_cases(p, confirm_budget=True)
        second.wait(30)
        assert second.snapshot()['cache_hit']
        report = read_cases_run(first.directory)['report']
        assert read_cases_run(second.directory)['report'] == report
        p, identifier = archive_analysis(p, path, first.directory)
        details = saved_analysis(p, path, identifier)
        assert details['comparison'] == 'current'
        b = get_budget(p)
        b['cases'][0]['loads_kg'][b['items'][2]['id']] = 3.0
        changed = set_budget(p, b)
        assert compare_request(first.request, changed) == 'stale'
        assert read_cases_run(details['directory'])['report'] == report
        third = with_workspace.submit_mass_cases(changed, confirm_budget=True)
        third.wait(30)
        assert not third.snapshot()['cache_hit']
        missing = deepcopy(p)
        missing.pop('mass_cases')
        assert compare_request(first.request, missing) == 'budget_missing'
        changed['engineering']['project_id'] = str(uuid4())
        assert compare_request(first.request, changed) == 'different_project'
        csv_path = next((x['path'] for x in read_cases_run(first.directory)['result']['artifacts'] if x['path'].endswith('mass-cases.csv')))
        assert (first.directory / csv_path).read_bytes() == cases_csv(report).encode()
    finally:
        with_workspace.close()

@pytest.mark.parametrize('artifact', ['mass-cases.json', 'mass-cases.csv'])
def test_resealed_numeric_or_csv_tampering_is_rejected(project, tmp_path, artifact):
    workspace = ProjectWorkspace(tmp_path / 'jobs')
    try:
        job = workspace.submit_mass_cases(project, confirm_budget=True)
        job.wait(30)
        result_path = job.directory / 'result.json'
        result = json.loads(result_path.read_text())
        entry = next((x for x in result['artifacts'] if Path(x['path']).name == artifact))
        target = job.directory / entry['path']
        if artifact.endswith('json'):
            doc = json.loads(target.read_text())
            doc['cases'][0]['quantities']['assessment_mass']['value'] += 1
            target.write_text(json.dumps(doc))
        else:
            target.write_bytes(target.read_bytes().replace(b'16.0', b'26.0'))
        entry['sha256'] = hashlib.sha256(target.read_bytes()).hexdigest()
        result_path.write_text(json.dumps(result))
        with pytest.raises(ValueError, match='disagrees'):
            read_cases_run(job.directory)
    finally:
        workspace.close()

def test_cooperative_cancel_does_not_publish_a_cached_success(project, tmp_path, monkeypatch):
    entered, release = (Event(), Event())
    original = MassCasesAdapter.execute_job

    def controlled(self, request, directory, context):
        entered.set()
        assert release.wait(15)
        return original(self, request, directory, context)
    monkeypatch.setattr(MassCasesAdapter, 'execute_job', controlled)
    workspace = ProjectWorkspace(tmp_path / 'jobs')
    try:
        job = workspace.submit_mass_cases(project, confirm_budget=True)
        assert entered.wait(15)
        job.cancel()
        assert not workspace.ready_to_close()
        release.set()
        assert job.wait(30).to_document()['status'] == 'cancelled'
        fresh = workspace.submit_mass_cases(project, confirm_budget=True)
        fresh.wait(30)
        assert fresh.snapshot()['status'] == 'succeeded' and (not fresh.snapshot()['cache_hit'])
    finally:
        release.set()
        workspace.close()
    with pytest.raises(RuntimeError, match='closed'):
        workspace.submit_mass_cases(project, confirm_budget=True)


def test_actual_desktop_budget_forms_run_retain_and_close_wait(project,tmp_path,monkeypatch):
    import tkinter as tk
    from tkinter import ttk
    from ui_harness import EngineeringTestWindow as IntegratedWorkflowUI
    import ui_harness as workspace_ui
    from redpoint.engineering import mass_sizing_ui
    try:root=tk.Tk()
    except tk.TclError:pytest.skip('Tk display unavailable')
    root.withdraw();errors=[];app=None
    monkeypatch.setattr(workspace_ui,'APP_DATA_DIRECTORY',tmp_path)
    monkeypatch.setattr(mass_sizing_ui.messagebox,'showerror',lambda *a,**kw:errors.append(a))
    def descendants(widget):
        for child in widget.winfo_children():
            yield child;yield from descendants(child)
    def fill_form(dialog,values):
        for widget in descendants(dialog):
            if isinstance(widget,(ttk.Entry,ttk.Combobox)):
                index=int(widget.grid_info()['row'])
                if index in values:
                    if isinstance(widget,ttk.Combobox):widget.set(values[index])
                    else:widget.delete(0,'end');widget.insert(0,values[index])
        root.update()
        next(x for x in descendants(dialog) if isinstance(x,ttk.Button) and x.cget('text')=='Apply to draft project').invoke()
        root.update()
    def drain(panel):
        deadline=time.monotonic()+30
        while panel.busy() and time.monotonic()<deadline:root.update();time.sleep(.01)
        panel._poll();assert not panel.busy()
    try:
        app=IntegratedWorkflowUI(root);app.project=project;app.project_path=save_project(project,tmp_path/'desktop.prism')
        assert app.book.nav.item(str(app.propulsion_cases_panel), 'text') == 'Propulsion Cases'
        app.book.select(app.propulsion_cases_panel);root.update()
        assert app.notebook.select()==str(app.propulsion_cases_panel)
        panel=app.mass_cases_panel;panel.refresh_saved()
        assert len(panel.items.get_children())==3 and len(panel.cases.get_children())==2
        item=get_budget(project)['items'][0];panel.items.selection_set(item['id'])
        panel.confirm.set(True);dialog=panel.item_form(True)
        fill_form(dialog,{0:'Airframe and engines reviewed',2:'11',3:'-1',4:'0',5:'0'})
        assert get_budget(app.project)['items'][0]['mass_kg']==11 and not panel.confirm.get()
        dialog=panel.case_form();fill_form(dialog,{0:'New zero-load case',1:'1000',2:'25',3:'1.5',4:'1',5:'0'})
        assert len(get_budget(app.project)['cases'])==3
        panel.confirm.set(True);panel.run();drain(panel)
        assert panel.directory is not None and 'whole-aircraft mass budget' in panel.summary.get('1.0','end')
        panel.retain();panel.open_saved();assert 'current' in panel.message.get()
        selected=panel.directory;captured=panel.summary.get('1.0','end')
        budget=get_budget(app.project);updated=deepcopy(budget);updated['items'][0]['mass_kg']=12
        panel._commit(updated,budget,'baseline');panel.compare();assert 'stale' in panel.message.get()
        assert panel.directory==selected and panel.summary.get('1.0','end')==captured
        monkeypatch.setattr(mass_sizing_ui.filedialog,'askdirectory',lambda **kw:'');panel.open();assert panel.directory==selected
        # Close must cancel and wait for a real shared worker without destroying Tk early.
        entered,release=Event(),Event();original=MassCasesAdapter.execute_job
        def controlled(self,request,directory,context):
            entered.set();assert release.wait(15);return original(self,request,directory,context)
        monkeypatch.setattr(MassCasesAdapter,'execute_job',controlled)
        panel.confirm.set(True);panel.reuse.set(False);panel.run();assert entered.wait(15)
        closed=[];app.request_close(lambda:closed.append(True));assert not closed
        release.set();deadline=time.monotonic()+30
        while not closed and time.monotonic()<deadline:root.update();time.sleep(.01)
        assert closed==[True] and not panel.busy() and not errors
    finally:
        if 'release' in locals():release.set()
        if app:app.close()
        root.destroy()
