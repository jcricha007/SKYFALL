import hashlib
import json
import pytest
from pathlib import Path
from redpoint.producer_inputs import load_mapping,anvil_participation_evidence,whisper_report_evidence


def test_actual_installed_anvil_writer_fixture():
    root=Path(__file__).parent/'fixtures/producer-anvil'
    provenance=json.loads((root/'provenance.json').read_text())
    assert hashlib.sha256((root/'participation.csv').read_bytes()).hexdigest()==provenance['fixture_sha256']
    result=anvil_participation_evidence(root/'participation.csv','synthetic-revision')['inputs']['structures']
    assert '2.5 kg' in result['evidence'] and 'mass' not in result


def test_hash_bound_mapping_and_revision(tmp_path):
    source=tmp_path/'source.json'; source.write_text('{"result":1}')
    doc=dict(schema_version=1,kind='redpoint-producer-mapping',producer='ANVIL',producer_version='2',design_revision='design-4',
        artifacts=[dict(path=source.name,sha256=hashlib.sha256(source.read_bytes()).hexdigest())],
        mapping=dict(schema_version=1,kind='redpoint-engineering-inputs',configuration_id='design-4',
        inputs=dict(structures=dict(source=dict(status='calculated',reference='modal study'),evidence='not flexible dynamics'))))
    path=tmp_path/'mapping.json'; path.write_text(json.dumps(doc))
    assert 'mapping_sha256' in load_mapping(path)['inputs']['structures']['source']['reference']
    source.write_text('{}')
    with pytest.raises(ValueError,match='changed'): load_mapping(path)
    doc['design_revision']='design-5';path.write_text(json.dumps(doc))
    with pytest.raises(ValueError,match='revision'): load_mapping(path)


def test_actual_anvil_csv_shape_is_evidence_only(tmp_path):
    p=tmp_path/'participation.csv';p.write_text('mode,frequency_hz,axis,physical_mesh_mass_kg,convention\n1,10,X,2.5,test\n1,10,Y,2.5,test\n')
    result=anvil_participation_evidence(p,'design-4')['inputs']['structures']
    assert 'mass' not in result and '2.5 kg' in result['evidence']


def test_whisper_point_never_becomes_flight_table(tmp_path):
    p=tmp_path/'report.json';p.write_text(json.dumps(dict(protocol=1,renderer_schema='whisper-static-report-v1',
        context=dict(coefficient_units='dimensionless'),report=dict(integrity='passed',numerical='failed',coefficients=dict(lift=.3,drag=.04)))))
    result=whisper_report_evidence(p,'design-4')['inputs']['aero']
    assert 'coefficient_maps' not in result and 'failed' in result['evidence']


@pytest.mark.parametrize('data',['[]','{"protocol":true}','{"protocol":1,"renderer_schema":"whisper-static-report-v1","report":[]}'])
def test_malformed_whisper_metadata_fails_as_validation_error(tmp_path,data):
    path=tmp_path/'report.json';path.write_text(data)
    with pytest.raises(ValueError):whisper_report_evidence(path,'design')


def test_nonfinite_exponent_in_nested_metadata_is_rejected():
    from redpoint.producer_inputs import decode
    with pytest.raises(ValueError,match='Nonfinite'):decode('{"nested":{"value":1e999}}')


@pytest.mark.parametrize('body',[
    'mode,mode,frequency_hz,axis,physical_mesh_mass_kg,convention\n1,2,10,X,2.5,test\n',
    'mode,frequency_hz,axis,physical_mesh_mass_kg,convention\n1,10,X,2.5,test\n1,10,X,2.5,test\n',
    'mode,frequency_hz,axis,physical_mesh_mass_kg,convention\n1,10,X,2.5,test\n1,11,Y,2.5,test\n',
    'mode,frequency_hz,axis,physical_mesh_mass_kg,convention\n1,10,X,2.5,test\n1,10,Y,2.5,other\n',
    'mode,frequency_hz,axis,physical_mesh_mass_kg,convention\nwrong,10,X,2.5,test\n',
    'mode,frequency_hz,axis,physical_mesh_mass_kg,convention\n1,10,X,2.5\n'])
def test_inconsistent_anvil_exports_are_not_admitted(tmp_path,body):
    path=tmp_path/'modal.csv';path.write_text(body)
    with pytest.raises(ValueError):anvil_participation_evidence(path,'design')
