from copy import deepcopy

import pytest

from redpoint.aircraft_project import configuration_id, load, save
from redpoint.helix_properties import configuration, identity, properties, review_helix
from redpoint.model import resolve
from redpoint.scenario import default_scenario
from test_desktop import workbench, pump_until


def design():
    mass = dict(mode='estimate', roll_kg_m2=1, pitch_kg_m2=2, yaw_kg_m2=2,
                center_of_mass_m=[.3, .01, .02])
    return dict(project=dict(aircraft=dict(design_mass_kg=3), mass_properties=mass,
                             engineering=dict(project_id='test')),
                domains=dict(geometry='shape'), revision='a'*64, snapshot='c'*64,
                units='m', frame='geometry_aru', references=dict(span_m=2, area_m2=.4, chord_m=.23))


def test_review_does_not_mutate_inputs_and_compiles_dimensions():
    scenario = default_scenario()
    doc = design()
    before = deepcopy(scenario)
    applied = review_helix(scenario, doc)
    assert before == scenario
    model, xml = resolve(applied)
    assert model['reference']['S_m2'] == .4 and model['reference']['b_m'] == 2
    assert model['reference']['cbar_m'] == .23 and model['mass']['mass_kg'] == 3
    assert applied['aircraft_definition']['mass']['cg_structural_m'] == [.3, .01, .02]
    assert applied['engineering_inputs']['bundle']['configuration_id'] == configuration(identity(doc))
    with pytest.raises(ValueError, match='another revision'):
        review_helix(applied, dict(doc, revision='e'*64))


def test_layout_requires_declared_axes_and_centroid():
    doc = design()
    props = doc['project']['mass_properties']
    props.update(mode='layout', total_mass_kg=4, layout_file='never-opened',
                 inertia_tensor_kg_m2=[[2, .1, 0], [.1, 2, 0], [0, 0, 3]])
    assert properties(doc)[1] is None
    props.update(frame='body_frd', tensor_reference='aggregate_center_of_mass')
    assert properties(doc)[1]['cg_structural_m'] == [-.3, .01, -.02]
    props.update(frame='geometry_aru')
    assert properties(doc)[1]['inertia_body_kgm2'][0][1] == -.1
    doc['references']['span_m'] = -1
    with pytest.raises(ValueError):
        properties(doc)


def test_review_stale_then_apply_and_reopen(workbench, tmp_path, monkeypatch):
    errors = []
    monkeypatch.setattr('redpoint.engineering_inputs_ui.messagebox.showerror',
                        lambda title, message, **kw: errors.append(message))
    app = workbench
    form = app.configuration.engineering_inputs
    app.airframe_link.receive(design())
    app.airframe.review_properties()
    pump_until(app, lambda: not form.pending)
    assert form.candidate and not app.aircraft_project.document
    updated = dict(design(), revision='b'*64)
    app.airframe_link.receive(updated)
    form.apply()
    assert 'HELIX changed' in errors[-1]
    app.airframe.review_properties()
    pump_until(app, lambda: not form.pending)
    form.apply()
    target = tmp_path/'test.redpoint.json'
    save(target, app.aircraft_project.document)
    assert configuration_id(load(target)) == configuration(identity(updated))
