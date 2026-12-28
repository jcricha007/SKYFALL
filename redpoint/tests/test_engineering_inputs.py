from copy import deepcopy
import itertools
import json
import pytest
from redpoint.aircraft_definition import capture
from redpoint.cli import main
from redpoint.engineering_inputs import compile_inputs, fidelity_report, load_bundle
from redpoint.model import prepare, resolve
from redpoint.scenario import default_scenario


def bundle(inputs=None):
    return dict(schema_version=1,kind='redpoint-engineering-inputs',configuration_id='fixture-rev1',inputs=inputs or {})

def item(**fields):
    return dict(source=dict(status='calculated',reference='synthetic fixture'),**fields)


def test_exact_project_design_revision_required():
    from redpoint.aircraft_definition import digest
    design=dict(id='HELIX-1',revision='2',sha256='a'*64)
    b=bundle(dict(structures=item(evidence='ANVIL inspection')))
    with pytest.raises(ValueError,match='identity'):compile_inputs(default_scenario(),b,design=design)
    b['configuration_id']='redpoint-design:'+digest(design)
    result=compile_inputs(default_scenario(),b,design=design)
    assert fidelity_report(result)['configuration_id']==b['configuration_id']
    with pytest.raises(ValueError,match='identity'):compile_inputs(default_scenario(),b,design={**design,'sha256':'b'*64})


def test_imported_mass_and_aero_drive_native_engine_analytically(tmp_path):
    from redpoint.physics_cases import engine,initialize
    s=default_scenario();d=capture(s)
    b=bundle(dict(structures=item(mass={**d['mass'],'mass_kg':1.7}),aero=item(
        coefficient_maps={'CL':dict(alpha_deg=[-20,40],mach=[0,.25],values=[[.2,.2],[.8,.8]],source='Synthetic analytical grid')},
        envelope=d['envelope'])))
    run=prepare(compile_inputs(s,b),tmp_path/'native');f,p=engine(run,.004);initialize(f,p,alpha=10)
    assert f['inertia/mass-slugs']*14.593902937206363==pytest.approx(1.7,rel=1e-7)
    expected=.5+f['fcs/elevator-pos-rad']*p['control_derivatives_per_rad']['elevator']['CL']
    expected+=f['velocities/q-aero-rad_sec']*p['derivatives_per_rad']['CL_q']*f['aero/ci2vel']
    assert f['aero/force/lift']/(f['aero/qbar-psf']*f['metrics/Sw-sqft'])==pytest.approx(expected,abs=1e-6)
    assert json.loads((run/'run.json').read_text())['model_status']=='estimated-unvalidated'

@pytest.mark.parametrize('domains',[c for n in range(4) for c in itertools.combinations(('cad','aero','structures'),n)])
def test_all_combinations(domains,tmp_path):
    s=default_scenario(); original=deepcopy(s);d=capture(s)
    inputs=dict(cad=item(reference=d['reference']),aero=item(aerodynamics=d['aerodynamics'],envelope=d['envelope']),structures=item(mass={**d['mass'],'mass_kg':1.7}))
    b=bundle({k:inputs[k] for k in domains});copy=deepcopy(b)
    result=compile_inputs(s,b);report=fidelity_report(result)
    assert s==original and b==copy
    assert report['aircraft_accuracy']=='unvalidated'
    assert set(report['evidence'])==set(domains)
    assert report['components'][0]['mode']==('mapped' if 'structures' in domains else 'baseline')
    assert resolve(result)[0]['mass']['mass_kg']==(1.7 if 'structures' in domains else d['mass']['mass_kg'])
    run=prepare(result,tmp_path/'run')
    assert json.loads((run/'engineering-fidelity.json').read_text())==report
    assert json.loads((run/'scenario.json').read_text())==result


def test_evidence_only_retains_dynamics():
    s=default_scenario();result=compile_inputs(s,bundle(dict(cad=item(evidence='STEP review'),structures=item(evidence='ANVIL modes'))))
    p,_=resolve(result);baseline,_=resolve(s)
    assert p['mass']['mass_kg']==baseline['mass']['mass_kg']
    assert p['tables']==baseline['tables']
    assert all(x['mode']=='baseline' for x in fidelity_report(result)['components'])
    assert 'flexible-body' in ' '.join(fidelity_report(result)['limitations'])


def test_conflicts_and_invalid_inputs():
    d=capture(default_scenario())
    with pytest.raises(ValueError,match='Conflicting mass'):
        compile_inputs(default_scenario(),bundle(dict(cad=item(mass=d['mass']),structures=item(mass=d['mass']))))
    with pytest.raises(ValueError,match='configuration_id'):
        compile_inputs(default_scenario(),bundle(dict(cad=item(evidence='geometry',configuration_id='other'))))
    with pytest.raises(ValueError,match='unknown'):
        compile_inputs(default_scenario(),bundle(dict(structures=item(stiffness=12))))
    d['mass']['mass_kg']=-1
    with pytest.raises(ValueError):compile_inputs(default_scenario(),bundle(dict(structures=item(mass=d['mass']))))

