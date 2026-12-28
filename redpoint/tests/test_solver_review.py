from copy import deepcopy
import hashlib
import json

import pytest

from redpoint.helix_properties import configuration, identity, review_helix
from redpoint.scenario import default_scenario
from redpoint.solver_review import review_solvers
from redpoint.engineering_inputs import fidelity_report
from test_helix_properties import design
from test_desktop import pump_until, workbench


def mappings(root):
    doc = design()
    scenario = review_helix(default_scenario(), doc)
    model = scenario['aircraft_definition']
    key = configuration(identity(doc))
    records = dict(WHISPER=('aero', dict(
        coefficient_maps={'CL': dict(alpha_deg=[-30, 60], mach=[0, .25],
                                     values=[[.1, .2], [.3, .4]], source='Synthetic grid')},
        envelope=model['envelope'])),
        ANVIL=('structures', dict(mass=dict(model['mass'], mass_kg=4.5))))
    result = []
    for producer, (domain, data) in records.items():
        artifact = root/(producer + '.txt')
        artifact.write_text('synthetic')
        pin = hashlib.sha256(artifact.read_bytes()).hexdigest()
        data.update(source=dict(status='calculated', reference='Synthetic test'))
        bundle = dict(schema_version=1, kind='redpoint-engineering-inputs',
                      configuration_id=key, inputs={domain: data})
        manifest = dict(schema_version=1, kind='redpoint-producer-mapping', producer=producer,
                        producer_version='1', design_revision=key,
                        artifacts=[dict(path=artifact.name, sha256=pin)], mapping=bundle)
        path = root/(producer + '.json')
        path.write_text(json.dumps(manifest))
        result.append(path)
    return scenario, identity(doc), result


def test_review_pair_preserves_dimensions_and_sources(tmp_path):
    scenario, ident, paths = mappings(tmp_path)
    old = deepcopy(scenario)
    with pytest.raises(ValueError, match='already supplies'):
        review_solvers(scenario, ident, paths)
    merged = review_solvers(scenario, ident, paths, replace_mass=True)
    assert scenario == old
    model = merged['aircraft_definition']
    assert model['mass']['mass_kg'] == 4.5 and model['reference']['b_m'] == 2
    assert 'CL' in model['coefficient_maps']
    report = fidelity_report(merged)
    assert report['evidence']['cad']['mapped_fields'] == ['reference']
    for key in ['structures', 'aero']:
        assert 'mapping_sha256' in report['evidence'][key]['source']['reference']
    first = review_solvers(scenario, ident, paths[:1])
    next_one = review_solvers(first, ident, paths[1:], replace_mass=True)
    assert next_one['aircraft_definition']['coefficient_maps'] == model['coefficient_maps']


def test_wrong_revision_duplicate_modified_and_partial(tmp_path):
    scenario, ident, paths = mappings(tmp_path)
    with pytest.raises(ValueError, match='different aircraft'):
        review_solvers(scenario, dict(ident, revision='another'), paths)
    with pytest.raises(ValueError, match='only one'):
        review_solvers(scenario, ident, paths[:1]*2)
    doc = json.loads(paths[1].read_text())
    item = doc['mapping']['inputs']['structures']
    item.pop('mass')
    item['evidence'] = 'modal only'
    paths[1].write_text(json.dumps(doc))
    with pytest.raises(ValueError, match='Modal'):
        review_solvers(scenario, ident, paths, replace_mass=True)
    (tmp_path/'WHISPER.txt').write_text('different')
    with pytest.raises(ValueError, match='changed'):
        review_solvers(scenario, ident, paths)


def test_solver_buttons_compile_a_single_candidate(workbench, tmp_path, monkeypatch):
    _, _, paths = mappings(tmp_path)
    app = workbench
    app.airframe_link.receive(design())
    editor = app.configuration.engineering_inputs
    errors = []
    monkeypatch.setattr('redpoint.engineering_inputs_ui.messagebox.showerror',
                        lambda title, message, **kw: errors.append(message))
    monkeypatch.setattr('redpoint.engineering_inputs_ui.filedialog.askopenfilenames',
                        lambda **kw: list(map(str, paths)))
    app.airframe.review_properties()
    pump_until(app, lambda: not editor.pending)
    editor.apply()
    editor.replace_mass.set(True)
    editor.solver_button.invoke()
    pump_until(app, lambda: not editor.pending)
    assert editor.candidate and not errors
    editor.replace_mass.set(False)
    editor.apply()
    assert 'selection changed' in errors[-1]
    assert app.scenario()['aircraft_definition']['mass']['mass_kg'] == 3
    editor.replace_mass.set(True)
    editor.apply()
    assert app.scenario()['aircraft_definition']['mass']['mass_kg'] == 4.5
    assert 'CL' in app.scenario()['aircraft_definition']['coefficient_maps']
