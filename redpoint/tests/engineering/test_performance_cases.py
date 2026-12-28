# Numerical regression cases migrated from PRISM at 0db8e38.
"""Independent low-speed force balances, availability boundaries and captured lifecycle."""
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
from redpoint.engineering.aircraft import add_configuration, remove_configuration, update_configuration
from redpoint.engineering.analysis_contracts import AnalysisRequest
from redpoint.engineering.analysis_history import compare_request
from redpoint.engineering.integrated.model import new_project, save_project, load_project, validate_project
from redpoint.engineering.mass_cases import get_budget, set_budget
from legacy_fixtures import example_budget
from legacy_fixtures import example_operating_map
from redpoint.engineering.propulsion_operating import get_operating_map, set_operating_map
from redpoint.engineering.performance_cases import PerformanceCasesAdapter, draft_aero_definition, get_aero_definition, set_aero_definition, validate_aero_definition, make_performance_request, assess_performance, read_performance_run
from redpoint.engineering.workspace import ProjectWorkspace

@pytest.fixture(autouse=True)
def collect_tk_on_main_thread():
    yield
    gc.collect()

@pytest.fixture
def project():
    p = new_project()
    p['propulsion'].update(engine_count=2, installed_thrust_factor=0.5)
    budget = example_budget(p)
    for case in budget['cases']:
        case.update(speed_m_s=40.0, load_factor=1.0)
    p = set_budget(p, budget)
    p = set_operating_map(p, example_operating_map())
    model = draft_aero_definition(p)
    model.update(source='Synthetic test polar, not validation data', drag_multiplier=1.2)
    return set_aero_definition(p, model)

def request(project):
    return make_performance_request(project, confirm_inputs=True)

def test_independent_lift_drag_thrust_and_power_benchmark(project):
    original = deepcopy(project)
    r = request(project)
    report = assess_performance(r)
    q = report['cases'][0]['performance']['quantities']
    refs = report['reference_geometry']
    density = 101325 / (287.05287 * 288.15)
    pressure = 0.5 * density * 40 ** 2
    cl = 24 * 9.80665 / (pressure * refs['area_m2'])
    ar = refs['span_m'] ** 2 / refs['area_m2']
    induced = cl ** 2 / (math.pi * 0.75 * ar)
    raw_drag = pressure * refs['area_m2'] * (0.03 + induced)
    reduced = 151.2
    assert q['dynamic_pressure']['value'] == pytest.approx(pressure, rel=1e-07)
    assert q['required_lift_coefficient']['value'] == pytest.approx(cl, rel=1e-07)
    assert q['induced_drag_coefficient']['value'] == pytest.approx(induced, rel=1e-07)
    assert q['model_drag']['value'] == pytest.approx(raw_drag, rel=1e-07)
    assert q['allowed_drag']['value'] == pytest.approx(raw_drag * 1.2, rel=1e-07)
    assert q['model_lift_to_drag']['value'] == pytest.approx(cl / (0.03 + induced), rel=1e-07)
    assert q['allowed_lift_to_drag']['value'] == pytest.approx(q['model_lift_to_drag']['value'] / 1.2)
    assert q['lower_operating_thrust']['value'] == pytest.approx(reduced)
    margin = reduced - raw_drag * 1.2
    assert q['lower_thrust_margin']['value'] == pytest.approx(margin, rel=1e-07)
    assert q['force_balance_acceleration'] == {'value': pytest.approx(margin / 24, rel=1e-07), 'unit': 'm/s2'}
    assert q['excess_power'] == {'value': pytest.approx(margin * 40, rel=1e-07), 'unit': 'W'}
    assert q['installed_fuel_flow']['value'] == pytest.approx(0.056)
    assert report['coverage']['joint_cases'] == 2 and report['screening_status'] == 'margins_met'
    assert project == original
    project['performance_inputs']['configurations'].clear()
    assert assess_performance(r) == report

def test_load_factor_changes_induced_drag_without_scaling_thrust(project):
    b = get_budget(project)
    original = deepcopy(b['cases'][0])
    b['cases'] = [original, {**deepcopy(original), 'id': str(uuid4()), 'name': 'Two g', 'load_factor': 2.0}]
    rows = assess_performance(request(set_budget(project, b)))['cases']
    one, two = [x['performance']['quantities'] for x in rows]
    assert two['induced_drag_coefficient']['value'] == pytest.approx(4 * one['induced_drag_coefficient']['value'])
    assert two['zero_lift_drag'] == one['zero_lift_drag']
    assert two['lower_operating_thrust'] == one['lower_operating_thrust']
    assert two['lower_thrust_margin']['value'] < one['lower_thrust_margin']['value']

