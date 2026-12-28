# Numerical regression cases migrated from PRISM at 0db8e38.
from copy import deepcopy
import hashlib
import json
import pytest
from redpoint.engineering.aircraft_forces import draft_aircraft_trajectory_definition, draft_pitch_moment_trajectory_definition
from redpoint.engineering.point_polar_csv import import_polar_csv, read_polar_csv, export_polar_csv, main, MAX_BYTES
CSV = b'alpha_deg,cl,cd\n-20,-.4,.1\n0,.1,.05\n20,.6,.12\n'
MOMENT_CSV = b'alpha_deg,cl,cd,cm\n-20,-.4,.1,-.2\n0,.1,.05,.01\n20,.6,.12,.3\n'
MOMENT_EXPORT = b'alpha_deg,cl,cd,cm\n-20.0,-0.4,0.1,-0.2\n0.0,0.1,0.05,0.01\n20.0,0.6,0.12,0.3\n'

def test_csv_import_detaches_preserves_metadata_and_pins_exact_bytes():
    d = draft_aircraft_trajectory_definition()
    before = deepcopy(d)
    data = b'\xef\xbb\xbf' + CSV
    updated = import_polar_csv(d, 'aero', data)
    assert d == before and updated is not d
    p = updated['force_providers'][0]
    assert p['cl'] == [-0.4, 0.1, 0.6] and p['cd'] == [0.1, 0.05, 0.12]
    assert hashlib.sha256(data).hexdigest() in p['source']
    assert updated['force_providers'][1] == before['force_providers'][1]
    assert updated['force_environment'] == before['force_environment']
    assert p['reference_area_m2'] == before['force_providers'][0]['reference_area_m2']
    assert updated['attitude_control'] == before['attitude_control']
    roundtrip = import_polar_csv(updated, 'aero', export_polar_csv(updated, 'aero').encode())
    assert roundtrip['force_providers'][0]['cl'] == p['cl']

@pytest.mark.parametrize('data', [b'', b'wrong,cl,cd\n-1,0,.1\n1,0,.1', b'alpha_deg,cl,cd,extra\n-1,0,.1,x\n1,0,.1,x', b'alpha_deg,cl,cd\n0,0,.1\n0,1,.1', b'alpha_deg,cl,cd\n-1,0,.1', b'alpha_deg,cl,cd\n-1,0,-.1\n1,0,.1', b'alpha_deg,cl,cd\n-1,NaN,.1\n1,0,.1', b'alpha_deg,cl,cd\n-1,1e999,.1\n1,0,.1', b'alpha_deg,cl,cd\n-1,=1+2,.1\n1,0,.1', b'alpha_deg,cl,cd\n-1,0,.1\n1,0,.1\n\n', b'\xff', b'\x00', b'x' * (MAX_BYTES + 1), b'alpha_deg,cl,cd\n-1,"unclosed,.1\n1,0,.1'], ids=['empty', 'wrong-header', 'extra-column', 'duplicate-alpha', 'one-row', 'negative-cd', 'nan', 'overflow', 'formula', 'blank-row', 'invalid-utf8', 'nul', 'oversize', 'unclosed-quote'])
def test_invalid_csv_preserves_original(data):
    d = draft_aircraft_trajectory_definition()
    before = deepcopy(d)
    with pytest.raises(ValueError):
        import_polar_csv(d, 'aero', data)
    assert d == before

def test_initial_coverage_and_selected_provider_are_required():
    d = draft_aircraft_trajectory_definition()
    with pytest.raises(ValueError, match='outside_declared_alpha'):
        import_polar_csv(d, 'aero', b'alpha_deg,cl,cd\n1,0,.1\n2,0,.1')
    with pytest.raises(ValueError, match='provider id'):
        import_polar_csv(d, 'absent', CSV)
    d['force_providers'].append(deepcopy(d['force_providers'][0]))
    with pytest.raises(ValueError, match='provider id'):
        import_polar_csv(d, 'aero', CSV)

def test_import_can_repair_coefficient_values_but_does_not_hide_other_invalid_inputs():
    d = draft_aircraft_trajectory_definition()
    d['force_providers'][0]['cl'] = ['invalid']
    assert import_polar_csv(d, 'aero', CSV)['force_providers'][0]['cl'] == [-0.4, 0.1, 0.6]
    d['force_environment']['density_kg_m3'] = -1
    with pytest.raises(ValueError):
        import_polar_csv(d, 'aero', CSV)