@pytest.mark.parametrize('change',['aircraft','bundle','hash','baseline'])
def test_snapshot_tampering(change,tmp_path):
    s=compile_inputs(default_scenario(),bundle())
    if change=='aircraft':s['aircraft_definition']['mass']['mass_kg']+=1
    if change=='bundle':s['engineering_inputs']['bundle']['configuration_id']='other'
    if change=='hash':s['engineering_inputs']['aircraft_sha256']='0'*64
    if change=='baseline':s['engineering_inputs']['baseline']['mass']['mass_kg']+=1
    with pytest.raises(ValueError,match='frozen aircraft'):prepare(s,tmp_path/'run')
    assert not (tmp_path/'run').exists()


def test_maps_replace_and_coverage():
    s=default_scenario();d=capture(s)
    aero=item(aerodynamics=d['aerodynamics'],envelope=d['envelope'])
    maps={'CL':dict(alpha_deg=[-20,40],mach=[0,.25],values=[[.1,.2],[.4,.5]],source='fixture')}
    s=compile_inputs(s,bundle(dict(aero=item(coefficient_maps=maps,envelope=d['envelope']))))
    report=fidelity_report(s)
    assert next(x for x in report['components'] if x['capability']=='aerodynamics')['mode']=='baseline'
    assert next(x for x in report['components'] if x['capability']=='coefficient_map.CL')['mode']=='mapped'
    assert 'coefficient_maps' not in compile_inputs(s,bundle(dict(aero=aero)))['aircraft_definition']
    aero['envelope']['mach'][1]=.3
    with pytest.raises(ValueError,match='baseline coverage'):compile_inputs(default_scenario(),bundle(dict(aero=aero)))


def test_native_mass_and_aero(tmp_path):
    from redpoint.physics_cases import engine,initialize
    d=capture(default_scenario())
    maps={'CL':dict(alpha_deg=[-20,40],mach=[0,.25],values=[[.1,.2],[.4,.5]],source='fixture')}
    inputs=dict(structures=item(mass={**d['mass'],'mass_kg':1.2}),aero=item(coefficient_maps=maps,envelope=d['envelope']))
    run=prepare(compile_inputs(default_scenario(),bundle(inputs)),tmp_path/'run')
    f,p=engine(run,.004);initialize(f,p,alpha=10,throttle=.5,speed=25)
    assert f['inertia/mass-slugs']*14.593902937206363==pytest.approx(1.2,rel=1e-7)
    cl=.1+(10+20)/60*.3+f['velocities/mach']/.25*.1
    actual=f['aero/force/lift']/(f['aero/qbar-psf']*f['metrics/Sw-sqft'])
    expected=cl+f['fcs/elevator-pos-rad']*p['control_derivatives_per_rad']['elevator']['CL']
    expected+=f['velocities/q-aero-rad_sec']*p['derivatives_per_rad']['CL_q']*f['aero/ci2vel']
    assert actual==pytest.approx(expected,abs=1e-8)


def test_cli(tmp_path):
    source=tmp_path/'bundle.json';out=tmp_path/'scenario.json'
    source.write_text(json.dumps(bundle(dict(structures=item(evidence='modes only')))))
    assert main(['engineering-compile',str(source),str(out)])==0
    assert main(['engineering-fidelity','--scenario',str(out)])==0
    saved=out.read_bytes()
    assert main(['engineering-compile',str(source),str(out)])==1
    assert out.read_bytes()==saved
    source.write_text('{"schema_version":1}')
    with pytest.raises(ValueError):load_bundle(source)


def test_sequential_import_retains_evidence_and_rejects_other_configuration():
    first=compile_inputs(default_scenario(),bundle(dict(cad=item(evidence="CAD review"))))
    second=compile_inputs(first,bundle(dict(structures=item(evidence="FEA review"))))
    assert set(fidelity_report(second)["evidence"])=={"cad","structures"}
    assert second["aircraft_definition"]["revision"]==first["aircraft_definition"]["revision"]+1
    other=bundle(dict(aero=item(evidence="CFD review")));other["configuration_id"]="different-aircraft"
    with pytest.raises(ValueError,match="configuration_id"):compile_inputs(first,other)


def test_empty_maps_rejected():
    d=capture(default_scenario())
    with pytest.raises(ValueError,match="at least one"):
        compile_inputs(default_scenario(),bundle(dict(aero=item(coefficient_maps={},envelope=d["envelope"]))))