def test_zero_cd0_keeps_induced_drag_and_new_quantity_units(project):
    from redpoint.engineering.conventions.units import to_si
    data = get_aero_definition(project)
    data['zero_lift_drag_coefficient'] = 0.0
    row = assess_performance(request(set_aero_definition(project, data)))['cases'][0]['performance']['quantities']
    assert row['zero_lift_drag']['value'] == 0 and row['induced_drag']['value'] > 0
    assert row['model_drag'] == row['induced_drag']
    for value, unit, dimension in [(100, 'Pa', 'pressure'), (50, 'W', 'power'), (-2, 'm/s2', 'acceleration')]:
        assert to_si(value, unit, dimension=dimension) == value

@pytest.mark.parametrize('change', ['adapter', 'unreviewed', 'extra_setting', 'null_map', 'zero_span', 'overflow_span'])
def test_captured_contract_rejects_incompatible_inputs(project, change):
    source = request(project).to_document()
    if change == 'adapter':
        source['adapter_id'] = 'unsupported'
    elif change == 'unreviewed':
        source['settings']['review_confirmed'] = False
    elif change == 'extra_setting':
        source['settings']['guessed_drag'] = 1
    elif change == 'null_map':
        source['settings']['operating_map'] = None
    elif change == 'zero_span':
        source['aircraft']['references']['span_m'] = 0.0
    else:
        source['aircraft']['references']['span_m'] = 1e+308
    with pytest.raises(ValueError):
        assess_performance(AnalysisRequest.from_document(source))

@pytest.mark.parametrize('case_change,definition_change,expected', [({'speed_m_s': 200.0}, {}, 'outside_declared_mach_range'), ({'speed_m_s': 5.0}, {}, 'lift_limit_exceeded'), ({}, {'maximum_valid_lift_coefficient': 0.1}, 'outside_declared_lift_range'), ({}, {'minimum_mach': 0.2}, 'outside_declared_mach_range')])
def test_unavailable_aerodynamics_never_extrapolates_drag_or_force_balance(project, case_change, definition_change, expected):
    b = get_budget(project)
    b['cases'][0].update(case_change)
    p = set_budget(project, b)
    model = get_aero_definition(p)
    model.update(definition_change)
    row = assess_performance(request(set_aero_definition(p, model)))['cases'][0]['performance']
    assert row['aerodynamic_status'] == expected
    assert 'allowed_drag' not in row['quantities'] and 'lower_thrust_margin' not in row['quantities']
    assert row['checks']['reduced_thrust_covers_drag'] is None

def test_optional_and_uncovered_propulsion_never_uses_static_fallback(project):
    no_map = set_operating_map(project, None)
    report = assess_performance(request(no_map))
    assert report['screening_status'] == 'incomplete'
    assert report['coverage'] == {'aerodynamic_cases': 2, 'propulsion_cases': 0, 'joint_cases': 0, 'total_cases': 2}
    for row in report['cases']:
        assert row['performance']['propulsion_status'] == 'operating_map_missing'
        assert 'allowed_drag' in row['performance']['quantities']
        assert 'lower_operating_thrust' not in row['performance']['quantities']
    assert report['sampled_performance_envelope']['minimum_lower_thrust_margin']['status'] == 'unavailable'
    b = get_budget(project)
    b['cases'][0]['altitude_m'] = 5000.0
    report = assess_performance(request(set_budget(project, b)))
    row = report['cases'][0]
    assert row['performance']['propulsion_status'] == 'outside_declared_map'
    assert row['id'] in report['sampled_performance_envelope']['minimum_lower_thrust_margin']['excluded_case_ids']

def test_unmet_thrust_mass_and_pressure_remain_explicit_completed_calculations(project):
    data = get_operating_map(project)
    data['net_thrust_n'] = [[1.0, 1.0], [1.0, 1.0]]
    p = set_operating_map(project, data)
    model = get_aero_definition(p)
    model['maximum_dynamic_pressure_pa'] = 1.0
    p = set_aero_definition(p, model)
    p['aircraft']['maximum_takeoff_mass_kg'] = 23.0
    report = assess_performance(request(p))
    row = report['cases'][0]['performance']
    assert row['status'] == report['screening_status'] == 'attention'
    assert row['quantities']['lower_thrust_margin']['value'] < 0
    assert row['quantities']['force_balance_acceleration']['value'] < 0
    assert row['checks']['mass_within_takeoff_limit'] is False
    assert row['checks']['dynamic_pressure_within_limit'] is False
    assert row['checks']['reduced_thrust_covers_drag'] is False
    assert report['cases'][0]['screening_status'] == row['status']
    assert report['cases'][0]['screens'] == row['checks']
    assert 'lower_static_thrust_exceeds_weight' in report['cases'][0]['static_screens']