def test_file_bounds_directory_and_symlink_are_rejected(tmp_path):
    d = draft_aircraft_trajectory_definition()
    p = tmp_path / 'polar.csv'
    p.write_bytes(CSV)
    assert read_polar_csv(d, 'aero', p)['force_providers'][0]['cl'][1] == 0.1
    with pytest.raises(ValueError):
        read_polar_csv(d, 'aero', tmp_path)
    p.write_bytes(b'x' * (MAX_BYTES + 1))
    with pytest.raises(ValueError):
        read_polar_csv(d, 'aero', p)
    link = tmp_path / 'link'
    try:
        link.symlink_to(p)
    except OSError:
        return
    with pytest.raises(ValueError):
        read_polar_csv(d, 'aero', link)

def test_cli_import_export_no_clobber_and_invalid_input_creates_no_output(tmp_path, capsys):
    definition = tmp_path / 'definition.json'
    definition.write_text(json.dumps(draft_aircraft_trajectory_definition()))
    source = tmp_path / 'supplied.csv'
    source.write_bytes(CSV)
    updated = tmp_path / 'updated.json'
    exported = tmp_path / 'exported.csv'
    args = ['import', '--definition', str(definition), '--provider', 'aero', '--csv', str(source), '--output', str(updated)]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)['review_required']
    before = updated.read_bytes()
    assert main(args) == 1
    capsys.readouterr()
    assert updated.read_bytes() == before
    assert main(['export', '--definition', str(updated), '--provider', 'aero', '--output', str(exported)]) == 0
    capsys.readouterr()
    assert exported.read_text().startswith('alpha_deg,cl,cd\n')
    source.write_bytes(b'bad')
    args[-1] = str(tmp_path / 'bad.json')
    assert main(args) == 1
    capsys.readouterr()
    assert not (tmp_path / 'bad.json').exists()
    definition.write_text('{"schema_version":6,"schema_version":6}')
    assert main(args) == 1
    assert 'Duplicate' in capsys.readouterr().out

def test_schema7_moment_csv_roundtrip_keeps_chord_other_providers_and_source_identity():
    d = draft_pitch_moment_trajectory_definition()
    before = deepcopy(d)
    data = b'\xef\xbb\xbf' + MOMENT_CSV
    updated = import_polar_csv(d, 'aero', data)
    assert d == before
    polar = updated['force_providers'][0]
    assert polar['cm'] == [-0.2, 0.01, 0.3]
    assert polar['reference_chord_m'] == before['force_providers'][0]['reference_chord_m']
    assert updated['force_providers'][1] == before['force_providers'][1]
    assert hashlib.sha256(data).hexdigest() in polar['source']
    assert export_polar_csv(updated, 'aero').encode() == MOMENT_EXPORT
    assert import_polar_csv(updated, 'aero', MOMENT_CSV)['force_providers'][0]['cm'] == polar['cm']

@pytest.mark.parametrize('data', [CSV, MOMENT_CSV.replace(b',cm', b',Cm'), b'alpha_deg,cl,cd,cm\n-20,0,.1,0\n20,0,.1\n', b'alpha_deg,cl,cd,cm\n-20,0,.1,NaN\n20,0,.1,0\n', b'alpha_deg,cl,cd,cm\n-20,0,.1,21\n20,0,.1,0\n'])
def test_schema7_invalid_moment_csv_preserves_original(data):
    d = draft_pitch_moment_trajectory_definition()
    before = deepcopy(d)
    with pytest.raises(ValueError):
        import_polar_csv(d, 'aero', data)
    assert d == before

def test_schema6_rejects_four_columns_and_schema7_legacy_provider_uses_three():
    d = draft_aircraft_trajectory_definition()
    with pytest.raises(ValueError, match='alpha_deg,cl,cd'):
        import_polar_csv(d, 'aero', MOMENT_CSV)
    newer = draft_pitch_moment_trajectory_definition()
    newer['force_providers'][0] = deepcopy(d['force_providers'][0])
    assert export_polar_csv(newer, 'aero').startswith('alpha_deg,cl,cd\n')
    assert import_polar_csv(newer, 'aero', CSV)['force_providers'][0]['cl'] == [-0.4, 0.1, 0.6]

def test_schema7_cli_import_export_with_cm(tmp_path, capsys):
    definition = tmp_path / 'moment.json'
    definition.write_text(json.dumps(draft_pitch_moment_trajectory_definition()))
    supplied = tmp_path / 'cm.csv'
    supplied.write_bytes(MOMENT_CSV)
    updated = tmp_path / 'updated.json'
    exported = tmp_path / 'export.csv'
    assert main(['import', '--definition', str(definition), '--provider', 'aero', '--csv', str(supplied), '--output', str(updated)]) == 0
    capsys.readouterr()
    assert json.loads(updated.read_text())['force_providers'][0]['cm'] == [-0.2, 0.01, 0.3]
    assert main(['export', '--definition', str(updated), '--provider', 'aero', '--output', str(exported)]) == 0
    capsys.readouterr()
    assert exported.read_bytes() == MOMENT_EXPORT
