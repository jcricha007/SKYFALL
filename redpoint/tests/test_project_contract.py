from copy import deepcopy
import pytest
from redpoint import aircraft_project as p
from redpoint.project_contract import ProjectAdapter
from redpoint.scenario import default_scenario


def test_scenarios_roundtrip_and_host_stale_save(tmp_path):
    original=p.create('Aircraft',default_scenario())
    second=deepcopy(original['scenario']);second['name']='Approach'
    d=p.add_scenario(original,'Approach',scenario=second)
    assert d['scenario']['name']=='Approach' and original['schema_version']==1
    d=p.select_scenario(d,'Default');assert d['scenario']==original['scenario']
    adapter=ProjectAdapter();path=tmp_path/'p.json';adapter.save(d,path)
    assert adapter.load(path)['scenarios']==['Default','Approach']
    adapter.select('Approach');adapter.save(adapter.document)
    other=ProjectAdapter();other.load(path)
    adapter.select('Default');adapter.save(adapter.document)
    with pytest.raises(ValueError,match='changed'):other.save(other.document)
    assert p.load(path)['active_scenario']=='Default'
    adapter.save(adapter.document,tmp_path/'copy.json')
    assert p.load(tmp_path/'copy.json')==p.load(path)


def test_switch_keeps_unsaved_scenario_and_rebind_revokes_all():
    d=p.add_scenario(p.create('Aircraft',default_scenario()),'Cruise')
    current=deepcopy(d['scenario']);current['name']='Edited'
    d=p.select_scenario(d,'Default',current=current)
    assert d['scenarios']['Cruise']['name']=='Edited'
    for s in d['scenarios'].values():s['overrides']['aero']={'test':'old geometry'}
    d['scenario']=deepcopy(d['scenarios']['Default'])
    d=p.revise(d,design={'id':'new','revision':'2','sha256':'a'*64})
    assert all('aero' not in s['overrides'] for s in d['scenarios'].values())
    d=p.remove_scenario(d,'Default');assert d['active_scenario']=='Cruise'
    with pytest.raises(ValueError):p.remove_scenario(d,'Cruise')
    with pytest.raises(ValueError):p.add_scenario(d,'cruise')
    d['scenario']['name']='diverged'
    with pytest.raises(ValueError,match='differs'):p.validate(d)


def test_host_edit_compile_and_rebind_are_transactional(tmp_path):
    adapter=ProjectAdapter();adapter.save(p.create('Host',default_scenario()),tmp_path/'host.json')
    assert adapter.compile()['readiness']['compiled_current']
    compiled=deepcopy(adapter.document)
    invalid=deepcopy(compiled['scenario']);invalid['duration_s']=-1
    with pytest.raises(ValueError):adapter.update(invalid)
    assert adapter.document==compiled
    edited=deepcopy(compiled['scenario']);edited['name']='Host edit'
    assert not adapter.update(edited)['readiness']['compiled_current']
    identity={'id':'aircraft','revision':'2','sha256':'a'*64}
    info=adapter.rebind(identity)
    assert info['design']==identity and info['producer_configuration_id']==p.configuration_id(adapter.document)
    adapter.save(adapter.document)
    restored=ProjectAdapter();restored.load(tmp_path/'host.json')
    assert restored.document==adapter.document


def test_host_compile_cannot_bypass_design_identity(tmp_path):
    from redpoint.engineering_inputs import compile_inputs
    bundle=dict(schema_version=1,kind='redpoint-engineering-inputs',configuration_id='other-design',inputs={})
    scenario=compile_inputs(default_scenario(),bundle)
    document=p.create('Host',scenario,design_id='current',design_revision='1',design_sha256='a'*64)
    adapter=ProjectAdapter();adapter.save(document,tmp_path/'host.json')
    before=deepcopy(adapter.document)
    with pytest.raises(ValueError,match='design revision'):adapter.compile()
    assert adapter.document==before


def test_host_compile_rechecks_asset_bytes_and_preserves_document(tmp_path):
    mesh=tmp_path/'source.stl';mesh.write_bytes(b'geometry')
    document=p.attach_asset(p.create('Host',default_scenario()),mesh,tmp_path)
    adapter=ProjectAdapter();adapter.save(document,tmp_path/'project.json')
    before=deepcopy(adapter.document)
    (tmp_path/document['assets'][0]['path']).write_bytes(b'changed after load')
    with pytest.raises(ValueError,match='Asset changed'):adapter.compile()
    assert adapter.document==before and adapter.document['compiled_binding'] is None