def test_tied_sampled_extrema_retain_all_case_ids(project):
    b = get_budget(project)
    first = deepcopy(b['cases'][0])
    duplicate = {**deepcopy(first), 'id': str(uuid4()), 'name': 'Identical sample'}
    b['cases'] = [first, duplicate]
    report = assess_performance(request(set_budget(project, b)))
    for entry in report['sampled_performance_envelope'].values():
        assert entry['case_ids'] == [first['id'], duplicate['id']] and (not entry['excluded_case_ids'])

@pytest.mark.parametrize('key,value', [('schema_version', True), ('model', 'automatic_cfd'), ('reference_area_basis', 'full_wing'), ('source', ' '), ('zero_lift_drag_coefficient', -1), ('zero_lift_drag_coefficient', True), ('oswald_efficiency', 0), ('oswald_efficiency', 1.1), ('drag_multiplier', 0.9), ('minimum_mach', -0.1), ('maximum_mach', 0.31), ('maximum_mach', 0), ('maximum_valid_lift_coefficient', 0), ('maximum_dynamic_pressure_pa', float('nan'))])
def test_rejects_invalid_or_ambiguous_aerodynamic_definitions(project, key, value):
    data = get_aero_definition(project)
    data[key] = value
    with pytest.raises(ValueError):
        validate_aero_definition(data)

def test_confirmation_configuration_ownership_and_freshness(project):
    original = deepcopy(project)
    for confirmed in (False, 1, 'yes', None):
        with pytest.raises(ValueError, match='Confirm'):
            make_performance_request(project, confirm_inputs=confirmed)
    r = request(project)
    p = add_configuration(project, 'Other', {})
    assert get_aero_definition(p, 'Other') is None
    p = set_aero_definition(p, draft_aero_definition(p, 'Other'), 'Other')
    assert compare_request(r, p) == 'current'
    p = update_configuration(p, 'Other', {}, new_name='Renamed')
    assert get_aero_definition(p, 'Renamed') is not None
    assert len(remove_configuration(p, 'Renamed')['performance_inputs']['configurations']) == 1
    assert compare_request(r, set_aero_definition(p, None)) == 'aerodynamic_definition_missing'
    model = get_aero_definition(p)
    model['source'] += ' revised'
    assert compare_request(r, set_aero_definition(p, model)) == 'stale'
    assert compare_request(r, set_operating_map(p, None)) == 'stale'
    assert project == original
    bad = deepcopy(p)
    bad['performance_inputs']['configurations']['unknown'] = model
    with pytest.raises(ValueError, match='unknown configuration'):
        validate_project(bad)

