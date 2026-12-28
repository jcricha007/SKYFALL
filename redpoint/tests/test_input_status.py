from types import SimpleNamespace
from redpoint.helix_properties import identity, review_helix
from redpoint.input_status import source_rows, stale_binding
from redpoint.scenario import default_scenario
from redpoint.solver_review import review_solvers
from test_desktop import workbench
from test_helix_properties import design
from test_solver_review import mappings


def test_current_stale_and_manual_states(tmp_path):
    scenario, ident, paths = mappings(tmp_path)
    applied = review_solvers(scenario, ident, paths, replace_mass=True)
    def states(doc):
        rows = source_rows(applied, doc, ident, {}, {'exit': '19', 'edited': {'exit'}})
        return {k: (owner, state) for k, owner, state, detail in rows}
    current = states(design())
    assert current['Mass'] == ('ANVIL', 'Calculated')
    assert current['Wing references'] == ('HELIX', 'Calculated')
    assert current['Coefficient maps'] == ('WHISPER', 'Calculated')
    assert current['Aerodynamics'][1] == 'Estimated'
    assert current['Launch speed'][1] == 'Manual'
    changed = dict(design(), revision='different')
    assert states(changed)['Mass'][1] == 'Outdated'
    assert stale_binding(applied, changed, ident)
    assert not stale_binding(applied, design(), ident)


def test_status_switches_on_revision_and_json_edit(workbench):
    app = workbench
    app.airframe_link.receive(design())
    app.airframe.commit_link(review_helix(default_scenario(), design()), identity(design()))
    app.show_page('sources')
    assert app.input_status.summary.get().startswith('Applied')
    app.airframe_link.receive(dict(design(), revision='another'))
    assert app.input_status.summary.get().startswith('Outdated')
    app.configuration.editor.insert('1.0', 'x')
    app.input_status.refresh()
    assert not app.input_status.table.get_children()
    assert 'JSON' in app.input_status.summary.get()


def test_bad_mesh_releases_binding_for_retry(workbench):
    app = workbench
    app._skyfall_design_bridge = SimpleNamespace(state={'geometry': 'g'})
    link = app.airframe_link
    link.receive(design())
    link.results.put((link.generation, None, 'Invalid mesh'))
    link.poll()
    state = app._skyfall_design_bridge.state
    assert state['geometry'] is None and state['phase'] == 'blocked'
    assert state['error'] == 'Invalid mesh'
    assert 'Resume' in app.airframe.message.get()