@pytest.mark.parametrize('artifact', ['performance-cases.json', 'performance-cases.csv'])
def test_verified_jobs_cache_and_re_pinned_semantic_corruption(project, tmp_path, artifact):
    workspace = ProjectWorkspace(tmp_path)
    try:
        first = workspace.submit_performance_cases(project, confirm_inputs=True, use_cache=False)
        assert first.wait(30).to_document()['status'] == 'succeeded'
        expected = read_performance_run(first.directory)['report']
        second = workspace.submit_performance_cases(project, confirm_inputs=True)
        second.wait(30)
        assert second.snapshot()['cache_hit'] and read_performance_run(second.directory)['report'] == expected
        path = first.directory / 'execution' / artifact
        if artifact.endswith('.json'):
            report = json.loads(path.read_text())
            report['cases'][0]['performance']['quantities']['allowed_drag']['value'] = 999.0
            path.write_text(json.dumps(report))
        else:
            path.write_bytes(path.read_bytes() + b'corrupt-row\n')
        result_path = first.directory / 'result.json'
        result = json.loads(result_path.read_text())
        next((x for x in result['artifacts'] if Path(x['path']).name == artifact))['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
        result_path.write_text(json.dumps(result))
        with pytest.raises(ValueError, match='disagrees'):
            read_performance_run(first.directory)
        retried = workspace.submit_performance_cases(project, confirm_inputs=True)
        retried.wait(30)
        assert not retried.snapshot()['cache_hit'] and read_performance_run(retried.directory)['report'] == expected
    finally:
        workspace.close()

def test_cancelled_and_failed_runs_are_isolated_and_not_reused(project, tmp_path, monkeypatch):
    entered, release = (Event(), Event())
    original = PerformanceCasesAdapter.execute_job

    def controlled(self, request, directory, context):
        entered.set()
        assert release.wait(15)
        return original(self, request, directory, context)
    monkeypatch.setattr(PerformanceCasesAdapter, 'execute_job', controlled)
    workspace = ProjectWorkspace(tmp_path)
    try:
        cancelled = workspace.submit_performance_cases(project, confirm_inputs=True)
        assert entered.wait(15)
        cancelled.cancel()
        assert not workspace.ready_to_close()
        release.set()
        assert cancelled.wait(30).to_document()['status'] == 'cancelled'

        def failure(*args):
            raise ValueError('isolated test error')
        monkeypatch.setattr(PerformanceCasesAdapter, 'execute_job', failure)
        failed = workspace.submit_performance_cases(project, confirm_inputs=True)
        assert failed.wait(30).to_document()['status'] == 'failed'
        monkeypatch.setattr(PerformanceCasesAdapter, 'execute_job', original)
        retry = workspace.submit_performance_cases(project, confirm_inputs=True)
        retry.wait(30)
        assert retry.snapshot()['status'] == 'succeeded' and (not retry.snapshot()['cache_hit'])
    finally:
        release.set()
        workspace.close()
    with pytest.raises(RuntimeError, match='closed'):
        workspace.submit_performance_cases(project, confirm_inputs=True)


def test_actual_desktop_editor_frozen_table_history_and_close_wait(project, tmp_path, monkeypatch):
    import tkinter as tk
    from tkinter import ttk
    from ui_harness import EngineeringTestWindow as IntegratedWorkflowUI
    import ui_harness as workspace_ui
    from redpoint.engineering import mass_sizing_ui
    try: root = tk.Tk()
    except tk.TclError: pytest.skip('Tk display unavailable')
    root.withdraw()
    monkeypatch.setattr(workspace_ui, 'APP_DATA_DIRECTORY', tmp_path / 'desktop-data')
    errors = []
    monkeypatch.setattr(mass_sizing_ui.messagebox, 'showerror', lambda *a, **kw: errors.append(a))
    app = None
    release = Event()
    def descendants(widget):
        for child in widget.winfo_children():
            yield child
            yield from descendants(child)
    try:
        app = IntegratedWorkflowUI(root)
        app.project = project
        app.project_path = save_project(project, tmp_path / 'desktop.prism')
        app.refresh()
        panel = app.performance_cases_panel
        panel.refresh_saved()
        assert 'declared polar/table' in panel.message.get() and panel.error_title == 'Performance assessment unavailable'
        assert app.book.nav.item(str(panel), 'text') == 'Performance Cases'
        app.book.select(panel)
        root.deiconify(); root.geometry('1040x720')
        root.update()
        assert app.notebook.select() == str(panel)
        for widget in descendants(panel):
            if isinstance(widget, ttk.Button):
                assert widget.winfo_ismapped() and widget.winfo_width() >= widget.winfo_reqwidth()
        assert not any(isinstance(x, ttk.Button) and x.cget('text') == 'Review design mass…' for x in descendants(panel))
        dialog = panel.edit_definition()
        source = next(x for x in descendants(dialog) if isinstance(x, ttk.Entry) and int(x.grid_info()['row']) == 1)
        source.delete(0, 'end'); source.insert(0, 'Reviewed synthetic desktop polar')
        next(x for x in descendants(dialog) if isinstance(x, ttk.Button) and x.cget('text') == 'Apply to draft project').invoke()
        root.update()
        assert get_aero_definition(app.project)['source'] == 'Reviewed synthetic desktop polar'
        assert not panel.confirm.get()
        panel.confirm.set(True)
        panel.run()
        deadline = time.monotonic() + 30
        while panel.busy() and time.monotonic() < deadline:
            root.update(); time.sleep(.01)
        panel._poll()
        assert not panel.busy() and len(panel.case_table.get_children()) == 2
        assert 'low-speed performance' in panel.summary.get('1.0', 'end')
        panel.retain(); panel.open_saved()
        assert 'current' in panel.message.get()
        frozen = [panel.case_table.item(x, 'values') for x in panel.case_table.get_children()]
        data = get_aero_definition(app.project)
        revised = {**data, 'zero_lift_drag_coefficient': .04}
        panel._commit_definition(revised, data, 'baseline', panel._owner('baseline'))
        panel.compare()
        assert 'stale' in panel.message.get() and not panel.confirm.get()
        assert [panel.case_table.item(x, 'values') for x in panel.case_table.get_children()] == frozen
        entered = Event()
        original = PerformanceCasesAdapter.execute_job
        def controlled(self, request, directory, context):
            entered.set(); assert release.wait(15)
            return original(self, request, directory, context)
        monkeypatch.setattr(PerformanceCasesAdapter, 'execute_job', controlled)
        panel.confirm.set(True); panel.reuse.set(False); panel.run()
        assert entered.wait(15)
        closed = []
        app.request_close(lambda: closed.append(True))
        assert not closed
        release.set()
        deadline = time.monotonic() + 30
        while not closed and time.monotonic() < deadline:
            root.update(); time.sleep(.01)
        assert closed == [True] and not panel.busy() and not errors
    finally:
        release.set()
        if app: app.close()
        root.destroy()
